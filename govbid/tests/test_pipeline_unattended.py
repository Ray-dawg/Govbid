"""Phase 2 exit criteria, end to end on a real database:

  1. a fixture bid moves through EVERY stage unattended (dry-run on), stopping only at the human
     gates and continuing by itself once the human has decided;
  2. it survives a restart in the middle of a stage without repeating finished work;
  3. it cannot skip a gate, by any route the orchestrator has.

The real agents, tools, repositories, queue, worker and orchestrator run. Only the LLM is a
scripted fake (see ``pipeline.py``). A "restart" is a brand-new ``Worker`` and ``BidOrchestrator``
that share nothing with the old ones except the database, which is all a restarted process has.
"""

from __future__ import annotations

import asyncio
import contextlib

import httpx
import psycopg
import pytest

from govbid.db import Database
from govbid.orchestrator import driver, queue
from govbid.repo import approvals, bids, escalations
from govbid.safety import audit, controls

from .conftest import force_stage, make_draftable, make_eligible, make_priced
from .conftest import make_biddable_bid as make_bid
from .pipeline import (
    ProcessKilled,
    ScriptedPipeline,
    drain,
    expire_leases,
    human_decides,
    make_runnable_now,
)

HUMAN = "ray@example.test"


async def start(db: Database, bid: dict, *, stage: str | None = None, autodrive: bool = True):
    """Put a bid where the test needs it and (optionally) switch unattended driving on."""
    if stage:
        await force_stage(db, bid["id"], stage)
    # the drafting gate wants a price from the verified rate card, and a bid that starts at the drafting
    # or review stage has the draft the earlier stages would have written
    if stage in ("drafting", "review"):
        await make_draftable(db, bid["id"])
    else:
        await make_priced(db, bid["id"])
    if autodrive:
        await make_eligible(db, bid["id"])
        await bids.set_autodrive(bid["id"], True, db=db)
        await driver.continue_driving(bid["id"], requested_by="system:driver", db=db)


async def stage_of(db: Database, bid: dict) -> str:
    return (await bids.get_stage_state(bid["id"], db=db))["stage"].value


async def jobs_of(db: Database, bid: dict) -> list[dict]:
    return await db.fetch_all(
        "SELECT * FROM jobs WHERE rfp_id = %s ORDER BY created_at", (bid["id"],)
    )


# ===================================================================================== exit 1


