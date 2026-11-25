"""
State machine for the GovBid bid pipeline.

Stages: discovered -> qualified -> decomposition -> drafting -> review -> ready -> submitted.

Rules enforced here (and by the database):
  * A stage change is a compare-and-set; it cannot skip a stage or act on a stale view.
  * Gated transitions never advance on their own: they enqueue ONE approval (idempotent per
    gate) and stop. Only an approval decision applied by ``HITLManager`` moves the stage.
  * ``ready -> submitted`` has no transition at all until the submission adapters exist
    (Phase 7). Reaching ``submitted`` is therefore impossible, not merely discouraged.
  * Fail closed: a missing agent, an agent error, or any non-success agent status stops the
    transition and is reported as an error.
  * The kill switch stops everything before any agent runs; an already-pending gate is never
    re-run (no double billing, no duplicate approvals).
  * Reviewer feedback from an earlier rejection is passed to the agents that re-run.
"""

from __future__ import annotations

import importlib
import logging
import time
from dataclasses import dataclass
from typing import Any

from govbid.models.enums import AgentStatus, PipelineStage
from govbid.models.schemas import AgentResult
from govbid.orchestrator.gates import GATES, Gate
from govbid.db import get_db
from govbid.repo import bids as bids_repo
from govbid.repo.errors import NotFound
from govbid.safety import controls

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Transition:
    next_stage: PipelineStage
    agents: tuple[str, ...]
    gate: Gate | None


_TRANSITIONS: dict[PipelineStage, Transition] = {
    PipelineStage.DISCOVERED: Transition(
        PipelineStage.QUALIFIED, ("QualificationAgent",), GATES[PipelineStage.DISCOVERED]
    ),
    PipelineStage.QUALIFIED: Transition(PipelineStage.DECOMPOSITION, ("DecomposerAgent",), None),
    PipelineStage.DECOMPOSITION: Transition(
        PipelineStage.DRAFTING, ("PricingAgent", "ArchitectureAgent", "WriterAgent"), None
    ),
    PipelineStage.DRAFTING: Transition(
        PipelineStage.REVIEW, ("ComplianceAgent",), GATES[PipelineStage.DRAFTING]
    ),
    PipelineStage.REVIEW: Transition(PipelineStage.READY, (), GATES[PipelineStage.REVIEW]),
}

_AGENT_MODULES: dict[str, str] = {
    "IngestionAgent": "govbid.agents.ingestion",
    "AwardIntelAgent": "govbid.agents.award_intel",
    "QualificationAgent": "govbid.agents.qualification",
    "DecomposerAgent": "govbid.agents.decomposer",
    "PricingAgent": "govbid.agents.pricing",
    "ArchitectureAgent": "govbid.agents.architecture",
    "WriterAgent": "govbid.agents.writer",
    "ComplianceAgent": "govbid.agents.compliance",
    "CopilotAgent": "govbid.agents.copilot",
}

_OK = (AgentStatus.SUCCESS, AgentStatus.AWAITING_APPROVAL)


def _error(rfp_id: str, name: str, message: str) -> AgentResult:
    return AgentResult(
        agent_name=name, rfp_id=str(rfp_id), status=AgentStatus.ERROR, errors=[message]
    )


def _load_agent_class(agent_name: str) -> Any | None:
    module_path = _AGENT_MODULES.get(agent_name)
    if module_path is None:
        return None
    try:
        return getattr(importlib.import_module(module_path), agent_name, None)
    except ImportError:
        logger.exception("could not import agent %s", agent_name)
        return None


