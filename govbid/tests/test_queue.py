"""The durable job queue, on real PostgreSQL: idempotent enqueue, exclusive claiming, leases,
crash recovery, fencing, attempt accounting and the audit trail."""

from __future__ import annotations

import asyncio

import psycopg
import pytest

from govbid.db import Database
from govbid.orchestrator import queue
from govbid.repo import bids, escalations
from govbid.safety import audit

from .conftest import make_bid
from .pipeline import expire_leases, make_runnable_now


async def claim(db: Database, worker: str = "w1") -> queue.Job:
    job = await queue.claim_next(worker, db=db)
    assert job is not None
    return job


# ------------------------------------------------------------------------------ enqueue


async def test_enqueue_is_idempotent_while_a_job_is_active(db: Database):
    bid = await make_bid(db)
    first, created = await queue.enqueue(bid["id"], requested_by="ray", db=db)
    second, created_again = await queue.enqueue(bid["id"], requested_by="ray", db=db)
    assert created is True and created_again is False and first == second
    assert await db.fetch_val("SELECT count(*) FROM jobs") == 1
    # also while it is RUNNING
    await claim(db)
    third, created_third = await queue.enqueue(bid["id"], requested_by="ray", db=db)
    assert third == first and created_third is False


async def test_a_finished_job_does_not_block_the_next(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", db=db)
    job = await claim(db)
    assert await queue.complete(job, outcome="advanced", db=db) is True
    second, created = await queue.enqueue(bid["id"], requested_by="ray", db=db)
    assert created is True and second != job.id


async def test_the_database_itself_refuses_two_active_jobs_for_one_bid(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", db=db)
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db.execute(
            "INSERT INTO jobs (kind, rfp_id, requested_by) VALUES ('advance', %s, 'rogue')",
            (bid["id"],),
        )


async def test_concurrent_enqueues_make_one_job(db: Database):
    bid = await make_bid(db)
    results = await asyncio.gather(
        *[queue.enqueue(bid["id"], requested_by=f"u{i}", db=db) for i in range(8)]
    )
    assert len({job_id for job_id, _ in results}) == 1
    assert sum(1 for _, created in results if created) == 1


async def test_unknown_kind_and_unknown_bid_are_refused(db: Database):
    bid = await make_bid(db)
    with pytest.raises(ValueError):
        await queue.enqueue(bid["id"], "submit", requested_by="ray", db=db)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await queue.enqueue("00000000-0000-0000-0000-000000000000", requested_by="ray", db=db)


# -------------------------------------------------------------------------------- claim


async def test_each_job_goes_to_exactly_one_worker(db: Database):
    for _ in range(6):
        await queue.enqueue((await make_bid(db))["id"], requested_by="ray", db=db)
    claimed = await asyncio.gather(*[queue.claim_next(f"w{i}", db=db) for i in range(12)])
    jobs = [j for j in claimed if j is not None]
    assert len(jobs) == 6 and len({j.id for j in jobs}) == 6
    assert await db.fetch_val("SELECT count(*) FROM jobs WHERE status = 'running'") == 6


async def test_a_job_scheduled_for_later_is_not_claimed_yet(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", delay_seconds=3600, db=db)
    assert await queue.claim_next("w1", db=db) is None
    await make_runnable_now(db)
    assert (await queue.claim_next("w1", db=db)).attempts == 1


# -------------------------------------------------------------------------------- leases


async def test_a_dead_workers_job_is_recovered_and_counts_as_an_attempt(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", db=db)
    lost = await claim(db, "w-dead")
    assert await queue.reap_expired(db=db) == {"requeued": [], "failed": []}  # lease still valid
    await expire_leases(db)
    reaped = await queue.reap_expired(db=db)
    assert reaped == {"requeued": [lost.id], "failed": []}
    again = await claim(db, "w-alive")
    assert again.id == lost.id and again.attempts == 2 and again.worker_id == "w-alive"


async def test_a_job_that_keeps_killing_its_worker_is_failed_and_escalated(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", max_attempts=2, db=db)
    for n in (1, 2):
        job = await claim(db, f"w{n}")
        assert job.attempts == n
        await expire_leases(db)
        reaped = await queue.reap_expired(db=db)
    assert reaped["failed"] == [job.id] and reaped["requeued"] == []
    row = await queue.get_job(job.id, db=db)
    assert row["status"] == "failed" and row["outcome"] == "lease_expired"
    [esc] = await escalations.list_escalations(db=db)
    assert esc["kind"] == escalations.LEASE_EXPIRED and str(esc["rfp_id"]) == str(bid["id"])
    assert await queue.claim_next("w3", db=db) is None  # it does not come back


async def test_heartbeat_keeps_a_lease_and_refuses_after_it_lapses(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", db=db)
    job = await claim(db)
    assert await queue.heartbeat(job, lease_seconds=60, db=db) is True
    assert await queue.holds_lease(job, db=db) is True
    await expire_leases(db)
    assert await queue.heartbeat(job, db=db) is False
    assert await queue.holds_lease(job, db=db) is False


# -------------------------------------------------------------------------------- fencing


async def test_a_worker_that_lost_its_lease_cannot_write_to_the_job(db: Database):
    """Worker A stalls; its lease expires; worker B takes over. When A wakes up and tries to
    finish, retry, defer or fail the job, none of it applies."""
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", db=db)
    a = await claim(db, "worker-a")
    await expire_leases(db)
    await queue.reap_expired(db=db)
    b = await claim(db, "worker-b")
    assert b.id == a.id and b.worker_id == "worker-b"

    assert await queue.complete(a, outcome="advanced", db=db) is False
    assert await queue.retry_later(a, error="x", delay_seconds=0, db=db) is False
    assert await queue.defer(a, reason="x", delay_seconds=0, db=db) is False
    assert await queue.fail(a, error="x", escalation_kind="stage_failed", db=db) is False
    assert await escalations.list_escalations(db=db) == []  # a fenced fail opens nothing
    row = await queue.get_job(b.id, db=db)
    assert row["status"] == "running" and row["locked_by"] == "worker-b"

    assert await queue.complete(b, outcome="advanced", db=db) is True


# --------------------------------------------------------------------- attempt accounting


async def test_retry_consumes_an_attempt_and_defer_does_not(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", db=db)
    job = await claim(db)
    assert await queue.retry_later(job, error="provider down", delay_seconds=0, db=db)
    job = await claim(db)
    assert job.attempts == 2
    assert await queue.defer(job, reason="kill switch", delay_seconds=0, db=db)
    job = await claim(db)
    assert job.attempts == 2  # the deferral gave the attempt back
    row = await queue.get_job(job.id, db=db)
    assert row["last_error"] == "kill switch"


def test_backoff_doubles_then_caps(monkeypatch: pytest.MonkeyPatch):
    from govbid.config import get_settings

    monkeypatch.setenv("JOB_RETRY_BASE_SECONDS", "30")
    monkeypatch.setenv("JOB_RETRY_MAX_SECONDS", "100")
    get_settings.cache_clear()
    assert [queue.backoff_seconds(n) for n in (1, 2, 3, 4, 9)] == [30, 60, 100, 100, 100]


# ------------------------------------------------------------------------ cancel and audit


async def test_only_a_queued_job_can_be_cancelled(db: Database):
    from govbid.repo.errors import Conflict

    bid = await make_bid(db)
    job_id, _ = await queue.enqueue(bid["id"], requested_by="ray", db=db)
    claimed = await claim(db)
    with pytest.raises(Conflict):
        await queue.cancel_queued(job_id, cancelled_by="ray", db=db)
    await queue.retry_later(claimed, error="x", delay_seconds=0, db=db)
    row = await queue.cancel_queued(job_id, cancelled_by="ray", db=db)
    assert row["status"] == "cancelled"
    other, created = await queue.enqueue(bid["id"], requested_by="ray", db=db)
    assert created is True and other != job_id


async def test_the_whole_job_lifecycle_is_on_the_audit_trail(db: Database):
    bid = await make_bid(db)
    job_id, _ = await queue.enqueue(bid["id"], requested_by="ray@example.test", db=db)
    job = await claim(db, "w9")
    await queue.retry_later(job, error="boom", delay_seconds=0, db=db)
    job = await claim(db, "w9")
    await queue.complete(job, outcome="advanced", db=db)
    events = await audit.list_events(event_type="job", db=db)
    seen = [(e["actor"], e["detail"]["event"]) for e in reversed(events) if e["subject"] == job_id]
    assert seen == [
        ("ray@example.test", "enqueued"),
        ("worker:w9", "claimed"),
        ("worker:w9", "retry_scheduled"),
        ("worker:w9", "claimed"),
        ("worker:w9", "succeeded"),
    ]
    assert await audit.verify_chain(db=db) == []


async def test_deleting_a_bid_takes_its_queue_state_with_it(db: Database):
    bid = await make_bid(db)
    await queue.enqueue(bid["id"], requested_by="ray", db=db)
    await db.execute("DELETE FROM rfps WHERE id = %s", (bid["id"],))
    assert await db.fetch_val("SELECT count(*) FROM jobs") == 0
    assert await bids.get_stage(bid["id"], db=db) is None


# -------------------------------------------------------------------------- stage_seq


async def test_stage_seq_counts_visits_and_cannot_be_forged(db: Database):
    from .conftest import force_stage

    bid = await make_bid(db)
    state = await bids.get_stage_state(bid["id"], db=db)
    assert state["stage_seq"] == 0 and state["autodrive"] is False
    await force_stage(db, bid["id"], "qualified")
    assert (await bids.get_stage_state(bid["id"], db=db))["stage_seq"] == 1
    # an in-place re-entry may bump by exactly one
    await db.execute(
        "UPDATE bid_state SET stage_seq = stage_seq + 1 WHERE rfp_id = %s", (bid["id"],)
    )
    assert (await bids.get_stage_state(bid["id"], db=db))["stage_seq"] == 2
    for bad in ("stage_seq + 5", "0", "stage_seq - 1"):
        with pytest.raises(psycopg.errors.CheckViolation):
            await db.execute(
                f"UPDATE bid_state SET stage_seq = {bad} WHERE rfp_id = %s", (bid["id"],)
            )
