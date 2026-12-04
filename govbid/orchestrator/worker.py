"""The orchestrator worker: claims queued jobs and drives bids one stage at a time.

Run it as its own process (``python -m govbid.orchestrator.worker``) or inside the API process
(``WORKER_ENABLED=true``). Run as many as you like: the queue hands each job to exactly one.

Each ``tick`` does, in order:
  1. apply decided approvals (moves bids past gates, or returns them with feedback);
  2. reap jobs whose worker died (their lease expired);
  3. sweep: queue every drivable bid that has no active job (the safety net);
  4. claim at most one job and run it.

Tenants: a worker serves every tenant but never mixes them. Steps 1, 3 and the tracking sweep run once
per active tenant, each inside that tenant's scope; a claimed job runs inside the scope of the tenant it
belongs to (``tenant_scope(job.tenant_id)``), so the agents and every query it makes are that tenant's. A
suspended tenant's work is not offered, is not driven, and is halted at its next checkpoint.

What a worker will NOT do, by construction:
  * run anything while the kill switch is on or a budget is spent (the engine checks before every
    agent; such jobs are put back without consuming an attempt);
  * pass a gate: it requests the approval and stops. Only a human decision moves the bid;
  * touch a job it no longer holds: every write is fenced by the lease holder;
  * keep driving a bid the operator switched off: a job the system queued re-checks ``autodrive``
    before every agent and before any gate or stage change, and stops if it is off;
  * keep retrying forever: after ``JOB_MAX_ATTEMPTS`` the job fails and the bid is escalated to
    a human, and a bid with an open escalation is never driven.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import time
import uuid
from dataclasses import dataclass

from govbid.config import get_settings
from govbid.db import Database, get_db
from govbid.db.scope import tenant_scope
from govbid.orchestrator import driver, queue
from govbid.orchestrator.engine import BidOrchestrator, Outcome, StageOutcome
from govbid.orchestrator.hitl import HITLManager
from govbid.repo import escalations
from govbid.repo.bids import as_uuid
from govbid.safety import controls
from govbid.tenancy import fanout

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------------------- is it alive?
#
# A worker that cannot reach the database does not crash: it logs and tries again (that is deliberate, the database
# may come back). From outside, that looks exactly like a healthy idle worker, so a container platform would never
# replace it. The worker therefore leaves a heartbeat: a file touched only after something that needed the
# database worked (a whole tick, or the lease heartbeat of a long job). ``python -m govbid.orchestrator.worker
# --health`` is the container health check; it fails when the file is missing or stale.


def _heartbeat_path() -> str:
    return get_settings().WORKER_HEARTBEAT_FILE


def beat() -> None:
    """Record that the database was reachable just now. Never raises: a heartbeat must not stop the work."""
    path = _heartbeat_path()
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a", encoding="utf-8"):
            pass
        os.utime(path)
    except OSError:
        logger.warning("could not write the worker heartbeat file %s", path)


def heartbeat_age_seconds(now: float | None = None) -> float | None:
    """Seconds since the last heartbeat, or None if there has never been one."""
    try:
        return (now if now is not None else time.time()) - os.stat(_heartbeat_path()).st_mtime
    except OSError:
        return None


def is_healthy(now: float | None = None) -> bool:
    """Healthy = the database was reachable recently. 'Recently' is several poll intervals, never under a minute."""
    age = heartbeat_age_seconds(now)
    limit = max(60.0, 10 * get_settings().WORKER_POLL_SECONDS)
    return age is not None and age <= limit


@dataclass(frozen=True)
class JobReport:
    job_id: str
    rfp_id: str
    outcome: str
    detail: str = ""


class JobLease:
    """The engine's proof of ownership: re-checked in the database before each step."""

    def __init__(self, job: queue.Job, db: Database | None = None) -> None:
        self._job = job
        self._db = db

    async def assert_held(self) -> None:
        """Called before every agent and before a gate or stage change is made."""
        if not await queue.holds_lease(self._job, db=self._db):
            raise queue.LeaseLost(f"job {self._job.id} is no longer held by {self._job.worker_id}")
        if self._job.needs_autodrive:
            on = await (self._db or get_db()).fetch_val(
                "SELECT autodrive FROM bid_state WHERE rfp_id = %s", (as_uuid(self._job.rfp_id),)
            )
            if not on:
                raise queue.StopRequested("autodrive was switched off for this bid")


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


