"""Append-only audit log.

Every tool call, decision, approval and control change is recorded here. The table is
append-only (the database refuses UPDATE/DELETE/TRUNCATE) and hash-chained, so tampering is
detectable with :func:`verify_chain`.

Fail closed: :func:`record` RAISES if the event cannot be written. Callers that cannot audit
an action must not perform it.
"""

from __future__ import annotations

import json
from typing import Any

from psycopg import AsyncConnection

from govbid.db import Database, Jsonb, get_db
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
) -> None:
    """Append one event. Pass ``conn`` to write inside the caller's transaction."""
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown audit event type {event_type!r}")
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
