"""Escalations: the human queue for work the system will not continue on its own.

An open escalation stops all unattended driving of its bid. Raising the same kind of escalation
for the same bid twice is one item (a unique index), so retries and sweeps never pile them up.
Resolving one is a human act, recorded with who and why.
"""

from __future__ import annotations

from typing import Any

from psycopg import AsyncConnection

from govbid.db import Database, Jsonb, get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit

# Kinds raised by the orchestrator. Later phases add their own (classification, missing documents).
STAGE_FAILED = "stage_failed"
NO_TRANSITION = "no_transition"
LEASE_EXPIRED = "job_lease_expired"
# Raised by ingestion when the tender behind an in-flight bid changes or goes away.
TENDER_AMENDED = "tender_amended"
TENDER_CANCELLED = "tender_cancelled"
TENDER_CLOSED = "tender_closed"
TENDER_MISSING = "tender_missing"
# Raised by tender preparation (Phase 4): the system will not bid on these by itself.
THIRD_PARTY_SUBMISSION = (
    "third_party_submission"  # Ariba / Connect / another portal: a human submits
)
CLASSIFICATION_UNKNOWN = "classification_unknown"  # the submission method could not be established
DOCUMENTS_INCOMPLETE = "documents_incomplete"  # a document is missing, blocked, unreadable
FRENCH_ONLY = "french_only"  # a French-only tender: English is the only language drafted
NOT_AUTONOMOUS = "not_autonomous"  # DIRECT but not an ordinary RFP (notice type, scope)
# Raised by the bid / no-bid hard stops (Phase 5).
HARD_STOP = "hard_stop"  # a reason not to bid that more information will not change
NEEDS_INPUT_ITEM = "needs_input"  # a fact a person must supply or a decision they must make
# Raised when a draft or a price cannot be completed from what the company has verified (Phase 6).
DRAFT_NEEDS_INPUT = "draft_needs_input"  # a section cites nothing it may claim, or lacks a fact
PRICING_INPUT = "pricing_input"  # no verified rate card entry to price from
# Raised by assembly and submission (Phase 7).
PACKAGE_INCOMPLETE = "package_incomplete"  # the bid cannot be assembled or checked clean
SUBMISSION_FAILED = "submission_failed"  # an attempt to send failed, definitely nothing was sent
SUBMISSION_UNCERTAIN = "submission_uncertain"  # an attempt may or may not have been delivered
SUBMISSION_TOO_LATE = "submission_too_late"  # the closing time is too close or has passed
PREPARATION_FAILED = "preparation_failed"  # downloading / parsing / classifying itself failed


async def raise_escalation(
    conn: AsyncConnection,
    *,
    rfp_id: Any,
    kind: str,
    reason: str,
    raised_by: str,
    detail: dict[str, Any] | None = None,
) -> str | None:
    """Open an escalation inside the caller's transaction. Returns its id, or ``None`` when an
    open one of this kind already exists for the bid."""
    cur = await conn.execute(
        """
        INSERT INTO escalations (rfp_id, kind, reason, detail, raised_by)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, rfp_id, kind) WHERE resolved_at IS NULL DO NOTHING
        RETURNING id
        """,
        (as_uuid(rfp_id), kind, reason[:2000], Jsonb(detail or {}), raised_by),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    await audit.record(
        "escalation",
        raised_by,
        rfp_id=rfp_id,
        subject=str(row["id"]),
        detail={"kind": kind, "reason": reason, **(detail or {})},
        conn=conn,
    )
    return str(row["id"])


async def has_open(rfp_id: Any, *, db: Database | None = None) -> bool:
    return bool(
        await (db or get_db()).fetch_val(
            "SELECT EXISTS (SELECT 1 FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL)",
            (as_uuid(rfp_id),),
        )
    )


async def list_escalations(
    *, open_only: bool = True, limit: int = 100, db: Database | None = None
) -> list[dict[str, Any]]:
    where = "WHERE e.resolved_at IS NULL" if open_only else ""
    return await (db or get_db()).fetch_all(
        f"SELECT e.*, r.title, r.solicitation_number FROM escalations e "  # noqa: S608 - fixed text
        f"JOIN rfps r ON r.id = e.rfp_id {where} ORDER BY e.created_at DESC LIMIT %s",
        (limit,),
    )


async def get(escalation_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    row = await (db or get_db()).fetch_one(
        "SELECT * FROM escalations WHERE id = %s", (as_uuid(escalation_id),)
    )
    if row is None:
        raise NotFound(f"escalation {escalation_id} not found")
    return row


async def resolve(
    escalation_id: Any, *, resolved_by: str, resolution: str, db: Database | None = None
) -> dict[str, Any]:
    """A human closes an escalation. Returns the row. 409 if it was already resolved."""
    if not resolved_by.strip() or not resolution.strip():
        raise ValueError("resolving an escalation needs who and why")
    db = db or get_db()
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s
             WHERE id = %s AND resolved_at IS NULL
            RETURNING *
            """,
            (resolved_by, resolution.strip()[:2000], as_uuid(escalation_id)),
        )
        row = await cur.fetchone()
        if row is None:
            await get(escalation_id, db=db)  # NotFound if it does not exist
            raise Conflict("escalation is already resolved")
        await audit.record(
            "escalation",
            resolved_by,
            rfp_id=row["rfp_id"],
            subject=str(row["id"]),
            detail={"resolved": True, "kind": row["kind"], "resolution": resolution},
            conn=conn,
        )
    return row
