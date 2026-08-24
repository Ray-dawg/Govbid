"""
QualificationAgent — Go/No-Go decision with HITL approval gate.

Evaluates an RFP against company capabilities, capacity, and strategic
fit to produce a scored qualification decision.  When the result
requires human approval, it writes to the approval queue via HITLManager.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.models.enums import AgentStatus
from govbid.models.schemas import QualificationResult
from govbid.orchestrator.hitl import HITLManager
from govbid.tools import (
    EMBED_EXECUTORS,
    EMBED_TOOLS,
    SUPABASE_EXECUTORS,
    SUPABASE_TOOLS,
)

logger = logging.getLogger(__name__)


class QualificationAgent(BaseAgent):
    """Produces a Go/No-Go qualification decision for an RFP."""

    def __init__(self) -> None:
        tools = SUPABASE_TOOLS + EMBED_TOOLS
        executors = {**SUPABASE_EXECUTORS, **EMBED_EXECUTORS}
        super().__init__(name="qualification", tools=tools, executor_map=executors)
        self.hitl = HITLManager()

    async def run(self, rfp_id: str, context: dict[str, Any]) -> QualificationResult:
        """Run the qualification loop and parse into QualificationResult.

        After the base agent loop completes, the final text output is
        expected to contain a JSON block with go_decision, score,
        risk_flags, rationale, and requires_approval.  If human approval
        is required, an approval request is created via HITLManager.
        """
        start_time = time.monotonic()

        # Run the standard agentic loop via the parent class
        base_result = await super().run(rfp_id, context)

        # Attempt to parse the structured qualification data from output
        parsed = self._parse_qualification(base_result.output)

        result = QualificationResult(
            agent_name=self.name,
            rfp_id=rfp_id,
            status=base_result.status,
            data=parsed,
            summary=parsed.get("rationale", base_result.output[:500]),
            tokens_used=base_result.tokens_used,
            duration_seconds=time.monotonic() - start_time,
            go_decision=parsed.get("go_decision", False),
            score=parsed.get("score", 0.0),
            risk_flags=parsed.get("risk_flags", []),
            rationale=parsed.get("rationale", ""),
            requires_approval=parsed.get("requires_approval", True),
        )

        # If approval is needed, enqueue a HITL checkpoint
        if result.requires_approval:
            try:
                approval_id = await self.hitl.request_approval(
                    rfp_id=rfp_id,
                    checkpoint_type="qualification_go_nogo",
                    agent_name=self.name,
                    data=result.data,
                )
                result.status = AgentStatus.AWAITING_APPROVAL
                logger.info(
                    "Qualification for %s awaiting approval (id=%s)",
                    rfp_id,
                    approval_id,
                )
            except Exception:
                logger.exception(
                    "Failed to request HITL approval for %s", rfp_id
                )

        return result

    @staticmethod
    def _parse_qualification(output: str) -> dict[str, Any]:
        """Extract structured qualification data from Claude's text output.

        Looks for a JSON code block in the output.  Falls back to empty
        defaults if parsing fails.
        """
        import re

        # Try to find a JSON block (```json ... ``` or raw { ... })
        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", output, re.DOTALL)
        if not json_match:
            json_match = re.search(r"(\{.*\})", output, re.DOTALL)

        if json_match:
            try:
                return json.loads(json_match.group(1))
            except json.JSONDecodeError:
                logger.warning("Failed to parse qualification JSON from output")

        return {}
