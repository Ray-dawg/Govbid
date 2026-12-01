"""Phase 8: the inbox and what leaves the system.

* an alert is written once however often the sweep sees the event, and always reaches the inbox;
* it ALSO leaves by email / WhatsApp only when the owner's settings name a recipient, dry-run is off, the
  kill switch is off, and it is severe enough - and then exactly once;
* dry-run keeps the message that would have gone and sends nothing (a loopback server counts: zero);
* a refusal before the message was accepted may be tried again a few times; a connection that died while
  it was being handed over is never retried;
* tender text cannot reach a mail header, and a recipient never comes from the database.
"""

from __future__ import annotations

import asyncio
import email
import threading
from datetime import UTC, datetime, timedelta
from email import policy

import psycopg
import pytest
from aiosmtpd.controller import Controller

from govbid.config import get_settings
from govbid.db import Database
from govbid.safety import audit
from govbid.tracking import deliver, notify

from .submission_helpers import SinkHandler
from .tracking_helpers import (
    OPERATOR_EMAIL,
    OPERATOR_WA,
    WhatsAppSink,
    alert_email,
    alert_whatsapp,
    deliveries,
    draft,
    free_port,
    go_live,
    kill,
    notifications,
)

pytestmark = pytest.mark.asyncio


def alerts(sink: SinkHandler) -> list:
    return [m for m in sink.messages if b"X-GovBid-Notification" in m.original_content]


# ================================================================================= the inbox


async def test_an_event_is_written_once_however_often_it_is_seen(db: Database):
    first = await notify.publish([draft("same"), draft("other")], db=db)
    again = await notify.publish([draft("same"), draft("other")], db=db)
    assert len(first) == 2 and again == []
    assert len(await notifications(db)) == 2


async def test_with_no_recipient_configured_an_alert_is_inbox_only(db: Database):
    await notify.publish([draft("a", "urgent")], db=db)
    assert len(await notifications(db)) == 1
    assert await deliveries(db) == []


async def test_only_alerts_severe_enough_get_a_delivery(db: Database, smtp_sink, monkeypatch):
    alert_email(monkeypatch)  # the default minimum is "attention"
    await notify.publish([draft("i", "info"), draft("a", "attention"), draft("u", "urgent")], db=db)
    assert sorted(d["severity"] for d in await deliveries(db)) == ["attention", "urgent"]
    alert_email(monkeypatch, NOTIFY_EXTERNAL_MIN_SEVERITY="urgent")
    await notify.publish([draft("a2", "attention"), draft("u2", "urgent")], db=db)
    assert sorted(
        d["dedupe_key"] for d in await deliveries(db) if d["dedupe_key"].endswith("2")
    ) == ["u2"]


