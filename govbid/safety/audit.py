"""Append-only audit log.

Every tool call, decision, approval and control change is recorded here. The table is
append-only (the database refuses UPDATE/DELETE/TRUNCATE) and hash-chained, so tampering is
detectable with :func:`verify_chain`.

There is one chain per tenant (``audit_log``) and one for the platform (``platform_audit_log``). Where an
event goes is decided by the scope the code runs in, never by an argument: work done for a tenant is that
tenant's, work done by the platform (ingestion, tenant administration, support access) is the platform's.

Fail closed: :func:`record` RAISES if the event cannot be written. Callers that cannot audit
an action must not perform it.
"""

from __future__ import annotations

import json
from typing import Any

from psycopg import AsyncConnection

from govbid.db import Database, Jsonb, get_db
from govbid.db.scope import ScopeError, current_scope
from govbid.repo.bids import as_uuid_or_none

EVENT_TYPES = frozenset(
    {
        "tool_call",
        "llm_call",
        "decision",
        "approval",
        "stage_change",
        "control_change",
        "auth",
        "webhook",
        "outbound",
        "system",
        "job",
        "escalation",
        "ingestion",
        "document",
        "classification",
        "knowledge",
        "draft",
        "pricing",
        "submission",
        "support",
        "tenant",
    }
)

# The platform's own chain accepts a smaller set of event types.
PLATFORM_EVENT_TYPES = frozenset(
    {
        "tenant",
        "support",
        "platform_control",
        "auth",
        "ingestion",
        "job",
        "overlap",
        "document",
        "classification",
        "decision",
        "system",
    }
)

_MAX_STRING = 2000


def clip(value: Any, limit: int = _MAX_STRING) -> Any:
    """Make ``value`` JSON-safe and bounded: the audit log records evidence, not megabytes."""
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"...[+{len(value) - limit} chars]"
    if isinstance(value, dict):
        return {str(k): clip(v, limit) for k, v in list(value.items())[:100]}
    if isinstance(value, (list, tuple)):
        return [clip(v, limit) for v in list(value)[:100]]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return clip(str(value), limit)


async def record(
    event_type: str,
    actor: str,
    *,
    rfp_id: Any = None,
    subject: str | None = None,
    detail: dict[str, Any] | None = None,
    db: Database | None = None,
    conn: AsyncConnection | None = None,
    about_tenant: Any = None,
) -> None:
    """Append one event. Pass ``conn`` to write inside the caller's transaction.

    Inside a tenant scope the event goes on that tenant's chain; inside a platform scope, on the
    platform's (``about_tenant`` names the tenant an administrative event is about). With neither,
    nothing can be recorded and this raises: an unauditable action must not be taken.
    """
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown audit event type {event_type!r}")
    scope = current_scope()
    if scope.tenant_id is not None:
        params = (
            event_type,
            actor,
            as_uuid_or_none(rfp_id),
            subject,
            Jsonb(clip(detail or {})),
        )
        sql = (
            "INSERT INTO audit_log (event_type, actor, rfp_id, subject, detail) "
            "VALUES (%s, %s, %s, %s, %s)"
        )
    elif scope.platform:
        if event_type not in PLATFORM_EVENT_TYPES:
            raise ValueError(f"{event_type!r} is not an event the platform records")
        body = dict(detail or {})
        if rfp_id is not None:
            body["rfp_id"] = str(rfp_id)
        params = (
            event_type,
            actor,
            as_uuid_or_none(about_tenant),
            subject,
            Jsonb(clip(body)),
        )
        sql = (
            "INSERT INTO platform_audit_log (event_type, actor, tenant_id, subject, detail) "
            "VALUES (%s, %s, %s, %s, %s)"
        )
    else:
        raise ScopeError(
            f"cannot record a {event_type!r} event: the work belongs to no tenant and is not platform work"
        )
    if conn is not None:
        await conn.execute(sql, params)
    else:
        await (db or get_db()).execute(sql, params)


async def verify_chain(*, db: Database | None = None) -> list[dict[str, Any]]:
    """Return the first broken link (an empty list means the chain is intact)."""
    return await (db or get_db()).fetch_all("SELECT bad_seq, reason FROM audit_log_verify()")


async def list_events(
    *,
    event_type: str | None = None,
    rfp_id: Any = None,
    limit: int = 100,
    offset: int = 0,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if event_type:
        clauses.append("event_type = %s")
        params.append(event_type)
    if rfp_id:
        rid = as_uuid_or_none(rfp_id)
        if rid is None:
            return []
        clauses.append("rfp_id = %s")
        params.append(rid)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params += [limit, offset]
    return await (db or get_db()).fetch_all(
        f"SELECT seq, occurred_at, event_type, actor, rfp_id, subject, detail, row_hash "
        f"FROM audit_log {where} ORDER BY seq DESC LIMIT %s OFFSET %s",
        params,
    )


def preview(value: Any, limit: int = 500) -> str:
    """Short JSON preview of a tool input/output for the audit detail."""
    try:
        text = json.dumps(value, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "...[truncated]"