async def test_a_bid_runs_every_stage_unattended_and_stops_only_at_human_gates(llm_env, db):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    await start(db, bid)  # the ONLY thing the operator does besides deciding gates

    # discovered: the qualification agent runs, then the system waits for a human.
    assert [r.outcome for r in await drain(worker)] == ["awaiting_approval"]
    assert await stage_of(db, bid) == "discovered"
    [pending] = await approvals.list_pending(db=db)
    assert pending["checkpoint_type"] == "qualification"
    assert await drain(worker) == []  # nothing more happens while the human has not decided

    # qualification approved -> decomposition, drafting by themselves -> stops at compliance
    await human_decides(db, by=HUMAN)
    assert [r.outcome for r in await drain(worker)] == [
        "advanced",  # qualified -> decomposition
        "advanced",  # decomposition -> drafting (pricing, architecture, writer)
        "awaiting_approval",  # drafting: compliance ran; human gate
    ]
    assert await stage_of(db, bid) == "drafting"
    assert [a["checkpoint_type"] for a in await approvals.list_pending(db=db)] == ["compliance"]

    # compliance approved -> review (no agents) -> stops at the review gate
    await human_decides(db, by=HUMAN)
    assert [r.outcome for r in await drain(worker)] == ["awaiting_approval"]
    assert await stage_of(db, bid) == "review"
    assert [a["checkpoint_type"] for a in await approvals.list_pending(db=db)] == ["review"]

    # review approved -> ready. The run from `ready` is assembly (Phase 7); this bid has no verified
    # corporate legal name, so it cannot be assembled: blocked, a person is told, nothing is asked.
    await human_decides(db, by=HUMAN)
    assert [r.outcome for r in await drain(worker)] == ["blocked"]
    assert await stage_of(db, bid) == "ready"
    assert [j for j in await jobs_of(db, bid) if j["status"] in ("queued", "running")] == []
    [open_item] = await db.fetch_all("SELECT * FROM escalations WHERE resolved_at IS NULL")
    assert open_item["kind"] == "package_incomplete" and "legal_name" in open_item["reason"]

    # --- evidence -------------------------------------------------------------------------
    assert pipe.runs == {  # every agent ran exactly once
        "QualificationAgent": 1,
        "DecomposerAgent": 1,
        "PricingAgent": 1,
        "ArchitectureAgent": 1,
        "WriterAgent": 1,
        "ComplianceAgent": 1,
    }
    rows = await db.fetch_all("SELECT * FROM approval_queue ORDER BY created_at")
    assert [r["checkpoint_type"] for r in rows] == ["qualification", "compliance", "review"]
    assert all(r["status"] == "approved" and r["decided_by"] == HUMAN for r in rows)
    assert all(r["applied_at"] is not None for r in rows)
    moves = [
        (e["detail"]["from"], e["detail"]["to"])
        for e in reversed(await audit.list_events(event_type="stage_change", db=db, limit=50))
    ]
    assert moves == [
        ("discovered", "qualified"),
        ("qualified", "decomposition"),
        ("decomposition", "drafting"),
        ("drafting", "review"),
        ("review", "ready"),
    ]
    assert await db.fetch_val("SELECT count(*) FROM bid_steps WHERE rfp_id = %s", (bid["id"],)) == 6
    assert await db.fetch_val("SELECT count(*) FROM requirements") == 2
    assert await db.fetch_val("SELECT count(*) FROM proposal_sections") == 2
    assert await db.fetch_val("SELECT count(*) FROM llm_usage WHERE rfp_id = %s", (bid["id"],)) > 0
    assert (await controls.get_controls(db=db)).dry_run is True  # the whole run was dry-run
    assert await audit.verify_chain(db=db) == []
    # `submitted` is unreachable: the database refuses it without a submission gate
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "UPDATE bid_state SET current_stage = 'submitted' WHERE rfp_id = %s", (bid["id"],)
        )


async def test_nothing_is_driven_unless_the_operator_opted_the_bid_in(llm_env, db, client):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    assert await drain(worker) == []  # no autodrive: the sweep queues nothing
    assert pipe.runs == {} and await jobs_of(db, bid) == []

    # a human-requested run is ONE explicit run and does not turn driving on
    r = await client.post(f"/api/bids/{bid['id']}/advance")
    assert r.status_code == 202
    assert [x.outcome for x in await drain(worker)] == ["awaiting_approval"]
    await human_decides(db, by=HUMAN)
    assert await drain(worker) == []  # approval applied, bid advanced, and nothing continues
    assert await stage_of(db, bid) == "qualified"
    assert pipe.runs == {"QualificationAgent": 1}
    assert [j for j in await jobs_of(db, bid) if j["status"] in ("queued", "running")] == []


# ===================================================================================== exit 2


async def test_a_process_kill_mid_stage_is_recovered_without_repeating_finished_steps(llm_env, db):
    pipe = ScriptedPipeline()
    bid = await make_bid(db)
    await start(db, bid, stage="decomposition")

    pipe.kill_in = "ArchitectureAgent"  # pricing finishes; the process dies inside architecture
    with pytest.raises(ProcessKilled):
        await pipe.worker(db, "w1").tick()
    [job] = await jobs_of(db, bid)
    assert job["status"] == "running" and job["locked_by"] == "w1"  # a corpse holding the lease
    assert await stage_of(db, bid) == "decomposition"
    assert pipe.runs == {"PricingAgent": 1, "ArchitectureAgent": 1}
    done = await db.fetch_all("SELECT agent_name FROM bid_steps WHERE rfp_id = %s", (bid["id"],))
    assert [d["agent_name"] for d in done] == ["PricingAgent"]

    # RESTART: a new process. It must not touch a job whose worker might still be alive...
    restarted = pipe.worker(db, "w2")
    assert await restarted.tick() is None
    assert (await jobs_of(db, bid))[0]["locked_by"] == "w1"
    # ...but once the lease has run out it recovers the job and finishes the stage.
    await expire_leases(db)
    reports = await drain(restarted)
    assert [r.outcome for r in reports] == ["advanced", "awaiting_approval"]
    assert pipe.runs == {  # pricing was NOT repeated (nor re-billed); architecture was retried
        "PricingAgent": 1,
        "ArchitectureAgent": 2,
        "WriterAgent": 1,
        "ComplianceAgent": 1,
    }
    recovered = (await jobs_of(db, bid))[0]
    assert recovered["attempts"] == 2 and recovered["outcome"] == "advanced"
    assert recovered["result"]["reused_steps"] == ["PricingAgent"]
    assert await stage_of(db, bid) == "drafting"
    assert [a["checkpoint_type"] for a in await approvals.list_pending(db=db)] == ["compliance"]


