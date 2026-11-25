"""Approval queue. One pending approval per (bid, gate); every decision is a guarded UPDATE."""

from __future__ import annotations

from typing import Any

from govbid.db import Database, Jsonb, get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound


async def request(
    *,
    rfp_id: Any,
    checkpoint_type: str,
    requested_by: str,
    context: dict[str, Any] | None,
    stage_from: str,
    stage_to: str,
    db: Database | None = None,
) -> tuple[str, bool]:
    """Create a pending approval, or return the existing pending one for the same gate.

    Returns ``(approval_id, created)``. The partial unique index
    ``uq_approval_pending_per_gate`` guarantees there is never more than one.
    """
    db = db or get_db()
    rid = as_uuid(rfp_id)
    row = await db.fetch_one(
        """
        INSERT INTO approval_queue
            (rfp_id, checkpoint_type, requested_by, context, stage_from, stage_to)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (rfp_id, checkpoint_type) WHERE status = 'pending' DO NOTHING
        RETURNING id
        """,
        (rid, checkpoint_type, requested_by, Jsonb(context or {}), stage_from, stage_to),
    )
    if row is not None:
        return str(row["id"]), True
    existing = await db.fetch_one(
        "SELECT id FROM approval_queue "
        "WHERE rfp_id = %s AND checkpoint_type = %s AND status = 'pending'",
        (rid, checkpoint_type),
    )
    if existing is None:  # raced with a decision between the two statements; caller retries
        raise Conflict("approval changed state concurrently; retry")
    return str(existing["id"]), False


async def get(approval_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    db = db or get_db()
    row = await db.fetch_one("SELECT * FROM approval_queue WHERE id = %s", (as_uuid(approval_id),))
    if row is None:
        raise NotFound(f"approval {approval_id} not found")
    return row


async def list_pending(*, db: Database | None = None) -> list[dict[str, Any]]:
    db = db or get_db()
    return await db.fetch_all(
        "SELECT * FROM approval_queue WHERE status = 'pending' ORDER BY created_at"
    )


async def decide(
    approval_id: Any,
    *,
    status: str,
    decided_by: str | None,
    notes: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Approve or reject a pending approval. Deciding twice is a ``Conflict``, never a no-op."""
    if status not in ("approved", "rejected"):
        raise ValueError("status must be 'approved' or 'rejected'")
    db = db or get_db()
    aid = as_uuid(approval_id)
    row = await db.fetch_one(
        """
        UPDATE approval_queue
           SET status = %s, decided_by = %s, decided_at = now(), reviewer_notes = %s
         WHERE id = %s AND status = 'pending'
        RETURNING *
        """,
        (status, decided_by, notes, aid),
    )
    if row is not None:
        return row
    await get(aid, db=db)  # raises NotFound if it does not exist
    raise Conflict(f"approval {approval_id} is not pending")
