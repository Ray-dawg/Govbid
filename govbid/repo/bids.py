"""Bids = an ``rfps`` row plus its ``bid_state`` row. Always created together, atomically."""

from __future__ import annotations

import uuid
from typing import Any

from govbid.db import Database, get_db
from govbid.models.enums import PipelineStage
from govbid.repo.errors import Conflict, NotFound

_BID_COLUMNS = """
    r.id, r.title, r.solicitation_number, r.department, r.description, r.naics_code,
    r.estimated_value, r.closing_date, r.published_date, r.source, r.source_url,
    r.status AS rfp_status, r.created_at,
    b.current_stage AS stage, b.priority, b.qualification_score AS score,
    b.go_no_go, b.assigned_to, b.stage_entered_at, b.autodrive,
    COALESCE(b.scope_decision, r.scope_status) AS scope_status, r.notice_type
"""
_FROM = "FROM rfps r JOIN bid_state b ON b.rfp_id = r.id"


def as_uuid(value: Any) -> uuid.UUID:
    """Parse an id; raise ``NotFound`` for anything that is not a UUID (never a 500)."""
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise NotFound(f"invalid id: {value!r}") from None


def as_uuid_or_none(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return as_uuid(value)
    except NotFound:
        return None


async def create_bid(
    *,
    title: str,
    solicitation_number: str | None = None,
    department: str | None = None,
    description: str | None = None,
    naics_code: str | None = None,
    estimated_value: float | None = None,
    closing_date: Any = None,
    source: str = "manual",
    source_url: str | None = None,
    raw_text: str | None = None,
    priority: str = "MEDIUM",
    db: Database | None = None,
) -> dict[str, Any]:
    """Insert an rfp and its bid_state (stage 'discovered') in one transaction."""
    db = db or get_db()
    async with db.transaction() as conn:
        cur = await conn.execute(
            """
            INSERT INTO rfps (title, solicitation_number, department, description, naics_code,
                              estimated_value, closing_date, source, source_url, raw_text)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                title,
                solicitation_number,
                department,
                description,
                naics_code,
                estimated_value,
                closing_date,
                source,
                source_url,
                raw_text,
            ),
        )
        rfp_id = (await cur.fetchone())["id"]
        await conn.execute(
            "INSERT INTO bid_state (rfp_id, current_stage, priority) VALUES (%s, 'discovered', %s)",
            (rfp_id, priority),
        )
    return await get_bid_summary(rfp_id, db=db)


async def get_bid_summary(rfp_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    db = db or get_db()
    row = await db.fetch_one(f"SELECT {_BID_COLUMNS} {_FROM} WHERE r.id = %s", (as_uuid(rfp_id),))
    if row is None:
        raise NotFound(f"bid {rfp_id} not found")
    return row


async def list_bids(
    *,
    stage: str | None = None,
    department: str | None = None,
    priority: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    db = db or get_db()
    clauses: list[str] = []
    params: list[Any] = []
    if stage:
        clauses.append("b.current_stage = %s")
        params.append(stage)
    if department:
        clauses.append("r.department = %s")
        params.append(department)
    if priority:
        clauses.append("b.priority = %s")
        params.append(priority)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params += [limit, offset]
    return await db.fetch_all(
        f"SELECT {_BID_COLUMNS} {_FROM} {where} "
        "ORDER BY r.created_at DESC, r.id LIMIT %s OFFSET %s",
        params,
    )


async def get_bid_detail(rfp_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    db = db or get_db()
    bid = await get_bid_summary(rfp_id, db=db)
    rid = bid["id"]
    requirements = await db.fetch_all(
        "SELECT * FROM requirements WHERE rfp_id = %s ORDER BY section_number, created_at",
        (rid,),
    )
    sections = await db.fetch_all(
        "SELECT * FROM proposal_sections WHERE rfp_id = %s ORDER BY section_number, created_at",
        (rid,),
    )
    return {"bid": bid, "requirements": requirements, "sections": sections}


async def get_stage(rfp_id: Any, *, db: Database | None = None) -> PipelineStage | None:
    db = db or get_db()
    value = await db.fetch_val(
        "SELECT current_stage FROM bid_state WHERE rfp_id = %s", (as_uuid(rfp_id),)
    )
    return PipelineStage(value) if value else None


async def move_stage(
    rfp_id: Any,
    *,
    expected_from: PipelineStage,
    to: PipelineStage,
    db: Database | None = None,
) -> bool:
    """Compare-and-set the stage.

    Returns False (and changes nothing) if the bid is not currently in ``expected_from``:
    a stage can never be skipped or moved from a stale view.
    """
    db = db or get_db()
    n = await db.execute(
        """
        UPDATE bid_state SET current_stage = %s, stage_entered_at = now()
        WHERE rfp_id = %s AND current_stage = %s
        """,
        (to.value, as_uuid(rfp_id), expected_from.value),
    )
    return n == 1


async def get_stage_state(rfp_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    """``{stage, stage_seq, autodrive}`` for a bid (one consistent read). Raises ``NotFound``."""
    db = db or get_db()
    row = await db.fetch_one(
        "SELECT current_stage, stage_seq, autodrive FROM bid_state WHERE rfp_id = %s",
        (as_uuid(rfp_id),),
    )
    if row is None:
        raise NotFound(f"bid {rfp_id} not found")
    return {
        "stage": PipelineStage(row["current_stage"]),
        "stage_seq": row["stage_seq"],
        "autodrive": row["autodrive"],
    }


async def open_for_bidding(rfp_id: Any, *, db: Database | None = None) -> str | None:
    """``None`` when the tender behind this bid can still be bid on, else the reason it cannot.

    A cancelled or closed tender, or one whose closing time has passed, is never worked on by the
    system, whatever else is true of the bid.
    """
    row = await (db or get_db()).fetch_one(
        "SELECT status, closing_date, closing_date <= now() AS past FROM rfps WHERE id = %s",
        (as_uuid(rfp_id),),
    )
    if row is None:
        raise NotFound(f"bid {rfp_id} not found")
    if row["status"] != "active":
        return f"the tender is {row['status']}"
    if row["past"]:
        return "the tender's closing time has passed"
    return None


async def autonomy_blocker(rfp_id: Any, *, db: Database | None = None) -> str | None:
    """``None`` when this bid may be driven unattended, else why not.

    Only a tender whose CURRENT classification is DIRECT, with every document read, no blocker, and
    decided on the tender's present version, is the system's to work on without a person.
    """
    row = await (db or get_db()).fetch_one(
        """
        SELECT r.content_hash AS current_hash, c.id AS cid, c.label, c.autonomous_eligible,
               c.content_hash AS decided_hash, c.blockers
          FROM rfps r
          LEFT JOIN current_classifications c ON c.rfp_id = r.id
         WHERE r.id = %s
        """,
        (as_uuid(rfp_id),),
    )
    if row is None:
        raise NotFound(f"bid {rfp_id} not found")
    if row["cid"] is None:
        return "the tender has not been prepared and classified yet"
    if row["decided_hash"] != row["current_hash"]:
        return "the tender changed since it was classified; it must be prepared again"
    if not row["autonomous_eligible"]:
        why = "; ".join(row["blockers"]) or f"its submission method is {row['label']}"
        return f"not open to the autonomous path: {why}"
    return None


async def record_recommendation(
    rfp_id: Any, go: bool, score: float, *, db: Database | None = None
) -> None:
    """Keep the qualification agent's recommendation on the bid (a person still decides)."""
    n = await (db or get_db()).execute(
        "UPDATE bid_state SET go_no_go = %s, qualification_score = %s WHERE rfp_id = %s",
        (go, score, as_uuid(rfp_id)),
    )
    if n != 1:
        raise NotFound(f"bid {rfp_id} not found")


async def set_autodrive(rfp_id: Any, enabled: bool, *, db: Database | None = None) -> None:
    """The operator's opt-in/out for unattended stage driving. Raises ``NotFound``, and
    ``Conflict`` when turning it on for a bid that is not eligible for the autonomous path."""
    if enabled:
        blocker = await autonomy_blocker(rfp_id, db=db)
        if blocker is not None:
            raise Conflict(blocker)
    n = await (db or get_db()).execute(
        "UPDATE bid_state SET autodrive = %s WHERE rfp_id = %s", (enabled, as_uuid(rfp_id))
    )
    if n != 1:
        raise NotFound(f"bid {rfp_id} not found")