class Worker:
    def __init__(
        self,
        orchestrator: BidOrchestrator | None = None,
        *,
        worker_id: str | None = None,
        db: Database | None = None,
    ) -> None:
        self.orchestrator = orchestrator or BidOrchestrator()
        self.worker_id = worker_id or default_worker_id()
        self._db = db
        self._last_tracking_sweep: float | None = None

    @property
    def db(self) -> Database:
        return self._db or get_db()

    # ------------------------------------------------------------------------- one tick

    async def reconcile(self) -> None:
        """Steps 1-3 of a tick, once for every active tenant, each under its own scope. Each is idempotent
        and safe to run from any number of workers."""
        await fanout.for_each_tenant(
            self._reconcile_tenant, actor=f"worker:{self.worker_id}", db=self.db
        )
        await queue.reap_expired(db=self.db)

    async def _reconcile_tenant(self) -> None:
        await HITLManager(self.db).apply_all_approved()
        try:
            await controls.assert_running(db=self.db)
        except controls.ControlsError:
            return  # halted: do not queue new work
        # Submissions (Phase 7): a send that was recorded but never finished is UNKNOWN, never retried;
        # an approved "submission" nobody has acted on gets its job.
        from govbid.submission import service as submission

        await submission.recover_stuck(db=self.db)
        await submission.enqueue_released(db=self.db)
        await driver.sweep(db=self.db)

    async def track(self, *, force: bool = False) -> None:
        """Phase 8: deadlines, notifications, deliveries, outcomes, once for every tenant. Throttled (it
        asks the database a dozen questions) and independent of the kill switch: the inbox keeps filling
        while the system is halted; ``deliver`` itself refuses to send anything outside while it is.

        Also each tenant's matching of new tenders, its reaction to tender changes and the settling of its
        human queue (all level-triggered)."""
        s = get_settings()
        now = time.monotonic()
        if (
            not force
            and self._last_tracking_sweep is not None
            and now - self._last_tracking_sweep < s.TRACKING_SWEEP_SECONDS
        ):
            return
        self._last_tracking_sweep = now
        from govbid.documents.prepare import settle_pending
        from govbid.ingestion import reactions
        from govbid.tracking import sweep

        async def one() -> list[str]:
            await reactions.match_tenders(db=self.db)
            await reactions.react(db=self.db)
            await settle_pending(db=self.db)
            return (await sweep.run(db=self.db)).errors

        for tid, errors in (
            await fanout.for_each_tenant(one, actor=f"worker:{self.worker_id}", db=self.db)
        ).items():
            if isinstance(errors, BaseException):
                logger.warning("tracking sweep for tenant %s failed: %s", tid, errors)
            elif errors:
                logger.warning(
                    "tracking sweep for tenant %s had errors: %s", tid, "; ".join(errors)
                )

    async def tick(self) -> JobReport | None:
        await self.reconcile()
        try:
            await self.track()
        except Exception:  # noqa: BLE001 - watching must never stop the work
            logger.exception("tracking sweep failed; continuing")
        job = await queue.claim_next(self.worker_id, db=self.db)
        if job is None:
            return None
        return await self.execute(job)

    # ----------------------------------------------------------------------- one job

    async def execute(self, job: queue.Job) -> JobReport:
        """Run one claimed job, inside the scope of the tenant it belongs to and nowhere else."""
        with tenant_scope(job.tenant_id, actor=f"worker:{self.worker_id}"):
            return await self._execute(job)

    async def _execute(self, job: queue.Job) -> JobReport:
        heartbeat = asyncio.create_task(self._keep_lease(job), name=f"heartbeat-{job.id}")
        lease = JobLease(job, self.db)
        try:
            if job.kind == queue.INTEL:
                # Advisory and read-only: an open item on the bid does not stop a person reading about
                # the market, and it never moves the bid.
                await lease.assert_held()
                return await self._intel(job)
            if await escalations.has_open(job.rfp_id, db=self.db):
                await queue.complete(job, outcome="blocked_by_escalation", db=self.db)
                return JobReport(job.id, job.rfp_id, "blocked_by_escalation")
            await lease.assert_held()  # a stopped bid does not even start
            if job.kind == queue.SUBMIT:
                return await self._release(job, lease)
            outcome = await self.orchestrator.run_stage(job.rfp_id, lease=lease)
            return await self._settle(job, outcome)
        except queue.StopRequested as exc:
            await queue.complete(job, outcome="stopped", result={"why": str(exc)}, db=self.db)
            return JobReport(job.id, job.rfp_id, "stopped", str(exc))
        except queue.LeaseLost as exc:
            logger.warning("abandoning job %s: %s", job.id, exc)
            return JobReport(job.id, job.rfp_id, "lease_lost", str(exc))
        except asyncio.CancelledError:
            # Graceful shutdown: hand the job back without costing it an attempt.
            with contextlib.suppress(Exception):
                await asyncio.shield(
                    queue.defer(job, reason="worker shutting down", delay_seconds=0, db=self.db)
                )
            raise
        except Exception as exc:
            logger.exception("job %s crashed the engine", job.id)
            return await self._retry_or_fail(job, f"{type(exc).__name__}: {exc}")
        finally:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await heartbeat

    async def _intel(self, job: queue.Job) -> JobReport:
        """An ``intel`` job: run the advisory agent once and keep its package if it is valid."""
        from govbid.tracking import intel

        run = await intel.run(
            job.rfp_id,
            requested_by=job.requested_by or "system:intel",
            db=self.db,
            still_mine=lambda: queue.holds_lease(job, db=self.db),
        )
        if run.outcome == "lease_lost":
            return JobReport(job.id, job.rfp_id, "lease_lost", run.detail)
        s = get_settings()
        if run.outcome == "halted":
            ok = await queue.defer(
                job,
                reason=f"halted: {run.detail}",
                delay_seconds=s.JOB_HALT_RECHECK_SECONDS,
                db=self.db,
            )
            return JobReport(job.id, job.rfp_id, "halted" if ok else "lease_lost", run.detail)
        if run.outcome == "failed":
            if job.attempts < job.max_attempts:
                delay = queue.backoff_seconds(job.attempts)
                ok = await queue.retry_later(job, error=run.detail, delay_seconds=delay, db=self.db)
                return JobReport(
                    job.id, job.rfp_id, "retry_scheduled" if ok else "lease_lost", run.detail
                )
            # Out of attempts. Finished, and said so: no escalation, because this is advice, not work
            # the bid is waiting on. The reason is on the job for a person to read.
        summary = {"outcome": run.outcome, "detail": run.detail}
        if not await queue.complete(job, outcome=run.outcome, result=summary, db=self.db):
            return JobReport(job.id, job.rfp_id, "lease_lost")
        return JobReport(job.id, job.rfp_id, run.outcome, run.detail)

    async def _release(self, job: queue.Job, lease: JobLease) -> JobReport:
        """A ``submit`` job: act on the bid's approved submission. Never retried after a send began."""
        from govbid.submission import service as submission

        released = await submission.release(job.rfp_id, lease=lease, db=self.db)
        s = get_settings()
        if released.outcome == "halted":
            ok = await queue.defer(
                job,
                reason=f"halted: {released.detail}",
                delay_seconds=s.JOB_HALT_RECHECK_SECONDS,
                db=self.db,
            )
            return JobReport(job.id, job.rfp_id, "halted" if ok else "lease_lost", released.detail)
        summary = {"outcome": released.outcome, "detail": released.detail}
        if not await queue.complete(job, outcome=released.outcome, result=summary, db=self.db):
            return JobReport(job.id, job.rfp_id, "lease_lost")
        return JobReport(job.id, job.rfp_id, released.outcome, released.detail)

    async def _settle(self, job: queue.Job, so: StageOutcome) -> JobReport:
        s = get_settings()
        o = so.outcome
        summary = {
            "outcome": o.value,
            "stage": so.stage.value if so.stage else None,
            "next_stage": so.next_stage.value if so.next_stage else None,
            "summary": so.result.summary,
            "reused_steps": so.reused_steps,
        }

        if o in (
            Outcome.ADVANCED,
            Outcome.AWAITING_APPROVAL,
            Outcome.IDLE,
            Outcome.STALE,
            Outcome.BLOCKED,
        ):
            if not await queue.complete(job, outcome=o.value, result=summary, db=self.db):
                return JobReport(job.id, job.rfp_id, "lease_lost")
            if o in (Outcome.ADVANCED, Outcome.STALE):
                # Level-triggered fallback: if this crashes, the next sweep queues it anyway.
                await driver.continue_driving(job.rfp_id, requested_by="system:driver", db=self.db)
            return JobReport(job.id, job.rfp_id, o.value, so.result.summary)

        if o is Outcome.HALTED:
            ok = await queue.defer(
                job,
                reason=f"halted: {so.reason}",
                delay_seconds=s.JOB_HALT_RECHECK_SECONDS,
                db=self.db,
            )
            return JobReport(job.id, job.rfp_id, "halted" if ok else "lease_lost", so.reason)

        if o is Outcome.RETRY:
            return await self._retry_or_fail(job, so.reason or "stage run failed")

        # Outcome.FAILED: no retry can fix it
        ok = await queue.fail(
            job,
            error=so.reason or "stage run failed",
            escalation_kind=escalations.STAGE_FAILED,
            db=self.db,
        )
        return JobReport(job.id, job.rfp_id, "failed" if ok else "lease_lost", so.reason)

    async def _retry_or_fail(self, job: queue.Job, error: str) -> JobReport:
        if job.attempts >= job.max_attempts and job.kind == queue.INTEL:
            # Advice that would not run is not work a submitted bid is waiting on: finish the job, say it
            # failed, and do not put the bid in the human queue.
            ok = await queue.complete(
                job,
                outcome="failed",
                result={
                    "outcome": "failed",
                    "detail": f"gave up after {job.attempts} attempts: {error}",
                },
                db=self.db,
            )
            return JobReport(job.id, job.rfp_id, "failed" if ok else "lease_lost", error)
        if job.attempts >= job.max_attempts:
            ok = await queue.fail(
                job,
                error=f"gave up after {job.attempts} attempts: {error}",
                escalation_kind=escalations.STAGE_FAILED,
                db=self.db,
            )
            return JobReport(job.id, job.rfp_id, "failed" if ok else "lease_lost", error)
        delay = queue.backoff_seconds(job.attempts)
        ok = await queue.retry_later(job, error=error, delay_seconds=delay, db=self.db)
        return JobReport(job.id, job.rfp_id, "retry_scheduled" if ok else "lease_lost", error)

    async def _keep_lease(self, job: queue.Job) -> None:
        interval = max(get_settings().JOB_LEASE_SECONDS / 3, 1)
        while True:
            await asyncio.sleep(interval)
            try:
                if not await queue.heartbeat(job, db=self.db):
                    logger.warning("job %s: heartbeat refused, the lease is gone", job.id)
                    return
                beat()  # a long job is not a dead worker: the database answered
            except Exception:
                logger.exception("job %s: heartbeat failed; will try again", job.id)

    # ------------------------------------------------------------------------ the loop

    async def run_forever(self, stop: asyncio.Event) -> None:
        poll = get_settings().WORKER_POLL_SECONDS
        logger.info("worker %s started", self.worker_id)
        while not stop.is_set():
            report: JobReport | None = None
            try:
                report = await self.tick()
                beat()  # only after a whole tick worked: a tick that needed the database and could not has raised
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("worker tick failed; continuing")
            if report is None:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=poll)
        logger.info("worker %s stopped", self.worker_id)


# ------------------------------------------------------------------------------- the process


async def _amain() -> None:
    from govbid.db import close_db, open_db
    from govbid.main import configure_logging

    configure_logging()
    settings = get_settings()
    await open_db(
        settings.require_database_url(),
        min_size=settings.DATABASE_POOL_MIN,
        max_size=settings.DATABASE_POOL_MAX,
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):  # Windows
            loop.add_signal_handler(sig, stop.set)
    try:
        await Worker().run_forever(stop)
    finally:
        await close_db()


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - process entry point
    import sys

    args = sys.argv[1:] if argv is None else argv
    if args == [
        "--health"
    ]:  # the container health check: exit 0 only if the database answered recently
        return 0 if is_healthy() else 1
    if args:
        print("usage: python -m govbid.orchestrator.worker [--health]")
        return 2
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_amain())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
