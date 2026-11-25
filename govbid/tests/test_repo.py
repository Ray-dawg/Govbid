"""Repository tests on real PostgreSQL."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from govbid.db import Database
from govbid.models.enums import PipelineStage
from govbid.repo import approvals, audit, bids, stats
from govbid.repo.errors import Conflict, NotFound

from .conftest import force_stage, make_bid


async def test_create_bid_creates_rfp_and_bid_state_together(db: Database):
    bid = await make_bid(db, title="T1", priority="HIGH")
    assert bid["stage"] == "discovered" and bid["priority"] == "HIGH"
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 1
    assert await db.fetch_val("SELECT count(*) FROM bid_state") == 1


async def test_create_bid_is_atomic(db: Database):
    with pytest.raises(psycopg.errors.CheckViolation):
        await bids.create_bid(title="x", priority="NOT_A_PRIORITY", db=db)
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 0


async def test_list_bids_filters_and_pages(db: Database):
    a = await make_bid(db, department="PSPC")
    await make_bid(db, department="DND")
    await force_stage(db, a["id"], "qualified")
    assert len(await bids.list_bids(db=db)) == 2
    assert [b["id"] for b in await bids.list_bids(stage="qualified", db=db)] == [a["id"]]
    assert len(await bids.list_bids(department="DND", db=db)) == 1
    assert len(await bids.list_bids(limit=1, db=db)) == 1
    assert await bids.list_bids(offset=5, db=db) == []


async def test_get_bid_detail_includes_requirements_and_sections(db: Database):
    bid = await make_bid(db)
    await db.execute(
        "INSERT INTO requirements (rfp_id, section_number, description) VALUES (%s,'M1','must')",
        (bid["id"],),
    )
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title) VALUES (%s,'1','Intro')",
        (bid["id"],),
    )
    detail = await bids.get_bid_detail(bid["id"], db=db)
    assert len(detail["requirements"]) == 1 and len(detail["sections"]) == 1


@pytest.mark.parametrize("bad", ["not-a-uuid", "", "123", str(uuid.uuid4())])
async def test_unknown_or_malformed_ids_are_not_found(db: Database, bad: str):
    with pytest.raises(NotFound):
        await bids.get_bid_summary(bad, db=db)


async def test_move_stage_is_compare_and_set(db: Database):
    bid = await make_bid(db)
    D, Q, X = PipelineStage.DISCOVERED, PipelineStage.QUALIFIED, PipelineStage.DECOMPOSITION
    await force_stage(db, bid["id"], "qualified")  # setup: discovered -> qualified is a gate
    assert await bids.move_stage(bid["id"], expected_from=Q, to=X, db=db) is True
    # a stale caller still believing the bid is 'qualified' cannot move it
    assert (
        await bids.move_stage(bid["id"], expected_from=Q, to=PipelineStage.DRAFTING, db=db) is False
    )
    assert await bids.get_stage(bid["id"], db=db) == X
    # and the database refuses a gated move that has no approval, even with a correct view
    other = await make_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await bids.move_stage(other["id"], expected_from=D, to=Q, db=db)


async def test_approval_request_is_idempotent_per_gate(db: Database):
    bid = await make_bid(db)
    kw = dict(
        rfp_id=bid["id"],
        checkpoint_type="qualification",
        requested_by="a",
        context={"x": 1},
        stage_from="discovered",
        stage_to="qualified",
        db=db,
    )
    first, created1 = await approvals.request(**kw)
    second, created2 = await approvals.request(**kw)
    assert first == second and created1 is True and created2 is False
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 1


async def test_deciding_twice_is_a_conflict(db: Database):
    bid = await make_bid(db)
    aid, _ = await approvals.request(
        rfp_id=bid["id"],
        checkpoint_type="compliance",
        requested_by="a",
        context={},
        stage_from="drafting",
        stage_to="review",
        db=db,
    )
    digest = (await approvals.get(aid, db=db))["artifact_hash"]
    row = await approvals.decide(
        aid, status="approved", decided_by="ray", notes="ok", artifact_hash=digest, db=db
    )
    assert row["status"] == "approved" and row["decided_by"] == "ray" and row["decided_at"]
    assert row["decided_artifact_hash"] == digest
    with pytest.raises(Conflict):
        await approvals.decide(aid, status="rejected", decided_by="ray", notes="x", db=db)
    with pytest.raises(NotFound):
        await approvals.decide(
            uuid.uuid4(), status="approved", decided_by="ray", artifact_hash=digest, db=db
        )
    with pytest.raises(ValueError):
        await approvals.decide(aid, status="maybe", decided_by="ray", db=db)


async def test_audit_log_roundtrip_and_validation(db: Database):
    bid = await make_bid(db)
    await audit.log_agent_run(
        agent_name="writer",
        rfp_id=bid["id"],
        action="agent_run",
        status="completed",
        output_summary="x" * 5000,
        token_count=42,
        duration_ms=7,
        db=db,
    )
    [row] = await audit.list_logs(agent_name="writer", db=db)
    assert row["token_count"] == 42 and len(row["output_summary"]) == 2000
    assert await audit.list_logs(rfp_id="garbage", db=db) == []
    with pytest.raises(ValueError):
        await audit.log_agent_run(agent_name="a", rfp_id=None, action="x", status="success", db=db)


async def test_stats_are_computed_over_all_rows_not_a_page(db: Database):
    for _ in range(60):  # the old implementation capped at 50 rows
        await make_bid(db)
    s = await stats.pipeline_stats(db=db)
    assert s["total_bids"] == 60 and s["active_bids"] == 60 and s["by_stage"] == {"discovered": 60}
