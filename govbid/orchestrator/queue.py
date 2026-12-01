"""Durable job queue on PostgreSQL.

Guarantees (each has a test):
  * Enqueueing is idempotent: at most one ACTIVE (queued or running) job per (bid, kind).
  * Claiming is safe across workers: ``FOR UPDATE SKIP LOCKED`` hands a job to exactly one.
  * A running job is held under a LEASE. A worker that stops heartbeating (crash, kill -9, lost
    network) loses it when the lease expires and the job is queued again. A crash counts as an
    attempt, so a job that kills its worker cannot loop forever: after ``max_attempts`` the job
    fails and the bid is escalated to a human.
  * Every completion is FENCED by the lease holder (``locked_by``): a worker that lost its lease
    cannot mark the job finished, retry it, or fail it. Its writes simply do not apply.
  * Lifecycle changes are audited, in the same transaction as the change.

Every job belongs to ONE tenant and is only ever touched inside that tenant's scope. A worker finds which
tenants have runnable work (a narrow, platform-only database function that returns tenant ids and nothing
else) and then claims, runs and finishes each job under that tenant's own scope, so it can never read or
write another tenant's rows while doing so. A suspended tenant's jobs are not offered at all.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection

from govbid.config import get_settings
from govbid.db import Database, Jsonb, get_db
from govbid.db.scope import tenant_scope
from govbid.repo import escalations
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit

logger = logging.getLogger(__name__)

ADVANCE = "advance"
SUBMIT = "submit"  # act on an approved "submission" approval (Phase 7)
INTEL = "intel"  # run the advisory AwardIntelAgent for a submitted bid (Phase 8)
JOB_KINDS = (ADVANCE, SUBMIT, INTEL)

Queryable = Database | AsyncConnection


class LeaseLost(Exception):
    """This worker no longer holds the job (its lease expired and another worker may have it).

    Raised OUT of the engine, never swallowed: the worker abandons the job without touching it.
    """


class StopRequested(Exception):
    """The operator switched ``autodrive`` off for this bid while a system-queued job was waiting
    or running. The job stops at the next checkpoint (before any agent, before any gate)."""


@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    rfp_id: str
    attempts: int
    max_attempts: int
    worker_id: str
    requested_by: str = ""
    tenant_id: str = ""

    @property
    def needs_autodrive(self) -> bool:
        """Jobs the SYSTEM queued (driver, sweep, approval hook) only run while ``autodrive`` is
        on. A job a human asked for (``advance``) is one explicit run and does not need it. A ``submit``
        job acts on an approval a person (or the owner's policy, re-checked) already gave: the approval
        is its authority, not ``autodrive``."""
        return self.kind == ADVANCE and self.requested_by.startswith("system:")

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Job:
        return cls(
            id=str(row["id"]),
            kind=row["kind"],
            rfp_id=str(row["rfp_id"]),
            attempts=row["attempts"],
            max_attempts=row["max_attempts"],
            worker_id=row["locked_by"],
            requested_by=row["requested_by"],
            tenant_id=str(row["tenant_id"]),
        )


# ------------------------------------------------------------------------------------ enqueue


async def enqueue(
    rfp_id: Any,
    kind: str = ADVANCE,
    *,
    requested_by: str,
    delay_seconds: float = 0,
    max_attempts: int | None = None,
    db: Queryable | None = None,
) -> tuple[str, bool]:
    """Queue a job unless one is already active for this bid and kind.

    Returns ``(job_id, created)``. Pass an open connection as ``db`` to enqueue atomically with
    the caller's own change (an approval being applied, for example). Otherwise the job and its
    audit event are written in one transaction of their own.
    """
    if kind not in JOB_KINDS:
        raise ValueError(f"unknown job kind {kind!r}")
    q: Queryable = db or get_db()
    if isinstance(q, AsyncConnection):
        return await _enqueue(q, rfp_id, kind, requested_by, delay_seconds, max_attempts)
    async with q.transaction() as conn:
        return await _enqueue(conn, rfp_id, kind, requested_by, delay_seconds, max_attempts)


async def _enqueue(
    conn: AsyncConnection,
    rfp_id: Any,
    kind: str,
    requested_by: str,
    delay_seconds: float,
    max_attempts: int | None,
) -> tuple[str, bool]:
    rid = as_uuid(rfp_id)
    attempts_allowed = max_attempts or get_settings().JOB_MAX_ATTEMPTS
    cur = await conn.execute(
        """
        INSERT INTO jobs (kind, rfp_id, requested_by, max_attempts, run_after)
        VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s))
        ON CONFLICT (tenant_id, rfp_id, kind) WHERE status IN ('queued', 'running') DO NOTHING
        RETURNING id
        """,
        (kind, rid, requested_by, attempts_allowed, delay_seconds),
    )
    row = await cur.fetchone()
    if row is not None:
        await audit.record(
            "job",
            requested_by,
            rfp_id=rid,
            subject=str(row["id"]),
            detail={"event": "enqueued", "kind": kind},
            conn=conn,
        )
        return str(row["id"]), True
    # ON CONFLICT DO NOTHING waited for the conflicting transaction, so the active job is visible.
    cur = await conn.execute(
        "SELECT id FROM jobs WHERE rfp_id = %s AND kind = %s AND status IN ('queued', 'running')",
        (rid, kind),
    )
    existing = await cur.fetchone()
    if existing is None:  # it finished in the instant between the two statements
        raise RuntimeError(f"could not enqueue {kind} for {rfp_id}: the active job just finished")
    return str(existing["id"]), False


# ------------------------------------------------------------------------------------- claim


async def claim_next(
    worker_id: str, *, lease_seconds: int | None = None, db: Database | None = None
) -> Job | None:
    """Take the oldest runnable job of any tenant under a lease. Counts the attempt.

    The returned job carries its tenant: the caller runs it inside ``tenant_scope(job.tenant_id)``."""
    from govbid.tenancy import fanout

    db = db or get_db()
    for tid in await fanout.tenants_with_runnable_jobs(db=db):
        with tenant_scope(tid, actor=f"worker:{worker_id}"):
            job = await _claim_in_scope(worker_id, lease_seconds, db)
        if job is not None:
            return job
    return None


async def _claim_in_scope(worker_id: str, lease_seconds: int | None, db: Database) -> Job | None:
    lease = lease_seconds or get_settings().JOB_LEASE_SECONDS
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            SELECT id FROM jobs
             WHERE status = 'queued' AND run_after <= now()
             ORDER BY run_after, created_at
             LIMIT 1
             FOR UPDATE SKIP LOCKED
            """
        )
        picked = await cur.fetchone()
        if picked is None:
            return None
        cur = await conn.execute(
            """
            UPDATE jobs SET status = 'running', locked_by = %s, attempts = attempts + 1,
                   lease_expires_at = now() + make_interval(secs => %s),
                   started_at = now(), updated_at = now()
             WHERE id = %s
            RETURNING *
            """,
            (worker_id, lease, picked["id"]),
        )
        row = await cur.fetchone()
        await audit.record(
            "job",
            f"worker:{worker_id}",
            rfp_id=row["rfp_id"],
            subject=str(row["id"]),
            detail={"event": "claimed", "attempt": row["attempts"], "of": row["max_attempts"]},
            conn=conn,
        )
    return Job.from_row(row)


