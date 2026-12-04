"""HTTP API tests: the real FastAPI app on a real per-test PostgreSQL database."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import psycopg
import pymupdf
import pytest
from starlette.testclient import TestClient

from govbid.config import ConfigError, get_settings
from govbid.db import Database
from govbid.models.enums import AgentStatus
from govbid.models.schemas import AgentResult
from govbid.repo import approvals, audit

from .conftest import ADMIN_EMAIL, force_stage
from .conftest import make_biddable_bid as make_bid

# ----------------------------------------------------------------------------- health


async def test_health_is_healthy_on_a_migrated_database(client: httpx.AsyncClient):
    r = await client.get("/api/health")
    body = r.json()
    assert r.status_code == 200
    assert body["status"] == "healthy" and body["database"] and body["pgvector"]
    assert body["migrations_pending"] == []


async def test_health_reports_unhealthy_when_the_database_is_gone(
    client: httpx.AsyncClient, db: Database
):
    """Regression: the old health check returned 'healthy' with no database at all."""
    await db.close()
    r = await client.get("/api/health")
    assert r.status_code == 503
    assert r.json()["status"] == "unhealthy" and r.json()["database"] is False


async def test_health_answers_503_promptly_when_the_database_hangs_instead_of_refusing(
    client: httpx.AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
):
    """With the database gone the connection pool waits for a connection for up to half a minute. A health check
    that waits with it never answers, which is no better to a load balancer than being wrong. (Found by stopping the
    database under the real containers: the API went unhealthy but its endpoint stopped answering.)"""
    import asyncio
    import time

    async def never(*args, **kwargs):
        await asyncio.sleep(60)

    monkeypatch.setattr(db, "fetch_val", never)
    started = time.monotonic()
    r = await client.get("/api/health")
    assert r.status_code == 503 and r.json()["status"] == "unhealthy"
    assert time.monotonic() - started < 8, "the health check waited for the hung database"


async def test_health_reports_degraded_when_migrations_are_pending(
    client: httpx.AsyncClient, db: Database
):
    with psycopg.connect(db.owner_dsn, autocommit=True) as owner:  # type: ignore[attr-defined]
        owner.execute("DELETE FROM schema_migrations WHERE version = '010_reconcile_schema'")
    r = await client.get("/api/health")
    assert r.status_code == 503
    assert r.json()["status"] == "degraded"
    assert r.json()["migrations_pending"] == ["010_reconcile_schema"]


# ----------------------------------------------------------------------------- bids


async def test_list_and_get_bids_come_from_real_tables(client: httpx.AsyncClient, db: Database):
    assert (await client.get("/api/bids")).json() == {"bids": [], "count": 0}
    bid = await make_bid(db, title="Fleet Vehicles")
    r = await client.get("/api/bids")
    assert r.json()["count"] == 1 and r.json()["bids"][0]["title"] == "Fleet Vehicles"
    detail = (await client.get(f"/api/bids/{bid['id']}")).json()
    assert detail["bid"]["stage"] == "discovered" and detail["requirements"] == []


async def test_bid_filters_and_validation(client: httpx.AsyncClient, db: Database):
    await make_bid(db)
    assert (await client.get("/api/bids?stage=discovered")).json()["count"] == 1
    assert (await client.get("/api/bids?stage=qualified")).json()["count"] == 0
    assert (await client.get("/api/bids?stage=bogus")).status_code == 422
    assert (await client.get("/api/bids?limit=0")).status_code == 422


@pytest.mark.parametrize("bad_id", ["missing", "123", str(uuid.uuid4())])
async def test_unknown_bid_is_404_never_500(client: httpx.AsyncClient, bad_id: str):
    assert (await client.get(f"/api/bids/{bad_id}")).status_code == 404
    assert (await client.post(f"/api/bids/{bad_id}/advance")).status_code == 404


async def test_advance_at_ready_assembles_but_cannot_submit_an_unfinished_bid(
    client: httpx.AsyncClient, db: Database
):
    """From `ready` the run is the assembly of the package (Phase 7). A bid with nothing drafted cannot
    be assembled: the run is blocked, a person is told, no approval is asked for, the bid stays put."""
    from govbid.orchestrator.worker import Worker

    bid = await make_bid(db)
    await force_stage(db, bid["id"], "ready")
    r = await client.post(f"/api/bids/{bid['id']}/advance")
    assert r.status_code == 202
    report = await Worker(db=db).tick()
    assert report is not None and report.outcome == "blocked"
    assert (await client.get(f"/api/bids/{bid['id']}")).json()["bid"]["stage"] == "ready"
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 0
    assert (
        await db.fetch_val("SELECT count(*) FROM escalations WHERE kind = 'package_incomplete'")
        == 1
    )


async def test_advance_without_llm_configuration_fails_closed(
    client: httpx.AsyncClient, db: Database
):
    """The request only QUEUES the work (202). When a worker runs it with no LLM configured the
    step fails closed: the bid does not move, no approval appears, the failure is on the job."""
    from govbid.orchestrator.worker import Worker

    bid = await make_bid(db)  # no LLM_MODEL / ANTHROPIC_API_KEY in the test environment
    r = await client.post(f"/api/bids/{bid['id']}/advance")
    assert r.status_code == 202 and r.json()["created"] is True
    report = await Worker(db=db).tick()
    assert report is not None and report.outcome == "retry_scheduled"
    job = (await client.get(f"/api/jobs/{r.json()['job_id']}")).json()
    assert job["status"] == "queued" and "agents cannot run" in job["last_error"]
    assert await db.fetch_val("SELECT current_stage FROM bid_state") == "discovered"
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 0


async def test_advance_gated_stage_returns_pending_approval(
    client: httpx.AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
):
    import govbid.orchestrator.engine as engine
    from govbid.orchestrator.worker import Worker

    class Agent:
        async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
            return AgentResult(agent_name="q", rfp_id=rfp_id, status=AgentStatus.SUCCESS)

    monkeypatch.setattr(engine, "_load_agent_class", lambda name: Agent)
    bid = await make_bid(db)
    r = await client.post(f"/api/bids/{bid['id']}/advance")
    assert r.status_code == 202
    again = await client.post(f"/api/bids/{bid['id']}/advance")  # idempotent: the same job
    assert again.json()["job_id"] == r.json()["job_id"] and again.json()["created"] is False
    report = await Worker(db=db).tick()
    assert report is not None and report.outcome == "awaiting_approval"
    job = (await client.get(f"/api/jobs/{r.json()['job_id']}")).json()
    assert job["status"] == "succeeded" and job["outcome"] == "awaiting_approval"
    assert (await client.get("/api/approvals")).json()["count"] == 1


# ----------------------------------------------------------------------------- ingest


def _pdf(text: str | None) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 100), text)
    return doc.tobytes()


async def test_pdf_upload_creates_a_bid_with_extracted_text(
    client: httpx.AsyncClient, db: Database
):
    pdf = _pdf("Request for Proposal: janitorial services for building 12.")
    r = await client.post("/api/bids/ingest", files={"file": ("rfp.pdf", pdf, "application/pdf")})
    assert r.status_code == 200
    bid = r.json()["bid"]
    assert bid["source"] == "manual_upload" and bid["stage"] == "discovered"
    assert "janitorial" in await db.fetch_val("SELECT raw_text FROM rfps")


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("notes.txt", b"just text", 400),
        ("fake.pdf", b"not really a pdf", 400),
        ("broken.pdf", b"%PDF-1.4 garbage that is not a real document", 422),
    ],
)
async def test_bad_uploads_are_rejected_and_create_nothing(
    client: httpx.AsyncClient, db: Database, name: str, content: bytes, expected: int
):
    r = await client.post("/api/bids/ingest", files={"file": (name, content, "application/pdf")})
    assert r.status_code == expected
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 0


async def test_scanned_pdf_without_text_is_rejected(client: httpx.AsyncClient, db: Database):
    r = await client.post("/api/bids/ingest", files={"file": ("scan.pdf", _pdf(None), "x/y")})
    assert r.status_code == 422 and "OCR" in r.json()["detail"]
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 0


async def test_oversize_upload_is_rejected(
    client: httpx.AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
):
    from govbid.services import ingest_service

    monkeypatch.setattr(ingest_service, "MAX_UPLOAD_BYTES", 100)
    r = await client.post(
        "/api/bids/ingest", files={"file": ("big.pdf", b"%PDF-" + b"x" * 500, "application/pdf")}
    )
    assert r.status_code == 413


# ----------------------------------------------------------------------------- approvals


async def _pending(db: Database, gate: str = "qualification") -> tuple[dict, str]:
    bid = await make_bid(db)
    aid, _ = await approvals.request(
        rfp_id=bid["id"],
        checkpoint_type=gate,
        requested_by="t",
        context={"score": 80},
        stage_from="discovered",
        stage_to="qualified",
        db=db,
    )
    return bid, aid


async def _hash(db: Database, aid: str) -> str:
    return (await approvals.get(aid, db=db))["artifact_hash"]


async def test_list_approve_and_reject(client: httpx.AsyncClient, db: Database):
    _, a1 = await _pending(db)
    _, a2 = await _pending(db)
    listing = (await client.get("/api/approvals")).json()
    assert listing["count"] == 2
    assert all(len(a["artifact_hash"]) == 64 for a in listing["approvals"])

    r = await client.post(
        f"/api/approvals/{a1}/approve", json={"artifact_hash": await _hash(db, a1), "notes": "ok"}
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    row = await approvals.get(a1, db=db)
    assert row["reviewer_notes"] == "ok" and row["decided_at"]
    # the decider is the authenticated user, never something the client typed
    assert row["decided_by"] == ADMIN_EMAIL

    r = await client.post(f"/api/approvals/{a2}/reject", json={"notes": "scope is wrong"})
    assert r.json()["status"] == "rejected"
    assert (await client.get("/api/approvals")).json()["count"] == 0


async def test_client_cannot_choose_who_decided(client: httpx.AsyncClient, db: Database):
    """Regression: approvals took ``decided_by`` from the body, so anyone could sign as anyone."""
    _, aid = await _pending(db)
    r = await client.post(
        f"/api/approvals/{aid}/approve",
        json={"artifact_hash": await _hash(db, aid), "decided_by": "the-ceo"},
    )
    assert r.status_code == 422
    assert (
        await db.fetch_val("SELECT status FROM approval_queue WHERE id = %s", (aid,)) == "pending"
    )


async def test_approve_persists_and_records_the_real_user(client: httpx.AsyncClient, db: Database):
    """Regression: sending resolved_by hit a non-existent column and silently did nothing."""
    _, aid = await _pending(db)
    await client.post(f"/api/approvals/{aid}/approve", json={"artifact_hash": await _hash(db, aid)})
    row = await db.fetch_one("SELECT status, decided_by FROM approval_queue WHERE id = %s", (aid,))
    assert (row["status"], row["decided_by"]) == ("approved", ADMIN_EMAIL)


async def test_approving_requires_the_artifact_hash(client: httpx.AsyncClient, db: Database):
    _, aid = await _pending(db)
    assert (await client.post(f"/api/approvals/{aid}/approve", json={})).status_code == 422
    wrong = "0" * 64
    r = await client.post(f"/api/approvals/{aid}/approve", json={"artifact_hash": wrong})
    assert r.status_code == 409  # not the artifact this approval covers
    assert (
        await db.fetch_val("SELECT status FROM approval_queue WHERE id = %s", (aid,)) == "pending"
    )


async def test_rejecting_requires_feedback(client: httpx.AsyncClient, db: Database):
    _, aid = await _pending(db)
    assert (await client.post(f"/api/approvals/{aid}/reject", json={})).status_code == 422
    assert (
        await client.post(f"/api/approvals/{aid}/reject", json={"notes": "  "})
    ).status_code == 422


async def test_deciding_twice_is_409_and_unknown_is_404(client: httpx.AsyncClient, db: Database):
    _, aid = await _pending(db)
    ok = {"artifact_hash": await _hash(db, aid)}
    assert (await client.post(f"/api/approvals/{aid}/approve", json=ok)).status_code == 200
    assert (
        await client.post(f"/api/approvals/{aid}/reject", json={"notes": "x"})
    ).status_code == 409
    assert (await client.post(f"/api/approvals/{aid}/approve", json=ok)).status_code == 409
    assert (await client.post(f"/api/approvals/{uuid.uuid4()}/approve", json=ok)).status_code == 404
    assert (await client.post("/api/approvals/nope/approve", json=ok)).status_code == 404


# ----------------------------------------------------------------------------- activity/analytics


async def test_activity_and_analytics(client: httpx.AsyncClient, db: Database):
    bid = await make_bid(db)
    await audit.log_agent_run(
        agent_name="writer",
        rfp_id=bid["id"],
        action="agent_run",
        status="completed",
        token_count=100,
        db=db,
    )
    logs = (await client.get("/api/activity?agent_name=writer")).json()
    assert logs["count"] == 1 and logs["logs"][0]["token_count"] == 100
    stats = (await client.get("/api/analytics")).json()
    assert stats["total_bids"] == 1 and stats["total_agent_runs"] == 1
    assert stats["avg_tokens_per_run"] == 100.0


# ----------------------------------------------------------------------------- copilot


async def test_copilot_without_llm_config_is_503(client: httpx.AsyncClient):
    r = await client.post("/api/copilot/chat", json={"message": "hi"})
    assert r.status_code == 503


async def test_copilot_returns_agent_output_and_hides_internal_errors(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    import govbid.agents.copilot as copilot

    class Ok:
        async def run(self, rfp_id: str, context: dict) -> AgentResult:
            return AgentResult(
                agent_name="c",
                rfp_id=rfp_id,
                status=AgentStatus.SUCCESS,
                output="hello",
                tokens_used=5,
            )

    monkeypatch.setattr(copilot, "CopilotAgent", Ok)
    r = await client.post("/api/copilot/chat", json={"message": "hi"})
    assert r.status_code == 200 and r.json() == {"response": "hello", "tokens_used": 5}

    class Broken:
        async def run(self, rfp_id: str, context: dict) -> AgentResult:
            raise RuntimeError("secret internal detail: db password=hunter2")

    monkeypatch.setattr(copilot, "CopilotAgent", Broken)
    r = await client.post("/api/copilot/chat", json={"message": "hi"})
    assert r.status_code == 500 and "hunter2" not in r.text

    assert (await client.post("/api/copilot/chat", json={"message": ""})).status_code == 422


# ----------------------------------------------------------------------------- auth + app wiring


async def test_there_is_no_open_mode_and_no_shared_key(anon_client: httpx.AsyncClient):
    """The old API_KEY mode was open when unset. Now nothing is open by default (see
    test_auth.py for the full default-closed matrix)."""
    assert (await anon_client.get("/api/bids")).status_code == 401
    assert (
        await anon_client.get("/api/bids", headers={"X-API-Key": "anything"})
    ).status_code == 401
    assert (await anon_client.get("/api/health")).status_code == 200


async def test_all_route_modules_are_registered():
    from govbid.main import create_app

    paths = set(create_app().openapi()["paths"])
    for expected in (
        "/api/health",
        "/api/bids",
        "/api/bids/ingest",
        "/api/bids/{bid_id}",
        "/api/bids/{bid_id}/advance",
        "/api/approvals",
        "/api/approvals/{approval_id}/approve",
        "/api/approvals/{approval_id}/reject",
        "/api/copilot/chat",
        "/api/activity",
        "/api/analytics",
        "/api/whatsapp/webhook",
    ):
        assert expected in paths, expected


async def test_whatsapp_verification_handshake(client: httpx.AsyncClient, monkeypatch):
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "tok")
    get_settings.cache_clear()
    ok = await client.get(
        "/api/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "tok", "hub.challenge": "42"},
    )
    assert ok.status_code == 200 and ok.text == "42"
    bad = await client.get(
        "/api/whatsapp/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "42"},
    )
    assert bad.status_code == 403


# These two use the real startup path (lifespan) in a sync TestClient.


def test_lifespan_opens_the_database_and_serves(db_dsn: str):
    from govbid.main import create_app

    with TestClient(create_app()) as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/api/bids").status_code == 401  # served, and closed by default


def test_startup_fails_closed_without_a_database_url():
    from govbid.main import create_app

    with pytest.raises(ConfigError, match="DATABASE_URL"):
        with TestClient(create_app()):
            pass
