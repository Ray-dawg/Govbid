"""Append-only audit log, hash chain, DB stage guard, and artifact-bound approvals.

These are database-level guarantees (migration 011): they hold no matter what application code
does, so the tests attack them with raw SQL as well as through the application.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import psycopg
import pytest

from govbid.agents.base import BaseAgent
from govbid.db import Database
from govbid.models.enums import AgentStatus, PipelineStage
from govbid.orchestrator.engine import BidOrchestrator
from govbid.orchestrator.hitl import HITLManager
from govbid.repo import approvals, bids
from govbid.repo.errors import Conflict
from govbid.safety import artifacts, audit

from .conftest import FakeAnthropic, force_stage, make_bid, text_message, tool_use_message

# ============================================================================ audit log


async def test_record_and_list_roundtrip(db: Database):
    bid = await make_bid(db)
    await audit.record(
        "decision", "user:ray", rfp_id=bid["id"], subject="go", detail={"why": "fit"}, db=db
    )
    [ev] = await audit.list_events(event_type="decision", db=db)
    assert (ev["actor"], ev["subject"], ev["detail"]) == ("user:ray", "go", {"why": "fit"})
    assert ev["rfp_id"] == bid["id"] and len(ev["row_hash"]) == 64
    assert await audit.list_events(rfp_id="not-a-uuid", db=db) == []


async def test_unknown_event_types_are_refused(db: Database):
    with pytest.raises(ValueError):
        await audit.record("gossip", "x", db=db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute("INSERT INTO audit_log (event_type, actor) VALUES ('gossip', 'x')")


async def test_long_values_are_clipped_not_dropped(db: Database):
    await audit.record("system", "t", detail={"big": "x" * 10_000}, db=db)
    ev = (await audit.list_events(db=db))[0]
    assert len(ev["detail"]["big"]) < 2200 and "chars]" in ev["detail"]["big"]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET actor = 'someone-else'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "UPDATE agent_logs SET status = 'completed'",
        "DELETE FROM agent_logs",
        "UPDATE llm_usage SET input_tokens = 0",
        "DELETE FROM llm_usage",
    ],
)
async def test_audit_tables_are_append_only(db: Database, statement: str):
    await audit.record("system", "t", db=db)
    await db.execute("INSERT INTO agent_logs (agent_name, action) VALUES ('a', 'x')")
    await db.execute(
        "INSERT INTO llm_usage (agent_name, model, input_tokens, output_tokens) VALUES ('a', 'm', 1, 1)"
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute(statement)


async def test_the_hash_chain_is_intact_and_detects_tampering(db: Database, owner_db: Database):
    for i in range(6):
        await audit.record("system", "t", subject=f"e{i}", detail={"i": i}, db=db)
    assert await audit.verify_chain(db=db) == []

    # An attacker with table-owner rights disables the guard and edits history...
    async with owner_db.transaction() as conn:
        await conn.execute("ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_immutable")
        await conn.execute("UPDATE audit_log SET detail = '{\"i\": 99}' WHERE subject = 'e3'")
        await conn.execute("ALTER TABLE audit_log ENABLE TRIGGER trg_audit_log_immutable")
    [bad] = await audit.verify_chain(db=db)
    assert "altered" in bad["reason"]

    # ...or deletes a row: the gap is detected too.
    async with owner_db.transaction() as conn:
        await conn.execute("ALTER TABLE audit_log DISABLE TRIGGER trg_audit_log_immutable")
        await conn.execute("UPDATE audit_log SET detail = '{\"i\": 3}' WHERE subject = 'e3'")
        await conn.execute("DELETE FROM audit_log WHERE subject = 'e1'")
        await conn.execute("ALTER TABLE audit_log ENABLE TRIGGER trg_audit_log_immutable")
    [bad] = await audit.verify_chain(db=db)
    assert "gap" in bad["reason"] or "previous hash" in bad["reason"]


async def test_concurrent_writers_keep_one_unbroken_chain(db: Database):
    await asyncio.gather(
        *[audit.record("system", f"w{i}", subject=str(i), db=db) for i in range(25)]
    )
    assert await audit.verify_chain(db=db) == []
    seqs = [r["seq"] for r in await db.fetch_all("SELECT seq FROM audit_log ORDER BY seq")]
    # 25 concurrent writes + what the fixture wrote first (the tenant's creation and the control_change row
    # its budget update produced): one chain, numbered without a gap
    assert seqs == list(range(1, len(seqs) + 1)) and len(seqs) == 25 + 2


async def test_audit_endpoints_are_admin_only_and_report_integrity(
    client: httpx.AsyncClient, anon_client, db: Database
):
    await audit.record("system", "t", subject="hello", db=db)
    assert (await anon_client.get("/api/audit")).status_code == 401
    assert (await anon_client.get("/api/audit/verify")).status_code == 401
    r = await client.get("/api/audit?event_type=system")
    assert r.status_code == 200 and r.json()["count"] >= 1
    assert (await client.get("/api/audit?event_type=bogus")).status_code == 422
    assert (await client.get("/api/audit/verify")).json() == {"intact": True, "problems": []}


async def test_every_tool_call_is_audited_before_and_after_it_runs(llm_env, db: Database):
    order: list[str] = []

    async def probe(_: dict) -> dict:
        n = await db.fetch_val("SELECT count(*) FROM audit_log WHERE event_type = 'tool_call'")
        order.append(f"audit rows visible while the tool runs: {n}")
        return {"ok": True}

    bid = await make_bid(db)
    agent = BaseAgent(
        name="copilot", tools=[], executor_map={"probe": probe}, tool_access={"probe": "read"}
    )
    agent.client = FakeAnthropic([tool_use_message("probe", {"q": 1}), text_message("done")])
    await agent.run(str(bid["id"]), {})
    assert order == [
        "audit rows visible while the tool runs: 1"
    ]  # the REQUEST was already on record
    rows = await db.fetch_all(
        "SELECT subject, detail FROM audit_log WHERE event_type = 'tool_call' ORDER BY seq"
    )
    assert [r["detail"]["phase"] for r in rows] == ["requested", "completed"]
    assert rows[0]["detail"]["input"] == {"q": 1} and rows[0]["detail"]["access"] == "read"
    assert rows[0]["detail"]["run_id"] == rows[1]["detail"]["run_id"]


async def test_if_the_audit_write_fails_the_tool_does_not_run(
    llm_env, db: Database, owner_db: Database
):
    ran: list[int] = []

    async def side_effect(_: dict) -> dict:
        ran.append(1)
        return {}

    agent = BaseAgent(name="copilot", tools=[], executor_map={"t": side_effect})
    agent.client = FakeAnthropic([tool_use_message("t"), text_message("done")])
    await owner_db.execute("DROP TABLE audit_log CASCADE")
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and ran == []


async def test_denied_and_oversize_tool_calls_are_audited_too(llm_env, db: Database):
    async def huge(_: dict) -> dict:
        return {"blob": "x" * 70_000}

    agent = BaseAgent(name="copilot", tools=[], executor_map={"huge": huge})
    agent.client = FakeAnthropic(
        [
            tool_use_message("approve_everything"),
            tool_use_message("huge", tool_id="2"),
            text_message("ok"),
        ]
    )
    await agent.run("", {})
    phases = [
        (r["subject"], r["detail"]["phase"])
        for r in await db.fetch_all(
            "SELECT subject, detail FROM audit_log WHERE event_type = 'tool_call' ORDER BY seq"
        )
    ]
    assert ("approve_everything", "denied") in phases and ("huge", "rejected_input") in phases


async def test_database_triggers_audit_stage_changes_and_approvals_even_for_raw_sql(db: Database):
    bid = await make_bid(db)
    aid, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="qualification", requested_by="t", context={},
        stage_from="discovered", stage_to="qualified", db=db,
    )  # fmt: skip
    await db.execute(  # bypasses the application entirely
        "UPDATE approval_queue SET status = 'rejected', decided_by = 'raw-sql', "
        "reviewer_notes = 'no', decided_at = now() WHERE id = %s",
        (aid,),
    )
    ev = await db.fetch_one("SELECT * FROM audit_log WHERE event_type = 'approval'")
    assert ev["actor"] == "raw-sql" and ev["detail"]["decision"] == "rejected"


# ============================================================================ decided approvals are final


async def _approved(db: Database, bid: dict) -> dict:
    aid, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="qualification", requested_by="t", context={"s": 1},
        stage_from="discovered", stage_to="qualified", db=db,
    )  # fmt: skip
    digest = (await approvals.get(aid, db=db))["artifact_hash"]
    return await approvals.decide(
        aid, status="approved", decided_by="ray", artifact_hash=digest, db=db
    )


async def test_a_decided_approval_cannot_be_reopened_or_rewritten(db: Database):
    row = await _approved(db, await make_bid(db))
    for statement in (
        "UPDATE approval_queue SET status = 'pending' WHERE id = %s",
        "UPDATE approval_queue SET status = 'rejected' WHERE id = %s",
        "UPDATE approval_queue SET decided_by = 'someone-else' WHERE id = %s",
        "UPDATE approval_queue SET artifact_hash = repeat('0', 64) WHERE id = %s",
        "UPDATE approval_queue SET stage_to = 'ready' WHERE id = %s",
    ):
        with pytest.raises(psycopg.errors.CheckViolation):
            await db.execute(statement, (row["id"],))
    assert (await approvals.get(row["id"], db=db))["status"] == "approved"


async def test_an_applied_approval_cannot_be_unapplied(db: Database):
    bid = await make_bid(db)
    row = await _approved(db, bid)
    assert (await HITLManager(db).apply_next_approved())["advanced"] is True
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute("UPDATE approval_queue SET applied_at = NULL WHERE id = %s", (row["id"],))


# ============================================================================ the DB stage guard


async def test_database_refuses_to_skip_stages(db: Database):
    bid = await make_bid(db)
    for target in ("decomposition", "drafting", "review", "ready", "submitted"):
        with pytest.raises(psycopg.errors.CheckViolation, match="skip"):
            await db.execute(
                "UPDATE bid_state SET current_stage = %s WHERE rfp_id = %s", (target, bid["id"])
            )


async def test_a_bid_cannot_be_created_in_a_later_stage(db: Database):
    bid = await make_bid(db)
    await db.execute("DELETE FROM bid_state WHERE rfp_id = %s", (bid["id"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO bid_state (rfp_id, current_stage) VALUES (%s, 'submitted')", (bid["id"],)
        )


# ("ready" -> "submitted" is not in this list since Phase 7: an approved "submission" gate is no longer
# enough, the database also wants a live submission that was sent. It is pinned, more strictly, by
# test_submitted_needs_the_approved_gate_and_a_sent_live_submission in test_submission_*.py.)
@pytest.mark.parametrize(
    "stage,nxt,gate",
    [("discovered", "qualified", "qualification"), ("drafting", "review", "compliance"),
     ("review", "ready", "review")],
)  # fmt: skip
async def test_gated_transitions_need_an_approved_artifact_bound_approval(
    db: Database, stage: str, nxt: str, gate: str
):
    bid = await make_bid(db)
    await force_stage(db, bid["id"], stage)
    move = ("UPDATE bid_state SET current_stage = %s WHERE rfp_id = %s", (nxt, bid["id"]))
    with pytest.raises(psycopg.errors.CheckViolation, match="requires an approved"):
        await db.execute(*move)

    def req():
        return approvals.request(
            rfp_id=bid["id"], checkpoint_type=gate, requested_by="t", context={},
            stage_from=stage, stage_to=nxt, db=db,
        )  # fmt: skip

    aid, _ = await req()
    with pytest.raises(psycopg.errors.CheckViolation):  # pending is not enough
        await db.execute(*move)
    digest = (await approvals.get(aid, db=db))["artifact_hash"]
    await approvals.decide(aid, status="approved", decided_by="ray", artifact_hash=digest, db=db)
    await db.execute(*move)  # NOW the database allows exactly this transition
    assert await bids.get_stage(bid["id"], db=db) == nxt


async def test_a_rejected_or_wrong_gate_or_wrong_binding_approval_never_unlocks_submission(
    db: Database,
):
    bid = await make_bid(db)
    await force_stage(db, bid["id"], "ready")
    move = ("UPDATE bid_state SET current_stage = 'submitted' WHERE rfp_id = %s", (bid["id"],))

    # approved, but for a different gate
    aid, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="review", requested_by="t", context={},
        stage_from="ready", stage_to="submitted", db=db,
    )  # fmt: skip
    await approvals.decide(
        aid,
        status="approved",
        decided_by="ray",
        artifact_hash=(await approvals.get(aid, db=db))["artifact_hash"],
        db=db,
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(*move)

    # a submission approval that was rejected
    sid, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="submission", requested_by="t", context={},
        stage_from="ready", stage_to="submitted", db=db,
    )  # fmt: skip
    await approvals.decide(sid, status="rejected", decided_by="ray", notes="not yet", db=db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(*move)

    # a submission approval with no human-seen artifact hash (inserted by raw SQL)
    await db.execute(
        "INSERT INTO approval_queue (rfp_id, checkpoint_type, status, stage_from, stage_to, decided_by) "
        "VALUES (%s, 'submission', 'approved', 'ready', 'submitted', 'forger')",
        (bid["id"],),
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(*move)
    assert await bids.get_stage(bid["id"], db=db) == "ready"


async def test_submitted_is_terminal_and_backward_moves_are_allowed_for_rejections(db: Database):
    bid = await make_bid(db)
    await force_stage(db, bid["id"], "review")
    await db.execute(
        "UPDATE bid_state SET current_stage = 'drafting' WHERE rfp_id = %s", (bid["id"],)
    )
    await force_stage(db, bid["id"], "submitted")
    with pytest.raises(psycopg.errors.CheckViolation, match="submitted"):
        await db.execute(
            "UPDATE bid_state SET current_stage = 'ready' WHERE rfp_id = %s", (bid["id"],)
        )


async def test_nothing_in_the_application_can_reach_submitted(db: Database):
    """No transition exists at READY, the engine refuses, and the DB would refuse anyway."""
    bid = await make_bid(db)
    await force_stage(db, bid["id"], "ready")
    result = await BidOrchestrator().advance_bid(bid["id"])
    assert result.status == AgentStatus.ERROR
    assert await bids.get_stage(bid["id"], db=db) == "ready"
    with pytest.raises(psycopg.errors.CheckViolation):  # even a direct move_stage is refused
        await bids.move_stage(
            bid["id"], expected_from=PipelineStage.READY, to=PipelineStage.SUBMITTED, db=db
        )


# ============================================================================ artifact binding


async def _drafting_bid(db: Database) -> dict:
    bid = await make_bid(db)
    await force_stage(db, bid["id"], "drafting")
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, content) VALUES (%s, '1', 'draft v1')",
        (bid["id"],),
    )
    return bid


def _request_compliance(db: Database, bid: dict, ctx: dict[str, Any] | None = None):
    return approvals.request(
        rfp_id=bid["id"], checkpoint_type="compliance", requested_by="t", context=ctx or {"passed": True},
        stage_from="drafting", stage_to="review", db=db,
    )  # fmt: skip


async def test_the_hash_is_stable_until_the_artifact_changes(db: Database):
    bid = await _drafting_bid(db)
    aid, _ = await _request_compliance(db, bid)
    h1 = (await approvals.get(aid, db=db))["artifact_hash"]
    assert await artifacts.current_hash_for_row(await approvals.get(aid, db=db), db=db) == h1
    await db.execute("UPDATE proposal_sections SET content = 'sneaky edit'")
    assert await artifacts.current_hash_for_row(await approvals.get(aid, db=db), db=db) != h1


async def test_approving_a_changed_artifact_is_refused(db: Database):
    bid = await _drafting_bid(db)
    aid, _ = await _request_compliance(db, bid)
    shown_to_the_human = (await approvals.get(aid, db=db))["artifact_hash"]
    await db.execute("UPDATE proposal_sections SET content = 'edited after the human opened it'")
    with pytest.raises(Conflict, match="changed"):
        await approvals.decide(
            aid, status="approved", decided_by="ray", artifact_hash=shown_to_the_human, db=db
        )
    assert (await approvals.get(aid, db=db))["status"] == "pending"


async def test_an_edit_between_approval_and_application_makes_it_stale(db: Database):
    bid = await _drafting_bid(db)
    aid, _ = await _request_compliance(db, bid)
    digest = (await approvals.get(aid, db=db))["artifact_hash"]
    await approvals.decide(aid, status="approved", decided_by="ray", artifact_hash=digest, db=db)
    await db.execute("UPDATE proposal_sections SET content = 'changed after approval'")
    out = await HITLManager(db).apply_next_approved()
    assert (
        out["outcome"] == "stale"
        and out["advanced"] is False
        and "changed after approval" in out["note"]
    )
    assert await bids.get_stage(bid["id"], db=db) == "drafting"


async def test_the_hash_covers_the_agents_result_and_the_gate(db: Database):
    bid = await _drafting_bid(db)
    a, _ = await _request_compliance(db, bid, {"passed": True})
    first = (await approvals.get(a, db=db))["artifact_hash"]
    again, created = await _request_compliance(
        db, bid, {"passed": False}
    )  # refresh the pending one
    assert again == a and created is False
    refreshed = await approvals.get(a, db=db)
    assert refreshed["artifact_hash"] != first and refreshed["context"] == {"passed": False}

    snap = await artifacts.live_snapshot(bid["id"], "compliance", db=db)
    assert artifacts.artifact_hash("compliance", "{}", snap) != artifacts.artifact_hash(
        "review", "{}", snap
    )


async def test_the_hash_must_be_what_the_human_saw(db: Database):
    bid = await _drafting_bid(db)
    aid, _ = await _request_compliance(db, bid)
    for bad in (None, "", "0" * 64, "f" * 64):
        with pytest.raises((Conflict, ValueError)):
            await approvals.decide(
                aid, status="approved", decided_by="ray", artifact_hash=bad, db=db
            )
    with pytest.raises(ValueError):
        await approvals.decide(aid, status="approved", decided_by="", artifact_hash="x", db=db)


async def test_only_drafts_the_gate_depends_on_are_in_the_review_hash(db: Database):
    bid = await _drafting_bid(db)
    await force_stage(db, bid["id"], "review")
    aid, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="review", requested_by="t", context={},
        stage_from="review", stage_to="ready", db=db,
    )  # fmt: skip
    before = (await approvals.get(aid, db=db))["artifact_hash"]
    await db.execute(
        "INSERT INTO pricing_models (rfp_id, labour_category, unit_price, quantity, total_price) "
        "VALUES (%s, 'Analyst', 100, 10, 1000)", (bid["id"],),
    )  # fmt: skip
    after = await artifacts.current_hash_for_row(await approvals.get(aid, db=db), db=db)
    assert after != before  # pricing is part of what 'review' approves


async def test_audit_rows_outlive_the_bid_they_describe(db: Database):
    """Deleting a bid must neither fail nor touch (UPDATE) its audit rows."""
    bid = await make_bid(db)
    await db.execute(
        "INSERT INTO agent_logs (agent_name, rfp_id, action) VALUES ('writer', %s, 'agent_run')",
        (bid["id"],),
    )
    await audit.record("decision", "user:ray", rfp_id=bid["id"], db=db)
    await db.execute("DELETE FROM rfps WHERE id = %s", (bid["id"],))
    assert (
        await db.fetch_val("SELECT count(*) FROM agent_logs WHERE rfp_id = %s", (bid["id"],)) == 1
    )
    assert await db.fetch_val("SELECT count(*) FROM audit_log WHERE rfp_id = %s", (bid["id"],)) == 1
    assert await audit.verify_chain(db=db) == []