async def heartbeat(
    job: Job, *, lease_seconds: int | None = None, db: Database | None = None
) -> bool:
    """Extend the lease. ``False`` means the lease is gone (another worker owns the job now)."""
    lease = lease_seconds or get_settings().JOB_LEASE_SECONDS
    n = await (db or get_db()).execute(
        """
        UPDATE jobs SET lease_expires_at = now() + make_interval(secs => %s), updated_at = now()
         WHERE id = %s AND locked_by = %s AND status = 'running' AND lease_expires_at > now()
        """,
        (lease, as_uuid(job.id), job.worker_id),
    )
    return n == 1


async def holds_lease(job: Job, *, db: Database | None = None) -> bool:
    return bool(
        await (db or get_db()).fetch_val(
            "SELECT EXISTS (SELECT 1 FROM jobs WHERE id = %s AND locked_by = %s "
            "AND status = 'running' AND lease_expires_at > now())",
            (as_uuid(job.id), job.worker_id),
        )
    )


# --------------------------------------------------------------------------------- finishing


async def _finish(
    job: Job,
    *,
    set_sql: str,
    params: tuple[Any, ...],
    event: str,
    detail: dict[str, Any],
    escalate: tuple[str, str] | None = None,
    db: Database | None = None,
) -> bool:
    """Apply a lease-fenced update and audit it atomically. ``False``: the lease was lost."""
    db = db or get_db()
    async with db.transaction() as conn:
        cur = await conn.execute(
            f"UPDATE jobs SET {set_sql}, updated_at = now() "  # noqa: S608 - fixed text from callers below
            "WHERE id = %s AND locked_by = %s AND status = 'running' RETURNING rfp_id",
            (*params, as_uuid(job.id), job.worker_id),
        )
        row = await cur.fetchone()
        if row is None:
            return False
        await audit.record(
            "job",
            f"worker:{job.worker_id}",
            rfp_id=row["rfp_id"],
            subject=job.id,
            detail={"event": event, "attempt": job.attempts, **detail},
            conn=conn,
        )
        if escalate is not None:
            await escalations.raise_escalation(
                conn,
                rfp_id=row["rfp_id"],
                kind=escalate[0],
                reason=escalate[1],
                raised_by=f"worker:{job.worker_id}",
                detail={"job_id": job.id, **detail},
            )
    return True


