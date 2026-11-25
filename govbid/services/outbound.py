"""The single chokepoint for messages that leave the system (WhatsApp now; email in Phase 7).

Every outbound message is checked against the system controls and written to the append-only
audit log BEFORE anything is sent:

  * kill switch engaged  -> refused (``KillSwitchEngaged``)
  * dry-run on (default) -> NOT sent; the intended message is audited as ``would_send``
  * otherwise            -> audited, then sent

Failure to write the audit row means the message is not sent.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.config import get_settings
from govbid.safety import audit, controls

logger = logging.getLogger(__name__)


def _last4(value: str) -> str:
    return "…" + value[-4:] if value else "?"


async def send_whatsapp_text(to: str, text: str) -> dict[str, Any]:
    """Send (or, in dry-run, record) a WhatsApp text message. Returns ``{"sent": bool, ...}``."""
    c = await controls.get_controls()
    if c.kill_switch:
        raise controls.KillSwitchEngaged("kill switch is engaged; message not sent")

    detail = {"channel": "whatsapp", "to": _last4(to), "chars": len(text), "preview": text[:120]}
    if c.dry_run:
        await audit.record(
            "outbound", "system", subject="whatsapp", detail={**detail, "would_send": True}
        )
        return {"sent": False, "dry_run": True}

    await audit.record(
        "outbound", "system", subject="whatsapp", detail={**detail, "would_send": False}
    )
    from govbid.services.whatsapp_service import send_text_message

    settings = get_settings()
    await send_text_message(
        phone_number_id=settings.WHATSAPP_PHONE_NUMBER_ID,
        access_token=settings.WHATSAPP_ACCESS_TOKEN,
        to=to,
        text=text,
    )
    return {"sent": True, "dry_run": False}
