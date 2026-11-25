"""Agent run audit log (``agent_logs``). Writes raise on failure: no silent audit gaps."""

from __future__ import annotations

from typing import Any

from govbid.db import Database, Jsonb, get_db
from govbid.repo.bids import as_uuid_or_none

_STATUSES = ("started", "completed", "failed", "tool_call")


async def log_agent_run(
    *,
    agent_name: str,
    rfp_id: Any,
    action: str,
    status: str,
    input_summary: str | None = None,
    output_summary: str | None = None,
    error_message: str | None = None,
    duration_ms: int | None = None,
    token_count: int | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    db: Database | None = None,
) -> None:
    if status not in _STATUSES:
        raise ValueError(f"invalid agent_logs status {status!r}")
    db = db or get_db()
    await db.execute(
        """
        INSERT INTO agent_logs (agent_name, rfp_id, action, status, input_summary, output_summary,
                                error_message, duration_ms, token_count, tool_calls)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            agent_name,
            as_uuid_or_none(rfp_id),
            action,
            status,
            input_summary,
            (output_summary or "")[:2000] or None,
            error_message,
            duration_ms,
            token_count,
            Jsonb(tool_calls or []),
        ),
    )


async def list_logs(
    *,
    agent_name: str | None = None,
    rfp_id: Any = None,
    limit: int = 50,
    offset: int = 0,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    db = db or get_db()
    clauses: list[str] = []
    params: list[Any] = []
    if agent_name:
        clauses.append("agent_name = %s")
        params.append(agent_name)
    if rfp_id:
        rid = as_uuid_or_none(rfp_id)
        if rid is None:
            return []
        clauses.append("rfp_id = %s")
        params.append(rid)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params += [limit, offset]
    return await db.fetch_all(
        f"SELECT * FROM agent_logs {where} ORDER BY created_at DESC, id LIMIT %s OFFSET %s",
        params,
    )
