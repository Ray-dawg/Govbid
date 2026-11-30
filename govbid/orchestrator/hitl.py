"""
Human-in-the-loop approvals.

An approval is created *pending* for a gate and bound to the exact artifact it covers. A human
decides it through the API (``repo.approvals.decide``). This module applies that decision to the
bid, in ONE transaction (REPEATABLE READ):

  approved:
    * lock the approval row;
    * re-hash the live artifact; if it no longer matches what the human approved, nothing moves
      (the approval is stamped stale and a fresh one must be requested);
    * compare-and-set the stage from ``stage_from`` to ``stage_to`` (the database also refuses
      this unless the approval is valid for exactly this transition);
    * stamp ``applied_at``.
  rejected:
    * return the bid to the gate's ``reject_to`` stage, attach the reviewer's feedback
      (``bid_feedback``) so the next agent run sees it, stamp ``applied_at``.

When the bid has ``autodrive`` on, the next stage run is queued in the SAME transaction (so a
crash cannot lose it). A rejection that leaves the bid where it is (the qualification gate)
switches ``autodrive`` off instead: the human said no to this very work, so it is not re-run
unattended.

The "submission" gate is the one exception to "approval moves the bid": an approved submission is
permission to SEND, and the bid becomes 'submitted' only when the send happened. It is therefore never
applied here; the submission service acts on it (a ``submit`` job) and moves the bid itself. A
REJECTED submission is applied like any other rejection (back to review, feedback attached).

Approving the review gate also makes the draft's clean sections FINAL in the same transaction: a person
approved them, and only final sections are ever assembled into a bid.

If the transaction fails nothing is consumed and the next poll retries. A stale approval can
never skip a stage. While the kill switch is engaged nothing is applied.
"""

from __future__ import annotations

import logging
from typing import Any

from psycopg import errors as pg_errors