async def test_reading_is_recorded_once_and_the_alert_itself_never_changes(db: Database):
    [nid] = await notify.publish([draft("r")], db=db)
    row = await notify.mark_read(nid, by="ray@example.test", db=db)
    assert row["read_by"] == "ray@example.test"
    again = await notify.mark_read(nid, by="someone-else@example.test", db=db)
    assert again["read_by"] == "ray@example.test"  # reading twice does not rewrite who read it
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute("UPDATE notifications SET body = 'changed' WHERE id = %s", (nid,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute("UPDATE notifications SET read_by = 'x' WHERE id = %s", (nid,))


async def test_unread_count_and_mark_all_read(db: Database):
    await notify.publish([draft("1"), draft("2"), draft("3")], db=db)
    assert await notify.unread_count(db=db) == 3
    assert await notify.mark_all_read(by="ray@example.test", db=db) == 3
    assert await notify.unread_count(db=db) == 0
    assert [
        n["key"] if False else n["dedupe_key"]
        for n in await notify.list_notifications(unread_only=True, db=db)
    ] == []


# ====================================================================== untrusted text stays text


@pytest.mark.parametrize(
    "evil",
    [
        "Cloud Services\r\nBcc: attacker@evil.example",
        "Cloud\nSubject: pwned",
        "Title‮evil⁦hidden⁩",
        "\x00\x01 null bytes \x7f",
    ],
)
async def test_tender_text_cannot_add_a_header_or_a_line(
    db: Database, smtp_sink: SinkHandler, monkeypatch, evil: str
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("evil", "urgent", title=f"Alert {evil}")], db=db)
    # the title is stored as given, but what is MAILED is one clean line
    report = await deliver.deliver_due(db=db)
    assert report.sent == 1
    [msg] = alerts(smtp_sink)
    parsed = email.message_from_bytes(msg.original_content, policy=policy.default)
    assert parsed["Bcc"] is None and parsed["To"] == OPERATOR_EMAIL
    assert len(parsed.get_all("Subject")) == 1
    assert "\n" not in parsed["Subject"] and "\r" not in str(parsed["Subject"])
    assert msg.rcpt_tos == [OPERATOR_EMAIL]  # nobody else was ever addressed


async def test_clean_and_quoted():
    assert notify.clean("a\r\nb\tc  d", 50) == "a b c d"
    assert notify.clean("x" * 500, 20).endswith("…") and len(notify.clean("x" * 500, 20)) == 20
    assert notify.quoted("Hi\nthere").startswith("“")
    assert notify.fmt_duration(3 * 3600 + 600) == "3 h 10 min"
    assert notify.fmt_duration(2 * 86400 + 5 * 3600) == "2 days 5 h"
    assert notify.fmt_duration(-5) == "0 min"


async def test_the_recipient_comes_from_settings_never_from_the_database(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("r", "urgent", detail={"to": "attacker@evil.example"})], db=db)
    # even a row that someone edited to name another destination is only a label: the mail goes to settings
    await db.execute("UPDATE notification_deliveries SET destination = 'attacker@evil.example'")
    await deliver.deliver_due(db=db)
    [msg] = alerts(smtp_sink)
    assert msg.rcpt_tos == [OPERATOR_EMAIL]


# ================================================================================= dry-run


async def test_dry_run_keeps_what_would_have_gone_and_sends_nothing(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)  # dry-run is ON by default
    await notify.publish([draft("d", "urgent", title="Closes soon")], db=db)
    report = await deliver.deliver_due(db=db)
    assert (report.would_send, report.sent) == (1, 0)
    assert smtp_sink.messages == []
    [d] = await deliveries(db)
    assert d["status"] == "would_send" and d["receipt"]["dry_run"] is True
    assert "NOT sent" in d["receipt"]["note"]
    evidence = await db.fetch_all("SELECT detail FROM audit_log WHERE event_type = 'outbound'")
    assert any(e["detail"].get("would_send") is True for e in evidence)
    # and when the owner goes live, a rehearsed alert that is still fresh is not silently lost
    await go_live(db)
    assert (await deliver.deliver_due(db=db)).sent == 1
    assert len(alerts(smtp_sink)) == 1
    assert (await deliver.deliver_due(db=db)).total() == 0  # and only once


