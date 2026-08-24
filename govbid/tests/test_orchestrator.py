"""
Tests for GovBid AI orchestrator: engine, HITL manager, and scheduler.
"""

from __future__ import annotations

import sys
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Mock heavy tool/service modules before orchestrator imports them.
# ---------------------------------------------------------------------------

_mock_supa = MagicMock()
_mock_supa.execute_supabase_query = AsyncMock(return_value={"records": []})
_mock_supa.execute_supabase_insert = AsyncMock(return_value={"records": []})
_mock_supa.execute_supabase_update = AsyncMock(return_value={"records": []})
_mock_supa.execute_supabase_upsert = AsyncMock(return_value={"records": []})
_mock_supa.execute_supabase_rpc = AsyncMock(return_value={"data": []})
_mock_supa.SUPABASE_TOOLS = []
_mock_supa.SUPABASE_EXECUTORS = {}

for mod in (
    "govbid.services.pdf_service",
    "govbid.services.embed_service",
    "govbid.services.pricing_service",
):
    if mod not in sys.modules:
        sys.modules[mod] = MagicMock()

sys.modules.setdefault("govbid.tools", MagicMock())
sys.modules["govbid.tools.supabase_tools"] = _mock_supa
sys.modules.setdefault("govbid.tools.pdf_tools", MagicMock())
sys.modules.setdefault("govbid.tools.embed_tools", MagicMock())

from govbid.models.enums import AgentStatus, ApprovalStatus, PipelineStage
from govbid.models.schemas import AgentResult


# ---------------------------------------------------------------------------
# BidOrchestrator tests
# ---------------------------------------------------------------------------


class TestBidOrchestratorTransitions:
    def test_valid_transitions_from_discovered(self):
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        assert orch.get_valid_transitions(PipelineStage.DISCOVERED) == [
            PipelineStage.QUALIFIED
        ]

    def test_valid_transitions_from_qualified(self):
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        assert orch.get_valid_transitions(PipelineStage.QUALIFIED) == [
            PipelineStage.DECOMPOSITION
        ]

    def test_valid_transitions_from_decomposition(self):
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        assert orch.get_valid_transitions(PipelineStage.DECOMPOSITION) == [
            PipelineStage.DRAFTING
        ]

    def test_valid_transitions_from_submitted(self):
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        assert orch.get_valid_transitions(PipelineStage.SUBMITTED) == []

    def test_all_stages_covered(self):
        from govbid.orchestrator.engine import BidOrchestrator, _TRANSITIONS

        # Every stage except SUBMITTED should have a transition
        for stage in PipelineStage:
            if stage == PipelineStage.SUBMITTED:
                assert stage not in _TRANSITIONS
            else:
                assert stage in _TRANSITIONS


class TestBidOrchestratorProcessBid:
    @pytest.mark.asyncio
    async def test_invalid_stage_returns_error(self):
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        result = await orch.process_bid("rfp-1", PipelineStage.SUBMITTED)
        assert result.status == AgentStatus.ERROR

    @pytest.mark.asyncio
    async def test_no_agent_stage_succeeds(self):
        """review -> ready has no agents, just HITL gate."""
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        with patch(
            "govbid.orchestrator.hitl.HITLManager"
        ) as MockHITL:
            MockHITL.return_value.request_approval = AsyncMock(
                return_value="appr-1"
            )
            result = await orch.process_bid("rfp-1", PipelineStage.REVIEW)

        assert result.status == AgentStatus.AWAITING_APPROVAL
        assert "appr-1" in result.data.get("approval_id", "")

    @pytest.mark.asyncio
    async def test_non_hitl_stage_advances(self):
        """qualified -> decomposition has no HITL gate."""
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()

        stub_result = AgentResult(
            agent_name="DecomposerAgent",
            rfp_id="rfp-1",
            status=AgentStatus.SUCCESS,
            summary="Decomposed",
        )
        orch._run_agents = AsyncMock(return_value=stub_result)
        orch._update_stage = AsyncMock()

        result = await orch.process_bid("rfp-1", PipelineStage.QUALIFIED)
        assert result.status == AgentStatus.SUCCESS
        orch._update_stage.assert_called_once_with(
            "rfp-1", PipelineStage.DECOMPOSITION
        )

    @pytest.mark.asyncio
    async def test_drafting_pipeline_called_for_decomposition(self):
        """decomposition -> drafting should call _run_drafting_pipeline."""
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()

        stub_result = AgentResult(
            agent_name="pipeline",
            rfp_id="rfp-1",
            status=AgentStatus.SUCCESS,
        )
        orch._run_drafting_pipeline = AsyncMock(return_value=stub_result)
        orch._update_stage = AsyncMock()

        result = await orch.process_bid("rfp-1", PipelineStage.DECOMPOSITION)
        orch._run_drafting_pipeline.assert_called_once_with("rfp-1")


class TestBidOrchestratorAdvanceBid:
    @pytest.mark.asyncio
    async def test_advance_bid_fetches_stage(self):
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        orch._get_current_stage = AsyncMock(
            return_value=PipelineStage.READY
        )
        orch._update_stage = AsyncMock()

        result = await orch.advance_bid("rfp-1")
        orch._get_current_stage.assert_called_once_with("rfp-1")
        # READY -> SUBMITTED has no HITL gate, should advance
        assert result.status == AgentStatus.SUCCESS

    @pytest.mark.asyncio
    async def test_advance_bid_unknown_rfp(self):
        from govbid.orchestrator.engine import BidOrchestrator

        orch = BidOrchestrator()
        orch._get_current_stage = AsyncMock(return_value=None)

        result = await orch.advance_bid("rfp-999")
        assert result.status == AgentStatus.ERROR


