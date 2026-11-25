"""
Human-in-the-loop approvals.

An approval is created *pending* for a gate. A human decides it through the API
(``repo.approvals.decide``). This module applies an approved decision to the bid:

  * in ONE transaction: lock the approval row, compare-and-set the bid stage from the
    approval's ``stage_from`` to ``stage_to``, and stamp ``applied_at``;
  * if the bid is no longer at ``stage_from`` the approval is stamped stale and nothing moves
    (so approving two overlapping approvals can never skip a stage);
  * if the transaction fails, nothing is consumed and the next poll retries.

Rejection handling (return to the prior stage with feedback attached) arrives in Phase 2.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.db import Database, get_db
from govbid.models.enums import ApprovalStatus, PipelineStage
from govbid.repo import approvals as approvals_repo

logger = logging.getLogger(__name__)


class HITLManager:
    def __init__(self, db: Database | None = None) -> None:
        self._db = db

    @property
    def db(self) -> Database:
        return self._db or get_db()

    async def request_approval(
        self,
        rfp_id: str,
        checkpoint_type: str,
        agent_name: str,
        data: dict[str, Any],
        *,
        stage_from: PipelineStage,
        stage_to: PipelineStage,
    ) -> str:
        """Create (or return the existing) pending approval for this gate."""
        approval_id, created = await approvals_repo.request(
            rfp_id=rfp_id,
            checkpoint_type=checkpoint_type,
            requested_by=agent_name,
            context=data,
            stage_from=stage_from.value,
            stage_to=stage_to.value,
            db=self.db,
        )
        logger.info(
            "approval %s %s: bid=%s gate=%s by=%s",
            approval_id,
            "requested" if created else "already pending",
            rfp_id,
            checkpoint_type,
            agent_name,
        )
        return approval_id

    async def check_approval(self, approval_id: str) -> ApprovalStatus:
        row = await approvals_repo.get(approval_id, db=self.db)
        return ApprovalStatus(row["status"])

    async def apply_next_approved(self) -> dict[str, Any] | None:
        """Apply at most one approved-but-unapplied approval. Returns a summary or None."""
        async with self.db.transaction() as conn:
            cur = await conn.execute(
                """
                SELECT * FROM approval_queue
                 WHERE status = 'approved' AND applied_at IS NULL
                 ORDER BY decided_at, id
                 LIMIT 1
                 FOR UPDATE SKIP LOCKED
                """
            )
            row = await cur.fetchone()
            if row is None:
                return None

            if not row["stage_from"] or not row["stage_to"]:
                advanced, note = False, "approval has no stage binding; not applied"
            else:
                cur = await conn.execute(
                    """
                    UPDATE bid_state SET current_stage = %s, stage_entered_at = now()
                     WHERE rfp_id = %s AND current_stage = %s
                    """,
                    (row["stage_to"], row["rfp_id"], row["stage_from"]),
                )
                if cur.rowcount == 1:
                    advanced, note = True, f"advanced {row['stage_from']} -> {row['stage_to']}"
                else:
                    advanced = False
                    note = f"stale: bid is not at '{row['stage_from']}'; nothing moved"

            await conn.execute(
                "UPDATE approval_queue SET applied_at = now(), apply_note = %s WHERE id = %s",
                (note, row["id"]),
            )
        logger.info("approval %s applied: %s", row["id"], note)
        return {
            "approval_id": str(row["id"]),
            "rfp_id": str(row["rfp_id"]),
            "advanced": advanced,
            "note": note,
        }

    async def apply_all_approved(self, limit: int = 100) -> int:
        n = 0
        while n < limit and await self.apply_next_approved() is not None:
            n += 1
        return n
