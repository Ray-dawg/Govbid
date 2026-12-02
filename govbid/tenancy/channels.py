"""A tenant's own channels: the bid mailbox, the alert recipients, the WhatsApp numbers.

Each tenant bids from its own mailbox and sending domain with its own credentials. They live in
``tenant_channels`` (tenant-owned, row-level security). The mailbox password is encrypted before it is
stored with ``CREDENTIAL_ENCRYPTION_KEY`` and is NEVER returned by the API or written to a log; the
ciphertext also names the tenant it belongs to, so a stored secret copied into another tenant's row is
refused rather than used.

Fail closed: without the key, a password cannot be stored; a channel that is not enabled is treated as not
configured; a secret that will not decrypt is a refusal to send, not a retry with something else.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from govbid.config import ConfigError, get_settings
from govbid.db import Database, Jsonb, get_db
from govbid.db.scope import require_tenant_id
from govbid.tenancy import netguard

KINDS = ("bid_email", "notify", "whatsapp")
SECURITIES = ("starttls", "ssl", "none")
_EMAIL = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


class ChannelError(ValueError):
    """The channel settings are not acceptable. The message says why."""


def valid_address(value: str) -> bool:
    return bool(value) and len(value) <= 254 and bool(_EMAIL.match(value.strip()))


def domain_of(address: str) -> str:
    return address.strip().rsplit("@", 1)[-1].lower()


# ------------------------------------------------------------------------------- the secret


def _fernet() -> Fernet:
    key = get_settings().CREDENTIAL_ENCRYPTION_KEY.strip()
    if not key:
        raise ConfigError(
            "CREDENTIAL_ENCRYPTION_KEY is not set, so a mailbox password cannot be stored or used."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise ConfigError("CREDENTIAL_ENCRYPTION_KEY is not a valid Fernet key.") from None


def encrypt_secret(secret: str, *, kind: str) -> str:
    tenant = str(require_tenant_id())
    payload = json.dumps({"tenant": tenant, "kind": kind, "secret": secret})
    return _fernet().encrypt(payload.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str, *, kind: str) -> str:
    tenant = str(require_tenant_id())
    try:
        data = json.loads(_fernet().decrypt(token.encode("ascii")).decode("utf-8"))
    except (InvalidToken, ValueError):
        raise ConfigError("the stored mailbox password cannot be read; enter it again") from None
    if data.get("tenant") != tenant or data.get("kind") != kind:
        raise ConfigError("the stored mailbox password does not belong to this tenant's channel")
    return str(data.get("secret") or "")


# ------------------------------------------------------------------------------- the view


@dataclass(frozen=True)
class ChannelView:
    """What the sending code needs, resolved from the current tenant's channels. Empty = not set up."""

    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_SECURITY: str = "starttls"
    SUBMISSION_FROM: str = ""
    SUBMISSION_COPY_TO: str = ""
    SUBMISSION_LEGAL_NAME: str = ""
    SENDING_DOMAIN: str = ""
    NOTIFY_EMAIL_TO: str = ""
    NOTIFY_FROM: str = ""
    NOTIFY_WHATSAPP_TO: str = ""
    WHATSAPP_NUMBERS: tuple[str, ...] = ()
    bid_email_enabled: bool = False
    notify_enabled: bool = False
    whatsapp_enabled: bool = False

    def whatsapp_allowed_senders(self) -> frozenset[str]:
        return frozenset(self.WHATSAPP_NUMBERS) if self.whatsapp_enabled else frozenset()


def _str(config: dict[str, Any], key: str) -> str:
    v = config.get(key)
    return v.strip() if isinstance(v, str) else ""