async def test_a_kill_between_the_decision_and_its_effect_loses_nothing(llm_env, db):
    """The human decided, then the process died before applying it. The decision is durable and
    the next worker applies it and carries on."""
    pipe = ScriptedPipeline()
    bid = await make_bid(db)
    await start(db, bid)
    await drain(pipe.worker(db, "w1"))
    await human_decides(db, by=HUMAN)  # ...and the worker dies here, before applying
    reports = await drain(pipe.worker(db, "w2"))
    assert [r.outcome for r in reports] == ["advanced", "advanced", "awaiting_approval"]
    assert await stage_of(db, bid) == "drafting"
    assert pipe.runs["QualificationAgent"] == 1


async def test_a_worker_shut_down_gracefully_gives_the_job_back_without_losing_an_attempt(
    llm_env, db
):
    pipe = ScriptedPipeline()
    bid = await make_bid(db)
    await start(db, bid, stage="qualified")
    pipe.block_in = "DecomposerAgent"
    task = asyncio.create_task(pipe.worker(db, "w1").tick())
    await asyncio.wait_for(pipe.entered.wait(), 30)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    [job] = await jobs_of(db, bid)
    assert job["status"] == "queued" and job["attempts"] == 0 and job["locked_by"] is None

    pipe.block_in = None
    assert [r.outcome for r in await drain(pipe.worker(db, "w2"))][0] == "advanced"
    assert await stage_of(db, bid) in ("decomposition", "drafting")


async def test_a_stalled_worker_that_lost_its_lease_cannot_move_the_bid(llm_env, db):
    """Worker A stalls inside a step; its lease expires and worker B takes the job. When A wakes
    it must stop: it may not run another agent, request a gate or change the stage."""
    pipe = ScriptedPipeline()
    bid = await make_bid(db)
    await start(db, bid, stage="decomposition")
    stolen: list[queue.Job] = []

    async def steal_the_job() -> None:
        await expire_leases(db)
        await queue.reap_expired(db=db)
        job = await queue.claim_next("w-b", db=db)
        assert job is not None
        stolen.append(job)

    pipe.hooks["ArchitectureAgent"] = steal_the_job
    report = await pipe.worker(db, "w-a").tick()
    assert report is not None and report.outcome == "lease_lost"
    assert pipe.runs.get("WriterAgent", 0) == 0  # A did not carry on
    assert await stage_of(db, bid) == "decomposition"  # and did not move the bid

    # B finishes the job, reusing A's finished steps.
    finished = await pipe.worker(db, "w-b").execute(stolen[0])
    assert finished.outcome == "advanced"
    assert pipe.runs["PricingAgent"] == 1 and pipe.runs["ArchitectureAgent"] == 1
    assert pipe.runs["WriterAgent"] == 1
    assert await stage_of(db, bid) == "drafting"


# ===================================================================================== exit 3


async def test_the_driver_cannot_pass_a_gate_however_often_it_runs(llm_env, db):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    await start(db, bid, stage="drafting")
    assert [r.outcome for r in await drain(worker)] == ["awaiting_approval"]
    for _ in range(6):  # ticks, sweeps and explicit re-queues change nothing
        await worker.tick()
        await driver.sweep(db=db)
        await queue.enqueue(bid["id"], requested_by="system:driver", db=db)
    await drain(worker)
    assert await stage_of(db, bid) == "drafting"
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 1
    assert pipe.runs == {"ComplianceAgent": 1}  # the pending gate is not re-run (no re-billing)


