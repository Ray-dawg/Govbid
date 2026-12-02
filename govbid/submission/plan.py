"""How would this bid go out, and could it go without a person?

Derived fresh every time it is needed (never stored as a decision), from the things that can change: the
tender's present classification, the owner's controls, the bid's value. The result goes into the
approval's artifact, so a person approves THIS channel, THIS address and THIS mode, and a change to any
of them makes the approval stale.

The channel is ``email`` only when the tender's classification is current, says DIRECT, is open to the
autonomous path, and names exactly one address. Everything else is ``manual``: a person submits it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from govbid.bidding import facts as F
from govbid.bidding.service import gather_facts
from govbid.classification import DIRECT
from govbid.classification.service import load_rfp
from govbid.db import Database
from govbid.repo.bids import as_uuid
from govbid.safety import controls
from govbid.submission import DRY_RUN, EMAIL, LIVE, MANUAL
from govbid.submission.adapters.base import valid_address

# An unattended release goes only to a Government of Canada mailbox. The address comes from the tender's own
# text, so a person sees it at the final gate; with nobody there, it must at least be a federal domain.
# Anything else is not refused, it is just a person's to release.
FEDERAL_DOMAINS = (".gc.ca", ".canada.ca")


@dataclass
class Plan:
    channel: str
    destination: str | None
    mode: str
    bid_value: float | None
    unattended: bool
    reasons: list[str] = field(default_factory=list)  # why manual, or why not unattended

    def as_context(self) -> dict[str, Any]:
        """What a person sees and approves. ``bid_value`` is also read by the database's policy guard."""
        return {
            "channel": self.channel,
            "destination": self.destination,
            "mode": self.mode,
            "bid_value": self.bid_value,
            "unattended": self.unattended,
            "reasons": self.reasons,
        }

    def binding(self) -> dict[str, Any]:
        """The part that is part of the approved artifact: what is sent, where, and whether for real."""
        return {"channel": self.channel, "destination": self.destination, "mode": self.mode}


def direct_addresses(evidence: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for e in evidence or []:
        if e.get("label") == DIRECT and not e.get("negated"):
            out.update(a.lower() for a in e.get("emails") or [])
    return out


def is_federal(address: str | None) -> bool:
    domain = (address or "").rsplit("@", 1)[-1].lower()
    return any(domain.endswith(d) or domain == d.lstrip(".") for d in FEDERAL_DOMAINS)


async def bid_value(db: Database, rfp: dict[str, Any], price_total: float | None) -> float | None:
    """The LARGEST value the bid states anywhere: the price we propose, the notice's estimated value,
    and any amount the tender's text states. A cap is compared against the biggest, never the smallest."""
    candidates: list[float] = []
    if price_total is not None:
        candidates.append(float(price_total))
    if rfp["estimated_value"] is not None:
        candidates.append(float(rfp["estimated_value"]))
    facts, _, _ = await gather_facts(db, rfp)
    candidates += [float(f.value["amount"]) for f in facts if f.kind == F.VALUE]
    return max(candidates) if candidates else None


async def make_plan(db: Database, rfp_id: Any) -> Plan:
    rid = as_uuid(rfp_id)
    rfp = await load_rfp(db, rid)
    ctl = await controls.get_controls(db=db)
    mode = DRY_RUN if (ctl.dry_run or ctl.kill_switch) else LIVE
    reasons: list[str] = []

    cls = await db.fetch_one("SELECT * FROM current_classifications WHERE rfp_id = %s", (rid,))
    channel, destination = MANUAL, None
    if cls is None:
        reasons.append("the tender has not been classified")
    elif cls["content_hash"] != rfp["content_hash"]:
        reasons.append("the tender changed after it was classified")
    elif cls["label"] != DIRECT:
        reasons.append(f"the tender is classified {cls['label']}: a person submits it")
    elif not cls["autonomous_eligible"]:
        reasons.append("the tender is not open to the autonomous path: a person submits it")
    else:
        addresses = direct_addresses(cls["evidence"])
        if len(addresses) != 1:
            reasons.append(f"the tender names {len(addresses)} addresses, not exactly one")
        else:
            (only,) = addresses
            if valid_address(only):
                channel, destination = EMAIL, only
            else:
                reasons.append("the address the tender names is not a valid email address")

    price = await db.fetch_one(
        "SELECT total FROM current_price_proposals WHERE rfp_id = %s AND status = 'ready'", (rid,)
    )
    value = await bid_value(db, rfp, float(price["total"]) if price else None)

    unattended = False
    if channel == EMAIL and mode == LIVE:
        if not ctl.platform_unattended_release:
            # The platform releases nothing without a person (it has not switched unattended release on). The
            # same words as the overlap rule below, so a business learns nothing about why.
            reasons.append("platform policy: a person releases this bid")
        elif not controls.unattended_allowed(ctl, channel, value):
            reasons.append(
                "the owner's settings do not allow this channel and value to go without a person"
            )
        elif not is_federal(destination):
            reasons.append(
                "the address is not on a Government of Canada domain: a person releases it"
            )
        else:
            on, open_item = await _driving_and_open_items(db, rid)
            if not on:
                reasons.append("the bid was not opted in to unattended driving")
            elif open_item:
                reasons.append("the bid has an open item in the human queue")
            elif await db.fetch_val("SELECT bid_overlap(%s)", (rid,)):
                # Platform policy: when more than one business has a bid on a solicitation, none of them
                # is released without a person. Deliberately worded without saying why, so a business
                # learns nothing about any other.
                reasons.append("platform policy: a person releases this bid")
            else:
                unattended = True
    elif channel == EMAIL:
        reasons.append("dry-run is on: this is a rehearsal and nothing is sent")
    return Plan(channel, destination, mode, value, unattended, reasons)


async def _driving_and_open_items(db: Database, rid: Any) -> tuple[bool, bool]:
    row = await db.fetch_one(
        "SELECT b.autodrive, EXISTS (SELECT 1 FROM escalations e WHERE e.rfp_id = b.rfp_id "
        "AND e.resolved_at IS NULL) AS open_item FROM bid_state b WHERE b.rfp_id = %s",
        (rid,),
    )
    return (bool(row["autodrive"]), bool(row["open_item"])) if row else (False, True)