async def load(*, db: Database | None = None, with_secret: bool = True) -> ChannelView:
    """The current tenant's channels. A channel that is not enabled contributes nothing."""
    rows = await (db or get_db()).fetch_all(
        "SELECT kind, config, secret_ciphertext, enabled FROM tenant_channels"
    )
    by = {r["kind"]: r for r in rows}
    fields: dict[str, Any] = {}
    bid = by.get("bid_email")
    if bid and bid["enabled"]:
        c = bid["config"] or {}
        password = ""
        if with_secret and bid["secret_ciphertext"]:
            password = decrypt_secret(bid["secret_ciphertext"], kind="bid_email")
        fields.update(
            SMTP_HOST=_str(c, "host"),
            SMTP_PORT=int(c.get("port") or 587),
            SMTP_USERNAME=_str(c, "username"),
            SMTP_PASSWORD=password,
            SMTP_SECURITY=_str(c, "security") or "starttls",
            SUBMISSION_FROM=_str(c, "from_address"),
            SUBMISSION_COPY_TO=_str(c, "copy_to"),
            SUBMISSION_LEGAL_NAME=_str(c, "legal_name"),
            SENDING_DOMAIN=_str(c, "sending_domain"),
            bid_email_enabled=True,
        )
    note = by.get("notify")
    if note and note["enabled"]:
        c = note["config"] or {}
        fields.update(
            NOTIFY_EMAIL_TO=_str(c, "email_to"),
            NOTIFY_FROM=_str(c, "from_address"),
            NOTIFY_WHATSAPP_TO=_str(c, "whatsapp_to"),
            notify_enabled=True,
        )
    wa = by.get("whatsapp")
    # WhatsApp is the PLATFORM's to switch on (it is off by default: businesses get email alerts only). While it
    # is off, nothing a business has set up routes, sends or is accepted.
    if (
        wa
        and wa["enabled"]
        and await (db or get_db()).fetch_val("SELECT platform_whatsapp_enabled()")
    ):
        numbers = await (db or get_db()).fetch_all(
            "SELECT number FROM my_whatsapp_numbers() WHERE verified"
        )
        fields.update(
            WHATSAPP_NUMBERS=tuple(r["number"] for r in numbers),
            whatsapp_enabled=True,
        )
    return ChannelView(**fields)


# ------------------------------------------------------------------------------- the API's view


async def describe(*, db: Database | None = None) -> dict[str, Any]:
    """Every channel as the API shows it: settings, whether a secret is stored, never the secret."""
    rows = await (db or get_db()).fetch_all(
        "SELECT kind, config, secret_ciphertext IS NOT NULL AS secret_set, enabled, updated_at, "
        "updated_by FROM tenant_channels"
    )
    out: dict[str, Any] = {k: {"configured": False, "enabled": False, "config": {}} for k in KINDS}
    for r in rows:
        out[r["kind"]] = {
            "configured": True,
            "enabled": r["enabled"],
            "config": r["config"] or {},
            "secret_set": r["secret_set"],
            "updated_at": r["updated_at"],
            "updated_by": r["updated_by"],
        }
    out["whatsapp"]["platform_available"] = bool(
        await (db or get_db()).fetch_val("SELECT platform_whatsapp_enabled()")
    )
    out["whatsapp"]["numbers"] = [
        {"number": r["number"], "verified": r["verified"], "requested_at": r["requested_at"],
         "verified_at": r["verified_at"]}
        for r in await (db or get_db()).fetch_all("SELECT * FROM my_whatsapp_numbers()")
    ]  # fmt: skip
    return out


def _clean_bid_email(config: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "host", "port", "security", "username", "from_address", "copy_to", "sending_domain",
        "legal_name",
    }  # fmt: skip
    unknown = set(config) - allowed
    if unknown:
        raise ChannelError(f"unknown mailbox setting(s): {sorted(unknown)}")
    host = _str(config, "host")
    sender = _str(config, "from_address")
    if not host:
        raise ChannelError("the mail server host is required")
    if not valid_address(sender):
        raise ChannelError("from_address must be a valid email address")
    security = _str(config, "security") or "starttls"
    if security not in SECURITIES:
        raise ChannelError(f"security must be one of {SECURITIES}")
    port = config.get("port", 587)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ChannelError("port must be a whole number from 1 to 65535")
    copy_to = _str(config, "copy_to")
    if copy_to and not valid_address(copy_to):
        raise ChannelError("copy_to must be a valid email address")
    domain = _str(config, "sending_domain").lower() or domain_of(sender)
    if domain != domain_of(sender):
        raise ChannelError("the sending domain must be the domain of from_address")
    legal = _str(config, "legal_name")
    if not legal:
        raise ChannelError(
            "legal_name is required: the legal entity this mailbox belongs to. A bid is sent only "
            "from the mailbox of the business whose name is on it."
        )
    return {
        "host": host, "port": port, "security": security, "username": _str(config, "username"),
        "from_address": sender, "copy_to": copy_to, "sending_domain": domain, "legal_name": legal,
    }  # fmt: skip


