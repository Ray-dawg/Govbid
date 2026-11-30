"""The hard stops: the deterministic half of bid / no-bid.

``evaluate`` is a pure function. Given a tender, the facts read from its documents, the company's
VERIFIED facts and the controls, it returns one of

  NO_BID        a reason not to bid that no further information changes (out of scope, a security
                clearance, a set-aside the company is verified not to qualify for, too close to the
                deadline, over the unattended cap, a required certification the company is verified
                not to hold, the tender is no longer open)
  NEEDS_INPUT   something a person has to supply or settle first (the scope is undecided, a document
                was not read, a fact about the company is not verified, a value is not stated)
  PROCEED       no hard stop. Only now may a model be asked for its opinion, and nothing it says can
                undo a stop.

The owner's decisions are encoded here and nowhere else: scope is goods, services and goods related to
services; **clearance-gated tenders are excluded** whatever the company holds. A company fact counts only
if it is verified (the brief's rule): with nothing verified, a tender that needs a certification or a
set-aside status is NEEDS_INPUT, never a guess in either direction.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from govbid.bidding import NEEDS_INPUT, NO_BID, PROCEED
from govbid.bidding import facts as F

RULES_VERSION = "2026.1"

# stop codes
OUT_OF_SCOPE = "out_of_scope"
NOT_OPEN = "tender_not_open"
CLEARANCE = "clearance_required"
DEADLINE = "deadline_too_close"
VALUE_OVER_CAP = "value_over_cap"
SET_ASIDE = "set_aside_not_eligible"
CERT_MISSING = "certification_not_held"
# needs-input codes
SCOPE_UNKNOWN = "scope_undecided"
NO_DEADLINE = "no_closing_time"
DOCS = "documents_not_read"
VALUE_UNKNOWN = "value_not_stated"
SET_ASIDE_UNKNOWN = "set_aside_status_unknown"
CERT_UNKNOWN = "certification_unverified"
CLEARANCE_CONFLICT = "clearance_statements_conflict"


@dataclass
class Reason:
    code: str
    detail: str
    quote: str = ""
    source: str = ""
    page: int | None = None

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CompanyFacts:
    """What the company can truthfully claim today, from the knowledge base: only records a person
    verified, with a source, that have not expired.

    ``certifications`` holds only such positive records. ``verified`` means a person has also verified
    that the list is COMPLETE (a ``certifications_complete`` status record), which is what lets an
    absence count as "not held". Without that, an absence is just "not known".
    """

    verified: bool = False
    certifications: frozenset[str] = frozenset()  # lower-case names, e.g. "iso 9001"
    indigenous_status: bool | None = None  # a verified yes/no about the company, if one exists

    @property
    def indigenous(self) -> bool | None:
        """``True``/``False`` once the company's status is verified; ``None`` while it is not."""
        if any("indigenous" in c or "psib" in c or "aboriginal" in c for c in self.certifications):
            return True
        if self.indigenous_status is not None:
            return self.indigenous_status
        return False if self.verified else None

    def holds(self, name: str) -> bool | None:
        if any(name in c for c in self.certifications):
            return True
        return False if self.verified else None


@dataclass
class Tender:
    scope_status: str
    status: str
    closing_at: datetime | None
    estimated_value: float | None
    documents_complete: bool
    documents_note: str = ""


@dataclass
class Verdict:
    verdict: str
    stops: list[Reason] = field(default_factory=list)
    needs_input: list[Reason] = field(default_factory=list)

    def as_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "stops": [r.as_json() for r in self.stops],
            "needs_input": [r.as_json() for r in self.needs_input],
        }


def _reason(code: str, detail: str, fact: F.Fact | None = None) -> Reason:
    if fact is None:
        return Reason(code, detail)
    return Reason(code, detail, fact.quote, fact.source_label, fact.page)


