"""WhatsApp webhook security (STATUS_REPORT section 6 #4 and #23)."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest
import pytest_asyncio

from govbid.api.routes_whatsapp import signature_is_valid
from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import platform_scope
from govbid.safety import controls

from .channel_helpers import set_channels
from .conftest import make_app

SECRET = "meta-app-secret-for-tests"
ALLOWED = "15145550100"
STRANGER = "15145559999"


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def payload(
    text: str = "hello",
    sender: str = ALLOWED,
    msg_id: str = "wamid.1",
    kind: str = "text",
    **doc: Any,
) -> bytes:
    message: dict[str, Any] = {"from": sender, "id": msg_id, "timestamp": "1", "type": kind}
    if kind == "text":
        message["text"] = {"body": text}
    else:
        message["document"] = doc
    return json.dumps(
        {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "contacts": [{"wa_id": sender, "profile": {"name": "Op"}}],
                                "messages": [message],
                            }
                        }
                    ]
                }
            ]
        }
    ).encode()


@pytest_asyncio.fixture
async def configured(db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", SECRET)
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-me")
    get_settings.cache_clear()
    # this business registered these two numbers as its own
    await set_channels(db, WHATSAPP_ALLOWED_SENDERS=f" {ALLOWED} , 15145550101 ")


@pytest.fixture
def copilot_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the LLM-backed reply (an external service) with a recorder."""
    calls: list[str] = []

    async def fake(message: str, **_: Any) -> str:
        calls.append(message)
        return f"echo: {message}"

    monkeypatch.setattr("govbid.api.routes_whatsapp._get_copilot_response", fake)
    return calls


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    out: list[dict] = []

    async def fake_send(**kw: Any) -> dict:
        out.append(kw)
        return {}

    monkeypatch.setattr("govbid.services.whatsapp_service.send_text_message", fake_send)
    return out


async def post(c: httpx.AsyncClient, body: bytes, signature: str | None = None, **headers: str):
    h = {"content-type": "application/json", **headers}
    if signature is not None:
        h["x-hub-signature-256"] = signature
    return await c.post("/api/whatsapp/webhook", content=body, headers=h)


# ----------------------------------------------------------------------------- handshake


async def test_verification_requires_a_configured_matching_token(anon_client, monkeypatch):
    q = {"hub.mode": "subscribe", "hub.challenge": "1234"}
    # no verify token configured: even an EMPTY token must not verify (it used to: "" == "")
    for token in ("", "anything"):
        r = await anon_client.get("/api/whatsapp/webhook", params={**q, "hub.verify_token": token})
        assert r.status_code == 403
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "verify-me")
    get_settings.cache_clear()
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://t")
    async with c:
        ok = await c.get("/api/whatsapp/webhook", params={**q, "hub.verify_token": "verify-me"})
        assert ok.status_code == 200 and ok.text == "1234"
        for params in (
            {**q, "hub.verify_token": "wrong"},
            {"hub.mode": "subscribe", "hub.verify_token": "verify-me"},  # no challenge
            {**q, "hub.mode": "unsubscribe", "hub.verify_token": "verify-me"},
            {},
        ):
            assert (await c.get("/api/whatsapp/webhook", params=params)).status_code == 403


# ----------------------------------------------------------------------------- signature


def test_signature_check_is_strict():
    body = b'{"a": 1}'
    good = sign(body)
    assert signature_is_valid(SECRET, body, good)
    assert not signature_is_valid("", body, good)  # no secret: nothing is valid
    assert not signature_is_valid(SECRET, body, "")
    assert not signature_is_valid(SECRET, body, good.replace("sha256=", "sha1="))
    assert not signature_is_valid(SECRET, body, good[:-1] + ("0" if good[-1] != "0" else "1"))
    assert not signature_is_valid(SECRET, body + b" ", good)  # body changed after signing
    assert not signature_is_valid("other-secret", body, good)


async def test_webhook_refuses_everything_until_the_app_secret_is_configured(
    anon_client, copilot_calls, sent, db: Database
):
    body = payload()
    r = await post(anon_client, body, sign(body))
    assert r.status_code == 503
    assert copilot_calls == [] and sent == []


@pytest.mark.parametrize(
    "header", [None, "", "sha256=", "sha256=deadbeef", "nonsense", "SHA256=abc"]
)
async def test_missing_or_invalid_signatures_are_rejected_and_nothing_runs(
    configured, copilot_calls, sent, db: Database, header
):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        r = await post(c, payload(), header)
    assert r.status_code == 403
    assert copilot_calls == [] and sent == []
    # nobody is identified yet, so it goes on the PLATFORM's trail, not any business's
    with platform_scope():
        ev = await db.fetch_one(
            "SELECT * FROM platform_audit_log WHERE subject = 'whatsapp_bad_signature' ORDER BY seq DESC"
        )
    assert ev["detail"]["outcome"] == "bad_signature"


async def test_a_signature_made_with_the_wrong_secret_is_rejected(
    configured, copilot_calls, db: Database
):
    body = payload()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        assert (await post(c, body, sign(body, "attacker-secret"))).status_code == 403
        assert (await post(c, body + b" ", sign(body))).status_code == 403  # tampered after signing
    assert copilot_calls == []


# ----------------------------------------------------------------------------- allowlist, replay, halting