async def test_a_gate_decided_on_a_changed_artifact_does_not_advance_and_asks_again(llm_env, db):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    await start(db, bid, stage="drafting")
    await drain(worker)
    [first] = await approvals.list_pending(db=db)
    await human_decides(db, by=HUMAN)
    # a section is edited AFTER the human approved, before the decision is applied
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, content) VALUES (%s, '9', 'sneaky')",
        (bid["id"],),
    )
    await drain(worker)
    assert await stage_of(db, bid) == "drafting"  # it did not advance on the stale approval
    old = await approvals.get(first["id"], db=db)
    assert "changed after approval" in old["apply_note"]
    [second] = await approvals.list_pending(db=db)  # a fresh approval for what is there NOW
    assert second["id"] != first["id"] and second["artifact_hash"] != first["artifact_hash"]
    assert pipe.runs == {"ComplianceAgent": 2}  # the check was redone for the changed drafts


async def test_a_rejection_returns_the_bid_and_the_agents_rerun_with_the_feedback(llm_env, db):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    await start(db, bid, stage="decomposition")
    assert [r.outcome for r in await drain(worker)] == ["advanced", "awaiting_approval"]

    await human_decides(db, approve=False, by=HUMAN, notes="Requirement 4.2 is not covered")
    reports = await drain(worker)
    assert [r.outcome for r in reports] == ["advanced", "awaiting_approval"]
    assert pipe.runs["PricingAgent"] == 2 and pipe.runs["WriterAgent"] == 2  # re-run, not reused
    assert pipe.contexts["PricingAgent"][0] == {}
    feedback = pipe.contexts["PricingAgent"][1]["human_feedback_to_address"]
    assert feedback[0]["feedback"] == "Requirement 4.2 is not covered"
    assert await db.fetch_val("SELECT consumed_at IS NOT NULL FROM bid_feedback") is True
    assert await stage_of(db, bid) == "drafting"
    rows = await db.fetch_all("SELECT status FROM approval_queue ORDER BY created_at")
    assert [r["status"] for r in rows] == ["rejected", "pending"]  # one live approval per gate


async def test_rejecting_qualification_stops_unattended_driving_until_a_human_restarts_it(
    llm_env, db, client
):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    await start(db, bid)
    await drain(worker)
    await human_decides(db, approve=False, by=HUMAN, notes="out of scope")
    assert await drain(worker) == []  # the work was refused: it is not re-run on its own
    assert await stage_of(db, bid) == "discovered"
    assert (await bids.get_stage_state(bid["id"], db=db))["autodrive"] is False
    assert pipe.runs == {"QualificationAgent": 1}

    # the human can ask for another pass; the agent then sees the feedback
    assert (await client.post(f"/api/bids/{bid['id']}/advance")).status_code == 202
    assert [r.outcome for r in await drain(worker)] == ["awaiting_approval"]
    assert pipe.runs == {"QualificationAgent": 2}
    assert pipe.contexts["QualificationAgent"][1]["human_feedback_to_address"][0]["feedback"] == (
        "out of scope"
    )


# ============================================================================ fail-closed paths


async def test_the_kill_switch_stops_the_pipeline_and_lifting_it_resumes(llm_env, db):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    await start(db, bid, stage="qualified")
    await controls.update_controls({"kill_switch": True}, updated_by=HUMAN, db=db)

    report = await worker.tick()
    assert report is not None and report.outcome == "halted"
    assert pipe.runs == {}  # nothing ran
    [job] = await jobs_of(db, bid)
    assert job["status"] == "queued" and job["attempts"] == 0  # no attempt was burned
    assert await drain(worker) == []
    assert await escalations.list_escalations(db=db) == []  # a pause is not a failure

    await controls.update_controls({"kill_switch": False}, updated_by=HUMAN, db=db)
    await make_runnable_now(db)
    assert [r.outcome for r in await drain(worker)][0] == "advanced"
    assert pipe.runs["DecomposerAgent"] == 1