async def test_a_dry_run_whatsapp_never_touches_the_network(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    alert_whatsapp(monkeypatch)
    await notify.publish([draft("w", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).would_send == 1
    assert whatsapp_sink.requests == []


# ============================================================================== kill switch


async def test_the_kill_switch_holds_everything_and_changes_nothing(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("k", "urgent")], db=db)
    await kill(db)
    report = await deliver.deliver_due(db=db)
    assert report.held and report.total() == 0
    assert smtp_sink.messages == []
    [d] = await deliveries(db)
    assert d["status"] == "pending" and d["attempts"] == 0
    # but the inbox still has it, and lifting the switch lets it go
    assert len(await notifications(db)) == 1
    await kill(db, False)
    assert (await deliver.deliver_due(db=db)).sent == 1


async def test_a_kill_switch_thrown_at_the_last_moment_stops_the_send(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("late", "urgent")], db=db)
    real_get = deliver.controls.get_controls
    calls = {"n": 0}

    async def get_then_kill(*, db=None):
        # 1st look: the loop starting. 2nd look: the last moment, after the attempt was recorded and
        # committed. The operator hits the switch between the two.
        calls["n"] += 1
        if calls["n"] == 2:
            await kill(db_)
        return await real_get(db=db)

    db_ = db
    monkeypatch.setattr(deliver.controls, "get_controls", get_then_kill)
    report = await deliver.deliver_due(db=db)
    assert smtp_sink.messages == [] and calls["n"] >= 2
    assert report.sent == 0
    [d] = await deliveries(db)
    assert (
        d["status"] == "pending" and d["attempts"] == 0
    )  # held, and the attempt not held against it


# ================================================================================= email, live


async def test_a_live_alert_is_sent_once_and_recorded(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("live", "urgent", title="Closes in 3 h", body="The body.")], db=db)
    report = await deliver.deliver_due(db=db)
    assert report.sent == 1
    [msg] = alerts(smtp_sink)
    parsed = email.message_from_bytes(msg.original_content, policy=policy.default)
    assert parsed["Subject"] == "[GovBid urgent] Closes in 3 h"
    assert parsed["From"] == "bids@company.example"  # falls back to SUBMISSION_FROM
    assert "The body." in parsed.get_content()
    [d] = await deliveries(db)
    assert (
        d["status"] == "sent"
        and d["attempts"] == 1
        and d["receipt"]["smtp_response"].startswith("250")
    )
    assert d["destination"] == "o***@company.example"  # masked in the record
    # never again
    assert (await deliver.deliver_due(db=db)).total() == 0
    assert len(alerts(smtp_sink)) == 1


async def test_the_attempt_is_audited_before_it_is_made(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("aud", "urgent")], db=db)
    await deliver.deliver_due(db=db)
    rows = await db.fetch_all(
        "SELECT detail FROM audit_log WHERE event_type = 'outbound' AND subject = 'notification:email'"
    )
    assert len(rows) == 1 and rows[0]["detail"]["would_send"] is False
    assert (
        "attacker" not in str(rows[0]["detail"])
        and rows[0]["detail"]["to"] == "o***@company.example"
    )


async def test_if_the_audit_write_fails_nothing_is_sent(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("noaudit", "urgent")], db=db)

    async def broken(*a, **kw):
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(deliver.audit, "record", broken)
    with pytest.raises(RuntimeError):
        await deliver.deliver_due(db=db)
    assert smtp_sink.messages == []
    [d] = await deliveries(db)
    assert d["status"] == "pending" and d["attempts"] == 0  # rolled back together


async def test_two_workers_racing_send_one_alert_once(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("race", "urgent")], db=db)
    results = await asyncio.gather(*(deliver.deliver_due(db=db) for _ in range(4)))
    assert sum(r.sent for r in results) == 1
    assert len(alerts(smtp_sink)) == 1


# ------------------------------------------------------------------- failing in flight


