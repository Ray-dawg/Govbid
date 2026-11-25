"""
ComplianceAgent — validates proposal compliance against RFP requirements.

Parses Claude's structured output into a ``ComplianceResult`` and, when
findings exist, triggers a HITL approval gate so a human reviewer can
sign off before the bid advances.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.models.enums import AgentStatus, PipelineStage
from govbid.models.schemas import ComplianceFinding, ComplianceResult
from govbid.tools import (
    EMBED_EXECUTORS,
    EMBED_TOOLS,
    DB_EXECUTORS,
    DB_TOOLS,
)

logger = logging.getLogger(__name__)


class ComplianceAgent(BaseAgent):
    """Validates compliance and gates on HITL approval when findings exist."""

    def __init__(self) -> None:
        tools = DB_TOOLS + EMBED_TOOLS
        executors = {**DB_EXECUTORS, **EMBED_EXECUTORS}
        super().__init__(name="compliance", tools=tools, executor_map=executors)

    # ------------------------------------------------------------------
    # Overridden run — parse into ComplianceResult + HITL gate
    # ------------------------------------------------------------------

    async def run(self, rfp_id: str, context: dict[str, Any]) -> ComplianceResult:
        """Run compliance check and convert output to ComplianceResult."""
        # Delegate the agentic loop to BaseAgent
        base_result = await super().run(rfp_id, context)

        # Parse the structured JSON from Claude's text output
        findings: list[ComplianceFinding] = []
        passed = True
        mandatory_met = 0
        mandatory_total = 0

        try:
            raw = json.loads(base_result.output or "{}")
            mandatory_met = raw.get("mandatory_met", 0)
            mandatory_total = raw.get("mandatory_total", 0)
            passed = raw.get("passed", mandatory_met == mandatory_total)

            for f in raw.get("findings", []):
                findings.append(ComplianceFinding(**f))
        except (json.JSONDecodeError, TypeError):
            logger.warning(
                "[compliance] Could not parse structured output for rfp_id=%s; "
                "treating raw text as summary",
                rfp_id,
            )

        requires_approval = len(findings) > 0
        status = (
            AgentStatus.AWAITING_APPROVAL
            if requires_approval
            else AgentStatus(base_result.status)
        )

        result = ComplianceResult(
            agent_name=self.name,
            rfp_id=rfp_id,
            status=status,
            summary=base_result.output or "",
            passed=passed,
            mandatory_met=mandatory_met,
            mandatory_total=mandatory_total,
            findings=findings,
            requires_approval=requires_approval,
            tokens_used=base_result.tokens_used,
        )

        # If there are findings, request the gate's approval (idempotent per gate). Fail
        # closed: if it cannot be recorded the run is an error.
        if requires_approval:
            try:
                from govbid.orchestrator.gates import GATES
                from govbid.orchestrator.hitl import HITLManager

                gate = GATES[PipelineStage.DRAFTING]
                approval_id = await HITLManager().request_approval(
                    rfp_id=rfp_id,
                    checkpoint_type=gate.checkpoint_type,
                    agent_name=self.name,
                    data={
                        "passed": passed,
                        "mandatory_met": mandatory_met,
                        "mandatory_total": mandatory_total,
                        "findings": [f.model_dump() for f in findings],
                    },
                    stage_from=gate.stage_from,
                    stage_to=gate.stage_to,
                )
                logger.info("[compliance] approval %s for rfp_id=%s", approval_id, rfp_id)
            except Exception as exc:
                logger.exception("[compliance] could not record approval for rfp_id=%s", rfp_id)
                result.status = AgentStatus.ERROR
                result.errors.append(f"could not record approval: {exc}")

        return result