async def test_a_spent_budget_halts_work_without_burning_attempts_or_escalating(llm_env, db):
    pipe = ScriptedPipeline()
    bid = await make_bid(db)
    await start(db, bid, stage="qualified")
    await db.execute("UPDATE system_controls SET daily_token_budget = 0")
    report = await pipe.worker(db).tick()
    assert report is not None and report.outcome == "halted"
    [job] = await jobs_of(db, bid)
    assert job["status"] == "queued" and job["attempts"] == 0
    assert job["last_error"].startswith("halted:")
    assert await escalations.list_escalations(db=db) == []
    assert await stage_of(db, bid) == "qualified"


async def test_a_failing_step_is_retried_with_backoff_then_escalated_and_driving_stops(
    llm_env, db, client
):
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid = await make_bid(db)
    await start(db, bid, stage="qualified")
    pipe.fail_times["DecomposerAgent"] = 99

    first = await worker.tick()
    assert first.outcome == "retry_scheduled"
    assert await worker.tick() is None  # backing off: not claimable yet
    for expected in ("retry_scheduled", "failed"):
        await make_runnable_now(db)
        assert (await worker.tick()).outcome == expected
    assert pipe.runs["DecomposerAgent"] == 3  # JOB_MAX_ATTEMPTS
    [job] = await jobs_of(db, bid)
    assert job["status"] == "failed" and "gave up after 3 attempts" in job["last_error"]
    [esc] = await escalations.list_escalations(db=db)
    assert esc["kind"] == "stage_failed" and esc["resolved_at"] is None
    assert await stage_of(db, bid) == "qualified"

    # the bid is now with a human: nothing re-queues it, not the sweep, not the API
    assert await drain(worker) == []
    assert len(await jobs_of(db, bid)) == 1
    r = await client.post(f"/api/bids/{bid['id']}/advance")
    assert r.status_code == 409 and "open escalation" in r.json()["detail"]

    # the human fixes the cause and resolves it; the opted-in bid is picked up again
    pipe.fail_times["DecomposerAgent"] = 0
    r = await client.post(
        f"/api/escalations/{esc['id']}/resolve", json={"resolution": "provider outage is over"}
    )
    assert r.status_code == 200 and r.json()["requeued_job_id"]
    assert (
        await client.post(f"/api/escalations/{esc['id']}/resolve", json={"resolution": "x"})
    ).status_code == 409
    assert [x.outcome for x in await drain(worker)][0] == "advanced"
    assert await stage_of(db, bid) != "qualified"


async def test_a_missing_agent_escalates_at_once_without_retries(llm_env, db):
    pipe = ScriptedPipeline()
    bid = await make_bid(db)
    await start(db, bid, stage="qualified")
    report = await pipe.worker(db, without=("DecomposerAgent",)).tick()
    assert report.outcome == "failed" and "not available" in report.detail
    [job] = await jobs_of(db, bid)
    assert job["status"] == "failed" and job["attempts"] == 1
    assert [e["kind"] for e in await escalations.list_escalations(db=db)] == ["stage_failed"]


async def test_switching_autodrive_off_stops_a_system_job_that_is_waiting_or_running(llm_env, db):
    pipe = ScriptedPipeline()
    bid = await make_bid(db)
    await start(db, bid, stage="qualified")
    await bids.set_autodrive(bid["id"], False, db=db)
    report = await pipe.worker(db).tick()  # the job was queued while autodrive was on
    assert report.outcome == "stopped" and pipe.runs == {}
    assert await stage_of(db, bid) == "qualified"

    # ...and mid-run: the operator switches it off while the agent is working.
    await bids.set_autodrive(bid["id"], True, db=db)
    await driver.continue_driving(bid["id"], requested_by="system:driver", db=db)

    async def operator_switches_off() -> None:
        await bids.set_autodrive(bid["id"], False, db=db)

    pipe.hooks["DecomposerAgent"] = operator_switches_off
    report = await pipe.worker(db).tick()
    assert report.outcome == "stopped"
    assert await stage_of(db, bid) == "qualified"  # the stage was NOT changed after the stop
    assert pipe.runs == {"DecomposerAgent": 1}

    # switching it back on resumes without paying for the finished step again
    await bids.set_autodrive(bid["id"], True, db=db)
    await driver.continue_driving(bid["id"], requested_by="system:driver", db=db)
    assert [r.outcome for r in await drain(pipe.worker(db))][0] == "advanced"
    assert pipe.runs["DecomposerAgent"] == 1


