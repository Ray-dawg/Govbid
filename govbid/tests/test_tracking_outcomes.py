"""Phase 8: what happened to a bid after it was submitted.

* a PERSON records what the buyer said or decided, with a reference or a note saying what they saw;
* the SYSTEM records only facts (the buyer cancelled; an award notice names the solicitation), once each,
  and never turns them into "won" or "lost";
* the database enforces both, so nothing else can write a verdict either;
* outcomes are append-only and exist only for bids that were submitted.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from govbid.db import Database
from govbid.repo.errors import Conflict, NotFound
from govbid.tracking import outcomes

from .conftest import shared_execute
from .submission_helpers import LEGAL_NAME, add_legal_name
from .tracking_helpers import submitted_bid, tracked_bid

pytestmark = pytest.mark.asyncio

RAY = "ray@example.test"


async def award(db: Database, solicitation: str, vendor: str = "Another Vendor Inc.", **kw) -> None:
    await shared_execute(
        db,
        "INSERT INTO awards (solicitation_number, vendor_name, award_value, award_date, source, source_url, title) "
        "VALUES (%s, %s, %s, %s, 'canadabuys', %s, 'Some award')",
        (
            solicitation,
            vendor,
            kw.get("value", 123456.5),
            kw.get("date", datetime(2026, 11, 1).date()),
            kw.get("url", "https://canadabuys.canada.ca/en/tender-opportunities/award/1"),
        ),
    )


# ===================================================================== a person's word


async def test_a_person_records_what_the_buyer_said(db: Database):
    bid = await submitted_bid(db)
    row = await outcomes.record(
        bid["id"], kind="acknowledged", recorded_by=RAY, reference="Acknowledgement #A-77", db=db
    )
    assert row["source"] == "operator" and row["reference"] == "Acknowledgement #A-77"
    state = await outcomes.status(bid["id"], db=db)
    assert state["state"] == "acknowledged" and state["acknowledged_at"] is not None
    assert state["closed"] is False
    audited = await db.fetch_all(
        "SELECT actor, detail FROM audit_log WHERE event_type = 'decision' AND subject = %s",
        (str(row["id"]),),
    )
    assert audited[0]["actor"] == RAY and audited[0]["detail"]["outcome"] == "acknowledged"


async def test_a_win_or_a_loss_needs_a_reference_or_a_note(db: Database):
    bid = await submitted_bid(db)
    for kind in ("won", "lost", "acknowledged", "withdrawn", "buyer_cancelled"):
        with pytest.raises(ValueError, match="reference or a note"):
            await outcomes.record(bid["id"], kind=kind, recorded_by=RAY, db=db)
    with pytest.raises(ValueError, match="needs text"):
        await outcomes.record(bid["id"], kind="note", recorded_by=RAY, reference="x", db=db)
    with pytest.raises(ValueError, match="unknown outcome"):
        await outcomes.record(bid["id"], kind="approved", recorded_by=RAY, note="x", db=db)
    with pytest.raises(ValueError, match="who recorded"):
        await outcomes.record(bid["id"], kind="note", recorded_by=" ", note="x", db=db)
    assert await outcomes.timeline(bid["id"], db=db) == []


async def test_only_a_submitted_bid_has_outcomes(db: Database):
    in_progress = await tracked_bid(db, hours=50)
    with pytest.raises(Conflict, match="was submitted"):
        await outcomes.record(in_progress["id"], kind="won", recorded_by=RAY, note="x", db=db)
    with pytest.raises(NotFound):
        await outcomes.record(
            "00000000-0000-0000-0000-000000000000", kind="note", recorded_by=RAY, note="x", db=db
        )
    # and the database says the same to anything that bypasses the service
    with pytest.raises(psycopg.errors.CheckViolation, match="was submitted"):
        await db.execute(
            "INSERT INTO bid_outcomes (rfp_id, kind, source, recorded_by, note) "
            "VALUES (%s, 'note', 'operator', 'x', 'x')",
            (in_progress["id"],),
        )


async def test_the_state_follows_the_history_and_the_latest_verdict_wins(db: Database):
    bid = await submitted_bid(db)
    assert (await outcomes.status(bid["id"], db=db))["state"] == "awaiting_acknowledgement"
    base = datetime.now(UTC) - timedelta(days=10)
    steps = [
        ("acknowledged", "acknowledged"),
        ("clarification_requested", "acknowledged"),
        ("shortlisted", "shortlisted"),
        ("lost", "lost"),
        ("won", "won"),  # corrected: the later verdict stands, the earlier one stays on the record
    ]
    for i, (kind, expected) in enumerate(steps):
        await outcomes.record(
            bid["id"],
            kind=kind,
            recorded_by=RAY,
            note="seen",
            occurred_at=base + timedelta(days=i),
            db=db,
        )
        assert (await outcomes.status(bid["id"], db=db))["state"] == expected
    assert [e["kind"] for e in await outcomes.timeline(bid["id"], db=db)] == [k for k, _ in steps]
    assert (await outcomes.status(bid["id"], db=db))["closed"] is True


async def test_outcomes_are_append_only(db: Database):
    bid = await submitted_bid(db)
    row = await outcomes.record(bid["id"], kind="note", recorded_by=RAY, note="first", db=db)
    with pytest.raises(psycopg.errors.Error):
        await db.execute("UPDATE bid_outcomes SET note = 'rewritten' WHERE id = %s", (row["id"],))


async def test_an_outcome_cannot_be_dated_in_the_future(db: Database):
    bid = await submitted_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation, match="future"):
        await outcomes.record(
            bid["id"],
            kind="note",
            recorded_by=RAY,
            note="x",
            occurred_at=datetime.now(UTC) + timedelta(days=2),
            db=db,
        )


# ================================================ the database refuses a verdict from anywhere else


@pytest.mark.parametrize(
    ("kind", "source"),
    [
        ("won", "feed"),
        ("lost", "feed"),
        ("won", "award_notice"),
        ("lost", "award_notice"),
        ("acknowledged", "feed"),
        ("note", "award_notice"),
        ("award_notice_found", "operator"),
        ("award_notice_found", "feed"),
        ("buyer_cancelled", "award_notice"),
    ],
)
async def test_the_system_can_never_write_a_verdict_or_a_response(
    db: Database, kind: str, source: str
):
    bid = await submitted_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO bid_outcomes (rfp_id, kind, source, recorded_by, note, dedupe_key) "
            "VALUES (%s, %s, %s, 'system:test', 'x', 'k')",
            (bid["id"], kind, source),
        )


async def test_a_system_fact_without_a_key_is_refused(db: Database):
    bid = await submitted_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO bid_outcomes (rfp_id, kind, source, recorded_by, note) "
            "VALUES (%s, 'buyer_cancelled', 'feed', 'system:feed', 'x')",
            (bid["id"],),
        )


# ======================================================== facts the system finds, and only facts


async def test_a_cancellation_in_the_feed_is_recorded_once_as_a_fact(db: Database):
    bid = await submitted_bid(db)
    await shared_execute(
        db,
        "INSERT INTO tender_events (rfp_id, kind, detail) VALUES (%s, 'cancelled', '{}')",
        (bid["id"],),
    )
    assert await outcomes.detect(db=db) == 1
    assert await outcomes.detect(db=db) == 0
    [fact] = await outcomes.timeline(bid["id"], db=db)
    assert (fact["kind"], fact["source"], fact["recorded_by"]) == (
        "buyer_cancelled",
        "feed",
        "system:feed",
    )
    assert (await outcomes.status(bid["id"], db=db))["state"] == "buyer_cancelled"


async def test_a_cancellation_before_submission_is_not_an_outcome(db: Database):
    bid = await tracked_bid(db, hours=50)
    await shared_execute(
        db,
        "INSERT INTO tender_events (rfp_id, kind, detail) VALUES (%s, 'cancelled', '{}')",
        (bid["id"],),
    )
    assert await outcomes.detect(db=db) == 0


async def test_an_award_notice_is_a_lead_never_a_verdict(db: Database):
    await add_legal_name(db, LEGAL_NAME)
    bid = await submitted_bid(db, solicitation_number="EN578-260001/A")
    # spelled differently from the tender's own number: spacing, case and punctuation do not matter
    await award(db, "en578 260001 a", vendor="Test Contracting Corp")
    assert await outcomes.detect(db=db) == 1
    assert await outcomes.detect(db=db) == 0
    [fact] = await outcomes.timeline(bid["id"], db=db)
    assert (fact["kind"], fact["source"]) == ("award_notice_found", "award_notice")
    assert fact["detail"]["vendor_name"] == "Test Contracting Corp"
    assert fact["detail"]["same_name_as_ours"] is True
    state = await outcomes.status(bid["id"], db=db)
    # the vendor IS us, and the system still does not say "won"
    assert state["state"] == "awaiting_acknowledgement" and state["closed"] is False
    assert state["award_notices"][0]["same_name_as_ours"] is True


async def test_an_award_to_someone_else_is_not_declared_a_loss(db: Database):
    await add_legal_name(db, LEGAL_NAME)
    bid = await submitted_bid(db, solicitation_number="SOL-77")
    await award(db, "SOL-77", vendor="Completely Different Ltd.")
    await outcomes.detect(db=db)
    state = await outcomes.status(bid["id"], db=db)
    assert state["award_notices"][0]["same_name_as_ours"] is False
    assert state["state"] != "lost" and state["closed"] is False


async def test_without_a_verified_legal_name_the_comparison_is_unknown(db: Database):
    bid = await submitted_bid(db, solicitation_number="SOL-88")
    await award(db, "SOL-88")
    await outcomes.detect(db=db)
    assert (await outcomes.status(bid["id"], db=db))["award_notices"][0][
        "same_name_as_ours"
    ] is None


async def test_awards_for_bids_not_submitted_or_for_other_solicitations_are_ignored(db: Database):
    await tracked_bid(db, hours=50, solicitation_number="SOL-A")
    await submitted_bid(db, solicitation_number="SOL-B")
    await award(db, "SOL-A")
    await award(db, "SOL-C")
    assert await outcomes.detect(db=db) == 0


async def test_blank_solicitation_numbers_never_match_each_other(db: Database):
    await submitted_bid(db, solicitation_number="")
    await award(db, "")
    await award(db, "--")
    assert await outcomes.detect(db=db) == 0


async def test_two_notices_for_one_solicitation_are_two_leads(db: Database):
    bid = await submitted_bid(db, solicitation_number="SOL-D")
    await award(db, "SOL-D", vendor="A")
    await award(db, "SOL-D", vendor="B")
    assert await outcomes.detect(db=db) == 2
    assert len((await outcomes.status(bid["id"], db=db))["award_notices"]) == 2


# ============================================================================== comparing names


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("Ray's G-contracting Service Corp.", "Rays G Contracting Service Corporation", True),
        ("ACME Inc.", "acme incorporated", True),
        ("Ray’s G-contracting Service Corp.", "RAY'S G-CONTRACTING SERVICE CORP", True),
        ("Acme Services Inc.", "Acme Inc.", False),  # a different name, not a spelling
        ("Acme", "Acme Holdings", False),
        ("Inc.", "Corp.", False),  # nothing left once the suffixes go: not a match
        (None, "Acme", None),
        ("Acme", "", None),
        (" ", "Acme", None),
    ],
)
async def test_company_names_compare_by_spelling_not_by_guesswork(a, b, expected):
    assert outcomes.same_company(a, b) is expected
