"""The step ledger: one row per COMPLETED agent step per stage visit.

A run that is interrupted (crash, restart, lost lease) and then retried reads this ledger and does
not repeat, or re-bill, a step that already finished. Only successful steps are recorded; a failed
step is simply run again. ``stage_seq`` (see migration 012) keeps one visit to a stage apart from
the next, so after a rejection the agents DO run again, with the reviewer's feedback.

At-least-once, not exactly-once: if a step's result is written but the ledger insert fails, the
step runs again. The agents' write tools replace rather than append, so that is safe.
"""

from __future__ import annotations

from typing import Any

from govbid.db import Database, Jsonb, get_db
from govbid.models.schemas import AgentResult
from govbid.repo.bids import as_uuid


async def get_step(
    rfp_id: Any, stage_seq: int, agent_name: str, *, db: Database | None = None
) -> AgentResult | None:
    row = await (db or get_db()).fetch_one(
        "SELECT result FROM bid_steps WHERE rfp_id = %s AND stage_seq = %s AND agent_name = %s",
        (as_uuid(rfp_id), stage_seq, agent_name),
    )
    return AgentResult.model_validate(row["result"]) if row else None


async def record_step(
    rfp_id: Any,
    stage: str,
    stage_seq: int,
    agent_name: str,
    result: AgentResult,
    *,
    db: Database | None = None,
) -> None:
    await (db or get_db()).execute(
        """
        INSERT INTO bid_steps (rfp_id, stage_seq, stage, agent_name, result, tokens_used)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, rfp_id, stage_seq, agent_name) DO NOTHING
        """,
        (
            as_uuid(rfp_id),
            stage_seq,
            stage,
            agent_name,
            Jsonb(result.model_dump(mode="json")),
            result.tokens_used,
        ),
    )


async def list_steps(rfp_id: Any, *, db: Database | None = None) -> list[dict[str, Any]]:
    return await (db or get_db()).fetch_all(
        "SELECT stage_seq, stage, agent_name, tokens_used, created_at FROM bid_steps "
        "WHERE rfp_id = %s ORDER BY stage_seq, created_at",
        (as_uuid(rfp_id),),
    )
