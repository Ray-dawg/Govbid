"""Orchestrator, gates and HITL application, on real PostgreSQL with stub agents."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from govbid.agents.qualification import QualificationAgent
from govbid.db import Database
from govbid.models.enums import AgentStatus, PipelineStage
from govbid.models.schemas import AgentResult
from govbid.orchestrator.engine import BidOrchestrator
from govbid.orchestrator.hitl import HITLManager
from govbid.repo import approvals, bids

from .conftest import FakeAnthropic, make_bid, text_message

S = PipelineStage


def stub_agent(
    status: AgentStatus = AgentStatus.SUCCESS, *, raises: bool = False, calls: list | None = None
):
    class _Agent:
        def __init__(self) -> None:
            pass

        async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
            if calls is not None:
                calls.append(rfp_id)
            if raises:
                raise RuntimeError("boom")
            return AgentResult(agent_name="stub", rfp_id=rfp_id, status=status, summary="did it")

    return _Agent


def orchestrator_with(**agents: Any) -> BidOrchestrator:
    o = BidOrchestrator()
    o._agent_cache.update(agents)
    return o


async def set_stage(db: Database, bid: dict, stage: str) -> None:
    await db.execute("UPDATE bid_state SET current_stage=%s WHERE rfp_id=%s", (stage, bid["id"]))


# ------------------------------------------------------------------ transition table


def test_transition_table_shape():
    o = BidOrchestrator()
    assert o.get_valid_transitions(S.DISCOVERED) == [S.QUALIFIED]
    assert o.get_valid_transitions(S.QUALIFIED) == [S.DECOMPOSITION]
    assert o.get_valid_transitions(S.DECOMPOSITION) == [S.DRAFTING]
    assert o.get_valid_transitions(S.DRAFTING) == [S.REVIEW]
    assert o.get_valid_transitions(S.REVIEW) == [S.READY]
    # no transition into 'submitted' exists until the submission adapters (Phase 7)
    assert o.get_valid_transitions(S.READY) == []
    assert o.get_valid_transitions(S.SUBMITTED) == []


async def test_ready_cannot_be_advanced_to_submitted(db: Database):
    """Regression for STATUS_REPORT section 6 #1: READY -> SUBMITTED was an ungated flag flip."""
    bid = await make_bid(db)
    await set_stage(db, bid, "ready")
    result = await BidOrchestrator().advance_bid(bid["id"])
    assert result.status == AgentStatus.ERROR
    assert await bids.get_stage(bid["id"], db=db) == S.READY
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 0


async def test_submitted_is_terminal(db: Database):
    bid = await make_bid(db)
    result = await BidOrchestrator().process_bid(bid["id"], S.SUBMITTED)
    assert result.status == AgentStatus.ERROR


# ------------------------------------------------------------------ ungated advance


async def test_ungated_stage_runs_agent_then_advances(db: Database):
    bid = await make_bid(db)
    await set_stage(db, bid, "qualified")
    calls: list[str] = []
    o = orchestrator_with(DecomposerAgent=stub_agent(calls=calls))
    result = await o.advance_bid(bid["id"])
    assert result.status == AgentStatus.SUCCESS and calls == [str(bid["id"])]
    assert await bids.get_stage(bid["id"], db=db) == S.DECOMPOSITION


async def test_agent_error_blocks_advance(db: Database):
    bid = await make_bid(db)
    await set_stage(db, bid, "qualified")
    for agent in (
        stub_agent(raises=True),
        stub_agent(AgentStatus.ERROR),
        stub_agent(AgentStatus.PARTIAL),
    ):
        result = await orchestrator_with(DecomposerAgent=agent).advance_bid(bid["id"])
        assert result.status == AgentStatus.ERROR
        assert await bids.get_stage(bid["id"], db=db) == S.QUALIFIED


