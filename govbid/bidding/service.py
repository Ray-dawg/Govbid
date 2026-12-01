"""Decide whether to bid, record why, and keep the human queue and the bid in step.

``evaluate_bid`` is free (no model) and safe to call at any time and as often as wanted: it re-reads the
tender, its documents, the company's verified facts and the controls, runs the hard stops, and only
writes a new ``bid_decisions`` row when something that matters changed. A tender close to its deadline
therefore flips from PROCEED to NO_BID by itself the next time it is looked at.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from govbid.bidding import NEEDS_INPUT, NO_BID, PROCEED
from govbid.bidding import facts as F
from govbid.bidding import hardstops as H
from govbid.classification import rules as R
from govbid.classification.service import build_sources, current_documents, load_rfp
from govbid.config import Settings, get_settings
from govbid.db import Database, Jsonb
from govbid.documents.service import Completeness, completeness, digest_of
from govbid.repo import escalations as esc
from govbid.repo.bids import as_uuid
from govbid.safety import audit, controls
from govbid.tenancy import settings as tenant_settings

logger = logging.getLogger(__name__)

ACTOR = "system:bid-rules"


@dataclass
class Evaluation:
    decision: dict[str, Any]  # the current bid_decisions row
    created: bool
    verdict: H.Verdict
    documents: Completeness


async def company_facts(db: Database) -> H.CompanyFacts:
    """The company's claims that are verified today (the knowledge base). Nothing else may be relied on."""
    rows = await db.fetch_all(
        "SELECT kind, key, title, data FROM kb_usable_facts "
        "WHERE kind IN ('certification', 'registration', 'status')"
    )
    certs: set[str] = set()
    complete = False
    indigenous: bool | None = None
    for r in rows:
        name = (r["key"] or r["title"]).strip().lower()
        if r["kind"] == "status":
            value = (r["data"] or {}).get("value")
            if name == "certifications_complete" and value is True:
                complete = True
            elif name == "indigenous_business" and isinstance(value, bool):
                indigenous = value
        else:
            certs.add(name)
    return H.CompanyFacts(complete, frozenset(certs), indigenous)


async def gather_facts(
    db: Database, rfp: dict[str, Any]
) -> tuple[list[F.Fact], list[dict[str, Any]], Completeness]:
    docs = await current_documents(db, rfp)
    done = await completeness(db, rfp)
    version = await db.fetch_one(
        "SELECT record FROM tender_versions WHERE rfp_id = %s ORDER BY id DESC LIMIT 1",
        (rfp["id"],),
    )
    rec = (version or {}).get("record") or {}
    desc_en = rec.get("description_en") or (rfp["description"] or "")
    desc_fr = rec.get("description_fr") or ""
    sources, _ = build_sources(rfp, desc_en, desc_fr, docs)
    return F.extract_all(sources), docs, done


def _signature(verdict: H.Verdict) -> list[Any]:
    return [
        verdict.verdict,
        sorted(r.code for r in verdict.stops),
        sorted(r.code for r in verdict.needs_input),
    ]