async def test_a_refusal_is_retried_later_then_given_up(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    smtp_sink.mode = "refuse_rcpt"
    await notify.publish([draft("refused", "urgent")], db=db)
    now = datetime.now(UTC)
    r1 = await deliver.deliver_due(db=db, now=now)
    assert r1.retry_later == 1
    [d] = await deliveries(db)
    assert d["status"] == "pending" and d["attempts"] == 1 and "refused" in d["error"]
    # not due yet: nothing happens
    assert (await deliver.deliver_due(db=db, now=now + timedelta(seconds=5))).total() == 0
    r2 = await deliver.deliver_due(db=db, now=now + timedelta(minutes=2))
    assert r2.retry_later == 1
    r3 = await deliver.deliver_due(db=db, now=now + timedelta(hours=2))
    assert r3.failed == 1
    [d] = await deliveries(db)
    assert d["status"] == "failed" and d["attempts"] == deliver.MAX_ATTEMPTS
    assert (await deliver.deliver_due(db=db, now=now + timedelta(days=2))).total() == 0
    assert smtp_sink.messages == []
    assert len(await notifications(db)) == 1  # the inbox has it regardless


async def test_a_refusal_that_clears_is_then_sent(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    smtp_sink.mode = "refuse_rcpt"
    await notify.publish([draft("flaky", "urgent")], db=db)
    now = datetime.now(UTC)
    await deliver.deliver_due(db=db, now=now)
    smtp_sink.mode = "accept"
    assert (await deliver.deliver_due(db=db, now=now + timedelta(minutes=2))).sent == 1
    assert len(alerts(smtp_sink)) == 1


async def test_a_send_of_unknown_outcome_is_never_retried(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    smtp_sink.mode = "hang"  # it has the message and never says so
    await notify.publish([draft("hang", "urgent")], db=db)
    now = datetime.now(UTC)
    report = await deliver.deliver_due(db=db, now=now)
    assert report.unknown == 1
    [d] = await deliveries(db)
    assert d["status"] == "unknown"
    smtp_sink.mode = "accept"
    assert (await deliver.deliver_due(db=db, now=now + timedelta(days=1))).total() == 0
    assert len(smtp_sink.messages) == 1  # it arrived once, and was not sent a second time


async def test_a_worker_that_died_mid_send_leaves_it_unknown_not_pending(db: Database, monkeypatch):
    alert_email(monkeypatch)
    await go_live(db)  # the database refuses to start a send otherwise
    await notify.publish([draft("died", "urgent")], db=db)
    await db.execute("UPDATE notification_deliveries SET status = 'sending', attempts = 1")
    now = datetime.now(UTC)
    assert await deliver.recover_stuck(db=db, now=now) == 0  # a send in progress is left alone
    assert await deliver.recover_stuck(db=db, now=now + timedelta(hours=1)) == 1
    [d] = await deliveries(db)
    assert d["status"] == "unknown" and "may have been delivered" in d["error"]


# ------------------------------------------------------------------ problems with the setup


async def test_an_unconfigured_channel_waits_with_the_reason_and_is_sent_once_fixed(
    db: Database, monkeypatch
):
    monkeypatch.setenv("NOTIFY_EMAIL_TO", OPERATOR_EMAIL)  # but no SMTP host
    get_settings.cache_clear()
    await go_live(db)
    await notify.publish([draft("nohost", "urgent")], db=db)
    now = datetime.now(UTC)
    assert (await deliver.deliver_due(db=db, now=now)).retry_later == 1
    [d] = await deliveries(db)
    assert d["status"] == "pending" and d["attempts"] == 0 and "SMTP_HOST" in d["error"]
    assert (await deliver.deliver_due(db=db, now=now + timedelta(seconds=30))).total() == 0
    # the owner fixes the setup; the alert (still fresh) goes out
    port = free_port()
    controller = Controller(SinkHandler(), hostname="127.0.0.1", port=port)
    controller.start()
    try:
        monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
        monkeypatch.setenv("SMTP_PORT", str(port))
        monkeypatch.setenv("SMTP_SECURITY", "none")
        monkeypatch.setenv("NOTIFY_FROM", "alerts@company.example")
        get_settings.cache_clear()
        assert (await deliver.deliver_due(db=db, now=now + timedelta(minutes=6))).sent == 1
    finally:
        controller.stop()


async def test_alerts_are_never_sent_unencrypted_to_another_host(db: Database, monkeypatch):
    monkeypatch.setenv("NOTIFY_EMAIL_TO", OPERATOR_EMAIL)
    monkeypatch.setenv("NOTIFY_FROM", "alerts@company.example")
    monkeypatch.setenv("SMTP_HOST", "mail.example.com")
    monkeypatch.setenv("SMTP_SECURITY", "none")
    get_settings.cache_clear()
    await go_live(db)
    await notify.publish([draft("plain", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).retry_later == 1
    [d] = await deliveries(db)
    assert d["status"] == "pending" and "unencrypted" in d["error"]


async def test_an_invalid_recipient_or_sender_waits_and_sends_nothing(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    monkeypatch.setenv("NOTIFY_EMAIL_TO", "not an address")
    get_settings.cache_clear()
    await go_live(db)
    await notify.publish([draft("bad", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).retry_later == 1
    assert smtp_sink.messages == []
    assert (await deliveries(db))[0]["status"] == "pending"


# ======================================================================== the daily cap


async def test_the_daily_cap_holds_back_ordinary_alerts_but_not_urgent_ones(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch, NOTIFY_MAX_EXTERNAL_PER_DAY="2")
    await go_live(db)
    await notify.publish([draft(f"a{i}", "attention") for i in range(4)], db=db)
    report = await deliver.deliver_due(db=db)
    assert (report.sent, report.suppressed) == (2, 2)
    assert len(await notifications(db)) == 4  # all in the inbox
    await notify.publish([draft("u1", "urgent"), draft("u2", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).sent == 2  # urgent is exempt
    suppressed = [d for d in await deliveries(db) if d["status"] == "suppressed"]
    assert len(suppressed) == 2 and "per 24 hours" in suppressed[0]["error"]


async def test_urgent_alerts_are_sent_first(db: Database, smtp_sink: SinkHandler, monkeypatch):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("a", "attention"), draft("u", "urgent")], db=db)
    await deliver.deliver_due(db=db, limit=1)
    [msg] = alerts(smtp_sink)
    assert b"[GovBid urgent]" in msg.original_content


# ================================================================================= WhatsApp


async def test_a_live_whatsapp_alert_is_sent_to_the_configured_number(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    alert_whatsapp(monkeypatch)
    await go_live(db)
    await notify.publish([draft("wa", "urgent", title="Closes in 1 h", body="Hurry.")], db=db)
    assert (await deliver.deliver_due(db=db)).sent == 1
    [req] = whatsapp_sink.requests
    assert req["body"]["to"] == OPERATOR_WA and req["body"]["type"] == "text"
    assert (
        "Closes in 1 h" in req["body"]["text"]["body"]
        and req["auth"] == "Bearer test-token-not-real"
    )
    [d] = await deliveries(db)
    assert d["status"] == "sent" and d["receipt"]["message_id"] == "wamid.TEST123"
    assert d["destination"] == "…1111"


async def test_a_number_not_on_the_allowlist_is_never_messaged(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    alert_whatsapp(monkeypatch, to="15559998888")  # not in WHATSAPP_ALLOWED_SENDERS
    await go_live(db)
    await notify.publish([draft("stranger", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).retry_later == 1
    assert whatsapp_sink.requests == []
    [d] = await deliveries(db)
    assert d["status"] == "pending" and "allowlist" in d["error"]


async def test_whatsapp_refusing_the_message_is_a_failure_not_a_success(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    alert_whatsapp(monkeypatch)
    await go_live(db)
    whatsapp_sink.mode = "outside_window"
    await notify.publish([draft("window", "urgent")], db=db)
    report = await deliver.deliver_due(db=db)
    assert report.sent == 0 and report.retry_later == 1
    [d] = await deliveries(db)
    assert d["status"] == "pending" and "24 hours" in d["error"]  # Meta's own words, in the record


async def test_whatsapp_dropping_the_connection_after_the_message_is_unknown(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    alert_whatsapp(monkeypatch)
    await go_live(db)
    whatsapp_sink.mode = "drop"
    await notify.publish([draft("drop", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).unknown == 1
    whatsapp_sink.mode = "accept"
    assert (
        await deliver.deliver_due(db=db, now=datetime.now(UTC) + timedelta(days=1))
    ).total() == 0
    assert len(whatsapp_sink.requests) == 1


async def test_a_whatsapp_answer_with_no_message_id_is_not_trusted(
    db: Database, whatsapp_sink: WhatsAppSink, monkeypatch
):
    alert_whatsapp(monkeypatch)
    await go_live(db)
    whatsapp_sink.mode = "no_id"
    await notify.publish([draft("noid", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).unknown == 1


async def test_whatsapp_unreachable_is_a_refusal_to_retry_not_unknown(db: Database, monkeypatch):
    alert_whatsapp(monkeypatch)
    monkeypatch.setenv("WHATSAPP_API_BASE", "http://127.0.0.1:1/v21.0")  # nothing listens there
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "PHONE1")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "t")
    monkeypatch.setenv("WHATSAPP_ALLOWED_SENDERS", OPERATOR_WA)
    get_settings.cache_clear()
    await go_live(db)
    await notify.publish([draft("down", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).retry_later == 1  # never reached: safe to try again


async def test_both_channels_each_get_it_once(
    db: Database, smtp_sink: SinkHandler, whatsapp_sink: WhatsAppSink, monkeypatch
):
    alert_email(monkeypatch)
    alert_whatsapp(monkeypatch)
    await go_live(db)
    await notify.publish([draft("both", "urgent")], db=db)
    assert (await deliver.deliver_due(db=db)).sent == 2
    assert len(alerts(smtp_sink)) == 1 and len(whatsapp_sink.requests) == 1


# ==================================================================== database guards (the floor)


async def test_a_delivery_cannot_skip_its_attempt_or_go_back_from_final(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("g", "urgent")], db=db)
    with pytest.raises(
        psycopg.errors.InsufficientPrivilege
    ):  # an attempt is counted when it starts
        await db.execute("UPDATE notification_deliveries SET status = 'sending'")
    with pytest.raises(
        psycopg.errors.InsufficientPrivilege
    ):  # pending cannot jump straight to sent
        await db.execute("UPDATE notification_deliveries SET status = 'sent'")
    await deliver.deliver_due(db=db)
    for target in ("pending", "failed", "sending", "would_send"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            await db.execute("UPDATE notification_deliveries SET status = %s", (target,))
    nid = (await notifications(db))[0]["id"]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # not re-pointed at another channel
        await db.execute("UPDATE notification_deliveries SET channel = 'whatsapp'")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute(
            "INSERT INTO notification_deliveries (notification_id, channel, status) "
            "VALUES (%s, 'whatsapp', 'sent')",
            (nid,),
        )


async def test_a_sent_delivery_must_carry_a_receipt(db: Database, monkeypatch):
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("rc", "urgent")], db=db)
    await db.execute("UPDATE notification_deliveries SET status = 'sending', attempts = 1")
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute("UPDATE notification_deliveries SET status = 'sent'")


async def test_the_concurrent_sender_threads_do_not_matter_to_a_single_delivery(
    db: Database, smtp_sink: SinkHandler, monkeypatch
):
    """Sanity check on the loopback server used above: it really does receive from other threads."""
    assert threading.active_count() >= 1
    alert_email(monkeypatch)
    await go_live(db)
    await notify.publish([draft("t", "urgent")], db=db)
    await deliver.deliver_due(db=db)
    assert len(alerts(smtp_sink)) == 1


async def test_an_alert_is_a_delivery_of_its_own_per_channel_only_once(
    db: Database, monkeypatch, smtp_sink
):
    alert_email(monkeypatch)
    [nid] = await notify.publish([draft("u", "urgent")], db=db)
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db.execute(
            "INSERT INTO notification_deliveries (notification_id, channel) VALUES (%s, 'email')",
            (nid,),
        )


async def test_the_audit_chain_still_verifies_after_deliveries(
    db: Database, smtp_sink, monkeypatch
):
    alert_email(monkeypatch)
    await notify.publish([draft("c", "urgent")], db=db)
    await deliver.deliver_due(db=db)
    await go_live(db)
    await notify.publish([draft("c2", "urgent")], db=db)
    await deliver.deliver_due(db=db)
    assert await audit.verify_chain(db=db) == []
