"""Phase 8: defects found by an independent review of the code, each pinned so it cannot come back.

1. turning dry-run off (or setting a recipient later) must not silently drop alerts that are still open;
2. a backlog held by the kill switch must not be flushed out as if it were news;
3. a WhatsApp server error does not say the message was not sent, so it is never retried;
4. a source of endless "urgent" events is bounded;
5. a notification that could not be written is reported, not counted as a clean run;
6. a sweep over a long history costs one query for what it already knows, not one transaction each;
7. a person's verdict outranks a fact the system found; outcomes cannot be deleted; the database itself
   refuses to start sending while dry-run or the kill switch is on;
8. one odd row cannot stop later facts being recorded;
9. a crashed advisory job does not put a submitted bid in the human queue, and a worker that lost its lease
   stores nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from govbid.agents.award_intel import AwardIntelAgent
from govbid.config import get_settings
from govbid.db import Database
from govbid.models.enums import PipelineStage
from govbid.orchestrator.hitl import HITLManager
from govbid.orchestrator.worker import Worker
from govbid.repo import approvals, escalations
from govbid.tools import registry  # noqa: F401  (the tool table the intel agent is built from)
from govbid.tracking import deliver, intel, notify, outcomes, sweep

from .conftest import FakeAnthropic, shared_execute, tool_use_message
from .submission_helpers import SinkHandler
from .tracking_helpers import (
    WhatsAppSink,
    alert_email,
    alert_whatsapp,
    deliveries,
    draft,
    go_live,
    kill,
    notifications,
    submitted_bid,
    tracked_bid,
)

pytestmark = pytest.mark.asyncio


def alerts(sink: SinkHandler) -> list:
    return [m for m in sink.messages if b"X-GovBid-Notification" in m.original_content]


# ============================================================ 1. going live does not drop open alerts


async def test_a_rehearsed_alert_is_sent_when_the_owner_goes_live(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await notify.publish([draft("standing", "urgent", title="Still open")], db=db)
    assert (await deliver.deliver_due(db=db)).would_send == 1
    await go_live(db)
    assert (await deliver.deliver_due(db=db)).sent == 1
    assert len(alerts(smtp_sink)) == 1 and (await deliveries(db))[0]["status"] == "sent"


async def test_an_alert_raised_before_a_recipient_was_set_is_sent_once_one_is(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await go_live(db)
    await notify.publish([draft("early", "urgent")], db=db)  # no NOTIFY_EMAIL_TO yet: inbox only
    assert await deliveries(db) == []
    await alert_email(db)
    assert (await deliver.deliver_due(db=db)).sent == 1
    assert len(alerts(smtp_sink)) == 1
    # and a lesser one is still held to the minimum severity
    await notify.publish([draft("minor", "info")], db=db)
    assert (await deliver.deliver_due(db=db)).total() == 0


async def test_only_alerts_fresh_enough_to_matter_are_brought_back(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await notify.publish([draft("old", "urgent")], db=db)
    await deliver.deliver_due(db=db)  # rehearsed
    await go_live(db)
    report = await deliver.deliver_due(db=db, now=datetime.now(UTC) + timedelta(hours=30))
    assert report.sent == 0 and smtp_sink.messages == []
    assert len(await notifications(db)) == 1  # still in the inbox


# ======================================================== 2. a held backlog is not flushed as news


async def test_alerts_held_by_the_kill_switch_are_not_flushed_when_it_lifts_if_they_are_old(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await go_live(db)
    await kill(db)
    await notify.publish([draft("held", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).held
    await kill(db, False)
    report = await deliver.deliver_due(db=db, now=datetime.now(UTC) + timedelta(days=2))
    assert report.suppressed == 1 and smtp_sink.messages == []
    [d] = await deliveries(db)
    assert d["status"] == "suppressed" and "hours old" in d["error"]


async def test_a_warning_about_a_closing_time_is_not_sent_after_it_has_passed(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await go_live(db)
    bid = await tracked_bid(db, hours=3)
    await kill(db)
    await sweep.run(db=db)
    await kill(db, False)
    # three hours later the tender has closed: "closes in 3 h" would be wrong
    report = await deliver.deliver_due(db=db, now=datetime.now(UTC) + timedelta(hours=4))
    assert report.sent == 0 and report.suppressed >= 1
    assert alerts(smtp_sink) == [] and bid["id"]
    assert any("closing time" in (d["error"] or "") for d in await deliveries(db))


async def test_alerts_about_resolved_or_decided_items_are_not_sent_late(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await go_live(db)
    await kill(db)
    esc_bid = await tracked_bid(db, hours=100)
    async with db.transaction() as conn:
        eid = await escalations.raise_escalation(
            conn, rfp_id=esc_bid["id"], kind=escalations.HARD_STOP, reason="x", raised_by="t"
        )
    appr_bid = await tracked_bid(db, hours=100)
    aid = await HITLManager(db).request_approval(
        str(appr_bid["id"]),
        "compliance",
        "ComplianceAgent",
        {},
        stage_from=PipelineStage.DRAFTING,
        stage_to=PipelineStage.REVIEW,
    )
    await sweep.run(db=db)
    await escalations.resolve(eid, resolved_by="ray", resolution="done", db=db)
    row = await approvals.get(aid, db=db)
    await approvals.decide(
        aid, status="rejected", decided_by="ray@example.test", notes="no", db=db
    ) if row else None
    await kill(db, False)
    report = await deliver.deliver_due(db=db)
    errors = " | ".join(d["error"] or "" for d in await deliveries(db))
    assert "has been resolved" in errors and "has been decided" in errors
    assert report.suppressed >= 2


# ================================================================== 3. WhatsApp server errors


async def test_a_whatsapp_server_error_is_unknown_and_never_retried(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    await alert_whatsapp(db)
    await go_live(db)
    await notify.publish([draft("five", "urgent")], db=db)

    report = await _deliver_with_status(whatsapp_sink, 502, db)
    assert report.unknown == 1
    assert (
        await deliver.deliver_due(db=db, now=datetime.now(UTC) + timedelta(hours=1))
    ).total() == 0
    assert (await deliveries(db))[0]["status"] == "unknown"  # and never sent a second time


async def _deliver_with_status(sink: WhatsAppSink, status: int, db: Database):
    """Point the WhatsApp stand-in at a server that answers ``status`` and deliver once."""
    from aiohttp import web

    from .tracking_helpers import free_port

    async def answer(request):
        sink.requests.append({"body": await request.json()})
        return web.Response(status=status, text="boom")

    app = web.Application()
    app.router.add_post("/v21.0/{phone}/messages", answer)
    runner = web.AppRunner(app)
    await runner.setup()
    port = free_port()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    import os

    os.environ["WHATSAPP_API_BASE"] = f"http://127.0.0.1:{port}/v21.0"
    get_settings.cache_clear()
    sink.requests.clear()
    try:
        return await deliver.deliver_due(db=db)
    finally:
        await runner.cleanup()
        os.environ["WHATSAPP_API_BASE"] = f"http://127.0.0.1:{sink.port}/v21.0"
        get_settings.cache_clear()


async def test_a_whatsapp_client_error_is_still_a_refusal_that_may_be_retried(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    await alert_whatsapp(db)
    await go_live(db)
    await notify.publish([draft("four", "urgent")], db=db)
    assert (await _deliver_with_status(whatsapp_sink, 400, db)).retry_later == 1


# ========================================================================= 4. a bounded flood


async def test_a_source_of_endless_urgent_events_is_bounded(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db, NOTIFY_MAX_EXTERNAL_PER_DAY="2")
    await go_live(db)
    await notify.publish([draft(f"u{i}", "urgent") for i in range(14)], db=db)
    report = await deliver.deliver_due(db=db, limit=50)
    assert report.sent == 2 * deliver.URGENT_CEILING_FACTOR and report.suppressed == 4
    assert len(await notifications(db)) == 14  # every one is in the inbox
    assert len(alerts(smtp_sink)) == 10


# ============================================================ 5. failed writes are not a clean run


async def test_a_notification_that_could_not_be_written_is_reported(db: Database, monkeypatch):
    bid = await tracked_bid(db, hours=2)
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn, rfp_id=bid["id"], kind=escalations.HARD_STOP, reason="x", raised_by="t"
        )
    real = notify._insert

    async def flaky(conn, d, settings):
        if d.kind == "escalation":
            raise psycopg.errors.OperationalError("disk full")
        return await real(conn, d, settings)

    monkeypatch.setattr(notify, "_insert", flaky)
    report = await sweep.run(db=db)
    assert any("could not be written" in e for e in report.errors)
    assert {n["kind"] for n in await notifications(db)} == {"deadline"}  # the others were not lost
    monkeypatch.setattr(notify, "_insert", real)
    again = await sweep.run(db=db)
    assert again.errors == [] and {n["kind"] for n in await notifications(db)} >= {"escalation"}


# ================================================================== 6. a long history is cheap


async def test_drafts_that_already_exist_cost_no_transactions(db: Database, monkeypatch):
    await notify.publish([draft(f"k{i}") for i in range(20)], db=db)

    def refuse():
        raise AssertionError("publish opened a transaction for something it already had")

    monkeypatch.setattr(db, "transaction", refuse)
    failures: list[str] = []
    assert await notify.publish([draft(f"k{i}") for i in range(20)], db=db, failures=failures) == []
    assert failures == []  # nothing was attempted, so nothing failed


# ============================================================ 7. verdicts, deletion, the database


async def test_a_persons_verdict_outranks_a_feed_cancellation_whatever_the_dates(db: Database):
    bid = await submitted_bid(db)
    await outcomes.record(
        bid["id"],
        kind="won",
        recorded_by="ray@example.test",
        note="award letter received",
        occurred_at=datetime.now(UTC) - timedelta(days=3),
        db=db,
    )
    await shared_execute(
        db,
        "INSERT INTO tender_events (rfp_id, kind, detail) VALUES (%s, 'cancelled', '{}')",
        (bid["id"],),
    )
    await outcomes.detect(db=db)  # a LATER cancellation fact
    state = await outcomes.status(bid["id"], db=db)
    assert state["state"] == "won"
    assert len(await outcomes.timeline(bid["id"], db=db)) == 2  # but both are on the record


async def test_outcomes_cannot_be_deleted(db: Database):
    bid = await submitted_bid(db)
    row = await outcomes.record(bid["id"], kind="note", recorded_by="ray", note="x", db=db)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute("DELETE FROM bid_outcomes WHERE id = %s", (row["id"],))


async def test_the_database_itself_refuses_to_start_sending_while_dry_run_or_killed(
    db: Database, monkeypatch, smtp_sink
):
    await alert_email(db)
    await notify.publish([draft("db", "urgent")], db=db)
    start = "UPDATE notification_deliveries SET status = 'sending', attempts = attempts + 1"
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="dry-run"):
        await db.execute(start)  # dry-run is on by default
    await go_live(db)
    await kill(db)
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="kill switch"):
        await db.execute(start)
    await kill(db, False)
    await db.execute(start)  # live and not killed: allowed
    assert (await deliveries(db))[0]["status"] == "sending"


async def test_only_a_rehearsal_can_be_queued_again(db: Database, monkeypatch, smtp_sink):
    await alert_email(db)
    await notify.publish([draft("re", "urgent")], db=db)
    await deliver.deliver_due(db=db)  # would_send
    await db.execute("UPDATE notification_deliveries SET status = 'pending'")  # allowed
    await db.execute("UPDATE notification_deliveries SET status = 'would_send'")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute("UPDATE notification_deliveries SET status = 'sent'")


# ============================================================ 8. one odd row does not stop the rest


async def award(db: Database, solicitation: str, value: str = "5000") -> None:
    await shared_execute(
        db,
        "INSERT INTO awards (solicitation_number, vendor_name, award_value, source) "
        "VALUES (%s, 'V Ltd', %s::numeric, 'pspc')",
        (solicitation, value),
    )


async def test_a_not_a_number_award_value_does_not_block_later_facts(db: Database):
    bid = await submitted_bid(db, solicitation_number="SOL-NAN")
    await award(db, "SOL-NAN", "NaN")
    await award(db, "SOL-NAN", "1234")
    failures: list[str] = []
    assert await outcomes.detect(db=db, failures=failures) == 2 and failures == []
    values = sorted(
        str(a["award_value"]) for a in (await outcomes.status(bid["id"], db=db))["award_notices"]
    )
    assert values == ["1234.0", "None"]


async def test_a_fact_that_cannot_be_recorded_is_reported_and_the_rest_still_are(
    db: Database, monkeypatch
):
    await submitted_bid(db, solicitation_number="SOL-A")
    await submitted_bid(db, solicitation_number="SOL-B")
    await award(db, "SOL-A")
    await award(db, "SOL-B")
    real = outcomes.audit.record
    calls = {"n": 0}

    async def fail_once(*a, **kw):
        if kw.get("subject") and calls["n"] == 0 and kw.get("detail", {}).get("outcome_fact"):
            calls["n"] += 1
            raise RuntimeError("audit store hiccup")
        return await real(*a, **kw)

    monkeypatch.setattr(outcomes.audit, "record", fail_once)
    failures: list[str] = []
    assert await outcomes.detect(db=db, failures=failures) == 1 and len(failures) == 1
    report = await sweep.run(db=db)  # the failed one is tried again on the next pass
    assert report.new_facts == 1 and report.errors == []


async def test_facts_already_recorded_are_not_read_again(db: Database):
    await submitted_bid(db, solicitation_number="SOL-ONCE")
    await award(db, "SOL-ONCE")
    assert await outcomes.detect(db=db) == 1
    rows = await db.fetch_all(
        "EXPLAIN SELECT a.id FROM awards a WHERE NOT EXISTS "
        "(SELECT 1 FROM bid_outcomes o WHERE o.dedupe_key = 'award:' || a.id)"
    )
    assert (
        rows
    )  # the query form used by detect() is valid SQL, and a second pass finds nothing new:
    assert await outcomes.detect(db=db) == 0


# ========================================================== 9. the advisory job fails gracefully


def wire(monkeypatch: pytest.MonkeyPatch, script: list) -> FakeAnthropic:
    fake = FakeAnthropic(script)
    original = AwardIntelAgent.__init__

    def init(self: AwardIntelAgent) -> None:
        original(self)
        self.client = fake

    monkeypatch.setattr(AwardIntelAgent, "__init__", init)
    return fake


async def test_a_worker_that_lost_its_lease_stores_nothing(db: Database, llm_env, monkeypatch):
    bid = await submitted_bid(db)
    package = {
        "bid_id": str(bid["id"]),
        "strategic_insights": "x",
        "data_as_of": "2026-10-31",
    }
    wire(monkeypatch, [tool_use_message("submit_result", package)])

    async def lost() -> bool:
        return False

    result = await intel.run(bid["id"], requested_by="user:ray", db=db, still_mine=lost)
    assert result.outcome == "lease_lost"
    assert await db.fetch_val("SELECT count(*) FROM bid_intel") == 0


async def test_a_crashing_intel_job_finishes_without_putting_the_bid_in_the_human_queue(
    db: Database, llm_env, monkeypatch
):
    bid = await submitted_bid(db)
    await intel.request(bid["id"], requested_by="user:ray", db=db)

    async def crash(*a, **kw):
        raise RuntimeError("the engine fell over")

    monkeypatch.setattr(intel, "run", crash)
    outcomes_seen = []
    for _ in range(6):
        await db.execute(
            "UPDATE jobs SET run_after = now() - interval '1 minute' WHERE status = 'queued'"
        )
        report = await Worker(db=db).tick()
        if report is None:
            break
        outcomes_seen.append(report.outcome)
    assert outcomes_seen[-1] == "failed"
    job = await db.fetch_one("SELECT status, outcome FROM jobs WHERE kind = 'intel'")
    assert (job["status"], job["outcome"]) == ("succeeded", "failed")
    assert await db.fetch_val("SELECT count(*) FROM escalations") == 0


# ================================================== gaps the mutation checks found in the tests above


async def test_the_claim_itself_rereads_the_kill_switch(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    """Between the loop looking and a delivery being claimed the switch can be thrown. The claim must see it."""
    await alert_email(db)
    await go_live(db)
    await notify.publish([draft("race", "urgent")], db=db)
    await kill(db)
    # call the single-delivery step directly, as the loop would after its own (earlier) look
    result = await deliver._one(db, get_settings(), datetime.now(UTC), None)
    assert result is None and smtp_sink.messages == []
    [d] = await deliveries(db)
    assert d["status"] == "pending" and d["attempts"] == 0


async def test_a_closing_time_moved_within_one_threshold_still_raises_a_new_reminder(db: Database):
    from govbid.tracking import deadlines

    from .tracking_helpers import set_closing

    bid = await tracked_bid(db, hours=20)
    first = await deadlines.scan(db=db)
    assert len(await notify.publish(first, db=db)) == 1
    await set_closing(db, bid["id"], 22)  # a different date, the same "within 24 h" band
    second = await deadlines.scan(db=db)
    assert len(second) == 1 and second[0].dedupe_key != first[0].dedupe_key
    assert len(await notify.publish(second, db=db)) == 1


async def test_a_buyer_cancellation_a_person_recorded_themselves_is_not_announced_back_to_them(
    db: Database,
):
    from govbid.tracking import events

    bid = await submitted_bid(db)
    await outcomes.record(
        bid["id"],
        kind="buyer_cancelled",
        recorded_by="ray@example.test",
        note="buyer emailed me",
        db=db,
    )
    assert await events.outcome_facts(db, get_settings(), datetime.now(UTC)) == []