async def test_missing_agent_is_an_error_not_a_pass_through(db: Database):
    bid = await make_bid(db)
    await set_stage(db, bid, "qualified")
    o = orchestrator_with(DecomposerAgent=None)  # None = could not be loaded
    result = await o.advance_bid(bid["id"])
    assert result.status == AgentStatus.ERROR
    assert "not available" in " ".join(result.errors)
    assert await bids.get_stage(bid["id"], db=db) == S.QUALIFIED


async def test_unknown_bid_is_an_error(db: Database):
    result = await BidOrchestrator().advance_bid("00000000-0000-0000-0000-000000000000")
    assert result.status == AgentStatus.ERROR


# ------------------------------------------------------------------ gated advance


async def test_gated_stage_waits_for_approval_and_does_not_move(db: Database):
    bid = await make_bid(db)
    o = orchestrator_with(QualificationAgent=stub_agent())
    result = await o.advance_bid(bid["id"])
    assert result.status == AgentStatus.AWAITING_APPROVAL
    assert await bids.get_stage(bid["id"], db=db) == S.DISCOVERED
    [row] = await approvals.list_pending(db=db)
    assert (row["checkpoint_type"], row["stage_from"], row["stage_to"]) == (
        "qualification",
        "discovered",
        "qualified",
    )


async def test_advancing_twice_creates_one_approval(db: Database):
    bid = await make_bid(db)
    o = orchestrator_with(QualificationAgent=stub_agent())
    await o.advance_bid(bid["id"])
    await o.advance_bid(bid["id"])
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 1


async def test_real_qualification_agent_and_orchestrator_yield_one_approval(db: Database, llm_env):
    """Regression: the agent AND the orchestrator both enqueued an approval (2 rows)."""
    bid = await make_bid(db)
    verdict = {"go_decision": True, "score": 72, "risk_flags": [], "rationale": "fits"}
    reply = "```json\n" + json.dumps(verdict) + "\n```"

    class WiredQualification(QualificationAgent):
        def __init__(self) -> None:
            super().__init__()
            self.client = FakeAnthropic([text_message(reply)])

    result = await orchestrator_with(QualificationAgent=WiredQualification).advance_bid(bid["id"])
    assert result.status == AgentStatus.AWAITING_APPROVAL
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 1
    assert await bids.get_stage(bid["id"], db=db) == S.DISCOVERED


async def test_every_gated_stage_requests_its_own_gate(db: Database):
    cases = [
        (S.DISCOVERED, "QualificationAgent", "qualification", "qualified"),
        (S.DRAFTING, "ComplianceAgent", "compliance", "review"),
        (S.REVIEW, None, "review", "ready"),
    ]
    for stage, agent_name, gate, nxt in cases:
        bid = await make_bid(db)
        await set_stage(db, bid, stage.value)
        agents = {agent_name: stub_agent()} if agent_name else {}
        result = await orchestrator_with(**agents).advance_bid(bid["id"])
        assert result.status == AgentStatus.AWAITING_APPROVAL, stage
        row = await db.fetch_one(
            "SELECT * FROM approval_queue WHERE rfp_id=%s AND status='pending'", (bid["id"],)
        )
        assert (row["checkpoint_type"], row["stage_to"]) == (gate, nxt)


# ------------------------------------------------------------------ HITL application


async def pending_approval(db: Database, bid: dict, gate: str, frm: str, to: str) -> str:
    aid, _ = await approvals.request(
        rfp_id=bid["id"],
        checkpoint_type=gate,
        requested_by="t",
        context={},
        stage_from=frm,
        stage_to=to,
        db=db,
    )
    return aid


