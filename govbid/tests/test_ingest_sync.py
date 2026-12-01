"""Open-tender ingestion against a real PostgreSQL, fed by recorded CanadaBuys files.

What is asserted is the behaviour the owner asked for: open tenders are ingested and deduplicated,
amendments, closing-date moves and cancellations are tracked, a damaged or suspicious feed changes
nothing, and a change under a bid that is already moving stops it and tells a human.

Only the network is replaced (``FeedHost`` serves recorded bytes); the fetcher, parser and
database are real. Rows that must *change* are derived from real rows with named column edits.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest

from govbid.db import Database
from govbid.db.scope import platform_scope
from govbid.ingestion.runner import run_ingestion
from govbid.ingestion.sync import RunSummary, run_feed
from govbid.repo import escalations
from govbid.safety import audit

from .conftest import force_stage, make_eligible, shared_execute
from .feeds import (
    NEW_URL,
    OPEN_URL,
    STATUS_URL,
    STATUS_URL_PREVIOUS,
    FeedHost,
    edited,
    load,
    ref,
)

NOW = datetime(2026, 11, 28, 16, 0, tzinfo=UTC)

HEADER, SNAPSHOT = load("open_snapshot_A.csv")
_, STATUS_ROWS = load("status_2026_2027.csv")


def in_scope(rows: list[dict[str, str]], n: int, *, skip: int = 0) -> list[dict[str, str]]:
    picked = [r for r in rows if "CNST" not in r["procurementCategory-categorieApprovisionnement"]]
    return picked[skip : skip + n]


def host_for(rows: list[dict[str, str]] | None = None) -> FeedHost:
    host = FeedHost()
    host.serve(OPEN_URL, HEADER, SNAPSHOT if rows is None else rows)
    host.serve(STATUS_URL, HEADER, STATUS_ROWS)
    host.serve(STATUS_URL_PREVIOUS, HEADER, [])
    header_new, rows_new = load("new_A.csv")
    host.serve(NEW_URL, header_new, rows_new)
    return host


async def ingest(
    db: Database,
    host: FeedHost,
    *,
    feed: str = "open",
    now: datetime = NOW,
    reconcile: bool = True,
) -> list[RunSummary]:
    return await run_ingestion(
        feed=feed,
        reconcile=reconcile,
        trigger="cli",
        requested_by="test",
        db=db,
        fetcher=host.fetcher(),
        now=now,
    )


async def tender(db: Database, reference: str) -> dict[str, Any]:
    row = await db.fetch_one("SELECT * FROM rfps WHERE reference_number = %s", (reference,))
    assert row is not None, f"{reference} was not stored"
    return row


async def events(db: Database, reference: str) -> list[dict[str, Any]]:
    return await db.fetch_all(
        "SELECT e.kind, e.detail FROM tender_events e JOIN rfps r ON r.id = e.rfp_id "
        "WHERE r.reference_number = %s ORDER BY e.id",
        (reference,),
    )


def kinds(evs: list[dict[str, Any]]) -> list[str]:
    return [e["kind"] for e in evs]


async def make_in_flight(
    db: Database, reference: str, *, stage: str = "qualified", autodrive: bool = True
) -> Any:
    rfp = await tender(db, reference)
    await force_stage(db, rfp["id"], stage)
    if autodrive:
        await make_eligible(db, rfp["id"])
    await db.execute(
        "UPDATE bid_state SET autodrive = %s WHERE rfp_id = %s", (autodrive, rfp["id"])
    )
    return rfp["id"]


async def open_escalations(db: Database, rfp_id: Any) -> list[str]:
    rows = await db.fetch_all(
        "SELECT kind FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL ORDER BY kind",
        (rfp_id,),
    )
    return [r["kind"] for r in rows]


# ------------------------------------------------------------------- the first ingest


async def test_first_ingest_stores_every_notice_with_its_history_and_a_bid_where_in_scope(
    db: Database,
):
    host = host_for()
    [summary] = await ingest(db, host, reconcile=False)
    assert summary.status == "succeeded"
    assert summary.counts["rows"] == summary.counts["accepted"] == len(SNAPSHOT)
    assert summary.counts["new"] == len(SNAPSHOT) and summary.counts["rejected"] == 0

    assert await db.fetch_val("SELECT count(*) FROM rfps") == len(SNAPSHOT)
    assert await db.fetch_val("SELECT count(*) FROM tender_versions") == len(SNAPSHOT)
    assert await db.fetch_val("SELECT count(*) FROM tender_events WHERE kind = 'new'") == len(
        SNAPSHOT
    )

    # construction-only notices are kept as facts but never become bids (owner scope)
    out = await db.fetch_val("SELECT count(*) FROM rfps WHERE scope_status = 'out_of_scope'")
    assert out > 0
    assert await db.fetch_val("SELECT count(*) FROM bid_state") == len(SNAPSHOT) - out
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM rfps r JOIN bid_state b ON b.rfp_id = r.id "
            "WHERE r.scope_status = 'out_of_scope'"
        )
        == 0
    )
    assert {
        r["current_stage"] for r in await db.fetch_all("SELECT current_stage FROM bid_state")
    } == {"discovered"}

    # facts from the notice are where later phases will look for them
    sample = await tender(db, ref(SNAPSHOT[0]))
    assert sample["source"] == "canadabuys" and sample["status"] == "active"
    assert sample["feed_state"] == "listed" and sample["first_seen_at"] == NOW
    assert sample["closing_date"] is not None and sample["content_hash"]
    assert isinstance(sample["attachment_urls"], list)

    run = await db.fetch_one("SELECT * FROM feed_runs WHERE id = %s", (summary.run_id,))
    assert run["status"] == "succeeded" and run["http"]["sha256"] and run["finished_at"]
    with platform_scope():  # reading the feed is platform work: it is on the PLATFORM's trail
        [event] = await db.fetch_all(
            "SELECT subject, detail FROM platform_audit_log WHERE event_type = 'ingestion' "
            "ORDER BY seq DESC LIMIT 1"
        )
        assert await db.fetch_all("SELECT * FROM platform_audit_verify()") == []
    assert event["subject"] == summary.run_id and event["detail"]["outcome"] == "succeeded"
    assert await audit.verify_chain(db=db) == []


async def test_nothing_is_driven_or_approved_by_ingesting(db: Database):
    await ingest(db, host_for(), reconcile=False)
    assert await db.fetch_val("SELECT count(*) FROM bid_state WHERE autodrive") == 0
    assert await db.fetch_val("SELECT count(*) FROM jobs") == 0
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 0
    assert await db.fetch_val("SELECT count(*) FROM llm_usage") == 0


# ------------------------------------------------------------------------- dedupe


async def test_reading_the_same_file_again_is_a_cheap_no_op(db: Database):
    host = host_for()
    await ingest(db, host, reconcile=False)
    [second] = await ingest(db, host, reconcile=False)
    assert second.status == "unchanged"
    # the second request carried the ETag, so the server sent no body
    assert host.requests[-1].headers["if-none-match"]
    assert await db.fetch_val("SELECT count(*) FROM rfps") == len(SNAPSHOT)
    assert await db.fetch_val("SELECT count(*) FROM tender_versions") == len(SNAPSHOT)


async def test_the_same_notices_in_a_different_file_are_not_duplicated(db: Database):
    await ingest(db, host_for(), reconcile=False)
    [again] = await ingest(db, host_for(list(reversed(SNAPSHOT))), reconcile=False)
    assert again.status == "succeeded"
    assert again.counts["unchanged"] == len(SNAPSHOT) and "new" not in again.counts
    assert await db.fetch_val("SELECT count(*) FROM rfps") == len(SNAPSHOT)
    assert await db.fetch_val("SELECT count(*) FROM tender_versions") == len(SNAPSHOT)
    assert await db.fetch_val("SELECT count(*) FROM tender_events WHERE kind <> 'new'") == 0


async def test_the_database_itself_refuses_a_second_row_for_one_reference(db: Database):
    await ingest(db, host_for(), reconcile=False)
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db.execute(
            "INSERT INTO rfps (title, reference_number) VALUES ('dup', %s)", (ref(SNAPSHOT[0]),)
        )


async def test_the_new_feed_adds_without_treating_the_rest_as_gone(db: Database):
    await ingest(db, host_for(), reconcile=False)
    _, new_rows = load("new_A.csv")
    [summary] = await ingest(db, host_for(), feed="new", reconcile=False)
    assert summary.status == "succeeded"
    # that notice may or may not be in our subset; either way nothing else was touched
    assert await db.fetch_val("SELECT count(*) FROM rfps WHERE feed_state = 'missing'") == 0
    assert await db.fetch_val("SELECT count(*) FROM rfps") in (
        len(SNAPSHOT),
        len(SNAPSHOT) + len(new_rows),
    )


# ------------------------------------------------------------------------ amendments


def amended_rows(index: int, **changes: str) -> list[dict[str, str]]:
    rows = list(SNAPSHOT)
    rows[index] = edited(rows[index], **changes)
    return rows


async def test_an_amendment_makes_a_new_version_and_records_what_moved(db: Database):
    target = in_scope(SNAPSHOT, 1, skip=2)[0]
    index = SNAPSHOT.index(target)
    await ingest(db, host_for(), reconcile=False)
    before = await tender(db, ref(target))

    new_attachment = "https://canadabuys.canada.ca/documents/pub/att/2026/11/28/addendum-1.pdf"
    rows = amended_rows(
        index,
        amendment="099",
        amended_on="2026-11-28",
        closing="2027-02-02T14:00:00",
        description="Addendum 1: the requirement now includes on-site training.",
        attachments=(target["attachment-piecesJointes-eng"] + "," + new_attachment).lstrip(","),
    )
    [summary] = await ingest(db, host_for(rows), reconcile=False)
    assert summary.counts["amended"] == 1 and summary.counts["unchanged"] == len(SNAPSHOT) - 1

    after = await tender(db, ref(target))
    assert after["amendment_number"] == "099" and after["id"] == before["id"]
    assert after["closing_date"] == datetime(2027, 2, 2, 19, 0, tzinfo=UTC)
    assert new_attachment in after["attachment_urls"]
    assert "on-site training" in after["description"]
    assert after["content_hash"] != before["content_hash"]

    evs = await events(db, ref(target))
    assert kinds(evs) == ["new", "amended", "closing_date_changed"]
    amended = evs[1]["detail"]
    assert amended["material"] is True and amended["to_amendment"] == "099"
    assert {"closing_at", "attachment_urls", "description_en", "amendment_number"} <= set(
        amended["changed_fields"]
    )
    moved = evs[2]["detail"]
    assert moved["direction"] in ("earlier", "later") and moved["to"].startswith("2027-02-02T19:00")

    versions = await db.fetch_all(
        "SELECT amendment_number, record FROM tender_versions WHERE rfp_id = %s ORDER BY id",
        (before["id"],),
    )
    assert [v["amendment_number"] for v in versions] == [
        target["amendmentNumber-numeroModification"],
        "099",
    ]
    assert (
        versions[0]["record"]["closing_at"] != versions[1]["record"]["closing_at"]
    )  # history kept


async def test_a_closing_date_moved_earlier_is_reported_as_earlier(db: Database):
    target = in_scope(SNAPSHOT, 1)[0]
    index = SNAPSHOT.index(target)
    await ingest(db, host_for(), reconcile=False)
    await ingest(
        db,
        host_for(amended_rows(index, amendment="050", closing="2026-12-01T09:00:00")),
        reconcile=False,
    )
    [moved] = [e for e in await events(db, ref(target)) if e["kind"] == "closing_date_changed"]
    assert moved["detail"]["direction"] == "earlier" and moved["detail"]["hours"] < 0


async def test_an_older_amendment_never_overwrites_a_newer_one(db: Database):
    target = in_scope(SNAPSHOT, 1)[0]
    index = SNAPSHOT.index(target)
    await ingest(db, host_for(amended_rows(index, amendment="005")), reconcile=False)
    stale = amended_rows(index, amendment="003", title="An older copy of the notice")
    [summary] = await ingest(db, host_for(stale), reconcile=False)
    assert summary.counts["stale_ignored"] == 1
    kept = await tender(db, ref(target))
    assert kept["amendment_number"] == "005" and "older copy" not in kept["title"]
    assert (
        await db.fetch_val("SELECT count(*) FROM tender_versions WHERE rfp_id = %s", (kept["id"],))
        == 1
    )


async def test_a_change_that_does_not_affect_the_bid_is_recorded_but_not_material(db: Database):
    target = in_scope(SNAPSHOT, 1)[0]
    index = SNAPSHOT.index(target)
    await ingest(db, host_for(), reconcile=False)
    rfp_id = await make_in_flight(db, ref(target), stage="drafting")
    await ingest(
        db, host_for(amended_rows(index, contact_email="new.contact@example.test")), reconcile=False
    )
    [_, amended] = await events(db, ref(target))
    assert amended["detail"]["material"] is False
    assert await open_escalations(db, rfp_id) == []


# ------------------------------------------------- in-flight bids stop for a human


async def test_amending_a_tender_under_an_in_flight_bid_stops_it_and_asks_a_human(db: Database):
    quiet, busy = in_scope(SNAPSHOT, 2, skip=1)
    await ingest(db, host_for(), reconcile=False)
    busy_id = await make_in_flight(db, ref(busy), stage="drafting", autodrive=True)
    quiet_id = (await tender(db, ref(quiet)))["id"]

    rows = list(SNAPSHOT)
    for target in (quiet, busy):
        rows[SNAPSHOT.index(target)] = edited(
            target, amendment="077", description="Scope changed: the contract term is now 5 years."
        )
    [summary] = await ingest(db, host_for(rows), reconcile=False)
    assert summary.counts["escalations"] == 1

    assert await open_escalations(db, busy_id) == [escalations.TENDER_AMENDED]
    assert (
        await db.fetch_val("SELECT autodrive FROM bid_state WHERE rfp_id = %s", (busy_id,)) is False
    )
    # a bid nobody has started is simply updated: nothing to stop
    assert await open_escalations(db, quiet_id) == []

    decision = [
        e
        for e in await audit.list_events(event_type="decision", rfp_id=busy_id, db=db)
        if e["subject"] == "autodrive"
    ]
    assert decision and decision[0]["actor"] == "system:ingestion"
    assert decision[0]["detail"]["enabled"] is False
    [esc] = await escalations.list_escalations(db=db)
    assert esc["raised_by"] == "system:ingestion" and "amended" in esc["reason"]


async def test_a_bid_opted_in_for_driving_counts_as_in_flight_even_at_discovered(db: Database):
    target = in_scope(SNAPSHOT, 1)[0]
    index = SNAPSHOT.index(target)
    await ingest(db, host_for(), reconcile=False)
    rfp_id = await make_in_flight(db, ref(target), stage="discovered", autodrive=True)
    await ingest(
        db,
        host_for(amended_rows(index, amendment="021", notice_type="Request for Information")),
        reconcile=False,
    )
    assert await open_escalations(db, rfp_id) == [escalations.TENDER_AMENDED]


async def test_an_escalation_is_not_duplicated_by_the_next_amendment(db: Database):
    target = in_scope(SNAPSHOT, 1)[0]
    index = SNAPSHOT.index(target)
    await ingest(db, host_for(), reconcile=False)
    rfp_id = await make_in_flight(db, ref(target), stage="review")
    await ingest(
        db, host_for(amended_rows(index, amendment="031", title="Amended once")), reconcile=False
    )
    await ingest(
        db, host_for(amended_rows(index, amendment="032", title="Amended twice")), reconcile=False
    )
    assert await open_escalations(db, rfp_id) == [escalations.TENDER_AMENDED]
    assert await db.fetch_val("SELECT count(*) FROM escalations WHERE rfp_id = %s", (rfp_id,)) == 1


# --------------------------------------------- cancellation, expiry, disappearance


def derived_open_from(status_row: dict[str, str], **changes: str) -> dict[str, str]:
    """An Open notice for a tender the status file reports Cancelled/Expired (the status files only
    hold finished tenders, so the earlier, open state of the same real notice is derived)."""
    base = {
        "status": "Open",
        "amendment": "000",
        "amended_on": "",
        "closing": "2026-12-30T14:00:00",
        "category": "*GD",
    }
    base.update(changes)
    return edited(status_row, **base)


def status_row(kind: str, n: int = 0) -> dict[str, str]:
    return [r for r in STATUS_ROWS if r["tenderStatus-appelOffresStatut-eng"] == kind][n]


async def test_a_tender_that_vanishes_and_is_cancelled_is_cancelled_and_its_bid_stopped(
    db: Database,
):
    cancelled = status_row("Cancelled")
    opened = derived_open_from(cancelled)
    base = [*SNAPSHOT, opened]
    await ingest(db, host_for(base), reconcile=False)
    rfp_id = await make_in_flight(db, ref(opened), stage="qualified", autodrive=True)

    summaries = await ingest(db, host_for(SNAPSHOT), now=NOW + timedelta(hours=1))
    assert [s.feed for s in summaries] == ["open", "status_2026_2027"]
    assert all(s.status == "succeeded" for s in summaries)

    after = await tender(db, ref(opened))
    assert after["status"] == "cancelled" and after["cancelled_at"] == NOW + timedelta(hours=1)
    assert after["feed_state"] == "missing"  # it is no longer listed; the status says why
    # the status file's row is the newest word on the notice, so it is applied as an amendment too
    assert kinds(await events(db, ref(opened))) == [
        "new",
        "missing",
        "amended",
        "closing_date_changed",
        "cancelled",
    ]
    assert await open_escalations(db, rfp_id) == [escalations.TENDER_CANCELLED]
    assert (
        await db.fetch_val("SELECT autodrive FROM bid_state WHERE rfp_id = %s", (rfp_id,)) is False
    )
    # the other tenders were not touched and the status file did not add its unrelated tenders
    assert await db.fetch_val("SELECT count(*) FROM rfps") == len(SNAPSHOT) + 1
    status_run = await db.fetch_one("SELECT * FROM feed_runs WHERE feed = 'status_2026_2027'")
    assert status_run["trigger"] == "reconcile" and status_run["counts"]["rows"] == len(STATUS_ROWS)


async def test_an_expired_status_closes_the_tender(db: Database):
    expired = status_row("Expired")
    opened = derived_open_from(expired)
    await ingest(db, host_for([*SNAPSHOT, opened]), reconcile=False)
    await ingest(db, host_for(SNAPSHOT), now=NOW + timedelta(hours=1))
    after = await tender(db, ref(opened))
    assert after["status"] == "closed" and after["closed_at"] is not None


async def test_a_vanished_tender_whose_closing_time_passed_is_closed_without_a_lookup(db: Database):
    opened = derived_open_from(status_row("Cancelled", 1), closing="2026-11-29T14:00:00")
    await ingest(db, host_for([*SNAPSHOT, opened]), reconcile=False)
    host = host_for(SNAPSHOT)
    await ingest(db, host, now=datetime(2026, 12, 3, 12, 0, tzinfo=UTC))
    after = await tender(db, ref(opened))
    assert after["status"] == "closed" and after["feed_state"] == "listed"
    assert host.count(STATUS_URL) == 0  # nothing was unexplained, so the big file was not read
    closed = [e for e in await events(db, ref(opened)) if e["kind"] == "closed"]
    assert "closing time passed" in closed[0]["detail"]["reason"]


async def test_a_tender_that_vanishes_unexplained_is_missing_and_only_in_flight_bids_escalate(
    db: Database,
):
    quiet, busy = status_row("Cancelled", 2), status_row("Cancelled", 3)
    quiet_open = derived_open_from(quiet)
    busy_open = derived_open_from(busy)
    # make sure the status file does NOT explain them
    host = host_for([*SNAPSHOT, quiet_open, busy_open])
    host.serve(
        STATUS_URL, HEADER, [r for r in STATUS_ROWS if ref(r) not in (ref(quiet), ref(busy))]
    )
    await ingest(db, host, reconcile=False)
    busy_id = await make_in_flight(db, ref(busy_open), stage="drafting")
    quiet_id = (await tender(db, ref(quiet_open)))["id"]

    host2 = host_for(SNAPSHOT)
    host2.serve(
        STATUS_URL, HEADER, [r for r in STATUS_ROWS if ref(r) not in (ref(quiet), ref(busy))]
    )
    await ingest(db, host2, now=NOW + timedelta(hours=1))

    for reference in (ref(quiet_open), ref(busy_open)):
        row = await tender(db, reference)
        assert row["status"] == "active" and row["feed_state"] == "missing"
        assert "missing" in kinds(await events(db, reference))
    assert await open_escalations(db, busy_id) == [escalations.TENDER_MISSING]
    assert await open_escalations(db, quiet_id) == []


async def test_the_status_files_are_not_reread_every_hour_while_something_is_unexplained(
    db: Database,
):
    unexplained = derived_open_from(status_row("Cancelled", 4))
    host = host_for([*SNAPSHOT, unexplained])
    await ingest(db, host, reconcile=False)

    def serve_without(h: FeedHost) -> None:
        h.serve(STATUS_URL, HEADER, [r for r in STATUS_ROWS if ref(r) != ref(unexplained)])

    gone = host_for(SNAPSHOT)
    serve_without(gone)
    await ingest(db, gone, now=NOW + timedelta(hours=1))
    first = gone.count(STATUS_URL)
    assert first == 1

    later = host_for(list(reversed(SNAPSHOT)))  # a changed file, so the open feed is re-applied
    serve_without(later)
    await ingest(db, later, now=NOW + timedelta(hours=2), reconcile=True)
    # (CLI-style runs force the lookup; scheduled ones respect the 6 hour spacing)
    scheduled = host_for(SNAPSHOT)
    serve_without(scheduled)
    await run_ingestion(
        feed="open",
        trigger="schedule",
        db=db,
        fetcher=scheduled.fetcher(),
        now=NOW + timedelta(hours=3),
    )
    assert scheduled.count(STATUS_URL) == 0


async def test_a_tender_that_comes_back_is_noted_and_listed_again(db: Database):
    gone = derived_open_from(status_row("Cancelled", 5))
    host = host_for([*SNAPSHOT, gone])
    host.serve(STATUS_URL, HEADER, [])
    await ingest(db, host, reconcile=False)
    away = host_for(SNAPSHOT)
    away.serve(STATUS_URL, HEADER, [])
    await ingest(db, away, now=NOW + timedelta(hours=1))
    assert (await tender(db, ref(gone)))["feed_state"] == "missing"
    await ingest(db, host_for([*SNAPSHOT, gone]), now=NOW + timedelta(hours=2), reconcile=False)
    assert (await tender(db, ref(gone)))["feed_state"] == "listed"
    assert "reappeared" in kinds(await events(db, ref(gone)))


async def test_a_cancelled_tender_listed_open_again_is_reopened_and_a_human_is_told(db: Database):
    cancelled = status_row("Cancelled", 6)
    opened = derived_open_from(cancelled)
    await ingest(db, host_for([*SNAPSHOT, opened]), reconcile=False)
    rfp_id = await make_in_flight(db, ref(opened), stage="qualified", autodrive=False)
    await ingest(db, host_for(SNAPSHOT), now=NOW + timedelta(hours=1))
    assert (await tender(db, ref(opened)))["status"] == "cancelled"
    await db.execute(
        "UPDATE escalations SET resolved_at = now(), resolved_by = 'test', resolution = 'seen'"
    )

    again = derived_open_from(cancelled, amendment="002", amended_on="2026-11-29")
    await ingest(db, host_for([*SNAPSHOT, again]), now=NOW + timedelta(hours=2), reconcile=False)
    row = await tender(db, ref(opened))
    assert row["status"] == "active" and row["cancelled_at"] is None
    assert "reopened" in kinds(await events(db, ref(opened)))
    assert await open_escalations(db, rfp_id) == [escalations.TENDER_AMENDED]


async def test_notices_for_tenders_we_never_saw_open_are_not_imported(db: Database):
    [summary] = [
        await run_feed(
            "status_2026_2027",
            db=db,
            fetcher=host_for().fetcher(),
            trigger="manual",
            now=NOW,
        )
    ]
    assert summary.status == "succeeded" and summary.counts["ignored_not_open"] == len(STATUS_ROWS)
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 0


# ------------------------------------------------------- fail closed: nothing applied


async def test_a_snapshot_far_smaller_than_the_last_is_refused_whole(db: Database):
    await ingest(db, host_for(), reconcile=False)
    tiny = host_for(SNAPSHOT[:5])
    [summary] = await ingest(db, tiny, now=NOW + timedelta(hours=1), reconcile=False)
    assert summary.status == "failed" and "far fewer" in (summary.error or "")
    # nothing went missing, nothing changed
    assert await db.fetch_val("SELECT count(*) FROM rfps WHERE feed_state = 'missing'") == 0
    assert await db.fetch_val("SELECT count(*) FROM tender_events WHERE kind <> 'new'") == 0
    run = await db.fetch_one("SELECT * FROM feed_runs WHERE id = %s", (summary.run_id,))
    assert run["status"] == "failed" and "far fewer" in run["error"]
    # and the next good snapshot is applied normally
    [ok] = await ingest(db, host_for(), now=NOW + timedelta(hours=2), reconcile=False)
    assert ok.status in ("succeeded", "unchanged")


async def test_a_file_with_many_bad_rows_is_refused_whole_but_one_bad_row_is_just_skipped(
    db: Database,
):
    broken = [edited(r, closing="soon") for r in SNAPSHOT[:10]] + SNAPSHOT[10:]
    [refused] = await ingest(db, host_for(broken), reconcile=False)
    assert refused.status == "failed" and "rejected" in (refused.error or "")
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 0

    one_bad = [edited(SNAPSHOT[0], closing="soon"), *SNAPSHOT[1:]]
    [ok] = await ingest(db, host_for(one_bad), reconcile=False)
    assert ok.status == "succeeded" and ok.counts["rejected"] == 1
    assert await db.fetch_val("SELECT count(*) FROM rfps") == len(SNAPSHOT) - 1
    [reject] = await db.fetch_all("SELECT * FROM feed_rejects WHERE run_id = %s", (ok.run_id,))
    assert reject["reference_number"] == ref(SNAPSHOT[0]) and "closing date" in reject["reason"]


async def test_a_changed_file_format_is_refused_and_says_which_column(db: Database):
    host = FeedHost()
    narrower = [h for h in HEADER if not h.startswith("tenderClosingDate")]
    host.serve(OPEN_URL, narrower, [{h: r[h] for h in narrower} for r in SNAPSHOT])
    [summary] = await ingest(db, host, reconcile=False)
    assert summary.status == "failed" and "tenderClosingDate" in (summary.error or "")
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 0


async def test_an_unreachable_feed_fails_the_run_and_changes_nothing(db: Database):
    host = host_for()
    host.before(OPEN_URL, *[lambda r: httpx.Response(503)] * 8)
    [summary] = await ingest(db, host, reconcile=False)
    assert summary.status == "failed" and "gave up" in (summary.error or "")
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 0
    [ok] = await ingest(db, host_for(), reconcile=False)  # the next run is unaffected
    assert ok.status == "succeeded"


async def test_a_failure_while_applying_rolls_the_whole_feed_back(db: Database, owner_db: Database):
    """A real database error half way through leaves no tender, version, event or bid behind."""
    await owner_db.execute("ALTER TABLE rfps ADD CONSTRAINT boom CHECK (title <> 'EXPLODE')")
    rows = list(SNAPSHOT)
    rows[40] = edited(rows[40], title="EXPLODE")
    [summary] = await ingest(db, host_for(rows), reconcile=False)
    assert summary.status == "failed" and "boom" in (summary.error or "")
    for table in ("rfps", "tender_versions", "tender_events", "bid_state", "feed_rejects"):
        assert await db.fetch_val(f"SELECT count(*) FROM {table}") == 0, table  # noqa: S608
    run = await db.fetch_one("SELECT status, error FROM feed_runs WHERE id = %s", (summary.run_id,))
    assert run["status"] == "failed"


# ------------------------------------------------------------------ run bookkeeping


async def test_two_runs_of_a_feed_cannot_overlap_and_an_abandoned_one_does_not_block(
    db: Database,
):
    await shared_execute(
        db,
        "INSERT INTO feed_runs (feed, url, trigger, requested_by) VALUES ('open', %s, 'cli', 'other')",
        (OPEN_URL,),
    )
    host = host_for()
    [skipped] = await ingest(db, host, reconcile=False)
    assert skipped.status == "skipped" and host.requests == []  # it did not even fetch

    await shared_execute(db, "UPDATE feed_runs SET started_at = now() - interval '2 hours'")
    [ok] = await ingest(db, host, reconcile=False)
    assert ok.status == "succeeded"
    old = await db.fetch_one("SELECT status, error FROM feed_runs WHERE requested_by = 'other'")
    assert old["status"] == "failed" and "abandoned" in old["error"]


async def test_history_is_append_only_but_goes_with_the_tender_when_it_is_deleted(db: Database):
    await ingest(db, host_for(), reconcile=False)
    with platform_scope():  # even platform work cannot rewrite history
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await db.execute("UPDATE tender_versions SET amendment_number = 'x'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await db.execute("UPDATE tender_events SET kind = 'closed'")
    rfp = await tender(db, ref(SNAPSHOT[0]))
    await shared_execute(db, "DELETE FROM rfps WHERE id = %s", (rfp["id"],))
    assert (
        await db.fetch_val("SELECT count(*) FROM tender_versions WHERE rfp_id = %s", (rfp["id"],))
        == 0
    )
    assert await audit.verify_chain(db=db) == []
