"""
Human-in-the-Loop (HITL) approval manager for GovBid AI.

Manages approval gates in the bid pipeline by writing to and reading
from the ``approval_queue`` table in Supabase.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from govbid.models.enums import ApprovalStatus
from govbid.tools.supabase_tools import (
    execute_supabase_insert,
    execute_supabase_query,
    execute_supabase_update,
)

logger = logging.getLogger(__name__)


class HITLManager:
    """Coordinates human approval checkpoints in the bid pipeline."""

    async def request_approval(
        self,
        rfp_id: str,
        checkpoint_type: str,
        agent_name: str,
        data: dict[str, Any],
    ) -> str:
        """Create an approval request in the approval_queue table.

        Args:
            rfp_id: The RFP / bid identifier.
            checkpoint_type: Type of checkpoint (e.g. ``discovered_to_qualified``).
            agent_name: Name of the agent that produced the data under review.
            data: Agent output or context for the reviewer.

        Returns:
            The generated approval_id (UUID string).
        """
        approval_id = str(uuid.uuid4())
        record = {
            "id": approval_id,
            "rfp_id": rfp_id,
            "checkpoint_type": checkpoint_type,
            "requested_by": agent_name,
            "status": ApprovalStatus.PENDING.value,
            "context": data,
        }

        result = await execute_supabase_insert(
            {"table": "approval_queue", "records": [record]}
        )

        if "error" in result:
            logger.error(
                "Failed to create approval request for bid %s: %s",
                rfp_id,
                result["error"],
            )
            raise RuntimeError(
                f"Could not create approval: {result['error']}"
            )

        logger.info(
            "Approval requested: id=%s bid=%s checkpoint=%s agent=%s",
            approval_id,
            rfp_id,
            checkpoint_type,
            agent_name,
        )
        return approval_id

    async def check_approval(self, approval_id: str) -> ApprovalStatus:
        """Check the current status of an approval request.

        Args:
            approval_id: The UUID of the approval item.

        Returns:
            Current ApprovalStatus (PENDING, APPROVED, or REJECTED).
        """
        result = await execute_supabase_query(
            {
                "table": "approval_queue",
                "columns": ["status"],
                "filters": [
                    {"column": "id", "operator": "eq", "value": approval_id}
                ],
                "limit": 1,
            }
        )

        records = result.get("records", [])
        if not records:
            logger.warning("Approval %s not found", approval_id)
            return ApprovalStatus.PENDING

        try:
            return ApprovalStatus(records[0]["status"])
        except (KeyError, ValueError):
            return ApprovalStatus.PENDING

    async def poll_approvals(self) -> list[dict[str, Any]]:
        """Find all newly approved items in the approval_queue.

        Returns:
            List of approval records with status == APPROVED that have not
            yet been processed (resolved_at is null).
        """
        result = await execute_supabase_query(
            {
                "table": "approval_queue",
                "filters": [
                    {
                        "column": "status",
                        "operator": "eq",
                        "value": ApprovalStatus.APPROVED.value,
                    },
                    {
                        "column": "decided_at",
                        "operator": "is",
                        "value": None,
                    },
                ],
                "order_by": "created_at",
                "limit": 50,
            }
        )

        records = result.get("records", [])
        if records:
            logger.info("Polled %d newly approved items", len(records))
        return records

    async def resume_after_approval(self, approval_id: str) -> None:
        """Resume orchestration after an approval is granted.

        Marks the approval as resolved, then advances the bid through
        the orchestrator.

        Args:
            approval_id: The UUID of the approved item.
        """
        # Mark as resolved
        now = datetime.now(timezone.utc).isoformat()
        await execute_supabase_update(
            {
                "table": "approval_queue",
                "updates": {"decided_at": now},
                "filters": [
                    {"column": "id", "operator": "eq", "value": approval_id}
                ],
            }
        )

        # Fetch the approval record to get rfp_id
        result = await execute_supabase_query(
            {
                "table": "approval_queue",
                "columns": ["rfp_id", "checkpoint_type"],
                "filters": [
                    {"column": "id", "operator": "eq", "value": approval_id}
                ],
                "limit": 1,
            }
        )
        records = result.get("records", [])
        if not records:
            logger.error(
                "Cannot resume: approval %s not found", approval_id
            )
            return

        bid_id = records[0]["rfp_id"]
        checkpoint = records[0].get("checkpoint_type", "")

        logger.info(
            "Resuming bid %s after approval %s (checkpoint=%s)",
            bid_id,
            approval_id,
            checkpoint,
        )

        # Advance the bid to its next stage
        from govbid.orchestrator.engine import BidOrchestrator

        orchestrator = BidOrchestrator()

        # The bid is still at the pre-gate stage — we need to update it
        # to the post-gate stage and then continue processing.
        current_stage = await orchestrator._get_current_stage(bid_id)
        if current_stage is None:
            logger.error("Cannot determine current stage for bid %s", bid_id)
            return

        valid_next = orchestrator.get_valid_transitions(current_stage)
        if valid_next:
            await orchestrator._update_stage(bid_id, valid_next[0])
            logger.info(
                "Bid %s advanced to %s after approval",
                bid_id,
                valid_next[0].value,
            )
