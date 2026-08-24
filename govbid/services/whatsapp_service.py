"""
WhatsApp Business Cloud API service for GovBid AI.

Handles sending messages via Meta's Graph API, parsing incoming
webhook payloads (text + document messages), and downloading media.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

_GRAPH_API = "https://graph.facebook.com/v21.0"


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
                c["wa_id"]: c.get("profile", {}).get("name", "")
                for c in value.get("contacts", [])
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
        async with session.get(
            f"{_GRAPH_API}/{media_id}", headers=headers
        ) as resp:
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
    url = f"{_GRAPH_API}/{phone_number_id}/messages"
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


async def mark_as_read(
    phone_number_id: str,
    access_token: str,
    message_id: str,
) -> None:
    """Mark an incoming message as read."""
    url = f"{_GRAPH_API}/{phone_number_id}/messages"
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
