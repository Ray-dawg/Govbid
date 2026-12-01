"""
WhatsApp webhook endpoint for GovBid AI.

Security (fail closed at every step):
  1. The webhook refuses everything (503) until ``WHATSAPP_APP_SECRET`` is configured.
  2. Every POST must carry a valid ``X-Hub-Signature-256`` (HMAC-SHA256 of the RAW body with the
     app secret), compared in constant time, BEFORE the body is parsed. Invalid -> 403.
  3. Only numbers a business has registered (its own ``whatsapp`` channel) are served, and each is served
     AS THAT BUSINESS and nobody else; a number nobody registered, or two businesses claim, is ignored
     (and the attempt is audited on the platform's trail). No registered number means nobody.
  4. Each message id is processed once (replayed deliveries are ignored).
  5. The kill switch stops all processing; replies go through ``services.outbound`` (dry-run
     records them instead of sending).

The handler can start an LLM run only through the read-only copilot, behind budgets.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from govbid.api.deps import rate_limit
from govbid.config import get_settings
from govbid.db import get_db
from govbid.db.scope import current_tenant_id, platform_scope, tenant_scope
from govbid.safety import audit, controls
from govbid.services.outbound import send_whatsapp_text

logger = logging.getLogger(__name__)
router = APIRouter()

# In-memory conversation history per (tenant, sender): one business's chat is never another's
_conversation_history: dict[tuple[str, str], list[dict[str, str]]] = {}
_MAX_HISTORY = 10
_MAX_BODY_BYTES = 1_000_000


def _last4(value: str) -> str:
    return "…" + value[-4:] if value else "?"


def signature_is_valid(secret: str, raw_body: bytes, header: str) -> bool:
    """Constant-time check of Meta's ``X-Hub-Signature-256`` header."""
    if not secret or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header[len("sha256=") :], expected)


