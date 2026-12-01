"""What happened to a bid AFTER it was submitted.

Two kinds of entry, kept apart on purpose:

  * **A person's word.** Acknowledged, clarification asked, shortlisted, won, lost, withdrawn, a note.
    Only a person can record these (the database refuses any other source). A win or a loss needs a
    reference or a note saying what they saw: it is evidence, not a click.
  * **Facts the system found.** The CanadaBuys feed says the tender was cancelled; a published award
    notice names this solicitation. They are recorded once, as facts, and raise a notification. The
    system NEVER turns them into "won" or "lost": an award notice naming another vendor, or one that
    is spelled differently from our legal name, is a lead for a person to read.

Outcomes are append-only; the latest terminal one wins and the history stays.
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime
from typing import Any

from govbid.db import Database, Jsonb, get_db
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import audit

logger = logging.getLogger(__name__)

OPERATOR_KINDS = (
    "acknowledged",
    "clarification_requested",
    "shortlisted",
    "won",
    "lost",
    "buyer_cancelled",
    "withdrawn",
    "note",
)
TERMINAL = ("won", "lost", "buyer_cancelled", "withdrawn")

_STATE_OF = {
    "won": "won",
    "lost": "lost",
    "buyer_cancelled": "buyer_cancelled",
    "withdrawn": "withdrawn",
    "shortlisted": "shortlisted",
    "acknowledged": "acknowledged",
}

_COMPANY_SUFFIXES = {
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "ltd",
    "limited",
    "ltee",
    "llc",
    "co",
    "company",
}


def _name_tokens(name: str) -> tuple[str, ...]:
    flat = re.sub(r"[‘’'`]", "", name.casefold())
    tokens = re.sub(r"[^a-z0-9]+", " ", flat).split()
    return tuple(t for t in tokens if t not in _COMPANY_SUFFIXES)


def same_company(a: str | None, b: str | None) -> bool | None:
    """Do two company names read the same once case, punctuation and legal suffixes are ignored?
    ``None`` when either is missing (we cannot say)."""
    if not a or not b or not a.strip() or not b.strip():
        return None
    ta, tb = _name_tokens(a), _name_tokens(b)
    return bool(ta) and ta == tb


# ------------------------------------------------------------------------------ a person's word


async def record(
    rfp_id: Any,
    *,
    kind: str,
    recorded_by: str,
    reference: str | None = None,
    note: str | None = None,
    occurred_at: datetime | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """A person records what happened. Raises ``Conflict`` for a bid that was not submitted."""
    db = db or get_db()
    if kind not in OPERATOR_KINDS:
        raise ValueError(f"unknown outcome {kind!r}; one of: {', '.join(OPERATOR_KINDS)}")
    if not recorded_by.strip():
        raise ValueError("an outcome needs who recorded it")
    reference = (reference or "").strip() or None
    note = (note or "").strip() or None
    if kind == "note" and not note:
        raise ValueError("a note needs text")
    if reference is None and note is None:
        raise ValueError(f"'{kind}' needs a reference or a note saying what you saw")
    rid = as_uuid(rfp_id)
    async with db.transaction() as conn:
        cur = await conn.execute("SELECT current_stage FROM bid_state WHERE rfp_id = %s", (rid,))
        state = await cur.fetchone()
        if state is None:
            raise NotFound(f"bid {rfp_id} not found")
        if state["current_stage"] != "submitted":
            raise Conflict(
                "an outcome can only be recorded for a bid that was submitted "
                f"(this one is at '{state['current_stage']}')"
            )
        cur = await conn.execute(
            """
            INSERT INTO bid_outcomes (rfp_id, kind, source, recorded_by, reference, note, occurred_at)
            VALUES (%s, %s, 'operator', %s, %s, %s, COALESCE(%s, now()))
            RETURNING *
            """,
            (rid, kind, recorded_by.strip(), reference, (note or "")[:4000] or None, occurred_at),
        )
        row = await cur.fetchone()
        await audit.record(
            "decision",
            recorded_by.strip(),
            rfp_id=rid,
            subject=str(row["id"]),
            detail={"outcome": kind, "reference": reference, "note": (note or "")[:300]},
            conn=conn,
        )
    return row


# ------------------------------------------------------------------------------------- reading


async def timeline(rfp_id: Any, *, db: Database | None = None) -> list[dict[str, Any]]:
    return await (db or get_db()).fetch_all(
        "SELECT * FROM bid_outcomes WHERE rfp_id = %s ORDER BY occurred_at, created_at, id",
        (as_uuid(rfp_id),),
    )


def derive_state(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Where a submitted bid stands, from its outcome history alone."""
    terminal = [e for e in events if e["kind"] in TERMINAL]
    ack = [e for e in events if e["kind"] == "acknowledged"]
    leads = [e for e in events if e["kind"] == "award_notice_found"]
    # A person's verdict outranks a fact the system found (the feed saying "cancelled"), whatever the dates:
    # the system's facts are evidence for a person, never the last word over one.
    people = [e for e in terminal if e["source"] == "operator"]
    pool = people or terminal
    last_terminal = max(pool, key=lambda e: (e["occurred_at"], e["created_at"])) if pool else None
    if last_terminal is not None:
        state = _STATE_OF[last_terminal["kind"]]
    elif any(e["kind"] == "shortlisted" for e in events):
        state = "shortlisted"
    elif ack:
        state = "acknowledged"
    else:
        state = "awaiting_acknowledgement"
    return {
        "state": state,
        "closed": last_terminal is not None,
        "acknowledged_at": min((e["occurred_at"] for e in ack), default=None),
        "award_notices": [
            {
                "id": str(e["id"]),
                "vendor_name": e["detail"].get("vendor_name"),
                "award_value": e["detail"].get("award_value"),
                "award_date": e["detail"].get("award_date"),
                "source_url": e["detail"].get("source_url"),
                "same_name_as_ours": e["detail"].get("same_name_as_ours"),
            }
            for e in leads
        ],
    }