async def test_two_workers_on_many_bids_run_every_agent_exactly_once_per_bid(llm_env, db):
    pipe = ScriptedPipeline()
    made = [await make_bid(db) for _ in range(4)]
    for bid in made:
        await start(db, bid, stage="qualified")
    a, b = pipe.worker(db, "a"), pipe.worker(db, "b")
    await asyncio.gather(drain(a), drain(b))
    await drain(a)
    assert dict(pipe.runs) == {
        n: 4
        for n in (
            "DecomposerAgent",
            "PricingAgent",
            "ArchitectureAgent",
            "WriterAgent",
            "ComplianceAgent",
        )
    }
    for bid in made:
        assert await stage_of(db, bid) == "drafting"
    assert await db.fetch_val("SELECT count(*) FROM approval_queue WHERE status = 'pending'") == 4
    assert await db.fetch_val("SELECT count(*) FROM jobs WHERE status = 'failed'") == 0


# ================================================================================== the API


async def test_autodrive_endpoint_and_job_views(
    llm_env, db, client: httpx.AsyncClient, anon_client: httpx.AsyncClient
):
    bid = await make_bid(db)
    await make_eligible(db, bid["id"])
    path = f"/api/bids/{bid['id']}/autodrive"
    assert (await client.put(path, json={"enabled": "yes"})).status_code == 422  # strict boolean
    assert (await client.put(path, json={})).status_code == 422
    assert (await anon_client.put(path, json={"enabled": True})).status_code == 401
    assert (
        await client.put("/api/bids/not-a-bid/autodrive", json={"enabled": True})
    ).status_code == 404

    on = await client.put(path, json={"enabled": True})
    assert on.status_code == 200 and on.json()["autodrive"] is True and on.json()["job_id"]
    job = (await client.get(f"/api/jobs/{on.json()['job_id']}")).json()
    assert job["status"] == "queued" and job["requested_by"] == "operator@example.test"
    listed = (await client.get(f"/api/jobs?bid_id={bid['id']}&status=queued")).json()
    assert listed["count"] == 1
    assert (await client.get("/api/jobs?status=bogus")).status_code == 422
    assert (await client.get(f"/api/jobs/{bid['id']}")).status_code == 404

    cancelled = await client.post(f"/api/jobs/{on.json()['job_id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert (await client.post(f"/api/jobs/{on.json()['job_id']}/cancel")).status_code == 409

    off = await client.put(path, json={"enabled": False})
    assert off.json() == {"bid_id": str(bid["id"]), "autodrive": False, "job_id": None}
    events = await audit.list_events(event_type="decision", rfp_id=bid["id"], db=db)
    assert [e["detail"]["enabled"] for e in reversed(events) if e["subject"] == "autodrive"] == [
        True,
        False,
    ]


async def test_starting_work_is_refused_while_the_kill_switch_is_on(db, client: httpx.AsyncClient):
    bid = await make_bid(db)
    await controls.update_controls({"kill_switch": True}, updated_by=HUMAN, db=db)
    assert (await client.post(f"/api/bids/{bid['id']}/advance")).status_code == 503
    r = await client.put(f"/api/bids/{bid['id']}/autodrive", json={"enabled": True})
    assert r.status_code == 503
    assert await db.fetch_val("SELECT count(*) FROM jobs") == 0
    assert (await bids.get_stage_state(bid["id"], db=db))["autodrive"] is False


async def test_new_routes_are_closed_to_anonymous_callers(anon_client: httpx.AsyncClient, db):
    bid = await make_bid(db)
    for method, path in [
        ("get", "/api/jobs"),
        ("get", f"/api/jobs/{bid['id']}"),
        ("post", f"/api/jobs/{bid['id']}/cancel"),
        ("get", "/api/escalations"),
        ("post", f"/api/escalations/{bid['id']}/resolve"),
        ("post", f"/api/bids/{bid['id']}/advance"),
        ("put", f"/api/bids/{bid['id']}/autodrive"),
    ]:
        r = await getattr(anon_client, method)(path)
        assert r.status_code == 401, (method, path, r.status_code)