async def test_approved_approval_advances_exactly_one_stage(db: Database):
    bid = await make_bid(db)
    aid = await pending_approval(db, bid, "qualification", "discovered", "qualified")
    h = HITLManager(db)
    assert await h.apply_next_approved() is None  # pending is not approved
    await approvals.decide(aid, status="approved", decided_by="ray", db=db)
    out = await h.apply_next_approved()
    assert out["advanced"] is True
    assert await bids.get_stage(bid["id"], db=db) == S.QUALIFIED
    assert await h.apply_next_approved() is None  # consumed
    row = await approvals.get(aid, db=db)
    assert row["applied_at"] is not None and "advanced" in row["apply_note"]


async def test_rejected_approval_never_moves_the_bid(db: Database):
    bid = await make_bid(db)
    aid = await pending_approval(db, bid, "qualification", "discovered", "qualified")
    await approvals.decide(aid, status="rejected", decided_by="ray", notes="no", db=db)
    assert await HITLManager(db).apply_all_approved() == 0
    assert await bids.get_stage(bid["id"], db=db) == S.DISCOVERED


async def test_stale_approval_cannot_skip_a_stage(db: Database):
    """Regression: approving two overlapping approvals moved discovered -> decomposition."""
    bid = await make_bid(db)
    a1 = await pending_approval(db, bid, "qualification", "discovered", "qualified")
    await approvals.decide(a1, status="approved", decided_by="ray", db=db)
    await HITLManager(db).apply_all_approved()
    assert await bids.get_stage(bid["id"], db=db) == S.QUALIFIED
    # a second approval for the same, already-passed gate (e.g. a late duplicate)
    a2 = await pending_approval(db, bid, "qualification", "discovered", "qualified")
    await approvals.decide(a2, status="approved", decided_by="ray", db=db)
    out = await HITLManager(db).apply_next_approved()
    assert out["advanced"] is False and "stale" in out["note"]
    assert await bids.get_stage(bid["id"], db=db) == S.QUALIFIED


async def test_approval_without_stage_binding_is_not_applied(db: Database):
    bid = await make_bid(db)
    await db.execute(
        "INSERT INTO approval_queue (rfp_id, checkpoint_type, status, decided_at) "
        "VALUES (%s, 'qualification', 'approved', now())",
        (bid["id"],),
    )
    out = await HITLManager(db).apply_next_approved()
    assert out["advanced"] is False and "no stage binding" in out["note"]
    assert await bids.get_stage(bid["id"], db=db) == S.DISCOVERED


async def test_failed_advance_does_not_consume_the_approval(db: Database):
    """Regression: the old poller stamped the approval 'done' BEFORE advancing the stage."""
    bid = await make_bid(db)
    aid = await pending_approval(db, bid, "qualification", "discovered", "qualified")
    await approvals.decide(aid, status="approved", decided_by="ray", db=db)
    await db.execute(
        """
        CREATE FUNCTION boom() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN RAISE EXCEPTION 'simulated failure'; END $$;
        """
    )
    await db.execute(
        "CREATE TRIGGER t_boom BEFORE UPDATE OF current_stage ON bid_state "
        "FOR EACH ROW EXECUTE FUNCTION boom()"
    )
    with pytest.raises(Exception, match="simulated failure"):
        await HITLManager(db).apply_next_approved()
    row = await approvals.get(aid, db=db)
    assert row["applied_at"] is None  # not consumed
    assert await bids.get_stage(bid["id"], db=db) == S.DISCOVERED
    await db.execute("DROP TRIGGER t_boom ON bid_state")
    out = await HITLManager(db).apply_next_approved()
    assert out["advanced"] is True


async def test_concurrent_appliers_apply_an_approval_once(db: Database):
    bid = await make_bid(db)
    aid = await pending_approval(db, bid, "qualification", "discovered", "qualified")
    await approvals.decide(aid, status="approved", decided_by="ray", db=db)
    results = await asyncio.gather(*[HITLManager(db).apply_next_approved() for _ in range(5)])
    applied = [r for r in results if r is not None]
    assert len(applied) == 1 and applied[0]["advanced"] is True
    assert await bids.get_stage(bid["id"], db=db) == S.QUALIFIED
