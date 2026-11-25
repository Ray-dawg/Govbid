"""
QualificationAgent: a go/no-go recommendation for a tender.

The agent's ONLY way to produce a result is the terminal ``submit_result`` tool, validated
against :class:`QualificationOutput`. Prose is never parsed. If no valid result is submitted the
run is an ERROR (it is not turned into a "no-go" and not queued for approval).

This agent does not touch approvals: the orchestrator requests the gate's approval from the
agent's validated result.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.models.enums import AgentStatus
from govbid.models.schemas import QualificationOutput, QualificationResult
from govbid.tools.registry import build_toolset

logger = logging.getLogger(__name__)


class QualificationAgent(BaseAgent):
    """Produces a Go/No-Go qualification recommendation for an RFP."""

    def __init__(self) -> None:
        tools, executors, access = build_toolset("qualification")
        super().__init__(
            name="qualification",
            tools=tools,
            executor_map=executors,
            tool_access=access,
            output_model=QualificationOutput,
        )

    async def run(self, rfp_id: str, context: dict[str, Any]) -> QualificationResult:
        base = await super().run(rfp_id, context)

        if base.status != AgentStatus.SUCCESS:
            return QualificationResult(
                agent_name=self.name,
                rfp_id=rfp_id,
                status=AgentStatus.ERROR,
                go_decision=False,
                score=0.0,
                errors=base.errors or [base.output],
                tokens_used=base.tokens_used,
                iterations=base.iterations,
            )

        verdict = QualificationOutput.model_validate(base.data)
        # An injection attempt or missing facts never yields an automatic "go".
        go = verdict.go_decision and not verdict.injection_suspected and not verdict.needs_input
        data = verdict.model_dump(mode="json")
        data["go_decision"] = go
        return QualificationResult(
            agent_name=self.name,
            rfp_id=rfp_id,
            status=AgentStatus.SUCCESS,
            data=data,
            summary=verdict.rationale,
            tokens_used=base.tokens_used,
            iterations=base.iterations,
            go_decision=go,
            score=verdict.score,
            risk_flags=verdict.risk_flags,
            rationale=verdict.rationale,
            requires_approval=True,
        )
