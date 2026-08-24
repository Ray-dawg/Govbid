"""D19 — API endpoint tests for GovBid AI."""
from __future__ import annotations
import sys
from unittest.mock import AsyncMock, MagicMock, patch

class _FakeRateLimitExceeded(Exception):
    pass

sys.modules["slowapi"] = MagicMock(Limiter=MagicMock(return_value=MagicMock()), _rate_limit_exceeded_handler=MagicMock())
sys.modules["slowapi.errors"] = MagicMock(RateLimitExceeded=_FakeRateLimitExceeded)
sys.modules["slowapi.util"] = MagicMock(get_remote_address=lambda r: "127.0.0.1")

_supa_mod = MagicMock()
qm = AsyncMock(return_value={"records": [], "count": 0})
um = AsyncMock(return_value={"records": [{"id": "u"}], "count": 1})
_supa_mod.execute_supabase_query = qm
_supa_mod.execute_supabase_insert = AsyncMock(return_value={"records": [{"id": "n"}], "count": 1})
_supa_mod.execute_supabase_update = um
_supa_mod.execute_supabase_upsert = AsyncMock(return_value={"records": [], "count": 0})
_supa_mod.execute_supabase_rpc = AsyncMock(return_value={"data": []})
_supa_mod.SUPABASE_TOOLS = []
_supa_mod.SUPABASE_EXECUTORS = {}

for m in ("govbid.services", "govbid.services.pdf_service", "govbid.services.embed_service", "govbid.services.pricing_service"):
    sys.modules.setdefault(m, MagicMock())
sys.modules["govbid.tools.supabase_tools"] = _supa_mod
sys.modules.setdefault("govbid.tools.pdf_tools", MagicMock(PDF_TOOLS=[], PDF_EXECUTORS={}))
sys.modules.setdefault("govbid.tools.embed_tools", MagicMock(EMBED_TOOLS=[], EMBED_EXECUTORS={}))
sys.modules.setdefault("govbid.tools", MagicMock(PDF_TOOLS=[], PDF_EXECUTORS={}, EMBED_TOOLS=[], EMBED_EXECUTORS={}, SUPABASE_TOOLS=[], SUPABASE_EXECUTORS={}))
sys.modules.setdefault("govbid.orchestrator.scheduler", MagicMock())

import pytest
from fastapi.testclient import TestClient
from govbid.main import app

client = TestClient(app, raise_server_exceptions=False)
BID = {"id": "bid-1", "title": "Test", "stage": "discovered", "department": "PSPC"}
APPR = {"id": "appr-1", "status": "pending", "bid_id": "bid-1"}
FOUND = {"records": [BID], "count": 1}
EMPTY = {"records": [], "count": 0}

@pytest.fixture(autouse=True)
def reset_mocks():
    qm.reset_mock(side_effect=True, return_value=True)
    qm.return_value = FOUND
    um.reset_mock(return_value=True)
    um.return_value = {"records": [{"id": "u"}], "count": 1}

class TestHealth:
    def test_health_ok(self):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert "version" in resp.json()

    def test_health_degraded(self):
        qm.side_effect = RuntimeError("down")
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["supabase_connected"] is False

class TestBids:
    def test_list(self):
        resp = client.get("/api/bids")
        assert resp.status_code == 200
        assert resp.json()["count"] == 1

    def test_filter(self):
        resp = client.get("/api/bids?stage=discovered")
        assert resp.status_code == 200

    def test_get(self):
        resp = client.get("/api/bids/bid-1")
        assert resp.status_code == 200
        assert "bid" in resp.json()

    def test_get_404(self):
        qm.return_value = EMPTY
        resp = client.get("/api/bids/missing")
        assert resp.status_code == 404

    def test_advance(self):
        from govbid.models.schemas import AgentResult
        from govbid.models.enums import AgentStatus
        mr = AgentResult(agent_name="orch", rfp_id="bid-1", status=AgentStatus.SUCCESS, summary="ok")
        with patch("govbid.orchestrator.engine.BidOrchestrator") as mock_o:
            mock_o.return_value.advance_bid = AsyncMock(return_value=mr)
            resp = client.post("/api/bids/bid-1/advance")
        assert resp.status_code == 200

    def test_advance_404(self):
        qm.return_value = EMPTY
        resp = client.post("/api/bids/missing/advance")
        assert resp.status_code == 404

class TestApprovals:
    def test_list(self):
        qm.return_value = {"records": [APPR], "count": 1}
        resp = client.get("/api/approvals")
        assert resp.status_code == 200
        assert resp.json()["count"] == 1

    def test_approve(self):
        qm.return_value = {"records": [APPR], "count": 1}
        resp = client.post("/api/approvals/appr-1/approve")
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

    def test_reject(self):
        qm.return_value = {"records": [APPR], "count": 1}
        resp = client.post("/api/approvals/appr-1/reject")
        assert resp.status_code == 200
        assert resp.json()["status"] == "rejected"

    def test_not_found(self):
        qm.return_value = EMPTY
        resp = client.post("/api/approvals/missing/approve")
        assert resp.status_code == 404

class TestCopilot:
    def test_chat(self):
        from govbid.models.schemas import AgentResult
        from govbid.models.enums import AgentStatus
        mr = AgentResult(agent_name="copilot", rfp_id="", status=AgentStatus.SUCCESS, output="ok", tokens_used=50)
        with patch("govbid.agents.copilot.CopilotAgent") as mock_c:
            mock_c.return_value.run = AsyncMock(return_value=mr)
            resp = client.post("/api/copilot/chat", json={"message": "hi"})
        assert resp.status_code == 200
        assert resp.json()["tokens_used"] == 50

class TestIngest:
    def test_upload(self):
        from govbid.models.schemas import AgentResult
        from govbid.models.enums import AgentStatus
        mr = AgentResult(agent_name="ingestion", rfp_id="new", status=AgentStatus.SUCCESS, output="ok")
        with patch("govbid.agents.ingestion.IngestionAgent") as mock_i:
            mock_i.return_value.run = AsyncMock(return_value=mr)
            resp = client.post("/api/bids/ingest", files={"file": ("t.pdf", b"%PDF x", "application/pdf")})
        assert resp.status_code == 200

    def test_non_pdf(self):
        resp = client.post("/api/bids/ingest", files={"file": ("t.txt", b"x", "text/plain")})
        assert resp.status_code == 400

class TestActivity:
    def test_list(self):
        resp = client.get("/api/activity")
        assert resp.status_code == 200
        assert "logs" in resp.json()

    def test_filter(self):
        resp = client.get("/api/activity?agent_name=x")
        assert resp.status_code == 200

class TestAnalytics:
    def test_stats(self):
        resp = client.get("/api/analytics")
        assert resp.status_code == 200
        assert "total_bids" in resp.json()