def evaluate(
    tender: Tender,
    facts: list[F.Fact],
    company: CompanyFacts,
    *,
    now: datetime,
    min_hours_to_close: int,
    value_cap: float,
    underway: bool = False,
) -> Verdict:
    """``underway``: the bid is already past the discovered stage. The 72-hour minimum is about
    whether to START a bid, so it is not applied to one already being prepared; everything else is."""
    stops: list[Reason] = []
    needs: list[Reason] = []

    # ---- the tender itself
    if tender.status != "active":
        stops.append(_reason(NOT_OPEN, f"the tender is {tender.status}"))
    if tender.scope_status == "out_of_scope":
        stops.append(
            _reason(
                OUT_OF_SCOPE,
                "the notice is construction only; the company bids on goods and services",
            )
        )
    elif tender.scope_status == "unknown":
        needs.append(
            _reason(
                SCOPE_UNKNOWN,
                "the notice has no procurement category, or mixes construction with other categories: "
                "a person decides whether it is in scope",
            )
        )

    # ---- the deadline
    if tender.closing_at is None:
        needs.append(_reason(NO_DEADLINE, "the notice states no closing time"))
    else:
        hours = (tender.closing_at - now).total_seconds() / 3600
        if hours <= 0:
            stops.append(_reason(NOT_OPEN, "the closing time has passed"))
        elif not underway and hours < min_hours_to_close:
            stops.append(
                _reason(
                    DEADLINE,
                    f"it closes in {hours:.0f} hours; the minimum to prepare and approve a bid is "
                    f"{min_hours_to_close}",
                )
            )

    # ---- documents: a stop that might be hiding in an unread document cannot be ruled out
    if not tender.documents_complete:
        needs.append(
            _reason(
                DOCS,
                f"not every document was read, so the hard stops cannot be ruled out: {tender.documents_note}",
            )
        )

    # ---- security clearance (owner decision: clearance-gated tenders are excluded)
    security = [f for f in facts if f.kind == F.SECURITY]
    required = [f for f in security if f.value["status"] == "required"]
    none = [f for f in security if f.value["status"] == "none"]
    if required:
        levels = sorted({lv for f in required for lv in f.value["levels"]})
        stops.append(
            _reason(
                CLEARANCE,
                "the tender states a security requirement"
                + (f" ({', '.join(levels)})" if levels else "")
                + "; clearance-gated tenders are excluded",
                required[0],
            )
        )
        if none:
            needs.append(
                _reason(
                    CLEARANCE_CONFLICT,
                    "one passage says there is no security requirement and another says there is",
                    none[0],
                )
            )

    # ---- set-aside
    # A plain "this tender is set aside" outranks any number of conditional mentions.
    for fact in sorted(
        (f for f in facts if f.kind == F.SET_ASIDE), key=lambda f: bool(f.value["conditional"])
    ):
        definite = not fact.value["conditional"]
        status = company.indigenous
        if status is True:
            continue
        if status is False and definite:
            stops.append(
                _reason(
                    SET_ASIDE,
                    "the tender is reserved for Indigenous businesses and the company is verified not to be one",
                    fact,
                )
            )
        elif status is None:
            needs.append(
                _reason(
                    SET_ASIDE_UNKNOWN,
                    (
                        "the tender is set aside for Indigenous businesses"
                        if definite
                        else "a set-aside may apply"
                    )
                    + "; the company's Indigenous-business status is not a verified fact",
                    fact,
                )
            )
        break  # one is enough to act on; the rest repeat it

    # ---- certifications the tender requires
    seen: set[str] = set()
    for fact in (f for f in facts if f.kind == F.CERTIFICATION):
        name = fact.value["name"]
        if name in seen:
            continue
        seen.add(name)
        held = company.holds(name)
        if held is False:
            stops.append(
                _reason(
                    CERT_MISSING,
                    f"the tender requires {name}; the company's verified record does not include it",
                    fact,
                )
            )
        elif held is None:
            needs.append(
                _reason(
                    CERT_UNKNOWN,
                    f"the tender requires {name}; the company's certifications are not verified",
                    fact,
                )
            )

    # ---- value against the unattended cap (0 = nothing is unattended: the final approval gate decides)
    if value_cap > 0:
        stated = [f for f in facts if f.kind == F.VALUE]
        top = max(stated, key=lambda f: f.value["amount"], default=None)
        # The column can be written by a tool and the text by the notice: compare against the
        # LARGEST of everything that states a value, never the smaller of two.
        candidates = [v for v in (tender.estimated_value,) if v is not None]
        if top is not None:
            candidates.append(float(top.value["amount"]))
        value = max(candidates) if candidates else None
        if value is None:
            needs.append(
                _reason(
                    VALUE_UNKNOWN,
                    f"the value is not stated and the unattended cap is ${value_cap:,.0f}",
                )
            )
        elif value > value_cap:
            stops.append(
                _reason(
                    VALUE_OVER_CAP,
                    f"the stated value ${value:,.0f} is over the unattended cap ${value_cap:,.0f}",
                    top if top is not None and float(top.value["amount"]) >= value else None,
                )
            )

    if stops:
        return Verdict(NO_BID, stops, needs)
    if needs:
        return Verdict(NEEDS_INPUT, [], needs)
    return Verdict(PROCEED)
