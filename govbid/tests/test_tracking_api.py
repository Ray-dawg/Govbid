"""Phase 8 over HTTP: deadlines, the inbox, the channel check, outcomes, and the intelligence request.

Everything needs a session. Nothing here can approve, advance, send a bid or change a setting.
"""

from __future__ import annotations

import pytest

from govbid.db import Database
from govbid.tracking import notify

from .submission_helpers import SinkHandler
from .tracking_helpers import (
    OPERATOR_WA,
    WhatsAppSink,
    alert_email,
    alert_whatsapp,
    draft,
    go_live,
    kill,
    submitted_bid,
    tracked_bid,
)

pytestmark = pytest.mark.asyncio

ROUTES = [
    ("GET", "/api/tracking/deadlines"),
    ("GET", "/api/notifications"),
    ("GET", "/api/notifications/channels"),
    ("POST", "/api/notifications/test"),
    ("POST", "/api/notifications/read-all"),
    ("POST", "/api/notifications/00000000-0000-0000-0000-000000000000/read"),
    ("POST", "/api/tracking/sweep"),
    ("GET", "/api/bids/00000000-0000-0000-0000-000000000000/tracking"),
    ("POST", "/api/bids/00000000-0000-0000-0000-000000000000/outcome"),
    ("GET", "/api/bids/00000000-0000-0000-0000-000000000000/intel"),
    ("POST", "/api/bids/00000000-0000-0000-0000-000000000000/intel"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
async def test_every_route_needs_a_session(anon_client, method: str, path: str):
    r = await anon_client.request(method, path)
    assert r.status_code == 401


# ================================================================================ deadlines


async def test_deadlines_lists_bids_in_progress_soonest_first(db: Database, client):
    soon = await tracked_bid(db, hours=5)
    await tracked_bid(db, hours=500)
    await submitted_bid(db)
    body = (await client.get("/api/tracking/deadlines")).json()
    assert [d["rfp_id"] for d in body["deadlines"]][0] == str(soon["id"])
    assert len(body["deadlines"]) == 2 and body["reminder_hours"] == [168, 72, 24, 4, 1]
    assert body["deadlines"][0]["severity"] == "urgent"


# ================================================================================= the inbox


async def test_the_inbox_lists_filters_and_marks_read(db: Database, client):
    bid = await tracked_bid(db, hours=50)
    await notify.publish(
        [
            draft("a", "urgent", rfp_id=bid["id"], kind="deadline"),
            draft("b", "info"),
            draft("c", "info"),
        ],
        db=db,
    )
    body = (await client.get("/api/notifications")).json()
    assert body["unread"] == 3 and len(body["notifications"]) == 3
    assert (await client.get(f"/api/notifications?bid_id={bid['id']}")).json()["notifications"][0][
        "dedupe_key"
    ] == "a"
    assert len((await client.get("/api/notifications?kind=deadline")).json()["notifications"]) == 1
    assert (await client.get("/api/notifications?kind=nonsense")).status_code == 422
    assert (
        await client.get("/api/notifications?bid_id=00000000-0000-0000-0000-000000000000")
    ).status_code == 404

    first = body["notifications"][0]["id"]
    r = await client.post(f"/api/notifications/{first}/read")
    assert r.status_code == 200 and r.json()["read_by"] == "operator@example.test"
    assert (
        await client.post(f"/api/notifications/{first}/read")
    ).status_code == 200  # twice is fine
    assert (await client.get("/api/notifications?unread=true")).json()["unread"] == 2
    assert (await client.post("/api/notifications/read-all")).json() == {"marked": 2}
    assert (await client.get("/api/notifications?unread=true")).json()["notifications"] == []
    assert (
        await client.post("/api/notifications/00000000-0000-0000-0000-000000000000/read")
    ).status_code == 404


async def test_a_notification_shows_what_became_of_its_deliveries(
    db: Database, client, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await notify.publish([draft("d", "urgent")], db=db)
    n = (await client.get("/api/notifications")).json()["notifications"][0]
    assert n["deliveries"] == [
        {
            "channel": "email",
            "status": "pending",
            "destination": "o***@company.example",
            "attempts": 0,
            "error": None,
            "finished_at": None,
        }
    ]


# ================================================================================== channels


async def test_channels_say_why_nothing_would_leave(db: Database, client):
    body = (await client.get("/api/notifications/channels")).json()
    assert body["email"]["destination"] is None and "NOTIFY_EMAIL_TO" in body["email"]["problem"]
    assert body["whatsapp"]["destination"] is None and body["email"]["ready"] is False
    assert body["dry_run"] is True and body["would_leave_the_system"] is False


async def test_channels_show_a_ready_setup_without_the_full_address(
    db: Database, client, smtp_sink: SinkHandler, whatsapp_sink: WhatsAppSink, monkeypatch
):
    await alert_email(db)
    await alert_whatsapp(db)
    await go_live(db)
    body = (await client.get("/api/notifications/channels")).json()
    assert body["email"] == {"destination": "o***@company.example", "ready": True, "problem": None}
    assert body["whatsapp"]["ready"] is True and body["whatsapp"]["destination"] == "…1111"
    assert "operator@company.example" not in str(body) and OPERATOR_WA not in str(body)
    assert body["would_leave_the_system"] is True
    await kill(db)
    assert (await client.get("/api/notifications/channels")).json()[
        "would_leave_the_system"
    ] is False


async def test_a_whatsapp_number_off_the_allowlist_is_reported_not_ready(
    db: Database, client, monkeypatch
):
    from .channel_helpers import set_channels

    await set_channels(db, NOTIFY_WHATSAPP_TO="15559998888", WHATSAPP_ALLOWED_SENDERS="15550001111")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "P")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "t")
    from govbid.config import get_settings

    get_settings.cache_clear()
    body = (await client.get("/api/notifications/channels")).json()
    assert body["whatsapp"]["ready"] is False and "registered" in body["whatsapp"]["problem"]


# ================================================================================ test alert


async def test_a_test_alert_reaches_the_inbox_and_rehearses_in_dry_run(
    db: Database, client, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    r = await client.post("/api/notifications/test", json={"severity": "urgent"})
    assert r.status_code == 200
    assert [d["status"] for d in r.json()["deliveries"]] == ["would_send"]
    assert smtp_sink.messages == []  # dry-run is on
    inbox = (await client.get("/api/notifications?kind=test")).json()["notifications"]
    assert len(inbox) == 1 and inbox[0]["severity"] == "urgent"


async def test_a_test_alert_goes_out_when_live_and_is_held_by_the_kill_switch(
    db: Database, client, smtp_sink: SinkHandler, monkeypatch
):
    await alert_email(db)
    await go_live(db)
    await kill(db)
    held = (await client.post("/api/notifications/test")).json()
    assert held["held"] is True and [d["status"] for d in held["deliveries"]] == ["pending"]
    assert smtp_sink.messages == []
    await kill(db, False)
    sent = (await client.post("/api/notifications/test")).json()
    assert [d["status"] for d in sent["deliveries"]].count("sent") >= 1
    assert any(b"Test alert from GovBid" in m.original_content for m in smtp_sink.messages)


async def test_a_test_alert_without_a_body_is_attention_and_inbox_only_by_default(
    db: Database, client
):
    r = await client.post("/api/notifications/test")
    assert r.status_code == 200 and r.json()["deliveries"] == []
    assert (await client.get("/api/notifications")).json()["notifications"][0][
        "severity"
    ] == "attention"
    assert (
        await client.post("/api/notifications/test", json={"severity": "loud"})
    ).status_code == 422
    assert (await client.post("/api/notifications/test", json={"to": "x@y.z"})).status_code == 422


async def test_a_manual_sweep_reports_what_it_found(db: Database, client):
    await tracked_bid(db, hours=2)
    body = (await client.post("/api/tracking/sweep")).json()
    assert body["notifications"] >= 1 and body["errors"] == [] and "sent" in body["delivery"]
    assert (await client.post("/api/tracking/sweep")).json()["notifications"] == 0


# ================================================================================== outcomes


async def test_recording_an_outcome_and_reading_the_tracking(db: Database, client):
    bid = await submitted_bid(db)
    before = (await client.get(f"/api/bids/{bid['id']}/tracking")).json()
    assert before["submitted"] is True and before["state"] == "awaiting_acknowledgement"
    r = await client.post(
        f"/api/bids/{bid['id']}/outcome", json={"kind": "acknowledged", "reference": "A-1"}
    )
    assert r.status_code == 200 and r.json()["state"] == "acknowledged"
    r = await client.post(
        f"/api/bids/{bid['id']}/outcome", json={"kind": "lost", "note": "notice read"}
    )
    assert r.json()["state"] == "lost" and r.json()["closed"] is True
    after = (await client.get(f"/api/bids/{bid['id']}/tracking")).json()
    assert [e["kind"] for e in after["timeline"]] == ["acknowledged", "lost"]
    assert after["timeline"][1]["recorded_by"] == "operator@example.test"


async def test_an_outcome_needs_evidence_a_submitted_bid_and_a_known_kind(db: Database, client):
    bid = await submitted_bid(db)
    r = await client.post(f"/api/bids/{bid['id']}/outcome", json={"kind": "won"})
    assert r.status_code == 422 and "reference or a note" in r.json()["detail"]
    assert (
        await client.post(
            f"/api/bids/{bid['id']}/outcome", json={"kind": "award_notice_found", "note": "x"}
        )
    ).status_code == 422
    assert (
        await client.post(
            f"/api/bids/{bid['id']}/outcome", json={"kind": "note", "note": "x", "source": "feed"}
        )
    ).status_code == 422
    working = await tracked_bid(db, hours=50)
    r = await client.post(f"/api/bids/{working['id']}/outcome", json={"kind": "won", "note": "x"})
    assert r.status_code == 409 and "was submitted" in r.json()["detail"]
    r = await client.post(
        "/api/bids/00000000-0000-0000-0000-000000000000/outcome", json={"kind": "note", "note": "x"}
    )
    assert r.status_code == 404


async def test_the_tracking_of_a_bid_in_progress_has_no_outcomes(db: Database, client):
    working = await tracked_bid(db, hours=50)
    body = (await client.get(f"/api/bids/{working['id']}/tracking")).json()
    assert body["submitted"] is False and body["timeline"] == [] and body["stage"] == "drafting"
    assert (
        await client.get("/api/bids/00000000-0000-0000-0000-000000000000/tracking")
    ).status_code == 404


# ===================================================================================== intel


async def test_the_intelligence_request_checks_everything_before_queueing(
    db: Database, client, llm_env
):
    working = await tracked_bid(db, hours=50)
    r = await client.post(f"/api/bids/{working['id']}/intel")
    assert r.status_code == 409 and "after a bid is submitted" in r.json()["detail"]
    done = await submitted_bid(db)
    r = await client.post(f"/api/bids/{done['id']}/intel")
    assert r.status_code == 200 and r.json()["created"] is True
    assert (await client.post(f"/api/bids/{done['id']}/intel")).json()["created"] is False
    assert (
        await client.post("/api/bids/00000000-0000-0000-0000-000000000000/intel")
    ).status_code == 404
    body = (await client.get(f"/api/bids/{done['id']}/intel")).json()
    assert body == {"intel": None, "advisory": True}


async def test_without_a_language_model_the_request_is_refused_up_front(db: Database, client):
    done = await submitted_bid(db)
    r = await client.post(f"/api/bids/{done['id']}/intel")
    assert r.status_code == 409 and "no language model" in r.json()["detail"]
    assert await db.fetch_val("SELECT count(*) FROM jobs WHERE kind = 'intel'") == 0
