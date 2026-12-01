"""
WhatsApp Business Cloud API service for GovBid AI.

Handles sending messages via Meta's Graph API, parsing incoming
webhook payloads (text + document messages), and downloading media.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)


def _api_base() -> str:
    from govbid.config import get_settings

    return get_settings().WHATSAPP_API_BASE.rstrip("/")


@dataclass
class IncomingMessage:
    """Parsed incoming WhatsApp message."""

    sender: str
    text: str
    message_id: str
    timestamp: str
    sender_name: str = ""
    msg_type: str = "text"
    # Document fields (populated when msg_type == "document")
    document_id: str = ""
    document_filename: str = ""
    document_mime_type: str = ""
    caption: str = ""


def parse_webhook_payload(payload: dict[str, Any]) -> list[IncomingMessage]:
    """Extract text and document messages from a WhatsApp webhook payload.

    Handles both text messages and document uploads (PDFs).
    """
    messages: list[IncomingMessage] = []

    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            contacts = {
                c["wa_id"]: c.get("profile", {}).get("name", "") for c in value.get("contacts", [])
            }

            for msg in value.get("messages", []):
                sender = msg.get("from", "")
                msg_type = msg.get("type", "")

                if msg_type == "text":
                    messages.append(
                        IncomingMessage(
                            sender=sender,
                            text=msg.get("text", {}).get("body", ""),
                            message_id=msg.get("id", ""),
                            timestamp=msg.get("timestamp", ""),
                            sender_name=contacts.get(sender, ""),
                            msg_type="text",
                        )
                    )
                elif msg_type == "document":
                    doc = msg.get("document", {})
                    messages.append(
                        IncomingMessage(
                            sender=sender,
                            text="",
                            message_id=msg.get("id", ""),
                            timestamp=msg.get("timestamp", ""),
                            sender_name=contacts.get(sender, ""),
                            msg_type="document",
                            document_id=doc.get("id", ""),
                            document_filename=doc.get("filename", ""),
                            document_mime_type=doc.get("mime_type", ""),
                            caption=doc.get("caption", ""),
                        )
                    )

    return messages


async def download_media(
    media_id: str,
    access_token: str,
) -> bytes:
    """Download a media file from WhatsApp Cloud API.

    Two-step process: first get the download URL, then fetch the file.

    Returns:
        Raw file bytes.
    """
    headers = {"Authorization": f"Bearer {access_token}"}

    async with aiohttp.ClientSession() as session:
        # Step 1: Get the media URL
        async with session.get(f"{_api_base()}/{media_id}", headers=headers) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Failed to get media URL: {await resp.text()}")
            media_info = await resp.json()
            download_url = media_info["url"]

        # Step 2: Download the actual file
        async with session.get(download_url, headers=headers) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Failed to download media: status {resp.status}")
            return await resp.read()


async def send_text_message(
    phone_number_id: str,
    access_token: str,
    to: str,
    text: str,
) -> dict[str, Any]:
    """Send a text message via WhatsApp Cloud API."""
    url = f"{_api_base()}/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    chunks = _chunk_text(text, max_len=4096)
    last_response: dict[str, Any] = {}

    async with aiohttp.ClientSession() as session:
        for chunk in chunks:
            body = {
                "messaging_product": "whatsapp",
                "to": to,
                "type": "text",
                "text": {"body": chunk},
            }
            async with session.post(url, json=body, headers=headers) as resp:
                last_response = await resp.json()
                if resp.status != 200:
                    logger.error("WhatsApp send failed: %s", last_response)
                else:
                    logger.info("WhatsApp message sent to %s", to)

    return last_response


async def send_text_checked(
    phone_number_id: str,
    access_token: str,
    to: str,
    text: str,
    *,
    timeout_seconds: float = 20.0,
) -> str:
    """Send ONE text message and say, truthfully, whether it was accepted. Returns Meta's message id.

    Unlike ``send_text_message`` (which logs a failure and returns normally), this raises:

    * ``NotSent``   - Meta refused it (a non-2xx answer) or we never reached Meta: nothing was sent;
    * ``Uncertain`` - the connection failed after the message was handed over, or the answer could not
                      be understood: it may have been sent, so the caller must not send it again.

    Meta only delivers free-form text inside the 24 hours after the recipient last wrote to the number;
    outside that window it answers with an error and this raises ``NotSent`` with its words.
    """
    from govbid.submission.adapters.base import NotSent, Uncertain

    if len(text) > 4096:
        raise NotSent("the message is longer than WhatsApp allows in one message")
    url = f"{_api_base()}/{phone_number_id}/messages"
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}}
    timeout = aiohttp.ClientTimeout(total=timeout_seconds, connect=min(10.0, timeout_seconds))
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=body, headers=headers) as resp:
                raw = await resp.text()
                status = resp.status
    except aiohttp.ClientConnectorError as exc:
        raise NotSent(f"could not reach WhatsApp: {exc}") from None
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise Uncertain(f"the connection to WhatsApp failed during the send: {exc}") from None
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError:
        payload = {}
    if status >= 500:
        # A server error does not say whether Meta accepted the message before failing: it may have.
        raise Uncertain(f"WhatsApp answered with a server error ({status}); it may have been sent")
    if status >= 400:
        message = ""
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            message = str(payload["error"].get("message", ""))
        raise NotSent(f"WhatsApp refused the message ({status}): {message or raw[:200]}")
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if (
        isinstance(messages, list)
        and messages
        and isinstance(messages[0], dict)
        and messages[0].get("id")
    ):
        return str(messages[0]["id"])
    raise Uncertain(f"WhatsApp answered {status} without a message id: {raw[:200]}")


async def mark_as_read(
    phone_number_id: str,
    access_token: str,
    message_id: str,
) -> None:
    """Mark an incoming message as read."""
    url = f"{_api_base()}/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    body = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=body, headers=headers) as resp:
            if resp.status != 200:
                logger.warning("Failed to mark message %s as read", message_id)


def _chunk_text(text: str, max_len: int = 4096) -> list[str]:
    """Split text into chunks respecting word boundaries."""
    if len(text) <= max_len:
        return [text]

    chunks: list[str] = []
    while text:
        if len(text) <= max_len:
            chunks.append(text)
            break
        split_at = text.rfind(" ", 0, max_len)
        if split_at == -1:
            split_at = max_len
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip()

    return chunks
