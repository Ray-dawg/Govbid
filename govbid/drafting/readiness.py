"""Is this draft finished, honestly? The gate between drafting and a person's review.

A draft is READY only when: it has at least one section; no section carries a NEEDS INPUT item or an
unsupported claim; every fact a section cites is STILL verified, unexpired and says what it said when it
was cited; the tender's page limit (if it states one) is respected; and a price exists, built from the
company's verified rate card. Anything else is listed, raised to the human queue as one item, and stops
the bid before a person is asked to approve it. The check runs again before the final review gate, so an
edit, an expiry or a withdrawn verification in between cannot slip through.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from govbid.bidding import facts as F
from govbid.bidding.service import gather_facts
from govbid.classification.service import load_rfp
from govbid.db import Database
from govbid.kb import pricing
from govbid.kb.service import claim_hash
from govbid.repo import escalations as esc
from govbid.repo.bids import as_uuid

ACTOR = "system:drafting"
WORDS_PER_PAGE = 400  # the writer's brief: about 400 words a page in standard GC formatting


@dataclass
class Readiness:
    ready: bool
    issues: list[dict[str, Any]] = field(default_factory=list)

    def summary(self) -> str:
        return "; ".join(
            (f"section {i['section']}: " if i.get("section") else "") + i["detail"]
            for i in self.issues
        )[:1700]


async def check(db: Database, rfp_id: Any) -> Readiness:
    rid = as_uuid(rfp_id)
    issues: list[dict[str, Any]] = []
    sections = await db.fetch_all(
        "SELECT section_number, content, issues, blocking, fact_ids, fact_snapshots, word_count "
        "FROM proposal_sections WHERE rfp_id = %s ORDER BY section_number",
        (rid,),
    )
    if not sections:
        issues.append({"code": "no_draft", "detail": "there is no drafted section"})
    for s in sections:
        for item in s["issues"]:
            issues.append(
                {
                    "code": item["code"],
                    "section": s["section_number"],
                    "detail": f"{item['detail']} — “{item.get('sentence', '')[:120]}”",
                }
            )
        ids = [str(i) for i in s["fact_ids"]]
        if ids:
            usable = {
                str(r["id"]): r
                for r in await db.fetch_all(
                    "SELECT id, statement FROM kb_usable_facts WHERE id = ANY(%s)", (s["fact_ids"],)
                )
            }
            for fid in ids:
                row = usable.get(fid)
                if row is None:
                    issues.append(
                        {
                            "code": "fact_no_longer_usable",
                            "section": s["section_number"],
                            "detail": f"fact {fid} is no longer verified, or has expired or been retired",
                        }
                    )
                elif claim_hash(row["statement"]) != s["fact_snapshots"].get(fid):
                    issues.append(
                        {
                            "code": "fact_changed",
                            "section": s["section_number"],
                            "detail": f"fact {fid} was edited after this section cited it",
                        }
                    )

    # the page limit the tender states (the smallest, if it states several)
    rfp = await load_rfp(db, rid)
    facts, _, _ = await gather_facts(db, rfp)
    limits = [f.value["pages"] for f in facts if f.kind == F.PAGE_LIMIT]
    if limits and sections:
        budget = min(limits) * WORDS_PER_PAGE
        words = sum(int(s["word_count"] or len((s["content"] or "").split())) for s in sections)
        if words > budget:
            issues.append(
                {
                    "code": "over_page_limit",
                    "detail": f"the draft is about {words} words; the tender's {min(limits)}-page limit "
                    f"allows about {budget}",
                }
            )

    price = await pricing.current(rid, db=db)
    if price is None:
        issues.append(
            {"code": "no_price", "detail": "no price has been built from the company's rate card"}
        )
    elif price["status"] == "ready":
        if price["content_hash"] != rfp["content_hash"]:
            issues.append(
                {
                    "code": "price_stale",
                    "detail": "the tender was amended after this price was built; price it again",
                }
            )
        ids = [line["rate_card_id"] for line in price["lines"]]
        usable = {
            str(r["id"]): r
            for r in await db.fetch_all(
                "SELECT id, rate FROM rate_card_usable WHERE id::text = ANY(%s)", (ids,)
            )
        }
        for line in price["lines"]:
            row = usable.get(line["rate_card_id"])
            if row is None:
                issues.append(
                    {
                        "code": "rate_no_longer_usable",
                        "detail": f"the rate for {line['role']} is no longer verified, or has expired or been retired",
                    }
                )
            elif str(row["rate"]) != str(line["rate"]) and float(row["rate"]) != float(
                line["rate"]
            ):
                issues.append(
                    {
                        "code": "rate_changed",
                        "detail": f"the rate for {line['role']} changed after this price was built",
                    }
                )
    else:
        issues.append(
            {
                "code": "price_needs_input",
                "detail": "the price needs input: "
                + "; ".join(i["detail"] for i in price["issues"])[:300],
            }
        )
    return Readiness(not issues, issues)


async def check_and_queue(db: Database, rfp_id: Any) -> Readiness:
    """Check, and keep exactly one open queue item while the draft is not ready."""
    rid = as_uuid(rfp_id)
    result = await check(db, rid)
    async with db.transaction() as conn:
        if result.ready:
            await conn.execute(
                "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
                "WHERE rfp_id = %s AND kind = %s AND raised_by = %s AND resolved_at IS NULL",
                (
                    ACTOR,
                    "Closed automatically: the draft is complete.",
                    rid,
                    esc.DRAFT_NEEDS_INPUT,
                    ACTOR,
                ),
            )
        else:
            await esc.raise_escalation(
                conn,
                rfp_id=rid,
                kind=esc.DRAFT_NEEDS_INPUT,
                reason="The draft is not ready for review: " + result.summary(),
                raised_by=ACTOR,
                detail={"codes": sorted({i["code"] for i in result.issues})},
            )
    return result
