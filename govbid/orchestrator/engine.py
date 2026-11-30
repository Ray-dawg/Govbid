"""
State machine for the GovBid bid pipeline.

Stages: discovered -> qualified -> decomposition -> drafting -> review -> ready -> submitted.

Rules enforced here (and by the database):
  * A stage change is a compare-and-set; it cannot skip a stage or act on a stale view.
  * Gated transitions never advance on their own: they enqueue ONE approval (idempotent per
    gate) and stop. Only an approval decision applied by ``HITLManager`` moves the stage.
  * ``ready -> submitted`` is a gate like the others, but approving it does not move the bid: at READY
    the engine assembles and checks the package and asks for the "submission" approval; the
    submission service (``govbid.submission.service``) sends it and only then moves the bid. The
    database refuses 'submitted' unless a live submission was actually sent.
  * Fail closed: a missing agent, an agent error, or any non-success agent status stops the
    transition and is reported as a failure; it is never read as success.
  * The kill switch (and an exhausted budget) stops everything before any agent runs; an
    already-pending gate is never re-run (no double billing, no duplicate approvals).
  * Reviewer feedback from an earlier rejection is passed to the agents that re-run.
  * Steps are idempotent: each finished agent step is recorded in a ledger keyed by the stage
    VISIT, so a run that is interrupted and retried does not repeat finished work.

``run_stage`` is the one primitive. The worker (``worker.py``) calls it with a job lease; the
older ``process_bid`` / ``advance_bid`` entry points are thin wrappers that keep the
``AgentResult`` contract.
"""

from __future__ import annotations

import importlib
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from govbid.db import get_db
from govbid.models.enums import AgentStatus, PipelineStage
from govbid.models.schemas import AgentResult
from govbid.orchestrator.gates import GATES, Gate
from govbid.repo import bids as bids_repo
from govbid.repo import steps as steps_repo
from govbid.repo.errors import NotFound
from govbid.safety import controls

logger = logging.getLogger(__name__)


class Lease(Protocol):
    """What the engine needs from a worker: proof it still owns the work."""

    async def assert_held(self) -> None:
        """Raise ``queue.LeaseLost`` if the lease is gone."""


class Outcome(str, Enum):
    ADVANCED = "advanced"  # the bid moved to the next stage
    AWAITING_APPROVAL = "awaiting_approval"  # stopped at a human gate (new or already pending)
    IDLE = "idle"  # nothing to do from this stage (ready/submitted)
    STALE = "stale"  # the bid moved while we worked: nothing was changed by us
    HALTED = "halted"  # kill switch / budget: nothing ran or nothing more may run
    RETRY = "retry"  # a step failed in a way another attempt may fix
    FAILED = "failed"  # a failure no retry can fix: escalate to a human
    BLOCKED = "blocked"  # a hard stop or a missing fact: a person has been told, nothing ran


