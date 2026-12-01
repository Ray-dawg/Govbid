"""Approval queue. One pending approval per (bid, gate), bound to an exact artifact version.

* ``request`` creates (or refreshes) the single pending approval for a gate and stamps the hash
  of the artifact it covers.
* ``decide`` records a human decision. Approving requires the artifact hash the human saw, and
  the live artifact must still match it; rejecting requires written feedback.
* Deciding twice is a ``Conflict``, never a no-op. A decided approval is immutable (trigger).
"""

from __future__ import annotations

from typing import Any

from govbid.db import Database, Jsonb, get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import artifacts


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
    """Create the pending approval for this gate, or refresh the existing pending one.

    Returns ``(approval_id, created)``. The partial unique index ``uq_approval_pending_per_gate``
    guarantees there is never more than one pending approval per bid and gate.
    """
    db = db or get_db()
    rid = as_uuid(rfp_id)
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            INSERT INTO approval_queue
                (rfp_id, checkpoint_type, requested_by, context, stage_from, stage_to)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (tenant_id, rfp_id, checkpoint_type) WHERE status = 'pending'
            DO UPDATE SET context = EXCLUDED.context, requested_by = EXCLUDED.requested_by
            RETURNING id, (xmax = 0) AS created, context::text AS context_text
            """,
            (rid, checkpoint_type, requested_by, Jsonb(context or {}), stage_from, stage_to),
        )
        row = await cur.fetchone()
        snapshot = await artifacts.live_snapshot(rid, checkpoint_type, db=conn)
        digest = artifacts.artifact_hash(checkpoint_type, row["context_text"], snapshot)
        await conn.execute(
            "UPDATE approval_queue SET artifact_hash = %s WHERE id = %s AND status = 'pending'",
            (digest, row["id"]),
        )
    return str(row["id"]), bool(row["created"])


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
    artifact_hash: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Approve or reject a pending approval.

    * ``approved`` needs ``artifact_hash`` equal to the approval's hash AND the live artifact must
      still match it (otherwise ``Conflict``: the human is approving something that changed).
    * ``rejected`` needs non-empty ``notes``: the feedback that goes back with the bid.
    * ``decided_by`` is mandatory: there are no anonymous decisions.
    """
    if status not in ("approved", "rejected"):
        raise ValueError("status must be 'approved' or 'rejected'")
    if not decided_by:
        raise ValueError("decided_by is required: approvals are never anonymous")
    if status == "rejected" and not (notes and notes.strip()):
        raise ValueError("feedback (notes) is required to reject")

    db = db or get_db()
    aid = as_uuid(approval_id)
    current = await get(aid, db=db)
    if current["status"] != "pending":
        raise Conflict(f"approval {approval_id} is not pending")

    if status == "approved":
        if not artifact_hash:
            raise ValueError("artifact_hash is required to approve")
        if current["artifact_hash"] is None or artifact_hash != current["artifact_hash"]:
            raise Conflict(
                "the artifact you approved is not the one this approval covers; reload and review it"
            )
        live = await artifacts.current_hash_for_row(current, db=db)
        if live != current["artifact_hash"]:
            raise Conflict(
                "the artifact changed after this approval was requested; "
                "reject it (with feedback) to restart the stage"
            )

    row = await db.fetch_one(
        """
        UPDATE approval_queue
           SET status = %s, decided_by = %s, decided_at = now(), reviewer_notes = %s,
               decided_artifact_hash = %s
         WHERE id = %s AND status = 'pending'
        RETURNING *
        """,
        (status, decided_by, notes, artifact_hash if status == "approved" else None, aid),
    )
    if row is None:
        raise Conflict(f"approval {approval_id} is not pending")
    return row