from govbid.db import Database, get_db
from govbid.models.enums import ApprovalStatus, PipelineStage
from govbid.orchestrator.driver import continue_driving
from govbid.orchestrator.gates import GATES_BY_CHECKPOINT
from govbid.repo import approvals as approvals_repo
from govbid.safety import artifacts, audit, controls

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
        """Create (or refresh) the single pending approval for this gate."""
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
            "requested" if created else "refreshed",
            rfp_id,
            checkpoint_type,
            agent_name,
        )
        return approval_id

    async def check_approval(self, approval_id: str) -> ApprovalStatus:
        row = await approvals_repo.get(approval_id, db=self.db)
        return ApprovalStatus(row["status"])

    async def apply_next_approved(self) -> dict[str, Any] | None:
        """Apply at most one decided-but-unapplied approval. Returns a summary or None."""
        try:
            await controls.assert_running(db=self.db)
        except controls.KillSwitchEngaged:
            logger.warning("kill switch engaged: not applying approvals")
            return None

        try:
            return await self._apply_next()
        except pg_errors.SerializationFailure:
            # Another worker applied it between our snapshot and our lock: nothing to do.
            logger.info("approval was applied concurrently by another worker")
            return None

    async def _apply_next(self) -> dict[str, Any] | None:
        async with self.db.transaction() as conn:
            await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cur = await conn.execute(
                """
                SELECT * FROM approval_queue
                 WHERE status IN ('approved', 'rejected') AND applied_at IS NULL
                   AND NOT (checkpoint_type = 'submission' AND status = 'approved')
                 ORDER BY decided_at, id
                 LIMIT 1
                 FOR UPDATE SKIP LOCKED
                """
            )
            row = await cur.fetchone()
            if row is None:
                return None

            gate = GATES_BY_CHECKPOINT.get(row["checkpoint_type"])
            if not row["stage_from"] or not row["stage_to"] or gate is None:
                outcome, note = "unbound", "approval has no valid stage binding; not applied"
            elif row["status"] == "rejected":
                outcome, note = await self._apply_rejection(conn, row, gate.reject_to.value)
            else:
                outcome, note = await self._apply_approval(conn, row)

            await conn.execute(
                "UPDATE approval_queue SET applied_at = now(), apply_note = %s WHERE id = %s",
                (note, row["id"]),
            )
            if outcome in ("advanced", "stale"):
                # "stale": nothing moved and the step ledger for this visit was retired, so the
                # next run re-checks the changed artifact and asks for a fresh approval.
                await continue_driving(row["rfp_id"], requested_by="system:hitl", db=conn)
            elif outcome == "returned":
                if row["stage_from"] == gate.reject_to.value:
                    await self._stop_driving(conn, row)
                else:
                    await continue_driving(row["rfp_id"], requested_by="system:hitl", db=conn)
        logger.info("approval %s applied (%s): %s", row["id"], outcome, note)
        return {
            "approval_id": str(row["id"]),
            "rfp_id": str(row["rfp_id"]),
            "outcome": outcome,
            "advanced": outcome == "advanced",
            "note": note,
        }

    @staticmethod
    async def _stop_driving(conn: Any, row: dict[str, Any]) -> None:
        cur = await conn.execute(
            "UPDATE bid_state SET autodrive = false WHERE rfp_id = %s AND autodrive",
            (row["rfp_id"],),
        )
        if cur.rowcount:
            await audit.record(
                "decision",
                "system:hitl",
                rfp_id=row["rfp_id"],
                subject=str(row["id"]),
                detail={
                    "event": "autodrive_off",
                    "why": "rejected in place: the work was refused and is not re-run unattended",
                },
                conn=conn,
            )

    @staticmethod
    async def _apply_approval(conn: Any, row: dict[str, Any]) -> tuple[str, str]:
        if (
            row["decided_artifact_hash"] is None
            or row["decided_artifact_hash"] != row["artifact_hash"]
        ):
            return "stale", "approved artifact does not match the requested artifact; nothing moved"
        live = await artifacts.current_hash_for_row(row, db=conn)
        if live != row["artifact_hash"]:
            # A new visit to the same stage: finished steps for the old artifact must not be reused.
            await conn.execute(
                "UPDATE bid_state SET stage_seq = stage_seq + 1 "
                "WHERE rfp_id = %s AND current_stage = %s",
                (row["rfp_id"], row["stage_from"]),
            )
            return (
                "stale",
                "the artifact changed after approval; nothing moved (re-request approval)",
            )
        cur = await conn.execute(
            """
            UPDATE bid_state SET current_stage = %s, stage_entered_at = now()
             WHERE rfp_id = %s AND current_stage = %s
            """,
            (row["stage_to"], row["rfp_id"], row["stage_from"]),
        )
        if cur.rowcount == 1:
            if row["checkpoint_type"] == "review":
                await conn.execute(
                    "UPDATE proposal_sections SET status = 'final' "
                    "WHERE rfp_id = %s AND status IN ('draft', 'review') AND NOT blocking",
                    (row["rfp_id"],),
                )
            return "advanced", f"advanced {row['stage_from']} -> {row['stage_to']}"
        return "stale", f"stale: bid is not at '{row['stage_from']}'; nothing moved"

    @staticmethod
    async def _apply_rejection(conn: Any, row: dict[str, Any], reject_to: str) -> tuple[str, str]:
        if row["checkpoint_type"] == "submission":
            cur = await conn.execute(
                "SELECT 1 FROM submissions WHERE rfp_id = %s AND mode = 'live' "
                "AND status IN ('sending', 'awaiting_confirmation', 'unknown')",
                (row["rfp_id"],),
            )
            if await cur.fetchone():
                # a send is in flight or waiting for a person: sending the bid back to review now would
                # strand it. The attempt is resolved first (confirm or cancel), then it can go back.
                return "stale", "not applied: a submission is in progress for this bid"
        cur = await conn.execute(
            """
            UPDATE bid_state SET current_stage = %s, stage_entered_at = now(),
                   stage_seq = CASE WHEN current_stage = %s THEN stage_seq + 1 ELSE stage_seq END
             WHERE rfp_id = %s AND current_stage = %s
            """,
            (reject_to, reject_to, row["rfp_id"], row["stage_from"]),
        )
        if cur.rowcount != 1:
            return "stale", f"stale: bid is not at '{row['stage_from']}'; nothing moved"
        await conn.execute(
            """
            INSERT INTO bid_feedback (rfp_id, approval_id, gate, from_stage, to_stage, feedback, given_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                row["rfp_id"],
                row["id"],
                row["checkpoint_type"],
                row["stage_from"],
                reject_to,
                row["reviewer_notes"] or "(no feedback given)",
                row["decided_by"],
            ),
        )
        return "returned", f"rejected: returned to '{reject_to}' with feedback attached"

    async def apply_all_approved(self, limit: int = 100) -> int:
        n = 0
        while n < limit and await self.apply_next_approved() is not None:
            n += 1
        return n