@dataclass
class StageOutcome:
    outcome: Outcome
    result: AgentResult
    stage: PipelineStage | None = None
    next_stage: PipelineStage | None = None
    reason: str = ""
    reused_steps: list[str] = field(default_factory=list)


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
    PipelineStage.READY: Transition(PipelineStage.SUBMITTED, (), GATES[PipelineStage.READY]),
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

    async def run_stage(
        self,
        rfp_id: str,
        *,
        lease: Lease | None = None,
        expected_stage: PipelineStage | None = None,
    ) -> StageOutcome:
        """Do the work for the bid's CURRENT stage, once, and say what happened."""
        rid = str(rfp_id)

        def out(
            outcome: Outcome,
            result: AgentResult,
            *,
            stage: PipelineStage | None = None,
            next_stage: PipelineStage | None = None,
            reason: str = "",
            reused: list[str] | None = None,
        ) -> StageOutcome:
            return StageOutcome(outcome, result, stage, next_stage, reason, reused or [])

        try:
            state = await bids_repo.get_stage_state(rid)
        except NotFound:
            return out(
                Outcome.FAILED,
                _error(rid, "orchestrator", f"Could not determine current stage for bid {rid}."),
                reason="bid not found",
            )
        stage: PipelineStage = state["stage"]
        seq: int = state["stage_seq"]

        if expected_stage is not None and expected_stage != stage:
            return out(
                Outcome.STALE,
                _error(
                    rid,
                    "orchestrator",
                    f"Bid is at stage '{stage.value}', not '{expected_stage.value}'; refusing to "
                    "act on a stale view.",
                ),
                stage=stage,
                reason="stale view",
            )

        transition = _TRANSITIONS.get(stage)
        if transition is None:
            return out(
                Outcome.IDLE,
                _error(
                    rid, "orchestrator", f"No transition is defined from stage '{stage.value}'."
                ),
                stage=stage,
                reason=f"no transition from {stage.value}",
            )

        # A cancelled or closed tender is never worked on, however the run was requested.
        closed = await bids_repo.open_for_bidding(rid)
        if closed is not None:
            return out(
                Outcome.IDLE,
                _error(rid, "orchestrator", f"Not running this bid: {closed}."),
                stage=stage,
                reason=closed,
            )

        try:
            await controls.assert_running()
        except controls.ControlsError as exc:
            return out(
                Outcome.HALTED, _error(rid, "orchestrator", str(exc)), stage=stage, reason=str(exc)
            )

        if transition.gate is not None:
            waiting = await self._waiting_approval(rid, transition.gate)
            if waiting is not None:
                return out(
                    Outcome.AWAITING_APPROVAL,
                    AgentResult(
                        agent_name="orchestrator",
                        rfp_id=rid,
                        status=AgentStatus.AWAITING_APPROVAL,
                        data={"approval_id": str(waiting["id"])},
                        summary=(
                            f"Already awaiting approval {waiting['id']} "
                            f"({transition.gate.checkpoint_type}, {waiting['status']}); "
                            "agents were not re-run"
                        ),
                    ),
                    stage=stage,
                    next_stage=transition.next_stage,
                )

        # The deterministic half of bid / no-bid runs BEFORE any model is asked for an opinion,
        # at EVERY stage that would ask one, and nothing a model says can undo a hard stop
        # (Phase 5). A tender amended into a clearance, or a cap lowered, stops a bid half-way.
        from govbid.bidding.service import may_ask_a_model

        allowed, why = await may_ask_a_model(
            get_db(), rid, underway=stage is not PipelineStage.DISCOVERED
        )
        if not allowed:
            return out(
                Outcome.BLOCKED,
                _error(rid, "bid-rules", f"Not asking a model: {why}"),
                stage=stage,
                reason=f"hard stop or missing fact: {why}",
            )

        if stage in (PipelineStage.DRAFTING, PipelineStage.REVIEW):
            # A draft goes to a person only when it is finished honestly (Phase 6): nothing blocking,
            # every cited fact still verified, a price from the verified rate card.
            from govbid.drafting.readiness import check_and_queue

            ready = await check_and_queue(get_db(), rid)
            if not ready.ready:
                return out(
                    Outcome.BLOCKED,
                    _error(rid, "drafting", f"The draft is not ready: {ready.summary()}"),
                    stage=stage,
                    reason=f"draft not ready: {ready.summary()}",
                )

        prepared = None
        if stage is PipelineStage.READY:
            # Assembly (Phase 7): build and check the package, and work out how it would go. Nothing is
            # asked of a person until it is complete; anything missing is put in front of one.
            from govbid.submission import service as submission

            prepared = await submission.prepare(get_db(), rid)
            if not prepared.ok:
                return out(
                    Outcome.BLOCKED,
                    _error(
                        rid,
                        "assembly",
                        "The bid cannot be assembled: " + "; ".join(prepared.blockers)[:1700],
                    ),
                    stage=stage,
                    reason="package not ready: " + "; ".join(prepared.blockers)[:400],
                )

        reused: list[str] = []
        if transition.agents:
            result, failure, reused = await self._run_agents(
                rid, stage, seq, list(transition.agents), lease
            )
        else:
            failure = None
            result = AgentResult(
                agent_name="orchestrator",
                rfp_id=rid,
                status=AgentStatus.SUCCESS,
                summary=f"No agents required for {stage.value} -> {transition.next_stage.value}",
            )
            if prepared is not None:
                result.data = prepared.context

        if failure is not None or result.status not in _OK:
            if result.status not in (AgentStatus.ERROR, *_OK):
                result.errors.append(f"agent finished with non-success status '{result.status}'")
            result.status = AgentStatus.ERROR
            kind = failure or await self._classify_failure(rid)
            return out(kind, result, stage=stage, reason="; ".join(result.errors)[:500])

        if lease is not None:
            await lease.assert_held()  # raises LeaseLost: the caller must not touch the bid

        if transition.agents:
            # The agents saw the reviewer's feedback and finished: it has been addressed.
            await get_db().execute(
                "UPDATE bid_feedback SET consumed_at = now() "
                "WHERE rfp_id = %s AND consumed_at IS NULL",
                (bids_repo.as_uuid(rid),),
            )

        qualification = (
            result.data.get("QualificationAgent") if isinstance(result.data, dict) else None
        )
        if (
            stage is PipelineStage.DISCOVERED
            and isinstance(qualification, dict)
            and "score" in qualification
            and "go_decision" in qualification
        ):
            # The recommendation is kept on the bid; the approval below is still the person's.
            await bids_repo.record_recommendation(
                rid, bool(qualification["go_decision"]), float(qualification["score"])
            )

        if transition.gate is not None:
            from govbid.orchestrator.hitl import HITLManager

            gate = transition.gate
            approval_id = await HITLManager().request_approval(
                rfp_id=rid,
                checkpoint_type=gate.checkpoint_type,
                agent_name=result.agent_name,
                data=result.data,
                stage_from=gate.stage_from,
                stage_to=gate.stage_to,
            )
            result.status = AgentStatus.AWAITING_APPROVAL
            result.data["approval_id"] = approval_id
            if prepared is not None and prepared.plan.unattended:
                # The owner's settings let this channel and value go without a person: the policy
                # decides the approval (the database re-checks the same conditions) and the release
                # job sends it. Anything short of every condition leaves the approval pending.
                from govbid.submission import service as submission

                if await submission.policy_release(get_db(), rid, approval_id):
                    result.data["released_by_policy"] = True
            result.summary = (
                f"Awaiting approval {approval_id} ({gate.checkpoint_type}) to advance from "
                f"{stage.value} to {transition.next_stage.value}"
            )
            return out(
                Outcome.AWAITING_APPROVAL,
                result,
                stage=stage,
                next_stage=transition.next_stage,
                reused=reused,
            )

        moved = await bids_repo.move_stage(rid, expected_from=stage, to=transition.next_stage)
        if not moved:
            return out(
                Outcome.STALE,
                _error(
                    rid,
                    "orchestrator",
                    f"Bid is no longer at stage '{stage.value}'; refusing to advance a stale view.",
                ),
                stage=stage,
                reason="stale view",
                reused=reused,
            )
        result.summary = f"Advanced bid to {transition.next_stage.value}"
        return out(
            Outcome.ADVANCED,
            result,
            stage=stage,
            next_stage=transition.next_stage,
            reused=reused,
        )

    async def process_bid(self, rfp_id: str, stage: PipelineStage) -> AgentResult:
        """``run_stage`` for a bid the caller believes is at ``stage``; returns the AgentResult.

        Anything other than a clean advance or a stop at a human gate is reported as ERROR.
        """
        outcome = await self.run_stage(rfp_id, expected_stage=stage)
        result = outcome.result
        if outcome.outcome in (Outcome.ADVANCED, Outcome.AWAITING_APPROVAL):
            return result
        if result.status != AgentStatus.ERROR:
            result.status = AgentStatus.ERROR
        if not result.errors:
            result.errors.append(outcome.reason or f"stage run ended as '{outcome.outcome.value}'")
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

    @staticmethod
    def has_transition(stage: PipelineStage) -> bool:
        return stage in _TRANSITIONS

    @staticmethod
    def gate_for(stage: PipelineStage) -> Gate | None:
        t = _TRANSITIONS.get(stage)
        return t.gate if t else None

    # ---------------------------------------------------------------- internal

    @staticmethod
    async def _waiting_approval(rfp_id: str, gate: Gate) -> dict[str, Any] | None:
        """An approval that is pending, or decided but not yet applied, for THIS gate."""
        return await get_db().fetch_one(
            """
            SELECT id, status FROM approval_queue
             WHERE rfp_id = %s AND checkpoint_type = %s AND stage_from = %s
               AND (status = 'pending' OR (status IN ('approved', 'rejected') AND applied_at IS NULL))
             ORDER BY created_at DESC LIMIT 1
            """,
            (bids_repo.as_uuid(rfp_id), gate.checkpoint_type, gate.stage_from.value),
        )

    @staticmethod
    async def _classify_failure(rfp_id: str) -> Outcome:
        """A step failed. Is the SYSTEM halted (kill switch, spent budget) or did the step itself
        fail? Halted work is deferred for free; a failed step is retried and eventually escalated."""
        try:
            await controls.assert_can_spend(rfp_id)
        except controls.ControlsError:
            return Outcome.HALTED
        return Outcome.RETRY

    async def _run_agents(
        self,
        rfp_id: str,
        stage: PipelineStage,
        seq: int,
        agent_names: list[str],
        lease: Lease | None,
    ) -> tuple[AgentResult, Outcome | None, list[str]]:
        combined = AgentResult(
            agent_name=",".join(agent_names), rfp_id=str(rfp_id), status=AgentStatus.SUCCESS
        )
        data: dict[str, Any] = {}
        summaries: list[str] = []
        reused: list[str] = []
        failure: Outcome | None = None
        for name in agent_names:
            done = await steps_repo.get_step(rfp_id, seq, name)
            if done is not None:
                result = done
                reused.append(name)
            else:
                if lease is not None:
                    await lease.assert_held()  # before spending anything
                result, permanent = await self._run_single_agent(rfp_id, name)
                if permanent:
                    failure = Outcome.FAILED
                if result.status in _OK and not permanent:
                    await steps_repo.record_step(rfp_id, stage.value, seq, name, result)
            data[name] = result.data
            summaries.append(f"{name}: {result.summary}")
            combined.tokens_used += result.tokens_used
            combined.duration_seconds += result.duration_seconds
            if result.status not in _OK or failure is not None:
                combined.status = AgentStatus.ERROR
                combined.errors.extend(result.errors or [f"{name} returned status {result.status}"])
                break
        combined.data = data
        combined.summary = "; ".join(summaries)
        return combined, failure, reused

    async def _run_single_agent(self, rfp_id: str, agent_name: str) -> tuple[AgentResult, bool]:
        """Run one agent. Returns ``(result, permanent)``; ``permanent`` = no retry can fix it."""
        start = time.monotonic()
        if agent_name not in self._agent_cache:
            self._agent_cache[agent_name] = _load_agent_class(agent_name)
        agent_cls = self._agent_cache[agent_name]
        if agent_cls is None:
            # Fail closed: a missing agent is an error, never a silent pass-through.
            return _error(rfp_id, agent_name, f"Agent {agent_name} is not available."), True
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
            return result, False
        except Exception as exc:
            logger.exception("Agent %s failed for %s", agent_name, rfp_id)
            return _error(rfp_id, agent_name, f"{type(exc).__name__}: {exc}"), False
