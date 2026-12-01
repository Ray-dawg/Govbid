"""Test SETUP for a business's channels (its bid mailbox, alert recipients, WhatsApp numbers).

The settings used to be environment variables for the one operator; they are now each tenant's own rows in
``tenant_channels``. ``set_channels`` takes the old names so a test reads as it always did, and writes the
rows directly (validation is bypassed on purpose: some tests need a half-configured channel).
"""

from __future__ import annotations

from typing import Any

from govbid.db import Database, Jsonb
from govbid.db.scope import current_tenant_id, platform_scope

_BID = {
    "SMTP_HOST": "host",
    "SMTP_PORT": "port",
    "SMTP_SECURITY": "security",
    "SMTP_USERNAME": "username",
    "SUBMISSION_FROM": "from_address",
    "SUBMISSION_COPY_TO": "copy_to",
    "SUBMISSION_LEGAL_NAME": "legal_name",
}
_NOTIFY = {
    "NOTIFY_EMAIL_TO": "email_to",
    "NOTIFY_FROM": "from_address",
    "NOTIFY_WHATSAPP_TO": "whatsapp_to",
}


async def _merge(db: Database, kind: str, changes: dict[str, Any], enabled: bool | None) -> None:
    row = await db.fetch_one("SELECT config, enabled FROM tenant_channels WHERE kind = %s", (kind,))
    config = dict((row or {}).get("config") or {})
    config.update(changes)
    on = (row["enabled"] if row else True) if enabled is None else enabled
    await db.execute(
        "INSERT INTO tenant_channels (kind, config, enabled, updated_by) VALUES (%s, %s, %s, 'test-setup') "
        "ON CONFLICT (tenant_id, kind) DO UPDATE SET config = EXCLUDED.config, enabled = EXCLUDED.enabled",
        (kind, Jsonb(config), on),
    )


async def set_channels(db: Database, **env: Any) -> None:
    """``set_channels(db, SMTP_HOST="127.0.0.1", SUBMISSION_FROM="bids@x.example", NOTIFY_EMAIL_TO=...)``."""
    bid = {_BID[k]: v for k, v in env.items() if k in _BID}
    note = {_NOTIFY[k]: v for k, v in env.items() if k in _NOTIFY}
    if bid:
        await _merge(db, "bid_email", bid, None)
    if note:
        await _merge(db, "notify", note, None)
    if "WHATSAPP_ALLOWED_SENDERS" in env:
        numbers = [n.strip() for n in str(env["WHATSAPP_ALLOWED_SENDERS"]).split(",") if n.strip()]
        await _merge(db, "whatsapp", {}, True)
        mine = current_tenant_id()
        for n in numbers:  # the platform has verified that these numbers really are this business's
            with platform_scope():
                await db.execute(
                    "INSERT INTO whatsapp_numbers (number, tenant_id, requested_by, verified_at, verified_by) "
                    "VALUES (%s, %s, 'test-setup', now(), 'test-setup') ON CONFLICT (number) DO UPDATE "
                    "SET tenant_id = EXCLUDED.tenant_id, verified_at = now(), verified_by = 'test-setup'",
                    (n, mine),
                )
    unknown = set(env) - set(_BID) - set(_NOTIFY) - {"WHATSAPP_ALLOWED_SENDERS"}
    if unknown:
        raise AssertionError(f"not a channel setting: {sorted(unknown)}")
