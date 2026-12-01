"""The channel adapter interface, and the one thing every adapter must be shown before it acts.

An adapter turns a message into a delivery. It never decides WHETHER to deliver: that is the service's
job, made after every check, and proved to the adapter by an :class:`Authorization` that only
``issue`` can create. An adapter called without one, for the wrong channel, or in the wrong mode (a
rehearsal adapter handed a live authorisation, an email adapter handed a rehearsal) refuses.

Nothing in this package signs in to a portal. ``manual`` exists precisely so that a person does.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Any

_KEY = object()
_ADDRESS = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


class SubmissionError(Exception):
    """Base class: delivery did not complete as asked."""


class Unauthorized(SubmissionError):
    """An adapter was called without a valid authorisation for this channel and mode."""


class NotSent(SubmissionError):
    """Delivery definitely did not happen: nothing reached the destination. Safe to report as failed."""


class MailboxMismatch(NotSent, Unauthorized):
    """The mailbox is not the one of the business whose legal name is on the package. A hard failure:
    nothing is sent, ever, from a mailbox that belongs to another business. It is both "not authorised"
    (the adapter refuses) and "not sent" (nothing left, so the attempt is recorded as failed, not unknown)."""


class Uncertain(SubmissionError):
    """Delivery may or may not have happened (a timeout or a dropped connection after the message was
    handed over). It is NEVER retried by the system: a person checks and says what happened."""


@dataclass(frozen=True)
class Authorization:
    submission_id: str
    rfp_id: str
    channel: str
    mode: str  # dry_run | live
    destination: str | None
    package_sha256: str
    # The business this send is for, and the legal name on the package: an adapter refuses to act unless
    # the mailbox it would use belongs to exactly this business.
    tenant_id: str = ""
    legal_name: str = ""
    _key: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._key is not _KEY:
            raise Unauthorized("an Authorization can only be issued by the submission service")


def issue(
    *,
    submission_id: str,
    rfp_id: str,
    channel: str,
    mode: str,
    destination: str | None,
    package_sha256: str,
    tenant_id: str = "",
    legal_name: str = "",
) -> Authorization:
    """Called by ``govbid.submission.service`` after every check has passed, and by nothing else."""
    return Authorization(
        submission_id, rfp_id, channel, mode, destination, package_sha256, tenant_id, legal_name,
        _key=_KEY,
    )  # fmt: skip


@dataclass(frozen=True)
class OutboundMessage:
    sender: str
    to: str
    copy_to: str | None
    subject: str
    message_id: str
    raw: bytes  # the exact bytes that are sent (or, in a rehearsal, would have been)
    attachments: tuple[str, ...]  # names, for the receipt


@dataclass(frozen=True)
class Receipt:
    kind: str  # smtp | rehearsal | handoff
    detail: dict[str, Any]


def valid_address(value: str | None) -> bool:
    return bool(value) and len(value) <= 254 and _ADDRESS.fullmatch(value) is not None


def _clean_header(value: str, what: str) -> str:
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"{what} contains a control character")
    return value.strip()


def build_message(
    *,
    sender: str,
    to: str,
    copy_to: str | None,
    subject: str,
    body: str,
    attachments: list[tuple[str, str, bytes]],
    message_id: str,
    date: datetime,
) -> OutboundMessage:
    """Build the email once. Every address is validated and no header can carry a line break."""
    for label, address in (("sender", sender), ("destination", to)):
        if not valid_address(address):
            raise ValueError(f"the {label} address is not a single valid email address")
    if copy_to and not valid_address(copy_to):
        raise ValueError("the copy-to address is not a single valid email address")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = _clean_header(subject, "the subject")
    msg["Date"] = format_datetime(date)
    msg["Message-ID"] = _clean_header(message_id, "the message id")
    msg.set_content(body)
    for name, media_type, data in attachments:
        main, _, sub = media_type.partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub or "octet-stream", filename=name)
    return OutboundMessage(
        sender=sender,
        to=to,
        copy_to=copy_to or None,
        subject=str(msg["Subject"]),
        message_id=message_id,
        raw=msg.as_bytes(policy=policy.SMTP),  # CRLF line endings, as SMTP requires
        attachments=tuple(name for name, _, _ in attachments),
    )


class Adapter(ABC):
    channel: str = ""
    mode: str = ""  # the one mode this adapter acts in

    async def deliver(self, auth: Authorization, message: OutboundMessage | None) -> Receipt:
        if not isinstance(auth, Authorization):
            raise Unauthorized("no authorisation")
        if auth.channel != self.channel or auth.mode != self.mode:
            raise Unauthorized(
                f"this adapter acts on {self.channel}/{self.mode}, not {auth.channel}/{auth.mode}"
            )
        return await self._deliver(auth, message)

    @abstractmethod
    async def _deliver(self, auth: Authorization, message: OutboundMessage | None) -> Receipt: ...
