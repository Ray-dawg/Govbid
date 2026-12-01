"""Phase 8: what a person is told, worked out from the state of the database.

Each scan is level-triggered: run it any number of times and each thing is said once. The submission alerts
come from the REAL Phase 7 flows (a rehearsal, a live send, a hand-off, a refused send, a send of unknown
outcome) against the loopback SMTP server; nothing is faked on the way to the inbox.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from govbid.config import get_settings
from govbid.db import Database, Jsonb
from govbid.models.enums import PipelineStage
from govbid.orchestrator.hitl import HITLManager
from govbid.orchestrator.worker import Worker
from govbid.repo import escalations
from govbid.tracking import events, notify, outcomes, sweep

from .conftest import make_bid, shared_execute
from .submission_helpers import SinkHandler, approve, ask_for_release, make_ready_bid
from .tracking_helpers import (
    alert_email,
    deliveries,
    go_live,
    kill,
    notifications,
    set_closing,
    submitted_bid,
    tracked_bid,
)

pytestmark = pytest.mark.asyncio

RAY = "ray@example.test"


async def run(scan, db: Database, now: datetime | None = None):
    return await scan(db, get_settings(), now or datetime.now(UTC))


async def raise_item(db: Database, bid, kind=escalations.HARD_STOP, reason="a reason"):
    async with db.transaction() as conn:
        return await escalations.raise_escalation(
            conn, rfp_id=bid["id"], kind=kind, reason=reason, raised_by="test"
        )


# ============================================================================ the human queue


async def test_an_open_escalation_is_an_alert_until_it_is_resolved(db: Database):
    bid = await tracked_bid(db, hours=50)
    eid = await raise_item(db, bid, reason="clearance required\r\nBcc: x@evil.example")
    [d] = await run(events.escalations, db)
    assert (
        d.kind == "escalation" and d.severity == "attention" and d.dedupe_key == f"escalation:{eid}"
    )
    assert "\r" not in d.body and "will not move until a person resolves it" in d.body
    await escalations.resolve(eid, resolved_by=RAY, resolution="decided", db=db)
    assert await run(events.escalations, db) == []


@pytest.mark.parametrize(
    "kind",
    [
        escalations.SUBMISSION_FAILED,
        escalations.SUBMISSION_UNCERTAIN,
        escalations.SUBMISSION_TOO_LATE,
        escalations.TENDER_CANCELLED,
        escalations.TENDER_CLOSED,
    ],
)
async def test_the_escalations_that_cost_a_bid_are_urgent(db: Database, kind: str):
    bid = await tracked_bid(db, hours=50)
    await raise_item(db, bid, kind=kind)
    assert (await run(events.escalations, db))[0].severity == "urgent"


async def test_a_pending_approval_is_an_alert_and_urgent_near_closing(db: Database):
    far = await tracked_bid(db, hours=100)
    near = await tracked_bid(db, hours=10)
    for bid in (far, near):
        await HITLManager(db).request_approval(
            str(bid["id"]),
            "compliance",
            "ComplianceAgent",
            {},
            stage_from=PipelineStage.DRAFTING,
            stage_to=PipelineStage.REVIEW,
        )
    by_bid = {str(d.rfp_id): d for d in await run(events.approvals, db)}
    assert by_bid[str(far["id"])].severity == "attention"
    assert by_bid[str(near["id"])].severity == "urgent"
    assert "review of the draft" in by_bid[str(far["id"])].title
    assert "closes in" in by_bid[str(near["id"])].body


# ============================================================================== the tender itself


async def add_event(db: Database, bid, kind: str, detail: dict | None = None, age_hours: float = 0):
    await shared_execute(
        db,
        "INSERT INTO tender_events (rfp_id, kind, detail, created_at) VALUES (%s, %s, %s, %s)",
        (bid["id"], kind, Jsonb(detail or {}), datetime.now(UTC) - timedelta(hours=age_hours)),
    )


async def test_a_closing_time_moved_earlier_is_urgent_and_later_is_not(db: Database):
    a = await tracked_bid(db, hours=100)
    b = await tracked_bid(db, hours=100)
    await add_event(db, a, "closing_date_changed", {"direction": "earlier", "from": "x", "to": "y"})
    await add_event(db, b, "closing_date_changed", {"direction": "later", "from": "x", "to": "y"})
    by_bid = {str(d.rfp_id): d for d in await run(events.tender_changes, db)}
    assert (
        by_bid[str(a["id"])].severity == "urgent" and "moved earlier" in by_bid[str(a["id"])].body
    )
    assert by_bid[str(b["id"])].severity == "attention"


async def test_a_wording_only_amendment_is_in_the_inbox_not_an_alert(db: Database):
    bid = await tracked_bid(db, hours=100)
    await add_event(
        db, bid, "amended", {"to_amendment": "2", "changed_fields": ["title"], "material": False}
    )
    await add_event(
        db,
        bid,
        "amended",
        {"to_amendment": "3", "changed_fields": ["description", "closing"], "material": True},
    )
    drafts = {d.detail["tender_event_id"]: d for d in await run(events.tender_changes, db)}
    quiet, loud = sorted(drafts.values(), key=lambda d: d.detail["tender_event_id"])
    assert (quiet.severity, loud.severity) == ("info", "attention")
    assert "amendment 3" in loud.body and "description, closing" in loud.body


async def test_a_change_after_you_submitted_is_urgent_because_the_buyer_may_expect_an_update(
    db: Database,
):
    bid = await submitted_bid(db)
    await add_event(db, bid, "amended", {"to_amendment": "4", "material": True})
    [d] = await run(events.tender_changes, db)
    assert d.severity == "urgent" and "already submitted a bid" in d.body


async def test_cancelled_and_closed_tenders(db: Database):
    live = await tracked_bid(db, hours=100)
    done = await submitted_bid(db)
    await add_event(db, live, "cancelled")
    await add_event(db, live, "closed")
    await add_event(db, done, "closed")
    by = {
        (str(d.rfp_id), d.detail["event"]): d.severity for d in await run(events.tender_changes, db)
    }
    assert by[(str(live["id"]), "cancelled")] == "urgent"
    assert by[(str(live["id"]), "closed")] == "urgent"  # closed with the bid unsent
    assert by[(str(done["id"]), "closed")] == "info"  # closed after we submitted: expected


async def test_changes_to_a_bid_nobody_started_and_old_changes_are_not_alerts(db: Database):
    fresh = await tracked_bid(db, hours=100, stage="discovered")
    old = await tracked_bid(db, hours=100)
    await add_event(db, fresh, "amended", {"material": True})
    await add_event(db, old, "amended", {"material": True}, age_hours=24 * 10)
    assert await run(events.tender_changes, db) == []


# =============================================================================== submissions (real)


async def one(scan, db: Database, status: str | None = None):
    drafts = await run(scan, db)
    if status is not None:
        drafts = [d for d in drafts if d.detail.get("status") == status]
    assert len(drafts) == 1, [d.title for d in drafts]
    return drafts[0]


async def test_a_rehearsal_says_so_and_that_nothing_was_sent(db: Database, smtp_sink: SinkHandler):
    bid = await make_ready_bid(db)  # dry-run is on
    await approve(db, await ask_for_release(db, bid["id"]))
    await Worker(db=db).tick()
    d = await one(events.submissions, db, "rehearsed")
    assert d.severity == "info" and "NOT sent" in d.body and smtp_sink.messages == []


async def test_a_sent_bid_says_it_was_accepted_by_our_server_not_received_by_the_buyer(
    db: Database, smtp_sink: SinkHandler
):
    bid = await make_ready_bid(db)
    await go_live(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await Worker(db=db).tick()
    d = await one(events.submissions, db, "sent")
    assert d.severity == "attention" and "bids@dept.gc.ca" in d.body
    assert "not receipt by the buyer" in d.body and "your approval" in d.body


async def test_a_package_for_a_portal_tells_you_to_submit_it_by_hand(
    db: Database, smtp_sink: SinkHandler
):
    bid = await make_ready_bid(db, label="ARIBA")
    await go_live(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await Worker(db=db).tick()
    d = await one(events.submissions, db, "awaiting_confirmation")
    assert d.severity == "urgent" and "submit yourself" in d.body and "closes in" in d.body
    assert smtp_sink.messages == []


async def test_a_refused_send_is_urgent_and_says_nothing_was_sent(
    db: Database, smtp_sink: SinkHandler
):
    smtp_sink.mode = "refuse_rcpt"
    bid = await make_ready_bid(db)
    await go_live(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await Worker(db=db).tick()
    d = await one(events.submissions, db, "failed")
    assert d.severity == "urgent" and "nothing was sent" in d.body


async def test_a_send_of_unknown_outcome_is_urgent_and_says_it_will_not_be_repeated(
    db: Database, smtp_sink: SinkHandler
):
    smtp_sink.mode = "hang"
    bid = await make_ready_bid(db)
    await go_live(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await Worker(db=db).tick()
    d = await one(events.submissions, db, "unknown")
    assert d.severity == "urgent" and "will NOT be sent again" in d.body


# ======================================================================== after the bid is in


async def sent_by_email(db: Database, smtp_sink: SinkHandler) -> dict:
    bid = await make_ready_bid(db)
    await go_live(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await Worker(db=db).tick()
    return bid


async def test_no_acknowledgement_after_a_day_is_raised_while_the_tender_is_still_open(
    db: Database, smtp_sink: SinkHandler
):
    bid = await sent_by_email(db, smtp_sink)
    sent_at = (await db.fetch_one("SELECT finished_at FROM submissions"))["finished_at"]
    assert await run(events.missing_acknowledgements, db, sent_at + timedelta(hours=23)) == []
    [d] = await run(events.missing_acknowledgements, db, sent_at + timedelta(hours=25))
    assert d.severity == "urgent" and "still open" in d.body and "send it again by hand" in d.body
    # once the tender has closed there is nothing left to resend: still raised, less shouty
    await set_closing(db, bid["id"], -5)
    [late] = await run(events.missing_acknowledgements, db, sent_at + timedelta(hours=25))
    assert late.severity == "attention" and "still open" not in late.body


async def test_an_acknowledgement_silences_it(db: Database, smtp_sink: SinkHandler):
    bid = await sent_by_email(db, smtp_sink)
    sent_at = (await db.fetch_one("SELECT finished_at FROM submissions"))["finished_at"]
    await outcomes.record(bid["id"], kind="acknowledged", recorded_by=RAY, reference="A-1", db=db)
    assert await run(events.missing_acknowledgements, db, sent_at + timedelta(hours=48)) == []


async def test_a_bid_handed_in_by_hand_is_not_chased_for_an_acknowledgement(
    db: Database, smtp_sink: SinkHandler
):
    from govbid.submission import service

    bid = await make_ready_bid(db, label="ARIBA")
    await go_live(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await Worker(db=db).tick()
    await service.confirm(bid["id"], reference="Ariba #1", confirmed_by=RAY, db=db)
    assert (
        await run(events.missing_acknowledgements, db, datetime.now(UTC) + timedelta(days=3)) == []
    )


async def test_a_follow_up_after_a_month_without_an_outcome(db: Database):
    quiet = await submitted_bid(db)
    done = await submitted_bid(db)
    for bid in (quiet, done):
        await set_closing(db, bid["id"], -24 * 40)
    await outcomes.record(done["id"], kind="lost", recorded_by=RAY, note="notice read", db=db)
    drafts = await run(events.outcome_followups, db)
    assert [str(d.rfp_id) for d in drafts] == [str(quiet["id"])]
    assert "over 30 days ago" in drafts[0].body
    await set_closing(db, quiet["id"], -24 * 10)  # only ten days ago: too soon
    assert await run(events.outcome_followups, db) == []


async def test_a_system_found_fact_is_an_alert_a_persons_own_entry_is_not(db: Database):
    bid = await submitted_bid(db, solicitation_number="SOL-1")
    await shared_execute(
        db,
        "INSERT INTO awards (solicitation_number, vendor_name, award_value, source) "
        "VALUES ('SOL-1', 'Rival Ltd.', 5000, 'pspc')",
    )
    await outcomes.detect(db=db)
    await outcomes.record(bid["id"], kind="note", recorded_by=RAY, note="I looked", db=db)
    [d] = await run(events.outcome_facts, db)
    assert d.kind == "award_notice" and "Rival Ltd." in d.body
    assert (
        "not a verdict" in d.body and "does NOT match our legal name" not in d.body
    )  # no name to compare
    assert "could not compare" in d.body


async def test_a_buyer_cancellation_after_submission_is_urgent(db: Database):
    bid = await submitted_bid(db)
    await add_event(db, bid, "cancelled")
    await outcomes.detect(db=db)
    [d] = await run(events.outcome_facts, db)
    assert d.severity == "urgent" and "cancelled" in d.title.lower()


async def test_intel_being_ready_is_an_info_alert(db: Database):
    bid = await submitted_bid(db)
    await db.execute(
        "INSERT INTO bid_intel (rfp_id, package, model, requested_by) VALUES (%s, %s, 'm', 'ray')",
        (bid["id"], Jsonb({"bid_id": str(bid["id"])})),
    )
    [d] = await run(events.intel_ready, db)
    assert d.severity == "info" and "nothing uses it" in d.body


# ============================================================================== the whole sweep


async def test_the_sweep_tells_you_each_thing_once(db: Database):
    bid = await tracked_bid(db, hours=20)
    await raise_item(db, bid)
    first = await sweep.run(db=db)
    assert first.notifications >= 2 and first.errors == []
    kinds = {n["kind"] for n in await notifications(db)}
    assert {"deadline", "escalation"} <= kinds
    again = await sweep.run(db=db)
    assert again.notifications == 0 and again.errors == []


async def test_the_inbox_keeps_filling_while_the_kill_switch_is_on_but_nothing_leaves(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await go_live(db)
    await kill(db)
    bid = await tracked_bid(db, hours=2)
    await raise_item(db, bid)
    report = await sweep.run(db=db)
    assert report.notifications >= 2 and report.delivery.held
    assert smtp_sink.messages == []
    assert {d["status"] for d in await deliveries(db)} == {"pending"}


async def test_a_scan_that_breaks_does_not_silence_the_others(db: Database, monkeypatch):
    bid = await tracked_bid(db, hours=20)
    await raise_item(db, bid)

    async def broken(db, settings, now):
        raise RuntimeError("scan exploded")

    monkeypatch.setattr(
        events, "ALL", (broken, *[f for f in events.ALL if f.__name__ != "approvals"])
    )
    report = await sweep.run(db=db)
    assert any("scan exploded" in e for e in report.errors)
    assert {n["kind"] for n in await notifications(db)} >= {"deadline", "escalation"}


async def test_dry_run_sweeps_record_what_would_have_been_sent(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    bid = await tracked_bid(db, hours=2)
    report = await sweep.run(db=db)
    assert report.delivery.would_send >= 1 and report.delivery.sent == 0
    assert smtp_sink.messages == []
    assert str(bid["id"])
    assert {d["status"] for d in await deliveries(db)} == {"would_send"}


async def test_live_sweeps_send_each_alert_exactly_once(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await go_live(db)
    await tracked_bid(db, hours=2)
    first = await sweep.run(db=db)
    second = await sweep.run(db=db)
    third = await sweep.run(db=db)
    assert first.delivery.sent == 1 and second.delivery.total() == 0 and third.delivery.total() == 0
    assert (
        len([m for m in smtp_sink.messages if b"X-GovBid-Notification" in m.original_content]) == 1
    )


async def test_a_worker_runs_the_sweep_but_not_on_every_tick(db: Database, monkeypatch):
    await tracked_bid(db, hours=2)
    worker = Worker(db=db)
    calls = []
    real = sweep.run

    async def counting(**kw):
        calls.append(1)
        return await real(**kw)

    monkeypatch.setattr(sweep, "run", counting)
    await worker.tick()
    await worker.tick()
    await worker.tick()
    assert len(calls) == 1  # throttled to TRACKING_SWEEP_SECONDS
    assert any(n["kind"] == "deadline" for n in await notifications(db))
    await worker.track(force=True)
    assert len(calls) == 2


async def test_an_uninteresting_database_produces_no_noise(db: Database):
    await make_bid(db)  # discovered, nothing happening
    report = await sweep.run(db=db)
    assert report.notifications == 0 and report.errors == []
    assert notify.SEVERITIES  # (the module is importable and the sweep is quiet)