async def evaluate_bid(
    db: Database,
    rfp_id: Any,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    decided_by: str = ACTOR,
    underway: bool = False,
) -> Evaluation:
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    rfp = await load_rfp(db, rfp_id)
    facts, docs, done = await gather_facts(db, rfp)
    ctl = await controls.get_controls(db=db)
    company = await company_facts(db)

    # The closing time is the EARLIER of the column and the feed's own record of it (a column can be
    # written by a tool; the feed's version history cannot).
    version = await db.fetch_one(
        "SELECT record->>'closing_at' AS closing_at FROM tender_versions WHERE rfp_id = %s "
        "ORDER BY id DESC LIMIT 1",
        (rfp["id"],),
    )
    closings = [rfp["closing_date"]]
    if version and version["closing_at"]:
        closings.append(datetime.fromisoformat(version["closing_at"]))
    closing = min((c for c in closings if c is not None), default=None)

    # The notice's own scope is a first guess; this business's decision about it (a person's) wins.
    decided = await db.fetch_val(
        "SELECT scope_decision FROM bid_state WHERE rfp_id = %s", (rfp["id"],)
    )
    scope_status = decided or rfp["scope_status"]
    min_hours = (await tenant_settings.get(db=db)).effective_min_hours()

    verdict = H.evaluate(
        H.Tender(
            scope_status,
            rfp["status"],
            closing,
            float(rfp["estimated_value"]) if rfp["estimated_value"] is not None else None,
            done.complete,
            done.note,
        ),
        facts,
        company,
        now=now,
        min_hours_to_close=min_hours,
        value_cap=float(ctl.unattended_value_cap),
        underway=underway,
    )
    applied = {
        "unattended_value_cap": float(ctl.unattended_value_cap),
        "min_hours_to_close": min_hours,
        "company_facts_verified": company.verified
        or bool(company.certifications)
        or company.indigenous_status is not None,
        "underway": underway,
    }
    digest = digest_of(docs)
    previous = await db.fetch_one(
        "SELECT * FROM current_bid_decisions WHERE rfp_id = %s", (rfp["id"],)
    )
    same = (
        previous is not None
        and previous["content_hash"] == rfp["content_hash"]
        and previous["docs_digest"] == digest
        and previous["controls"] == applied
        and previous["rules_version"] == H.RULES_VERSION
        and [
            previous["verdict"],
            sorted(r["code"] for r in previous["stops"]),
            sorted(r["code"] for r in previous["needs_input"]),
        ]
        == _signature(verdict)
    )
    created = False
    row = previous
    if not same:
        row = await db.fetch_one(
            """
            INSERT INTO bid_decisions (rfp_id, content_hash, docs_digest, verdict, stops, needs_input,
                facts, controls, rules_version, decided_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
            """,
            (
                rfp["id"],
                rfp["content_hash"],
                digest,
                verdict.verdict,
                Jsonb([r.as_json() for r in verdict.stops]),
                Jsonb([r.as_json() for r in verdict.needs_input]),
                Jsonb([f.as_json() for f in facts]),
                Jsonb(applied),
                H.RULES_VERSION,
                decided_by,
            ),
        )
        created = True
        await audit.record(
            "decision",
            decided_by,
            rfp_id=rfp["id"],
            subject="bid_decision",
            detail={
                "verdict": verdict.verdict,
                "stops": [r.code for r in verdict.stops],
                "needs_input": [r.code for r in verdict.needs_input],
            },
        )
    assert row is not None
    await _apply(db, rfp, row, verdict)
    return Evaluation(row, created, verdict, done)


async def _apply(
    db: Database, rfp: dict[str, Any], row: dict[str, Any], verdict: H.Verdict
) -> None:
    """Side effects of a verdict: the bid's go/no-go, unattended driving, and the human queue."""
    if verdict.verdict == NO_BID:
        await db.execute("UPDATE bid_state SET go_no_go = false WHERE rfp_id = %s", (rfp["id"],))
    if verdict.verdict != PROCEED:
        stopped = await db.execute(
            "UPDATE bid_state SET autodrive = false WHERE rfp_id = %s AND autodrive", (rfp["id"],)
        )
        if stopped:
            await audit.record(
                "decision",
                ACTOR,
                rfp_id=rfp["id"],
                subject="autodrive",
                detail={"enabled": False, "reason": f"bid decision is {verdict.verdict}"},
            )
    kind = {NO_BID: esc.HARD_STOP, NEEDS_INPUT: esc.NEEDS_INPUT_ITEM}.get(verdict.verdict)
    async with db.transaction() as conn:
        cur = await conn.execute(
            "SELECT id, kind FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL "
            "AND raised_by = %s AND kind = ANY(%s)",
            (rfp["id"], ACTOR, [esc.HARD_STOP, esc.NEEDS_INPUT_ITEM]),
        )
        for old in await cur.fetchall():
            if old["kind"] == kind:
                continue
            await conn.execute(
                "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
                "WHERE id = %s AND resolved_at IS NULL",
                (
                    ACTOR,
                    "Closed automatically: the bid decision was evaluated again and this item no "
                    f"longer applies (now: {verdict.verdict}).",
                    old["id"],
                ),
            )
            await audit.record(
                "escalation",
                ACTOR,
                rfp_id=rfp["id"],
                subject=str(old["id"]),
                detail={"resolved": True, "kind": old["kind"], "automatic": True},
                conn=conn,
            )
        if kind is not None:
            reasons = verdict.stops if verdict.verdict == NO_BID else verdict.needs_input
            await esc.raise_escalation(
                conn,
                rfp_id=rfp["id"],
                kind=kind,
                reason="; ".join(r.detail for r in reasons)[:1800],
                raised_by=ACTOR,
                detail={
                    "decision_id": str(row["id"]),
                    "verdict": verdict.verdict,
                    "codes": [r.code for r in reasons],
                },
            )


# The model's opinion may only be asked for once every hard stop has passed.
async def may_ask_a_model(db: Database, rfp_id: Any, *, underway: bool = False) -> tuple[bool, str]:
    ev = await evaluate_bid(db, rfp_id, underway=underway)
    if ev.verdict.verdict == PROCEED:
        return True, ""
    reasons = ev.verdict.stops or ev.verdict.needs_input
    return False, "; ".join(r.detail for r in reasons)[:500]


__all__ = [
    "ACTOR",
    "Evaluation",
    "R",
    "as_uuid",
    "company_facts",
    "evaluate_bid",
    "may_ask_a_model",
]