async def test_only_allowlisted_senders_are_served(configured, copilot_calls, sent, db: Database):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        stranger = payload(sender=STRANGER, msg_id="w.s")
        assert (await post(c, stranger, sign(stranger))).status_code == 200
        allowed = payload(sender=ALLOWED, msg_id="w.a", text="status?")
        assert (await post(c, allowed, sign(allowed))).status_code == 200
    assert copilot_calls == ["status?"]  # the stranger never reached the model
    outcomes = [
        r["detail"]["outcome"]
        for r in await db.fetch_all(
            "SELECT detail FROM audit_log WHERE event_type = 'webhook' ORDER BY seq"
        )
    ]
    assert "accepted" in outcomes  # the business's own trail has the message it served
    with (
        platform_scope()
    ):  # the stranger belongs to no business: the platform's trail has the refusal
        refused = await db.fetch_all(
            "SELECT detail FROM platform_audit_log WHERE subject = 'whatsapp_sender_not_allowed'"
        )
    assert [r["detail"]["outcome"] for r in refused] == ["sender_not_allowed"]


async def test_an_empty_allowlist_serves_nobody(monkeypatch, copilot_calls, db: Database):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", SECRET)
    get_settings.cache_clear()
    body = payload()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        assert (await post(c, body, sign(body))).status_code == 200
    assert copilot_calls == []


async def test_a_replayed_delivery_is_processed_once(configured, copilot_calls, db: Database):
    body = payload(msg_id="wamid.same")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        for _ in range(3):
            assert (await post(c, body, sign(body))).status_code == 200
    assert len(copilot_calls) == 1
    assert await db.fetch_val("SELECT count(*) FROM whatsapp_seen") == 1


async def test_the_kill_switch_stops_all_processing(configured, copilot_calls, sent, db: Database):
    await controls.update_controls({"kill_switch": True}, updated_by="t", db=db)
    body = payload()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        assert (await post(c, body, sign(body))).status_code == 200
    assert copilot_calls == [] and sent == []
    assert await db.fetch_val("SELECT count(*) FROM whatsapp_seen") == 0


async def test_malformed_and_oversize_bodies(configured, copilot_calls, db: Database):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        junk = b"{not json"
        assert (await post(c, junk, sign(junk))).status_code == 400
        weird = json.dumps({"entry": "not-a-list"}).encode()
        assert (await post(c, weird, sign(weird))).status_code == 400
        big = b" " * 1_000_001
        assert (await post(c, big, sign(big))).status_code == 413
    assert copilot_calls == []


async def test_the_webhook_is_rate_limited(configured, db: Database, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_WEBHOOK", "3/minute")
    get_settings.cache_clear()
    body = b'{"entry": []}'
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        codes = [(await post(c, body, sign(body))).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


# ----------------------------------------------------------------------------- replies and honesty


async def test_replies_are_recorded_not_sent_while_dry_run_is_on(
    configured, copilot_calls, sent, db: Database
):
    body = payload(text="hi")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        await post(c, body, sign(body))
    assert sent == []  # global dry-run is on by default: no real message leaves the system
    ev = await db.fetch_one("SELECT * FROM audit_log WHERE event_type = 'outbound'")
    assert ev["detail"]["would_send"] is True and ev["detail"]["preview"] == "echo: hi"


async def test_replies_are_sent_when_live(configured, copilot_calls, sent, db: Database):
    await controls.update_controls({"dry_run": False}, updated_by="t", db=db)
    body = payload(text="hi")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        await post(c, body, sign(body))
    assert [(s["to"], s["text"]) for s in sent] == [(ALLOWED, "echo: hi")]


async def test_pdf_upload_creates_a_bid_deterministically_and_makes_no_false_promises(
    configured, sent, db: Database, test_pdf_bytes: bytes, monkeypatch
):
    async def fake_download(media_id: str, access_token: str) -> bytes:
        return test_pdf_bytes

    monkeypatch.setattr("govbid.services.whatsapp_service.download_media", fake_download)
    await controls.update_controls({"dry_run": False}, updated_by="t", db=db)
    body = payload(
        kind="document", msg_id="w.doc", id="m1", filename="tender.pdf", mime_type="application/pdf"
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        assert (await post(c, body, sign(body))).status_code == 200
    bid = await db.fetch_one("SELECT source FROM rfps")
    assert bid["source"] == "whatsapp"
    assert await db.fetch_val("SELECT current_stage FROM bid_state") == "discovered"
    reply = sent[0]["text"]
    for promise in ("qualify it automatically", "i'll qualify", "auto-approve", "auto-qualif"):
        assert promise not in reply.lower()  # the old reply promised work that no code did
    assert "Nothing happens automatically" in reply
    assert await db.fetch_val("SELECT count(*) FROM llm_usage") == 0  # no model was involved


async def test_auto_qualify_is_not_stored_and_the_reply_is_honest(configured, sent, db: Database):
    await controls.update_controls({"dry_run": False}, updated_by="t", db=db)
    body = payload(text="auto qualify above 80", msg_id="w.aq")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        await post(c, body, sign(body))
    reply = sent[0]["text"]
    assert "not available" in reply
    assert "auto-approved" not in reply and "enabled" not in reply
    assert await db.fetch_val("SELECT count(*) FROM user_preferences") == 0  # nothing was stored


async def test_copilot_failures_are_never_relayed_to_the_chat_verbatim(
    configured, llm_env, sent, db: Database
):
    """With default budgets the copilot refuses; the chat gets a generic message, not internals."""
    await controls.update_controls(
        {"dry_run": False, "daily_token_budget": 0}, updated_by="t", db=db
    )
    body = payload(text="how are we doing?", msg_id="w.err")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        await post(c, body, sign(body))
    reply = sent[0]["text"]
    assert (
        "Budget" not in reply and "token" not in reply.lower() and "can't answer right now" in reply
    )
