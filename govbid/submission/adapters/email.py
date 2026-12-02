"""The email adapter: one message, over SMTP, to the one address the tender names.

What it will not do: send unencrypted to any host but this machine, send to more than the destination
(and the optional copy to the company's own mailbox), or guess. It distinguishes the two ways a send can
go wrong, because they need opposite handling:

  * NotSent    - the server refused before it accepted the message (cannot connect, will not
                 authenticate, refused the sender or the recipient, or answered the end of the message
                 with an error). Nothing was delivered. The attempt is recorded as failed.
  * Uncertain  - the connection died or timed out while the message was being handed over. It may have
                 arrived. It is never retried: a person checks the mailbox and says what happened.

SMTP "accepted" means the sending server took responsibility for the message. It does not mean the buyer
has it: the receipt says so (OPEN_QUESTIONS 62).
"""

from __future__ import annotations

import asyncio
import hashlib
import smtplib
import ssl
from datetime import UTC, datetime
from ipaddress import ip_address

from govbid.config import get_settings
from govbid.db.scope import current_tenant_id
from govbid.submission import EMAIL, LIVE
from govbid.submission.adapters.base import (
    Adapter,
    Authorization,
    MailboxMismatch,
    NotSent,
    OutboundMessage,
    Receipt,
    Unauthorized,
    Uncertain,
    valid_address,
)
from govbid.tenancy import netguard
from govbid.tenancy.channels import ChannelView
from govbid.tenancy.channels import load as load_channels

_LOCAL = {"localhost"}


def _is_local(host: str) -> bool:
    if host.lower() in _LOCAL:
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class EmailAdapter(Adapter):
    channel = EMAIL
    mode = LIVE

    def __init__(self, channels: ChannelView | None = None) -> None:
        self._channels = channels

    async def _deliver(self, auth: Authorization, message: OutboundMessage | None) -> Receipt:
        if message is None:
            raise NotSent("there is no message to send")
        if auth.destination != message.to:
            raise Unauthorized(
                "the message is addressed to someone the authorisation does not name"
            )
        # A tenant sends only from its OWN mailbox, and only for the business whose legal name is on the
        # package. Anything else is refused before a connection is made.
        tenant = current_tenant_id()
        if tenant is None or auth.tenant_id != str(tenant):
            raise MailboxMismatch("this send is not for the business that is asking to send it")
        s = self._channels or await load_channels()
        if not s.SMTP_HOST or not valid_address(s.SUBMISSION_FROM):
            raise NotSent("the email channel is not configured (the bid mailbox is not set up)")
        if not auth.legal_name or _norm(s.SUBMISSION_LEGAL_NAME) != _norm(auth.legal_name):
            raise MailboxMismatch(
                "the bid mailbox belongs to a different legal entity than the one named on the package"
            )
        if s.SMTP_SECURITY == "none" and not _is_local(s.SMTP_HOST):
            raise NotSent("a bid is never sent unencrypted to a host other than this machine")
        if message.sender != s.SUBMISSION_FROM:
            raise MailboxMismatch("the message is not from this business's own mailbox")
        recipients = [message.to] + ([message.copy_to] if message.copy_to else [])
        return await asyncio.to_thread(self._send, s, message, recipients)

    @staticmethod
    def _send(s: ChannelView, message: OutboundMessage, recipients: list[str]) -> Receipt:
        code, reply = smtp_transfer(s, message.sender, recipients, message.raw)
        return Receipt(
            "smtp",
            {
                "smtp_response": f"{code} {reply}",
                "message_id": message.message_id,
                "to": message.to,
                "copy_to": message.copy_to,
                "subject": message.subject,
                "attachments": list(message.attachments),
                "message_bytes": len(message.raw),
                "message_sha256": hashlib.sha256(message.raw).hexdigest(),
                "accepted_at": datetime.now(UTC).isoformat(),
                "note": "accepted by the sending mail server; delivery to the buyer is not confirmed",
            },
        )


def _norm(name: str) -> str:
    return " ".join((name or "").split()).casefold()


class _SafeSMTP(smtplib.SMTP):
    """SMTP that connects only to an address vetted at that moment (``self._host`` stays the NAME, so TLS
    still checks the certificate against it)."""

    def _get_socket(self, host: str, port: int, timeout: float):  # type: ignore[override]
        return netguard.connect(host, port, timeout, self.source_address)


class _SafeSMTP_SSL(smtplib.SMTP_SSL):
    def _get_socket(self, host: str, port: int, timeout: float):  # type: ignore[override]
        raw = netguard.connect(host, port, timeout, self.source_address)
        return self.context.wrap_socket(raw, server_hostname=self._host)


def smtp_transfer(
    s: ChannelView, sender: str, recipients: list[str], raw: bytes
) -> tuple[int, str]:
    """Hand one message to the configured mail server. Returns ``(code, reply)`` once it is accepted.

    Raises ``NotSent`` when the server refused before accepting the message (nothing was delivered) and
    ``Uncertain`` when the connection failed while the message was being handed over (it may have been).
    Used for bids and for alerts alike, so both get the same two-way distinction.
    """
    smtp: smtplib.SMTP
    timeout = get_settings().SMTP_TIMEOUT_SECONDS
    try:
        if s.SMTP_SECURITY == "ssl":
            smtp = _SafeSMTP_SSL(
                s.SMTP_HOST,
                s.SMTP_PORT,
                timeout=timeout,
                context=ssl.create_default_context(),
            )
        else:
            smtp = _SafeSMTP(s.SMTP_HOST, s.SMTP_PORT, timeout=timeout)
    except (OSError, smtplib.SMTPException, netguard.HostNotAllowed) as exc:
        raise NotSent(f"could not connect to the mail server: {exc}") from None
    try:
        # Everything up to and including the recipients happens BEFORE any message data is handed
        # over, so a failure here cannot have delivered anything.
        try:
            smtp.ehlo()
            if s.SMTP_SECURITY == "starttls":
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            if s.SMTP_USERNAME:
                smtp.login(s.SMTP_USERNAME, s.SMTP_PASSWORD)
            code, reply = smtp.mail(sender)
            if code != 250:
                raise NotSent(f"the mail server refused the sender: {code} {_text(reply)}")
            for r in recipients:
                code, reply = smtp.rcpt(r)
                if code not in (250, 251):
                    raise NotSent(f"the mail server refused {r}: {code} {_text(reply)}")
        except NotSent:
            raise
        except (OSError, smtplib.SMTPException) as exc:
            raise NotSent(f"the mail server refused the connection: {exc}") from None
        try:
            code, reply = smtp.data(raw)
        except smtplib.SMTPDataError as exc:
            # The server answered the end of the message with an error: it did not accept it.
            raise NotSent(f"the mail server did not accept the message: {exc}") from None
        except (OSError, smtplib.SMTPException) as exc:
            raise Uncertain(
                f"the connection failed while the message was being handed over: {exc}"
            ) from None
        if code != 250:
            raise NotSent(f"the mail server did not accept the message: {code} {_text(reply)}")
        return code, _text(reply)
    finally:
        try:
            smtp.quit()
        except Exception:  # noqa: BLE001 - the message is already decided one way or the other
            try:
                smtp.close()
            except Exception:  # noqa: BLE001, S110 - closing a connection that already failed: nothing more to do
                pass


def _text(reply: bytes | str) -> str:
    return reply.decode("utf-8", "replace") if isinstance(reply, bytes) else str(reply)
