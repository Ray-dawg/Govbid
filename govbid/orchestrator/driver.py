"""Deciding WHEN a bid should be driven, as one predicate used everywhere.

A bid is drivable only if ALL of these hold:
  * the operator turned ``autodrive`` on for it (default off; nothing is driven unasked);
  * it has no open escalation (a human must look at it first);
  * it is not waiting on a human gate (an approval pending, or decided but not yet applied);
  * its stage has a transition (``ready`` waits for the Phase 7 submission gate);
  * its tender is still open for bids: not cancelled, not closed, closing time not passed;
  * its tender is classified DIRECT (a bid is emailed to a stated address) with every document
    read, decided on the tender's present version (Phase 4): anything else is a person's to submit.

Two callers use it: ``continue_driving`` (right after a stage change, in the same transaction as
the change, so a crash cannot lose the continuation) and ``sweep`` (a level-triggered safety net
that repairs anything an edge-triggered path missed: a crash between steps, a job that was
cancelled, an escalation that was resolved).
"""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection

from govbid.db import Database, get_db
from govbid.models.enums import PipelineStage
from govbid.orchestrator import queue
from govbid.orchestrator.engine import BidOrchestrator
from govbid.repo.bids import as_uuid

Queryable = Database | AsyncConnection

_DRIVABLE = """
SELECT b.rfp_id, b.current_stage
  FROM bid_state b
  JOIN rfps r ON r.id = b.rfp_id
 WHERE b.autodrive
   AND r.status = 'active'
   AND (r.closing_date IS NULL OR r.closing_date > now())
   AND EXISTS (SELECT 1 FROM current_classifications c
                WHERE c.rfp_id = b.rfp_id AND c.autonomous_eligible
                  AND c.content_hash IS NOT DISTINCT FROM r.content_hash)
   AND NOT EXISTS (SELECT 1 FROM escalations e
                    WHERE e.rfp_id = b.rfp_id AND e.resolved_at IS NULL)
   AND NOT EXISTS (SELECT 1 FROM approval_queue a
                    WHERE a.rfp_id = b.rfp_id AND a.stage_from = b.current_stage
                      AND (a.status = 'pending'
                           OR (a.status IN ('approved', 'rejected') AND a.applied_at IS NULL)))
"""


async def _rows(q: Queryable, sql: str, params: Any = None) -> list[dict[str, Any]]:
    if isinstance(q, AsyncConnection):
        cur = await q.execute(sql, params)
        return list(await cur.fetchall())
    return await q.fetch_all(sql, params)


async def continue_driving(
    rfp_id: Any, *, requested_by: str = "system:driver", db: Queryable | None = None
) -> str | None:
    """Queue the next stage run for this bid if it is drivable. Returns the job id or ``None``."""
    q: Queryable = db or get_db()
    rows = await _rows(q, _DRIVABLE + " AND b.rfp_id = %s", (as_uuid(rfp_id),))
    if not rows or not BidOrchestrator.has_transition(PipelineStage(rows[0]["current_stage"])):
        return None
    job_id, _created = await queue.enqueue(rfp_id, requested_by=requested_by, db=q)
    return job_id


async def sweep(*, db: Database | None = None) -> list[str]:
    """Queue every drivable bid that has no active job. Idempotent; safe to run from any worker."""
    db = db or get_db()
    queued: list[str] = []
    rows = await _rows(
        db,
        _DRIVABLE + " AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.rfp_id = b.rfp_id "
        "AND j.status IN ('queued', 'running'))",
    )
    for row in rows:
        if not BidOrchestrator.has_transition(PipelineStage(row["current_stage"])):
            continue
        job_id, created = await queue.enqueue(row["rfp_id"], requested_by="system:sweep", db=db)
        if created:
            queued.append(job_id)
    return queued
