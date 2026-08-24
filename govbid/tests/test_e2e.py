"""D20 — End-to-end pipeline tests for GovBid AI.

Tests multi-step workflows: ingest-to-qualify, approval flow,
and pipeline stage completeness.
"""

from __future__ import annotations

import sys
from unittest.mock import AsyncMock, MagicMock, patch

# ---------------------------------------------------------------------------
# Mock heavy modules BEFORE any govbid import.
# Use setdefault for supabase_tools so test_api.py's mock wins if loaded first.
# ---------------------------------------------------------------------------


class _FakeRateLimitExceeded(Exception):
    pass


sys.modules.setdefault(
    "slowapi",
    MagicMock(
        Limiter=MagicMock(return_value=MagicMock()),
        _rate_limit_exceeded_handler=MagicMock(),
    ),
)
sys.modules.setdefault(
    "slowapi.errors",
    MagicMock(RateLimitExceeded=_FakeRateLimitExceeded),
)
sys.modules.setdefault(
    "slowapi.util",
    MagicMock(get_remote_address=lambda r: "127.0.0.1"),
)

_mock_supa = MagicMock()
_mock_supa.execute_supabase_query = AsyncMock(
    return_value={"records": [], "count": 0},
)
_mock_supa.execute_supabase_insert = AsyncMock(
    return_value={"records": [{"id": "new-1"}], "count": 1},
)
_mock_supa.execute_supabase_update = AsyncMock(
    return_value={"records": [], "count": 0},
)
_mock_supa.SUPABASE_TOOLS = []
_mock_supa.SUPABASE_EXECUTORS = {}

for mod in (
    "govbid.services",
    "govbid.services.pdf_service",
    "govbid.services.embed_service",
    "govbid.services.pricing_service",
):
    sys.modules.setdefault(mod, MagicMock())

sys.modules.setdefault("govbid.tools.supabase_tools", _mock_supa)
# Rebind to whichever was actually set (may be from test_api.py)
_mock_supa = sys.modules["govbid.tools.supabase_tools"]

sys.modules.setdefault(
    "govbid.tools.pdf_tools", MagicMock(PDF_TOOLS=[], PDF_EXECUTORS={})
)
sys.modules.setdefault(
    "govbid.tools.embed_tools", MagicMock(EMBED_TOOLS=[], EMBED_EXECUTORS={})
)
sys.modules.setdefault(
    "govbid.tools",
    MagicMock(
        PDF_TOOLS=[],
        PDF_EXECUTORS={},
        EMBED_TOOLS=[],
        EMBED_EXECUTORS={},
        SUPABASE_TOOLS=[],
        SUPABASE_EXECUTORS={},
    ),
)
sys.modules.setdefault("govbid.orchestrator.scheduler", MagicMock())
sys.modules.setdefault("govbid.agents.copilot", MagicMock())
sys.modules.setdefault("govbid.agents.ingestion", MagicMock())

# ---------------------------------------------------------------------------
# NOW import app and test client
# ---------------------------------------------------------------------------

import pytest
from fastapi.testclient import TestClient
from govbid.main import app
from govbid.models.enums import AgentStatus, PipelineStage

client = TestClient(app, raise_server_exceptions=False)

_EMPTY = {"records": [], "count": 0}


def _qm():
    """Return the live query mock from sys.modules."""
    return sys.modules["govbid.tools.supabase_tools"].execute_supabase_query


def _um():
    """Return the live update mock from sys.modules."""
    return sys.modules["govbid.tools.supabase_tools"].execute_supabase_update


@pytest.fixture(autouse=True)
def _reset():
    """Reset mocks before each test."""
    qm = _qm()
    qm.reset_mock(side_effect=True, return_value=True)
    qm.return_value = _EMPTY
    um = _um()
    um.reset_mock(return_value=True)
    um.return_value = _EMPTY


# ============================================================================
# E2E: Ingest to Qualify flow
# ============================================================================


class TestIngestToQualifyFlow:
    """Upload PDF, verify bid listing, advance to qualification."""

    def test_ingest_to_qualify_flow(self):
        """Full flow: ingest a PDF, list bids, advance the bid."""
        from govbid.models.schemas import AgentResult

        # Step 1 -- Ingest PDF
        mock_ingest = AgentResult(
            agent_name="ingestion",
            rfp_id="rfp-e2e",
            status=AgentStatus.SUCCESS,
            output="Ingested",
        )
        with patch("govbid.agents.ingestion.IngestionAgent") as MI:
            MI.return_value.run = AsyncMock(return_value=mock_ingest)
            resp = client.post(
                "/api/bids/ingest",
                files={"file": ("rfp.pdf", b"%PDF-1.4 test", "application/pdf")},
            )
        assert resp.status_code == 200

        # Step 2 -- List bids (bid should appear)
        _qm().return_value = {
            "records": [{"id": "rfp-e2e", "stage": "discovered"}],
            "count": 1,
        }
        resp = client.get("/api/bids")
        assert resp.status_code == 200
        assert resp.json()["count"] == 1

        # Step 3 -- Advance bid
        mock_advance = AgentResult(
            agent_name="orchestrator",
            rfp_id="rfp-e2e",
            status=AgentStatus.SUCCESS,
            summary="Advanced",
        )
        with patch("govbid.orchestrator.engine.BidOrchestrator") as MO:
            MO.return_value.advance_bid = AsyncMock(return_value=mock_advance)
            resp = client.post("/api/bids/rfp-e2e/advance")
        assert resp.status_code == 200
        assert resp.json()["bid_id"] == "rfp-e2e"


# ============================================================================
# E2E: Approval flow
# ============================================================================


class TestApprovalFlow:
    """List pending, approve, verify update call."""

    def test_approval_flow(self):
        """Verify approval lifecycle: list pending, approve, check update."""
        pending = {
            "id": "appr-1",
            "status": "pending",
            "bid_id": "rfp-1",
            "checkpoint_type": "qualification",
        }
        _qm().return_value = {"records": [pending], "count": 1}

        # Step 1 -- List pending
        resp = client.get("/api/approvals")
        assert resp.status_code == 200
        assert resp.json()["count"] == 1

        # Step 2 -- Approve
        resp = client.post("/api/approvals/appr-1/approve")
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

        # Step 3 -- Verify update was called
        _um().assert_called_once()


# ============================================================================
# E2E: Pipeline stage completeness
# ============================================================================


class TestPipelineStages:
    """Verify that all expected pipeline stages are defined."""

    def test_full_pipeline_stages(self):
        """All 7 pipeline stages exist in PipelineStage enum."""
        expected = {
            "discovered",
            "qualified",
            "decomposition",
            "drafting",
            "review",
            "ready",
            "submitted",
        }
        actual = {s.value for s in PipelineStage}
        assert actual == expected

    def test_pipeline_stage_order(self):
        """Pipeline stages start with discovered and end with submitted."""
        stages = [s.value for s in PipelineStage]
        assert stages[0] == "discovered"
        assert stages[-1] == "submitted"

    def test_submitted_is_terminal(self):
        """Submitted is excluded from active stages."""
        active = {s.value for s in PipelineStage if s != PipelineStage.SUBMITTED}
        assert "submitted" not in active
        assert len(active) == 6