async def complete(
    job: Job, *, outcome: str, result: dict[str, Any] | None = None, db: Database | None = None
) -> bool:
    return await _finish(
        job,
        set_sql=(
            "status = 'succeeded', outcome = %s, result = %s, finished_at = now(), "
            "locked_by = NULL, lease_expires_at = NULL"
        ),
        params=(outcome, Jsonb(audit.clip(result or {}))),
        event="succeeded",
        detail={"outcome": outcome},
        db=db,
    )


async def retry_later(
    job: Job, *, error: str, delay_seconds: float, db: Database | None = None
) -> bool:
    """Give the job back for another attempt after ``delay_seconds`` (the attempt stays counted)."""
    return await _finish(
        job,
        set_sql=(
            "status = 'queued', last_error = %s, locked_by = NULL, lease_expires_at = NULL, "
            "run_after = now() + make_interval(secs => %s)"
        ),
        params=(error[:2000], delay_seconds),
        event="retry_scheduled",
        detail={"error": error, "delay_seconds": delay_seconds},
        db=db,
    )


async def defer(job: Job, *, reason: str, delay_seconds: float, db: Database | None = None) -> bool:
    """Put the job back WITHOUT consuming an attempt (the system, not the job, is what's blocked:
    the kill switch is on, a budget is spent, a worker is shutting down)."""
    return await _finish(
        job,
        set_sql=(
            "status = 'queued', last_error = %s, locked_by = NULL, lease_expires_at = NULL, "
            "attempts = greatest(attempts - 1, 0), "
            "run_after = now() + make_interval(secs => %s)"
        ),
        params=(reason[:2000], delay_seconds),
        event="deferred",
        detail={"reason": reason, "delay_seconds": delay_seconds},
        db=db,
    )


async def fail(job: Job, *, error: str, escalation_kind: str, db: Database | None = None) -> bool:
    """Permanently fail the job AND open an escalation, in one transaction (fail closed: a
    failed stage never just disappears)."""
    return await _finish(
        job,
        set_sql=(
            "status = 'failed', outcome = 'failed', last_error = %s, finished_at = now(), "
            "locked_by = NULL, lease_expires_at = NULL"
        ),
        params=(error[:2000],),
        event="failed",
        detail={"error": error},
        escalate=(escalation_kind, error),
        db=db,
    )


def backoff_seconds(attempt: int) -> int:
    s = get_settings()
    return min(s.JOB_RETRY_BASE_SECONDS * 2 ** max(attempt - 1, 0), s.JOB_RETRY_MAX_SECONDS)


# --------------------------------------------------------------------------------- recovery