# ---------------------------------------------------------------------------
# HITLManager tests
# ---------------------------------------------------------------------------


class TestHITLManager:
    @pytest.mark.asyncio
    async def test_request_approval_inserts_record(self):
        from govbid.orchestrator.hitl import HITLManager

        hitl = HITLManager()
        with patch(
            "govbid.orchestrator.hitl.execute_supabase_insert",
            new_callable=AsyncMock,
            return_value={"records": [{"id": "appr-1"}]},
        ) as mock_insert:
            approval_id = await hitl.request_approval(
                rfp_id="rfp-1",
                checkpoint_type="qualification_go_nogo",
                agent_name="qualification",
                data={"score": 85},
            )

        assert isinstance(approval_id, str)
        assert len(approval_id) > 0
        mock_insert.assert_called_once()
        call_args = mock_insert.call_args[0][0]
        assert call_args["table"] == "approval_queue"

    @pytest.mark.asyncio
    async def test_check_approval_returns_status(self):
        from govbid.orchestrator.hitl import HITLManager

        hitl = HITLManager()
        with patch(
            "govbid.orchestrator.hitl.execute_supabase_query",
            new_callable=AsyncMock,
            return_value={"records": [{"status": "approved"}]},
        ):
            status = await hitl.check_approval("appr-1")

        assert status == ApprovalStatus.APPROVED

    @pytest.mark.asyncio
    async def test_check_approval_missing_returns_pending(self):
        from govbid.orchestrator.hitl import HITLManager

        hitl = HITLManager()
        with patch(
            "govbid.orchestrator.hitl.execute_supabase_query",
            new_callable=AsyncMock,
            return_value={"records": []},
        ):
            status = await hitl.check_approval("missing-id")

        assert status == ApprovalStatus.PENDING

    @pytest.mark.asyncio
    async def test_poll_approvals_returns_list(self):
        from govbid.orchestrator.hitl import HITLManager

        hitl = HITLManager()
        approved = [
            {"id": "a1", "bid_id": "rfp-1", "status": "approved"},
            {"id": "a2", "bid_id": "rfp-2", "status": "approved"},
        ]
        with patch(
            "govbid.orchestrator.hitl.execute_supabase_query",
            new_callable=AsyncMock,
            return_value={"records": approved},
        ):
            result = await hitl.poll_approvals()

        assert len(result) == 2
        assert result[0]["id"] == "a1"

    @pytest.mark.asyncio
    async def test_resume_after_approval_updates_and_advances(self):
        from govbid.orchestrator.hitl import HITLManager

        hitl = HITLManager()
        with patch(
            "govbid.orchestrator.hitl.execute_supabase_update",
            new_callable=AsyncMock,
            return_value={"records": []},
        ), patch(
            "govbid.orchestrator.hitl.execute_supabase_query",
            new_callable=AsyncMock,
            return_value={
                "records": [
                    {"rfp_id": "rfp-1", "checkpoint_type": "discovered_to_qualified"}
                ]
            },
        ), patch(
            "govbid.orchestrator.engine.BidOrchestrator"
        ) as MockOrch:
            mock_orch = MockOrch.return_value
            mock_orch._get_current_stage = AsyncMock(
                return_value=PipelineStage.DISCOVERED
            )
            mock_orch.get_valid_transitions = MagicMock(
                return_value=[PipelineStage.QUALIFIED]
            )
            mock_orch._update_stage = AsyncMock()

            await hitl.resume_after_approval("appr-1")

            mock_orch._update_stage.assert_called_once_with(
                "rfp-1", PipelineStage.QUALIFIED
            )


# ---------------------------------------------------------------------------
# Scheduler tests
# ---------------------------------------------------------------------------


class TestScheduler:
    def test_setup_creates_four_jobs(self):
        from govbid.orchestrator.scheduler import setup_scheduler, _scheduler

        scheduler = setup_scheduler()
        jobs = scheduler.get_jobs()
        assert len(jobs) == 4

        job_ids = {j.id for j in jobs}
        assert "ingest_new_opportunities" in job_ids
        assert "refresh_award_data" in job_ids
        assert "refresh_benchmarks" in job_ids
        assert "check_approvals" in job_ids

        # Cleanup
        from govbid.orchestrator import scheduler as sched_mod
        sched_mod._scheduler = None

    @pytest.mark.asyncio
    async def test_start_scheduler(self):
        from govbid.orchestrator.scheduler import (
            start_scheduler,
            stop_scheduler,
        )

        scheduler = start_scheduler()
        assert scheduler.running is True
        stop_scheduler()

    @pytest.mark.asyncio
    async def test_stop_scheduler(self):
        from govbid.orchestrator.scheduler import (
            start_scheduler,
            stop_scheduler,
        )
        import govbid.orchestrator.scheduler as sched_mod

        start_scheduler()
        stop_scheduler()
        assert sched_mod._scheduler is None

    def test_job_functions_are_callable(self):
        from govbid.orchestrator.scheduler import (
            ingest_new_opportunities,
            refresh_award_data,
            refresh_benchmarks,
            check_approvals,
        )

        assert callable(ingest_new_opportunities)
        assert callable(refresh_award_data)
        assert callable(refresh_benchmarks)
        assert callable(check_approvals)
