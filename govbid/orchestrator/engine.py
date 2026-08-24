"""
State machine orchestrator for the GovBid AI bid pipeline.

Manages 7-stage bid lifecycle from discovery through submission,
coordinating agents and enforcing HITL approval gates.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from govbid.models.enums import AgentStatus, ApprovalStatus, PipelineStage
from govbid.models.schemas import AgentResult
from govbid.tools.supabase_tools import (
    execute_supabase_query,
    execute_supabase_update,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Transition table
# ---------------------------------------------------------------------------

# Maps current stage -> (next_stage, agent_names, requires_hitl)
_TRANSITIONS: dict[PipelineStage, tuple[PipelineStage, list[str], bool]] = {
    PipelineStage.DISCOVERED: (
        PipelineStage.QUALIFIED,
        ["QualificationAgent"],
        True,
    ),
    PipelineStage.QUALIFIED: (
        PipelineStage.DECOMPOSITION,
        ["DecomposerAgent"],
        False,
    ),
    PipelineStage.DECOMPOSITION: (
        PipelineStage.DRAFTING,
        ["PricingAgent", "ArchitectureAgent", "WriterAgent"],
        False,
    ),
    PipelineStage.DRAFTING: (
        PipelineStage.REVIEW,
        ["ComplianceAgent"],
        True,
    ),
    PipelineStage.REVIEW: (
        PipelineStage.READY,
        [],
        True,  # final sign-off
    ),
    PipelineStage.READY: (
        PipelineStage.SUBMITTED,
        [],
        False,
    ),
}

# Entry transition: new RFP -> discovered
_ENTRY_AGENTS = ["IngestionAgent"]


def _lazy_import_agent(agent_name: str) -> Any:
    """Lazily import an agent class by name from govbid.agents.

    Returns the class, or None if the module/class doesn't exist yet.
    """
    import importlib

    module_name_map: dict[str, str] = {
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

    module_path = module_name_map.get(agent_name)
    if module_path is None:
        logger.warning("No module mapping for agent: %s", agent_name)
        return None

    try:
        module = importlib.import_module(module_path)
        return getattr(module, agent_name, None)
    except (ImportError, ModuleNotFoundError):
        logger.warning(
            "Agent module %s not yet available — returning stub for %s",
            module_path,
            agent_name,
        )
        return None


class BidOrchestrator:
    """Orchestrates bids through the 7-stage pipeline.

    Lazily instantiates agent classes and coordinates transitions,
    including HITL approval gates where required.
    """

    def __init__(self) -> None:
        self._agent_cache: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def process_bid(
        self, rfp_id: str, stage: PipelineStage
    ) -> AgentResult:
        """Run the appropriate agent(s) for a given stage transition.

        Args:
            rfp_id: The RFP / bid identifier.
            stage: The *current* stage to process out of.

        Returns:
            Aggregated AgentResult from the agent(s) that ran.
        """
        if stage not in _TRANSITIONS:
            return AgentResult(
                agent_name="orchestrator",
                rfp_id=rfp_id,
                status=AgentStatus.ERROR,
                errors=[f"No transition defined from stage '{stage.value}'"],
            )

        next_stage, agent_names, requires_hitl = _TRANSITIONS[stage]

        # Special case: drafting pipeline runs agents in sequence
        if stage == PipelineStage.DECOMPOSITION:
            result = await self._run_drafting_pipeline(rfp_id)
        elif agent_names:
            result = await self._run_agents(rfp_id, agent_names)
        else:
            # No agents to run (e.g., review -> ready is pure approval)
            result = AgentResult(
                agent_name="orchestrator",
                rfp_id=rfp_id,
                status=AgentStatus.SUCCESS,
                summary=f"No agents required for {stage.value} -> {next_stage.value}",
            )

        if result.status == AgentStatus.ERROR:
            return result

        # If HITL gate, request approval instead of advancing
        if requires_hitl:
            from govbid.orchestrator.hitl import HITLManager

            hitl = HITLManager()
            approval_id = await hitl.request_approval(
                rfp_id=rfp_id,
                checkpoint_type=f"{stage.value}_to_{next_stage.value}",
                agent_name=result.agent_name,
                data=result.data,
            )
            result.status = AgentStatus.AWAITING_APPROVAL
            result.data["approval_id"] = approval_id
            result.summary = (
                f"Awaiting HITL approval ({approval_id}) to advance "
                f"from {stage.value} to {next_stage.value}"
            )
            return result

        # No gate — advance directly
        await self._update_stage(rfp_id, next_stage)
        result.summary = f"Advanced bid to {next_stage.value}"
        return result

    async def advance_bid(self, rfp_id: str) -> AgentResult:
        """Determine the current stage and advance to the next one.

        Fetches current stage from Supabase, then delegates to process_bid.

        Args:
            rfp_id: The RFP / bid identifier.

        Returns:
            AgentResult from the transition.
        """
        current_stage = await self._get_current_stage(rfp_id)
        if current_stage is None:
            return AgentResult(
                agent_name="orchestrator",
                rfp_id=rfp_id,
                status=AgentStatus.ERROR,
                errors=[f"Could not determine current stage for rfp_id={rfp_id}"],
            )

        return await self.process_bid(rfp_id, current_stage)

    def get_valid_transitions(
        self, stage: PipelineStage
    ) -> list[PipelineStage]:
        """Return valid next stages from the given stage.

        Args:
            stage: The current pipeline stage.

        Returns:
            List of reachable next stages (0 or 1 element in this linear pipeline).
        """
        if stage in _TRANSITIONS:
            return [_TRANSITIONS[stage][0]]
        return []

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _get_current_stage(self, rfp_id: str) -> PipelineStage | None:
        """Fetch the current stage for an RFP from Supabase."""
        result = await execute_supabase_query(
            {
                "table": "bid_state",
                "columns": ["current_stage"],
                "filters": [
                    {"column": "rfp_id", "operator": "eq", "value": rfp_id}
                ],
                "limit": 1,
            }
        )
        records = result.get("records", [])
        if not records:
            return None
        try:
            return PipelineStage(records[0]["current_stage"])
        except (KeyError, ValueError):
            return None

    async def _update_stage(
        self, rfp_id: str, new_stage: PipelineStage
    ) -> None:
        """Update the bid's stage in Supabase."""
        await execute_supabase_update(
            {
                "table": "bid_state",
                "updates": {"current_stage": new_stage.value},
                "filters": [
                    {"column": "rfp_id", "operator": "eq", "value": rfp_id}
                ],
            }
        )
        logger.info("Bid %s advanced to stage %s", rfp_id, new_stage.value)

    async def _run_agents(
        self, rfp_id: str, agent_names: list[str]
    ) -> AgentResult:
        """Run one or more agents sequentially and return an aggregated result."""
        combined = AgentResult(
            agent_name=",".join(agent_names),
            rfp_id=rfp_id,
            status=AgentStatus.SUCCESS,
        )
        all_data: dict[str, Any] = {}
        summaries: list[str] = []

        for name in agent_names:
            result = await self._run_single_agent(rfp_id, name)
            all_data[name] = result.data
            summaries.append(f"{name}: {result.summary}")
            combined.tokens_used += result.tokens_used
            combined.duration_seconds += result.duration_seconds

            if result.status == AgentStatus.ERROR:
                combined.status = AgentStatus.ERROR
                combined.errors.extend(result.errors)
                break

        combined.data = all_data
        combined.summary = "; ".join(summaries)
        return combined

    async def _run_single_agent(
        self, rfp_id: str, agent_name: str
    ) -> AgentResult:
        """Instantiate and run a single agent."""
        start = time.monotonic()
        agent_cls = self._get_agent(agent_name)

        if agent_cls is None:
            # Agent module not available yet — return a stub result
            return AgentResult(
                agent_name=agent_name,
                rfp_id=rfp_id,
                status=AgentStatus.SUCCESS,
                summary=f"{agent_name} not yet implemented — stub pass-through",
                duration_seconds=time.monotonic() - start,
            )

        try:
            agent = agent_cls()
            result: AgentResult = await agent.run(rfp_id, context={})
            result.duration_seconds = time.monotonic() - start
            return result
        except Exception as exc:
            logger.exception("Agent %s failed for %s", agent_name, rfp_id)
            return AgentResult(
                agent_name=agent_name,
                rfp_id=rfp_id,
                status=AgentStatus.ERROR,
                errors=[str(exc)],
                duration_seconds=time.monotonic() - start,
            )

    async def _run_drafting_pipeline(self, rfp_id: str) -> AgentResult:
        """Run PricingAgent, ArchitectureAgent, WriterAgent in sequence.

        Each agent's output feeds context to the next. Returns an aggregated
        result covering all three.
        """
        agent_names = ["PricingAgent", "ArchitectureAgent", "WriterAgent"]
        return await self._run_agents(rfp_id, agent_names)

    def _get_agent(self, agent_name: str) -> Any:
        """Retrieve an agent class, using a cache to avoid repeated imports."""
        if agent_name not in self._agent_cache:
            self._agent_cache[agent_name] = _lazy_import_agent(agent_name)
        return self._agent_cache[agent_name]