def _clean_notify(config: dict[str, Any]) -> dict[str, Any]:
    unknown = set(config) - {"email_to", "from_address", "whatsapp_to"}
    if unknown:
        raise ChannelError(f"unknown alert setting(s): {sorted(unknown)}")
    email_to, sender = _str(config, "email_to"), _str(config, "from_address")
    if email_to and not valid_address(email_to):
        raise ChannelError("email_to must be a valid email address")
    if sender and not valid_address(sender):
        raise ChannelError("from_address must be a valid email address")
    return {
        "email_to": email_to,
        "from_address": sender,
        "whatsapp_to": _str(config, "whatsapp_to"),
    }


def _clean_whatsapp(config: dict[str, Any]) -> dict[str, Any]:
    unknown = set(config) - {"numbers"}
    if unknown:
        raise ChannelError(f"unknown WhatsApp setting(s): {sorted(unknown)}")
    numbers = config.get("numbers") or []
    if not isinstance(numbers, list) or not all(isinstance(n, str) for n in numbers):
        raise ChannelError("numbers must be a list of phone numbers")
    cleaned = sorted({n.strip() for n in numbers if n.strip()})
    if any(not re.fullmatch(r"\d{6,20}", n) for n in cleaned):
        raise ChannelError("a WhatsApp number is digits only, with the country code, no plus sign")
    return {"numbers": cleaned}


async def put(
    kind: str,
    config: dict[str, Any],
    *,
    updated_by: str,
    enabled: bool,
    password: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:
    """Create or replace the current tenant's channel of this kind.

    ``password`` is the mailbox password: stored encrypted, left unchanged when omitted, and required
    before the channel can be enabled when the server asks for a login.
    """
    if kind not in KINDS:
        raise ChannelError(f"unknown channel {kind!r}")
    if kind == "whatsapp" and not await (db or get_db()).fetch_val(
        "SELECT platform_whatsapp_enabled()"
    ):
        raise ChannelError("WhatsApp is not available on this platform: alerts go by email only")
    cleaned = {
        "bid_email": _clean_bid_email,
        "notify": _clean_notify,
        "whatsapp": _clean_whatsapp,
    }[kind](config)
    if password is not None and kind != "bid_email":
        raise ChannelError("only the bid mailbox has a password")
    db = db or get_db()
    existing = await db.fetch_one(
        "SELECT secret_ciphertext FROM tenant_channels WHERE kind = %s", (kind,)
    )
    ciphertext = existing["secret_ciphertext"] if existing else None
    if password:
        ciphertext = encrypt_secret(password, kind=kind)
    if kind == "bid_email":
        # the host is vetted when it is set and again every time it is connected to
        try:
            await asyncio.to_thread(netguard.check_mail_host, cleaned["host"], cleaned["port"])
        except netguard.HostNotAllowed as exc:
            raise ChannelError(str(exc)) from None
    if kind == "bid_email" and enabled:
        if cleaned["username"] and not ciphertext:
            raise ChannelError("this mail server needs a login: enter the mailbox password first")
        if cleaned["security"] == "none" and not get_settings().SMTP_ALLOW_PRIVATE_HOSTS:
            raise ChannelError("an unencrypted connection to a mail server is not allowed")
    if kind == "whatsapp":
        # A business REQUESTS its numbers; the platform VERIFIES each one is really theirs before it routes
        # anything. A number someone else asked for first is just "unavailable": nobody is told who.
        refused = []
        for n in cleaned["numbers"]:
            answer = await db.fetch_val("SELECT request_whatsapp_number(%s, %s)", (n, updated_by))
            if answer == "unavailable":
                refused.append(n)
        if refused:
            raise ChannelError(
                f"{', '.join(refused)} cannot be registered; contact the platform operator"
            )
        # a number the business no longer lists stops routing at once (the registry follows the list)
        for held in await db.fetch_all("SELECT number FROM my_whatsapp_numbers()"):
            if held["number"] not in cleaned["numbers"]:
                await db.fetch_val("SELECT release_my_whatsapp_number(%s)", (held["number"],))
        cleaned = {}  # the numbers live in the registry, not in the channel row
    await db.execute(
        """
        INSERT INTO tenant_channels (kind, config, secret_ciphertext, enabled, updated_by)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (tenant_id, kind) DO UPDATE
           SET config = EXCLUDED.config, secret_ciphertext = EXCLUDED.secret_ciphertext,
               enabled = EXCLUDED.enabled, updated_at = now(), updated_by = EXCLUDED.updated_by
        """,
        (kind, Jsonb(cleaned), ciphertext, enabled, updated_by),
    )
    return (await describe(db=db))[kind]