async def reap_expired(*, db: Database | None = None) -> dict[str, list[str]]:
    """Recover jobs whose worker died, for every tenant (a suspended tenant's too: a lease must not
    stay held for ever). Re-queue them, or fail+escalate once attempts are spent."""
    from govbid.tenancy import fanout

    db = db or get_db()
    requeued: list[str] = []
    failed: list[str] = []

    async def one() -> dict[str, list[str]]:
        return await _reap_in_scope(db)

    for result in (
        await fanout.for_each_tenant(one, actor="system:reaper", active_only=False, db=db)
    ).values():
        if isinstance(result, BaseException):
            continue
        requeued += result["requeued"]
        failed += result["failed"]
    return {"requeued": requeued, "failed": failed}


async def _reap_in_scope(db: Database) -> dict[str, list[str]]:
    requeued: list[str] = []
    failed: list[str] = []
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            SELECT id, rfp_id, attempts, max_attempts, locked_by FROM jobs
             WHERE status = 'running' AND lease_expires_at < now()
             FOR UPDATE SKIP LOCKED
            """
        )
        for row in await cur.fetchall():
            dead_worker = f"worker:{row['locked_by']}"
            if row["attempts"] >= row["max_attempts"]:
                msg = (
                    f"the worker stopped responding on every one of {row['attempts']} attempts "
                    "(lease expired each time)"
                )
                await conn.execute(
                    "UPDATE jobs SET status = 'failed', outcome = 'lease_expired', last_error = %s, "
                    "finished_at = now(), locked_by = NULL, lease_expires_at = NULL, "
                    "updated_at = now() WHERE id = %s",
                    (msg, row["id"]),
                )
                await escalations.raise_escalation(
                    conn,
                    rfp_id=row["rfp_id"],
                    kind=escalations.LEASE_EXPIRED,
                    reason=msg,
                    raised_by="system:reaper",
                    detail={"job_id": str(row["id"])},
                )
                failed.append(str(row["id"]))
                event = "failed"
            else:
                await conn.execute(
                    "UPDATE jobs SET status = 'queued', last_error = %s, locked_by = NULL, "
                    "lease_expires_at = NULL, run_after = now(), updated_at = now() WHERE id = %s",
                    ("lease expired (the worker stopped or crashed)", row["id"]),
                )
                requeued.append(str(row["id"]))
                event = "lease_expired_requeued"
            await audit.record(
                "job",
                "system:reaper",
                rfp_id=row["rfp_id"],
                subject=str(row["id"]),
                detail={"event": event, "lost_worker": dead_worker, "attempts": row["attempts"]},
                conn=conn,
            )
    return {"requeued": requeued, "failed": failed}


# ----------------------------------------------------------------------------------- queries


async def get_job(job_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    row = await (db or get_db()).fetch_one("SELECT * FROM jobs WHERE id = %s", (as_uuid(job_id),))
    if row is None:
        raise NotFound(f"job {job_id} not found")
    return row


async def list_jobs(
    *,
    rfp_id: Any = None,
    status: str | None = None,
    limit: int = 100,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if rfp_id is not None:
        clauses.append("rfp_id = %s")
        params.append(as_uuid(rfp_id))
    if status:
        clauses.append("status = %s")
        params.append(status)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return await (db or get_db()).fetch_all(
        f"SELECT * FROM jobs {where} ORDER BY created_at DESC LIMIT %s",  # noqa: S608 - fixed text
        (*params, limit),
    )


async def cancel_queued(
    job_id: Any, *, cancelled_by: str, db: Database | None = None
) -> dict[str, Any]:
    """Cancel a job that has not started. A running job cannot be cancelled mid-step: stop the
    bid with ``autodrive=false`` or engage the kill switch (both are honoured between steps)."""
    db = db or get_db()
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            UPDATE jobs SET status = 'cancelled', outcome = 'cancelled', finished_at = now(),
                   updated_at = now()
             WHERE id = %s AND status = 'queued'
            RETURNING *
            """,
            (as_uuid(job_id),),
        )
        row = await cur.fetchone()
        if row is None:
            await get_job(job_id, db=db)  # NotFound if absent
            raise Conflict("only a queued job can be cancelled")
        await audit.record(
            "job",
            cancelled_by,
            rfp_id=row["rfp_id"],
            subject=str(row["id"]),
            detail={"event": "cancelled"},
            conn=conn,
        )
    return row
