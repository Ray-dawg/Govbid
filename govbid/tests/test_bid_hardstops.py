"""Facts a tender states, criteria in its documents, and the hard-stop decision table.

Sentences are quoted from real CanadaBuys notices and from the real documents recorded for the tests.
The table itself is pure code, tested without a database.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from govbid.bidding import NEEDS_INPUT, NO_BID, PROCEED
from govbid.bidding import criteria as C
from govbid.bidding import facts as F
from govbid.bidding import hardstops as H
from govbid.classification import rules as R
from govbid.documents import parse

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = json.loads((FIXTURES / "documents" / "MANIFEST.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def facts_of(text: str, *, wrapped: bool = False) -> list[F.Fact]:
    return F.extract_facts(R.Source("s", "source", text, wrapped=wrapped))


def kinds(text: str) -> list[tuple[str, str]]:
    return [
        (f.kind, str(f.value.get("status") or f.value.get("name") or "")) for f in facts_of(text)
    ]


def real_text(part: str) -> tuple[R.Source, str]:
    entry = next(d for d in MANIFEST["documents"] if part in d["url"])
    parsed = parse.parse((FIXTURES / "documents" / entry["file"]).read_bytes(), entry["url"])
    return R.Source(
        "d", part, parsed.text, wrapped=parsed.detected_type == "pdf"
    ), parsed.detected_type


# ================================================================================ security


@pytest.mark.parametrize(
    "text",
    [
        "Supplier Security Clearance required: DOS - Reliability",
        "Minimum Corporate Security Required: Facility Security Clearance at the level of SECRET",
        "Facility Security Required: Secret",
        "There are security requirements associated with this requirement:",
        "Security Requirements: This contract includes security requirements.",
        "Security Requirement: Yes",
        "Level of Security Requirement:\nMinimum Resource Security Required: Reliability Status",
        "- Contractor’s personnel must be citizens of Canada and each hold a valid personnel security "
        "screening at the level of Secret, granted by PWGSC.",
        "The Contractor will be required to hold, at all times, at least a valid Designated "
        "Organization Screening (DOS) issued by Public Services and Procurement Canada.",
    ],
)
def test_a_stated_security_requirement_is_found(text: str):
    found = [f for f in facts_of(text) if f.kind == F.SECURITY]
    assert found and found[0].value["status"] == "required", text
    assert found[0].quote


@pytest.mark.parametrize(
    "text",
    [
        "There are no security requirements for this contract.",
        "No Security Requirement",
        "(No Security Requirements)",
        "There is no security requirement applicable to the Supply Arrangement.",
        "2.1. Security Requirements. There are no security requirements associated with this "
        "solicitation of offers.",
        "Security Requirement: No",
        "Security Level required (Document Safeguarding): None",
        "Security Requirements: N/AComprehensive Land Claim Agreements (CLCA): N/A",
    ],
)
def test_a_stated_absence_of_security_requirements_is_its_own_fact(text: str):
    found = [f for f in facts_of(text) if f.kind == F.SECURITY]
    assert found and all(f.value["status"] == "none" for f in found), text


@pytest.mark.parametrize(
    "text",
    [
        "Operational efficiency and reliability of the fleet are critical.",  # the word, not the status
        "CSC is responsible for managing institutions of various security levels.",
        "Security Requirements",  # a heading with nothing under it
        "SA Holders do not need to have the required clearance to submit a bid.",
    ],
)
def test_the_words_alone_are_not_a_requirement(text: str):
    assert [f for f in facts_of(text) if f.kind == F.SECURITY] == []


def test_the_real_rfp_says_there_are_no_security_requirements():
    src, _ = real_text("t2062-260013")
    sec = [f for f in F.extract_facts(src) if f.kind == F.SECURITY]
    assert sec and {f.value["status"] for f in sec} == {"none"}
    assert "no security requirements" in sec[0].quote.lower()


# ================================================================================ set-aside, certs, money


def test_a_tender_reserved_for_indigenous_businesses_is_definite_only_when_it_says_this_tender():
    definite = [
        f
        for f in facts_of(
            "This procurement is set aside under the federal government’s PSIB, as detailed in Annex 9.4."
        )
        if f.kind == F.SET_ASIDE
    ]
    assert definite and definite[0].value["conditional"] is False
    for text in (
        "Tenders may be set aside for Indigenous businesses in accordance with the PSIB.",
        "However, if two or more Indigenous businesses submit a bid, then the procurement is set aside under PSIB.",
        "This procurement contains a separate stream for a set aside under the federal government’s PSIB.",
        "A profile in the IBD can also allow you to compete for federal government contracts that are "
        "set-aside for Indigenous businesses through the Procurement Strategy for Indigenous Business.",
        "SET-ASIDE UNDER THE PROCUREMENT STRATEGY FOR INDIGENOUS BUSINESS",
        "CONDITIONAL SET-ASIDE: This procurement has been conditionally set aside under the PSIB.",
    ):
        found = [f for f in facts_of(text) if f.kind == F.SET_ASIDE]
        assert not found or found[0].value["conditional"] is True, text


def test_certifications_need_definite_wording():
    assert [
        f.value["name"]
        for f in facts_of("The Offeror must be certified to ISO 9001:2015.")
        if f.kind == F.CERTIFICATION
    ] == ["iso 9001"]
    assert [
        f.value["name"]
        for f in facts_of("Suppliers must be registered under the Controlled Goods Program.")
        if f.kind == F.CERTIFICATION
    ] == ["controlled goods"]
    for text in (
        "Any resulting bid solicitation may be subject to the Controlled Goods Program.",
        "ISO 9001 certification is not required.",
        "Many suppliers talk about ISO 9001 in their brochures.",
    ):
        assert [f for f in facts_of(text) if f.kind == F.CERTIFICATION] == [], text


def test_money_is_read_for_value_and_for_insurance_separately():
    v = [
        f
        for f in facts_of(
            "The estimated services are expected to cost $790,000 per year for a contract value of $1,580,000 with possibility to extend up to a total amount of $3,950,000."
        )
        if f.kind == F.VALUE
    ]
    assert v and v[0].value["amount"] == 3_950_000
    r = [
        f
        for f in facts_of(
            "To assist with bonding and insurance requirements, this project is estimated at a value between $500,001 > $1,000,000, Taxes extra."
        )
    ]
    assert [f.kind for f in r] == [F.INSURANCE]  # an insurance sentence is not the contract value
    m = [f for f in facts_of("Expected Offer value: $1.5 million CAD") if f.kind == F.VALUE]
    assert m and m[0].value["amount"] == 1_500_000
    assert [
        f for f in facts_of("Delivery costs $40 per unit are included.") if f.kind == F.VALUE
    ] == []


def test_forms_and_bid_validity_are_found_in_a_real_rfp():
    src, _ = real_text("t2062-260013")
    names = {f.value["name"] for f in F.extract_facts(src) if f.kind == F.FORM}
    assert {"Integrity Declaration Form", "Offer Submission Form"} <= names
    assert [
        f.value["days"]
        for f in facts_of("Offers must remain valid for 120 days from the closing date.")
        if f.kind == F.VALIDITY
    ] == [120]


# ================================================================================ criteria


def test_numbered_criteria_are_read_from_a_real_word_table_and_a_real_pdf():
    docx, _ = real_text("to_be_completed_by_suppliers.docx")
    found = C.extract_criteria(docx)
    assert [c.criterion_id for c in found][:6] == ["M1", "M2", "M3", "M4", "M5", "M6"]
    assert all(
        c.requirement_type == "mandatory" and c.quote and c.text.startswith(c.criterion_id)
        for c in found
    )
    assert found[0].category == "technical"  # "operate" must not read as a rate

    rfp, _ = real_text("t2062-260013")
    pdf = C.extract_criteria(rfp)
    assert [c.criterion_id for c in pdf] == ["M1", "M2", "M3", "M4", "M5"]
    assert pdf[0].page == 11 and "Roof Turret Assembly" in pdf[0].text
    # every quotation is a verbatim span of the document
    for c in pdf:
        assert c.quote in rfp.text


def test_rated_criteria_carry_their_points_and_contents_lines_are_not_criteria():
    text = "Table of contents\nM1 ........ 5\nR1 Experience of the project team, 20 points.\nR2 Quality plan  worth 10 points\n\nM2 The bidder must hold a valid licence."
    found = C.extract_criteria(R.Source("s", "s", text))
    assert [(c.criterion_id, c.requirement_type, c.weight) for c in found] == [
        ("R1", "rated", 20.0),
        ("R2", "rated", 10.0),
        ("M2", "mandatory", None),
    ]
    assert found[2].category == "certification"


# ================================================================================ the decision table


def tender(**over) -> H.Tender:
    base = dict(scope_status="in_scope", status="active", closing_at=NOW + timedelta(days=10),
                estimated_value=None, documents_complete=True, documents_note="")  # fmt: skip
    base.update(over)
    return H.Tender(**base)


def decide(tender_: H.Tender | None = None, facts=None, company=None, *, cap=0.0, hours=72):
    return H.evaluate(
        tender_ or tender(), facts or [], company or H.CompanyFacts(), now=NOW,
        min_hours_to_close=hours, value_cap=cap,
    )  # fmt: skip


def fact(kind: str, **value) -> F.Fact:
    return F.Fact(kind, value, f"quote for {kind}", "s", "source", 1)


def codes(v: H.Verdict) -> tuple[list[str], list[str]]:
    return [r.code for r in v.stops], [r.code for r in v.needs_input]


def test_a_clean_tender_proceeds():
    v = decide()
    assert v.verdict == PROCEED and codes(v) == ([], [])


def test_a_clearance_is_a_hard_stop_whatever_the_company_holds():
    required = fact(F.SECURITY, status="required", levels=["secret"])
    for company in (
        H.CompanyFacts(),
        H.CompanyFacts(True, frozenset({"facility security clearance"})),
    ):
        v = decide(facts=[required], company=company)
        assert v.verdict == NO_BID and codes(v)[0] == [H.CLEARANCE]
        assert v.stops[0].quote == "quote for security" and "excluded" in v.stops[0].detail


def test_no_security_requirement_does_not_stop_and_a_conflict_is_flagged_for_a_person():
    none = fact(F.SECURITY, status="none", levels=[])
    assert decide(facts=[none]).verdict == PROCEED
    both = decide(facts=[none, fact(F.SECURITY, status="required", levels=[])])
    assert both.verdict == NO_BID and H.CLEARANCE_CONFLICT in codes(both)[1]


def test_scope_out_is_a_stop_and_unknown_is_a_question():
    assert codes(decide(tender(scope_status="out_of_scope")))[0] == [H.OUT_OF_SCOPE]
    v = decide(tender(scope_status="unknown"))
    assert v.verdict == NEEDS_INPUT and codes(v)[1] == [H.SCOPE_UNKNOWN]


def test_the_deadline_stops_a_bid_that_cannot_be_prepared_in_time():
    assert codes(decide(tender(closing_at=NOW + timedelta(hours=71))))[0] == [H.DEADLINE]
    assert decide(tender(closing_at=NOW + timedelta(hours=73))).verdict == PROCEED
    assert codes(decide(tender(closing_at=NOW - timedelta(minutes=1))))[0] == [H.NOT_OPEN]
    assert codes(decide(tender(status="cancelled")))[0] == [H.NOT_OPEN]
    assert decide(tender(closing_at=NOW + timedelta(hours=30)), hours=24).verdict == PROCEED
    none = decide(tender(closing_at=None))
    assert none.verdict == NEEDS_INPUT and codes(none)[1] == [H.NO_DEADLINE]


def test_an_unread_document_means_the_stops_cannot_be_ruled_out():
    v = decide(tender(documents_complete=False, documents_note="1 of 2 documents are not read"))
    assert (
        v.verdict == NEEDS_INPUT and codes(v)[1] == [H.DOCS] and "1 of 2" in v.needs_input[0].detail
    )


def test_the_unattended_cap_only_applies_when_there_is_one():
    big = fact(F.VALUE, amount=2_000_000.0)
    assert (
        decide(facts=[big], cap=0).verdict == PROCEED
    )  # cap 0: nothing is unattended; the final gate decides
    assert codes(decide(facts=[big], cap=500_000))[0] == [H.VALUE_OVER_CAP]
    assert decide(facts=[big], cap=2_000_000).verdict == PROCEED  # at the cap is within it
    unknown = decide(cap=500_000)
    assert unknown.verdict == NEEDS_INPUT and codes(unknown)[1] == [H.VALUE_UNKNOWN]
    assert codes(decide(tender(estimated_value=900_000.0), cap=500_000))[0] == [H.VALUE_OVER_CAP]


def test_a_company_fact_only_counts_when_it_is_verified():
    """``CompanyFacts`` is built from verified knowledge-base records only: what it lists is verified,
    and an absence counts as "not held" only when a person also verified that the list is complete."""
    reserved = fact(F.SET_ASIDE, reserved_for="indigenous", conditional=False)
    conditional = fact(F.SET_ASIDE, reserved_for="indigenous", conditional=True)
    cert = fact(F.CERTIFICATION, name="iso 9001")
    nothing_verified = H.CompanyFacts()
    assert nothing_verified.indigenous is None and nothing_verified.holds("iso 9001") is None
    for f, expected in (
        (reserved, H.SET_ASIDE_UNKNOWN),
        (conditional, H.SET_ASIDE_UNKNOWN),
        (cert, H.CERT_UNKNOWN),
    ):
        v = decide(facts=[f], company=nothing_verified)
        assert v.verdict == NEEDS_INPUT and codes(v)[1] == [expected]

    complete_and_empty = H.CompanyFacts(True, frozenset())  # "the list is complete" and it is empty
    assert codes(decide(facts=[reserved], company=complete_and_empty))[0] == [H.SET_ASIDE]
    assert (
        decide(facts=[conditional], company=complete_and_empty).verdict == PROCEED
    )  # a risk, not a bar
    assert codes(decide(facts=[cert], company=complete_and_empty))[0] == [H.CERT_MISSING]

    # a verified positive record counts without any completeness claim; an absence is still unknown
    holds_iso = H.CompanyFacts(False, frozenset({"iso 9001"}))
    assert decide(facts=[cert], company=holds_iso).verdict == PROCEED
    assert decide(facts=[reserved], company=holds_iso).verdict == NEEDS_INPUT
    # a verified yes/no about Indigenous status settles a set-aside either way
    assert codes(decide(facts=[reserved], company=H.CompanyFacts(False, frozenset(), False)))[
        0
    ] == [H.SET_ASIDE]
    assert (
        decide(facts=[reserved], company=H.CompanyFacts(False, frozenset(), True)).verdict
        == PROCEED
    )

    verified_yes = H.CompanyFacts(True, frozenset({"indigenous business", "iso 9001:2015"}))
    assert decide(facts=[reserved, cert], company=verified_yes).verdict == PROCEED


def test_a_stop_beats_a_question_and_every_stop_is_listed():
    v = decide(
        tender(
            scope_status="out_of_scope",
            closing_at=NOW + timedelta(hours=1),
            documents_complete=False,
        ),
        [fact(F.SECURITY, status="required", levels=[])],
    )
    assert v.verdict == NO_BID
    assert set(codes(v)[0]) == {H.OUT_OF_SCOPE, H.DEADLINE, H.CLEARANCE}
    assert codes(v)[1] == [H.DOCS]


# ================================================================================ real notices


def test_real_notices_are_stopped_or_passed_for_the_stated_reason():
    from govbid.ingestion.feed import parse_feed

    fixtures = FIXTURES / "canadabuys"
    by_ref = {
        t.reference_number: t
        for p in ("classification_set.csv", "holdout_set.csv")
        for t in parse_feed(fixtures / p).tenders
    }

    def verdict_for(ref: str) -> H.Verdict:
        t = by_ref[ref]
        found: list[F.Fact] = []
        for sid, text in (("en", t.description_en), ("fr", t.description_fr)):
            if text.strip():
                found += F.extract_facts(R.Source(sid, sid, text))
        return decide(tender(scope_status=t.scope_status), found, H.CompanyFacts(True, frozenset()))

    # "Supplier Security Clearance required: DOS - Reliability"
    assert H.CLEARANCE in codes(verdict_for("cb-485-47484340"))[0]
    # "Minimum Corporate Security Required: Facility Security Clearance at the level of SECRET"
    assert H.CLEARANCE in codes(verdict_for("cb-336-68484575"))[0]
    # "There is no security requirement applicable to the Supply Arrangement"
    assert H.CLEARANCE not in codes(verdict_for("cb-8334-33513598"))[0]
    # "This procurement is set aside under the federal government's PSIB": a verified non-Indigenous company is out
    assert H.SET_ASIDE in codes(verdict_for("cb-898-26415771"))[0]
