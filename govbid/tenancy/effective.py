"""The settings the CURRENT tenant's work actually runs under.

Platform settings (``govbid.config.Settings``) are the same for everyone. A few of the values the alert and
bid code reads are a business's own: its mailbox, who its alerts go to, its WhatsApp numbers, how severe an
alert must be to leave its inbox. This wraps the platform settings and overlays the current tenant's, so
code written against ``settings.NOTIFY_EMAIL_TO`` or ``settings.SMTP_HOST`` gets THIS business's value and
never another's. A tenant cannot loosen a platform floor: its severity threshold may only be stricter and
its daily cap only lower.
"""

from __future__ import annotations

from typing import Any

from govbid.config import Settings, get_settings
from govbid.db import Database, get_db
from govbid.tenancy import channels
from govbid.tenancy import settings as tenant_settings

_SEVERITIES = ("info", "attention", "urgent")


class EffectiveSettings:
    def __init__(self, base: Settings, overrides: dict[str, Any], senders: frozenset[str]) -> None:
        self._base = base
        self._overrides = overrides
        self._senders = senders

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._overrides:
            return self._overrides[name]
        return getattr(self._base, name)

    def whatsapp_allowed_senders(self) -> frozenset[str]:
        return self._senders


async def effective_settings(db: Database | None = None) -> EffectiveSettings:
    db = db or get_db()
    base = get_settings()
    ch = await channels.load(db=db)
    mine = await tenant_settings.get(db=db)
    overrides: dict[str, Any] = {
        name: getattr(ch, name)
        for name in (
            "SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_SECURITY",
            "SUBMISSION_FROM", "SUBMISSION_COPY_TO", "NOTIFY_EMAIL_TO", "NOTIFY_FROM",
            "NOTIFY_WHATSAPP_TO",
        )
    }  # fmt: skip
    floor = base.NOTIFY_EXTERNAL_MIN_SEVERITY
    sev = mine.notify_min_severity
    if sev in _SEVERITIES and _SEVERITIES.index(sev) >= _SEVERITIES.index(floor):
        overrides["NOTIFY_EXTERNAL_MIN_SEVERITY"] = sev
    if mine.notify_max_per_day:
        overrides["NOTIFY_MAX_EXTERNAL_PER_DAY"] = min(
            mine.notify_max_per_day, base.NOTIFY_MAX_EXTERNAL_PER_DAY
        )
    return EffectiveSettings(base, overrides, ch.whatsapp_allowed_senders())