async def status(rfp_id: Any, *, db: Database | None = None) -> dict[str, Any]:
    return derive_state(await timeline(rfp_id, db=db))


# ------------------------------------------------------------------------ facts the system finds


async def detect(*, db: Database | None = None, failures: list[str] | None = None) -> int:
    """Record, once each, the facts the system can establish about submitted bids. Returns how many are
    new. It records facts only; it never decides a win or a loss. A fact that cannot be written (one odd
    row) is reported in ``failures`` and does not stop the rows after it."""
    from govbid.submission.package import legal_name

    db = db or get_db()
    new = 0

    # The buyer cancelled the tender (the feed's cancellation event for a tender we submitted to).
    cancelled = await db.fetch_all(
        """
        SELECT te.id, te.rfp_id, te.created_at, te.detail
          FROM tender_events te JOIN bid_state bs ON bs.rfp_id = te.rfp_id
         WHERE te.kind = 'cancelled' AND bs.current_stage = 'submitted'
           AND NOT EXISTS (SELECT 1 FROM bid_outcomes o WHERE o.dedupe_key = 'feed-cancelled:' || te.id)
         ORDER BY te.id LIMIT 500
        """
    )
    for ev in cancelled:
        new += await _insert_fact(
            db,
            ev["rfp_id"],
            kind="buyer_cancelled",
            source="feed",
            by="system:feed",
            key=f"feed-cancelled:{ev['id']}",
            occurred_at=ev["created_at"],
            note="The CanadaBuys feed reports this tender as cancelled.",
            detail={"tender_event_id": ev["id"], **(ev["detail"] or {})},
            failures=failures,
        )

    # A published award notice names this solicitation.
    ours = await legal_name(db)
    awards = await db.fetch_all(
        """
        SELECT r.id AS rfp_id, a.id AS award_id, a.solicitation_number, a.vendor_name, a.award_value,
               a.award_date, a.source_url, a.title
          FROM rfps r
          JOIN bid_state bs ON bs.rfp_id = r.id
          JOIN awards a
            ON regexp_replace(upper(a.solicitation_number), '[^A-Z0-9]', '', 'g')
             = regexp_replace(upper(r.solicitation_number), '[^A-Z0-9]', '', 'g')
         WHERE bs.current_stage = 'submitted'
           AND regexp_replace(upper(coalesce(r.solicitation_number, '')), '[^A-Z0-9]', '', 'g') <> ''
           AND NOT EXISTS (SELECT 1 FROM bid_outcomes o WHERE o.dedupe_key = 'award:' || a.id)
         ORDER BY a.id LIMIT 500
        """
    )
    for a in awards:
        new += await _insert_fact(
            db,
            a["rfp_id"],
            kind="award_notice_found",
            source="award_notice",
            by="system:awards",
            key=f"award:{a['award_id']}",
            note=(
                "An award notice names this solicitation. This is a lead, not a verdict: read it and "
                "record the outcome yourself."
            ),
            detail={
                "award_id": str(a["award_id"]),
                "vendor_name": a["vendor_name"],
                "award_value": _finite(a["award_value"]),
                "award_date": a["award_date"].isoformat() if a["award_date"] else None,
                "source_url": a["source_url"],
                "title": a["title"],
                # Spelled the same as the verified legal name? None = we cannot say. False does NOT
                # mean we lost: names differ in spelling, and a joint venture names someone else.
                "same_name_as_ours": same_company(a["vendor_name"], ours),
            },
            failures=failures,
        )
    return new


async def _insert_fact(
    db: Database,
    rfp_id: Any,
    *,
    kind: str,
    source: str,
    by: str,
    key: str,
    note: str,
    detail: dict[str, Any],
    occurred_at: datetime | None = None,
    failures: list[str] | None = None,
) -> int:
    try:
        async with db.transaction() as conn:
            cur = await conn.execute(
                """
                INSERT INTO bid_outcomes (rfp_id, kind, source, recorded_by, note, detail, dedupe_key,
                                          occurred_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()))
                ON CONFLICT (tenant_id, dedupe_key) DO NOTHING
                RETURNING id
                """,
                (rfp_id, kind, source, by, note, Jsonb(detail), key, occurred_at),
            )
            row = await cur.fetchone()
            if row is None:
                return 0
            await audit.record(
                "system",
                by,
                rfp_id=rfp_id,
                subject=str(row["id"]),
                detail={"outcome_fact": kind, "source": source, "key": key},
                conn=conn,
            )
    except Exception:  # noqa: BLE001 - one odd row must not hide the facts after it
        logger.exception("could not record outcome fact %s", key)
        if failures is not None:
            failures.append(key)
        return 0
    return 1


def _finite(value: Any) -> float | None:
    """A number safe to put in JSON: NaN and infinity (which a ``numeric`` column can hold) become None."""
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None