@router.get("/whatsapp/webhook")
async def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Handle Meta webhook verification (refuses when no verify token is configured)."""
    expected = get_settings().WHATSAPP_VERIFY_TOKEN
    if (
        expected
        and hub_mode == "subscribe"
        and hub_verify_token
        and hub_challenge is not None
        and hmac.compare_digest(hub_verify_token.encode(), expected.encode())
    ):
        logger.info("WhatsApp webhook verified")
        return PlainTextResponse(content=hub_challenge)

    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/whatsapp/webhook", dependencies=[rate_limit("webhook", "RATE_LIMIT_WEBHOOK")])
async def handle_webhook(request: Request) -> dict[str, str]:
    """Process incoming WhatsApp messages (text, PDFs, settings) from allowed senders only."""
    from govbid.services.whatsapp_service import parse_webhook_payload

    settings = get_settings()
    if not settings.WHATSAPP_APP_SECRET:
        raise HTTPException(status_code=503, detail="WhatsApp webhook is not configured")

    raw = await request.body()
    if len(raw) > _MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")
    if not signature_is_valid(
        settings.WHATSAPP_APP_SECRET, raw, request.headers.get("x-hub-signature-256", "")
    ):
        with platform_scope(actor="system:webhook"):
            await audit.record(
                "system",
                "anonymous",
                subject="whatsapp_bad_signature",
                detail={"outcome": "bad_signature"},
            )
        raise HTTPException(status_code=403, detail="Invalid signature")

    try:
        payload: dict[str, Any] = json.loads(raw)
        messages = parse_webhook_payload(payload)
    except (ValueError, AttributeError, TypeError, KeyError):
        raise HTTPException(status_code=400, detail="Malformed payload") from None

    if not messages:
        return {"status": "ok"}

    # Meta signs the webhook for the platform. WHICH business a message is for is decided by the number it
    # came from: each business registers its own numbers, and a number belongs to at most one business. A
    # number nobody registered (or two businesses claim) is ignored.
    for msg in messages:
        owners = await get_db().fetch_all("SELECT tenant_for_whatsapp(%s) AS t", (msg.sender,))
        owners = [o["t"] for o in owners if o["t"] is not None]
        if len(owners) != 1:
            with platform_scope(actor="system:webhook"):
                await audit.record(
                    "system",
                    f"whatsapp:{_last4(msg.sender)}",
                    subject="whatsapp_sender_not_allowed",
                    detail={"outcome": "sender_not_allowed" if not owners else "sender_ambiguous"},
                )
            continue
        with tenant_scope(owners[0], actor=f"whatsapp:{_last4(msg.sender)}"):
            await _handle_message(msg, settings)

    return {"status": "ok"}


async def _handle_message(msg, settings) -> None:
    """One message from a number that belongs to the current business."""
    try:
        await controls.assert_running()
    except controls.ControlsError:
        await audit.record(
            "webhook", "system", subject="whatsapp", detail={"outcome": "halted_by_kill_switch"}
        )
        return
    if not msg.message_id:
        return
    first_time = await get_db().fetch_one(
        "INSERT INTO whatsapp_seen (message_id) VALUES (%s) "
        "ON CONFLICT (tenant_id, message_id) DO NOTHING RETURNING message_id",
        (msg.message_id,),
    )
    if first_time is None:
        await audit.record(
            "webhook",
            f"whatsapp:{_last4(msg.sender)}",
            subject="whatsapp",
            detail={"outcome": "replay_ignored", "message_id": msg.message_id},
        )
        return

    await audit.record(
        "webhook",
        f"whatsapp:{_last4(msg.sender)}",
        subject="whatsapp",
        detail={"outcome": "accepted", "type": msg.msg_type, "message_id": msg.message_id},
    )
    if msg.msg_type == "document":
        response_text = await _handle_document(msg, settings)
    else:
        response_text = await _handle_text(msg)

    try:
        await send_whatsapp_text(msg.sender, response_text)
    except controls.ControlsError:
        logger.warning("reply not sent: controls refused")


# ---------------------------------------------------------------------------
# Text message handler (settings commands + copilot chat)
# ---------------------------------------------------------------------------


async def _handle_text(msg) -> str:
    """Handle a text message — check for settings commands first, then copilot."""
    from govbid.services.user_preferences import (
        get_preferences,
        load_preferences_from_db,
        parse_settings_command,
    )

    await load_preferences_from_db(msg.sender)

    # Check if this is a settings command
    parsed = parse_settings_command(msg.text)
    if parsed is not None:
        return await _handle_settings_command(msg.sender, parsed)

    # Otherwise, route to CopilotAgent with preferences context
    history = _conversation_history.get((str(current_tenant_id()), msg.sender), [])
    prefs = get_preferences(msg.sender)

    response_text = await _get_copilot_response(
        message=msg.text,
        sender=msg.sender,
        history=history,
        preferences=prefs,
    )

    # Update conversation history
    history.append({"role": "user", "content": msg.text})
    history.append({"role": "assistant", "content": response_text})
    _conversation_history[(str(current_tenant_id()), msg.sender)] = history[-_MAX_HISTORY * 2 :]

    return response_text


async def _handle_settings_command(phone: str, parsed: tuple[str, Any]) -> str:
    """Process a parsed settings command and return a response."""
    from govbid.services.user_preferences import (
        SETTINGS_HELP,
        format_preferences,
        get_preferences,
        save_preferences_to_db,
        update_preference,
    )

    key, value = parsed

    if key == "_show":
        prefs = get_preferences(phone)
        return format_preferences(prefs)

    if key == "_help":
        return SETTINGS_HELP

    if key == "_clear_filters":
        update_preference(phone, "auto_bid_keywords", [])
        update_preference(phone, "auto_bid_departments", [])
        update_preference(phone, "auto_bid_naics", [])
        update_preference(phone, "min_bid_value", 0)
        update_preference(phone, "max_bid_value", 0)
        await save_preferences_to_db(phone)
        return "✅ All bid filters cleared. I'll show you all available bids."

    if key == "_remove_keyword":
        prefs = get_preferences(phone)
        kw = prefs.get("auto_bid_keywords", [])
        kw = [k for k in kw if k.lower() != value.lower()]
        update_preference(phone, "auto_bid_keywords", kw)
        await save_preferences_to_db(phone)
        return f"✅ Removed keyword '{value}'. Active keywords: {', '.join(kw) or 'none'}"

    if key == "_remove_department":
        prefs = get_preferences(phone)
        depts = prefs.get("auto_bid_departments", [])
        depts = [d for d in depts if d != value]
        update_preference(phone, "auto_bid_departments", depts)
        await save_preferences_to_db(phone)
        return f"✅ Removed department '{value}'. Active departments: {', '.join(depts) or 'all'}"

    # List-append keys (keywords, departments, NAICS)
    if key in ("auto_bid_keywords", "auto_bid_departments", "auto_bid_naics"):
        prefs = get_preferences(phone)
        current = prefs.get(key, [])
        if value not in current:
            current.append(value)
        update_preference(phone, key, current)
        await save_preferences_to_db(phone)

        label = key.replace("auto_bid_", "").replace("_", " ")
        return f"✅ Added '{value}' to {label}. Active: {', '.join(current)}"

    if key == "auto_qualify_threshold":
        # Not implemented, and deliberately not stored: every qualification needs a human.
        return (
            "ℹ️ Auto-qualification is not available. Every bid needs a person to approve it "
            "in the web app, so this setting was not changed."
        )

    # Scalar keys
    update_preference(phone, key, value)
    await save_preferences_to_db(phone)

    if key.startswith("notify_"):
        action = "enabled" if value else "disabled"
        label = key.replace("notify_", "").replace("_", " ")
        return f"🔔 {label.title()} notifications {action}."

    if key == "summary_length":
        return f"📝 Summary style set to *{value}*."

    return f"✅ Setting updated: {key} = {value}"


# ---------------------------------------------------------------------------
# Document handler (PDF ingestion)
# ---------------------------------------------------------------------------


async def _handle_document(msg, settings) -> str:
    """Handle a document upload: download the PDF and create a bid deterministically (no LLM)."""
    from govbid.services.ingest_service import IngestError, ingest_pdf_bytes
    from govbid.services.whatsapp_service import download_media

    filename = msg.document_filename or "document"
    mime = msg.document_mime_type or ""

    if "pdf" not in mime.lower() and not filename.lower().endswith(".pdf"):
        return (
            f"📎 I received '{filename}' but I can only process PDF files. "
            "Please send your RFP as a PDF document."
        )

    try:
        pdf_bytes = await download_media(
            media_id=msg.document_id,
            access_token=settings.WHATSAPP_ACCESS_TOKEN,
        )
        created = await ingest_pdf_bytes(pdf_bytes, filename, source="whatsapp")
    except IngestError as exc:
        return f"⚠️ I could not use '{filename}': {exc.detail}."
    except Exception:
        logger.exception("Failed to process PDF '%s' from %s", filename, _last4(msg.sender))
        return (
            f"❌ Sorry, I couldn't process '{filename}'. "
            "The file may be corrupted or too large. Please try again or upload via the web app."
        )

    return (
        "✅ *Tender added*\n\n"
        f"📄 *File*: {filename}\n"
        f"📑 *Pages*: {created['pages']}\n"
        "🔄 *Next*: it is in the 'Discovered' stage. Nothing happens automatically: "
        "review it and start qualification from the web app."
    )


# ---------------------------------------------------------------------------
# Copilot response (with preferences context)
# ---------------------------------------------------------------------------


async def _get_copilot_response(
    message: str,
    sender: str,
    history: list[dict[str, str]],
    preferences: dict[str, Any] | None = None,
) -> str:
    """Call the CopilotAgent with user preferences as context."""
    try:
        from govbid.agents.copilot import CopilotAgent

        context: dict[str, Any] = {
            "message": message,
            "history": history,
            "channel": "whatsapp",
        }  # the sender's number is deliberately NOT sent to the model provider

        if preferences:
            context["user_preferences"] = preferences
            # Tell the agent about active filters
            kw = preferences.get("auto_bid_keywords", [])
            if kw:
                context["active_filters"] = (
                    f"User is focused on: {', '.join(kw)}. Prioritize these topics in responses."
                )

        agent = CopilotAgent()
        result = await agent.run(rfp_id="", context=context)
        if result.status == "error":
            # never relay internal error text (budgets, kill switch, provider errors) to a chat
            logger.warning("copilot run failed for a WhatsApp message: %s", result.errors)
            return (
                "I can't answer right now: the system may be paused, over its usage budget, "
                "or unavailable. Please check the web app."
            )
        return result.output or "I processed your request but have no response to show."

    except Exception:
        logger.exception("CopilotAgent failed for WhatsApp message from %s", sender)
        return (
            "Sorry, I'm having trouble right now. "
            "Please try again or use the web dashboard at app.govbid.ai"
        )
