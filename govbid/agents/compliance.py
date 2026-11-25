"""
ComplianceAgent: checks drafted sections against the tender's requirements.

Fail closed. The result comes only from the terminal ``submit_result`` tool, validated against
:class:`ComplianceOutput`. Prose-wrapped, malformed or missing output is an ERROR with
``passed=False``; it is never read as "no findings". ``passed`` is DERIVED from the validated
fields (see ``ComplianceOutput.passed``), never taken from the model's say-so.

This agent does not touch approvals: the orchestrator requests the gate's approval from the
validated result, bound to the exact drafts and checklist that were checked.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.models.enums import AgentStatus
from govbid.models.schemas import ComplianceOutput, ComplianceResult
from govbid.tools.registry import build_toolset

logger = logging.getLogger(__name__)


class ComplianceAgent(BaseAgent):
    """Validates compliance and reports a derived pass/fail."""

    def __init__(self) -> None:
        tools, executors, access = build_toolset("compliance")
        super().__init__(
            name="compliance",
            tools=tools,
            executor_map=executors,
            tool_access=access,
            output_model=ComplianceOutput,
        )

    async def run(self, rfp_id: str, context: dict[str, Any]) -> ComplianceResult:
        base = await super().run(rfp_id, context)

        if base.status != AgentStatus.SUCCESS:
            return ComplianceResult(
                agent_name=self.name,
                rfp_id=rfp_id,
                status=AgentStatus.ERROR,
                passed=False,
                errors=base.errors or [base.output],
                tokens_used=base.tokens_used,
                iterations=base.iterations,
            )

        report = ComplianceOutput.model_validate(base.data)
        data = report.model_dump(mode="json")
        data["passed"] = report.passed
        return ComplianceResult(
            agent_name=self.name,
            rfp_id=rfp_id,
            status=AgentStatus.SUCCESS,
            data=data,
            summary=report.summary,
            passed=report.passed,
            mandatory_met=report.mandatory_met,
            mandatory_total=report.mandatory_total,
            findings=report.findings,
            requires_approval=True,
            tokens_used=base.tokens_used,
            iterations=base.iterations,
        )