class BidOrchestrator:
    """Runs the agents for one stage transition and either gates or advances."""

    def __init__(self) -> None:
        self._agent_cache: dict[str, Any] = {}

    # ------------------------------------------------------------------ public

    async def process_bid(self, rfp_id: str, stage: PipelineStage) -> AgentResult:
        transition = _TRANSITIONS.get(stage)
        if transition is None:
            return _error(
                rfp_id,
                "orchestrator",
                f"No transition is defined from stage '{stage.value}'.",
            )

        try:
            await controls.assert_running()
        except controls.ControlsError as exc:
            return _error(rfp_id, "orchestrator", str(exc))

        if transition.gate is not None:
            pending = await get_db().fetch_one(
                "SELECT id FROM approval_queue WHERE rfp_id = %s AND checkpoint_type = %s "
                "AND status = 'pending'",
                (bids_repo.as_uuid(rfp_id), transition.gate.checkpoint_type),
            )
            if pending is not None:
                return AgentResult(
                    agent_name="orchestrator",
                    rfp_id=str(rfp_id),
                    status=AgentStatus.AWAITING_APPROVAL,
                    data={"approval_id": str(pending["id"])},
                    summary=(
                        f"Already awaiting approval {pending['id']} "
                        f"({transition.gate.checkpoint_type}); agents were not re-run"
                    ),
                )

        if transition.agents:
            result = await self._run_agents(rfp_id, list(transition.agents))
        else:
            result = AgentResult(
                agent_name="orchestrator",
                rfp_id=str(rfp_id),
                status=AgentStatus.SUCCESS,
                summary=f"No agents required for {stage.value} -> {transition.next_stage.value}",
            )

        if result.status not in _OK:
            if result.status != AgentStatus.ERROR:
                result.errors.append(f"agent finished with non-success status '{result.status}'")
                result.status = AgentStatus.ERROR
            return result

        if transition.agents:
            # The agents saw the reviewer's feedback and finished: it has been addressed.
            await get_db().execute(
                "UPDATE bid_feedback SET consumed_at = now() "
                "WHERE rfp_id = %s AND consumed_at IS NULL",
                (bids_repo.as_uuid(rfp_id),),
            )

        if transition.gate is not None:
            from govbid.orchestrator.hitl import HITLManager

            gate = transition.gate
            approval_id = await HITLManager().request_approval(
                rfp_id=rfp_id,
                checkpoint_type=gate.checkpoint_type,
                agent_name=result.agent_name,
                data=result.data,
                stage_from=gate.stage_from,
                stage_to=gate.stage_to,
            )
            result.status = AgentStatus.AWAITING_APPROVAL
            result.data["approval_id"] = approval_id
            result.summary = (
                f"Awaiting approval {approval_id} ({gate.checkpoint_type}) to advance from "
                f"{stage.value} to {transition.next_stage.value}"
            )
            return result

        moved = await bids_repo.move_stage(rfp_id, expected_from=stage, to=transition.next_stage)
        if not moved:
            return _error(
                rfp_id,
                "orchestrator",
                f"Bid is no longer at stage '{stage.value}'; refusing to advance a stale view.",
            )
        result.summary = f"Advanced bid to {transition.next_stage.value}"
        return result

    async def advance_bid(self, rfp_id: str) -> AgentResult:
        try:
            stage = await bids_repo.get_stage(rfp_id)
        except NotFound:
            stage = None
        if stage is None:
            return _error(
                rfp_id, "orchestrator", f"Could not determine current stage for bid {rfp_id}."
            )
        return await self.process_bid(rfp_id, stage)

    @staticmethod
    def get_valid_transitions(stage: PipelineStage) -> list[PipelineStage]:
        t = _TRANSITIONS.get(stage)
        return [t.next_stage] if t else []

    # ---------------------------------------------------------------- internal

    async def _run_agents(self, rfp_id: str, agent_names: list[str]) -> AgentResult:
        combined = AgentResult(
            agent_name=",".join(agent_names), rfp_id=str(rfp_id), status=AgentStatus.SUCCESS
        )
        data: dict[str, Any] = {}
        summaries: list[str] = []
        for name in agent_names:
            result = await self._run_single_agent(rfp_id, name)
            data[name] = result.data
            summaries.append(f"{name}: {result.summary}")
            combined.tokens_used += result.tokens_used
            combined.duration_seconds += result.duration_seconds
            if result.status not in _OK:
                combined.status = AgentStatus.ERROR
                combined.errors.extend(result.errors or [f"{name} returned status {result.status}"])
                break
        combined.data = data
        combined.summary = "; ".join(summaries)
        return combined

    async def _run_single_agent(self, rfp_id: str, agent_name: str) -> AgentResult:
        start = time.monotonic()
        if agent_name not in self._agent_cache:
            self._agent_cache[agent_name] = _load_agent_class(agent_name)
        agent_cls = self._agent_cache[agent_name]
        if agent_cls is None:
            # Fail closed: a missing agent is an error, never a silent pass-through.
            return _error(rfp_id, agent_name, f"Agent {agent_name} is not available.")
        try:
            agent = agent_cls()
            feedback = await get_db().fetch_all(
                "SELECT gate, from_stage, to_stage, feedback, given_by, created_at "
                "FROM bid_feedback WHERE rfp_id = %s AND consumed_at IS NULL ORDER BY created_at",
                (bids_repo.as_uuid(rfp_id),),
            )
            context: dict[str, Any] = {}
            if feedback:
                context["human_feedback_to_address"] = feedback
            result: AgentResult = await agent.run(str(rfp_id), context=context)
            result.duration_seconds = time.monotonic() - start
            return result
        except Exception as exc:
            logger.exception("Agent %s failed for %s", agent_name, rfp_id)
            return _error(rfp_id, agent_name, f"{type(exc).__name__}: {exc}")
