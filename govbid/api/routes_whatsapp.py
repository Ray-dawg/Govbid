"""
WhatsApp webhook endpoint for GovBid AI.

Handles three types of interactions:
  1. Text messages → routed to CopilotAgent (with user preferences as context)
  2. Document uploads (PDFs) → ingested via IngestionAgent
  3. Settings commands → update user preferences

Setup:
  1. Create a Meta Developer App at https://developers.facebook.com
  2. Add the WhatsApp product
  3. Set webhook URL to: https://api.govbid.ai/api/whatsapp/webhook
  4. Set verify token to match WHATSAPP_VERIFY_TOKEN env var
  5. Subscribe to "messages" webhook field
"""

from __future__ import annotations

import base64
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

logger = logging.getLogger(__name__)
router = APIRouter()

# In-memory conversation history per sender
_conversation_history: dict[str, list[dict[str, str]]] = {}
_MAX_HISTORY = 10


@router.get("/whatsapp/webhook")
async def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Handle Meta webhook verification."""
    from govbid.config import get_settings

    settings = get_settings()
    if hub_mode == "subscribe" and hub_verify_token == settings.WHATSAPP_VERIFY_TOKEN:
        logger.info("WhatsApp webhook verified")
        return PlainTextResponse(content=hub_challenge)

    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/whatsapp/webhook")
async def handle_webhook(request: Request) -> dict[str, str]:
    """Process incoming WhatsApp messages — text, PDFs, and settings."""
    from govbid.config import get_settings
    from govbid.services.whatsapp_service import (
        mark_as_read,
        parse_webhook_payload,
        send_text_message,
    )

    settings = get_settings()
    payload: dict[str, Any] = await request.json()
    messages = parse_webhook_payload(payload)

    if not messages:
        return {"status": "ok"}

    for msg in messages:
        logger.info(
            "WhatsApp %s from %s: %s",
            msg.msg_type,
            msg.sender_name or msg.sender,
            msg.text[:100] or msg.document_filename,
        )

        # Route based on message type
        if msg.msg_type == "document":
            response_text = await _handle_document(msg, settings)
        else:
            response_text = await _handle_text(msg)

        # Send response
        await send_text_message(
            phone_number_id=settings.WHATSAPP_PHONE_NUMBER_ID,
            access_token=settings.WHATSAPP_ACCESS_TOKEN,
            to=msg.sender,
            text=response_text,
        )

        # Mark as read
        await mark_as_read(
            phone_number_id=settings.WHATSAPP_PHONE_NUMBER_ID,
            access_token=settings.WHATSAPP_ACCESS_TOKEN,
            message_id=msg.message_id,
        )

    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Text message handler (settings commands + copilot chat)
# ---------------------------------------------------------------------------


async def _handle_text(msg) -> str:
    """Handle a text message — check for settings commands first, then copilot."""
    from govbid.services.user_preferences import (
        SETTINGS_HELP,
        format_preferences,
        get_preferences,
        load_preferences_from_db,
        parse_settings_command,
        save_preferences_to_db,
        update_preference,
    )

    await load_preferences_from_db(msg.sender)

    # Check if this is a settings command
    parsed = parse_settings_command(msg.text)
    if parsed is not None:
        return await _handle_settings_command(msg.sender, parsed)

    # Otherwise, route to CopilotAgent with preferences context
    history = _conversation_history.get(msg.sender, [])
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
    _conversation_history[msg.sender] = history[-_MAX_HISTORY * 2:]

    return response_text


async def _handle_settings_command(
    phone: str, parsed: tuple[str, Any]
) -> str:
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

    # Scalar keys
    update_preference(phone, key, value)
    await save_preferences_to_db(phone)

    if key == "auto_qualify_threshold":
        if value > 0:
            return f"✅ Auto-qualification enabled. Bids scoring ≥{value} will be auto-approved."
        return "✅ Auto-qualification disabled. All bids require manual approval."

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
    """Handle a document upload — download and ingest the PDF."""
    from govbid.services.whatsapp_service import download_media

    filename = msg.document_filename or "document"
    mime = msg.document_mime_type or ""

    if "pdf" not in mime.lower() and not filename.lower().endswith(".pdf"):
        return (
            f"📎 I received '{filename}' but I can only process PDF files. "
            "Please send your RFP as a PDF document."
        )

    try:
        # Step 1: Download the PDF from WhatsApp
        pdf_bytes = await download_media(
            media_id=msg.document_id,
            access_token=settings.WHATSAPP_ACCESS_TOKEN,
        )
        pdf_b64 = base64.b64encode(pdf_bytes).decode("utf-8")

        logger.info(
            "Downloaded PDF '%s' (%d bytes) from %s",
            filename,
            len(pdf_bytes),
            msg.sender,
        )

        # Step 2: Run IngestionAgent
        from govbid.agents.ingestion import IngestionAgent

        agent = IngestionAgent()
        result = await agent.run(
            rfp_id="",
            context={
                "pdf_base64": pdf_b64,
                "filename": filename,
                "source": "whatsapp",
                "submitted_by": msg.sender,
            },
        )

        if result.status == "error":
            return (
                f"⚠️ I received '{filename}' but had trouble processing it:\n"
                f"{result.output[:500]}\n\n"
                "Try uploading again or use the web dashboard."
            )

        return (
            f"✅ *RFP Ingested Successfully*\n\n"
            f"📄 *File*: {filename}\n"
            f"📊 *Status*: Processing complete\n"
            f"🔄 *Next*: The bid is now in the 'Discovered' stage. "
            "I'll qualify it automatically and let you know if it's worth pursuing.\n\n"
            f"_Say 'show pipeline' to see all active bids._"
        )

    except Exception:
        logger.exception("Failed to process PDF '%s' from %s", filename, msg.sender)
        return (
            f"❌ Sorry, I couldn't process '{filename}'. "
            "The file may be corrupted or too large. "
            "Please try again or upload via the web dashboard."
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
            "sender": sender,
        }

        if preferences:
            context["user_preferences"] = preferences
            # Tell the agent about active filters
            kw = preferences.get("auto_bid_keywords", [])
            if kw:
                context["active_filters"] = (
                    f"User is focused on: {', '.join(kw)}. "
                    "Prioritize these topics in responses."
                )

        agent = CopilotAgent()
        result = await agent.run(rfp_id="", context=context)
        return result.output or "I processed your request but have no response to show."

    except Exception:
        logger.exception("CopilotAgent failed for WhatsApp message from %s", sender)
        return (
            "Sorry, I'm having trouble right now. "
            "Please try again or use the web dashboard at app.govbid.ai"
        )
