"""Phase 7, the channel adapters (W14): what each one will and will not do.

The email adapter is tested against a REAL SMTP conversation: a server this process starts on 127.0.0.1
(aiosmtpd) that keeps what it is sent. Nothing leaves the machine. The refusals are the point: no
authorisation, the wrong mode, the wrong address, an unconfigured or unencrypted channel.
"""

from __future__ import annotations

import email
import hashlib
import pathlib
import re
import socket
from datetime import UTC, datetime
from email import policy

import pytest

from govbid.db import Database
from govbid.db.scope import current_tenant_id
from govbid.submission import DRY_RUN, EMAIL, LIVE, MANUAL
from govbid.submission.adapters import (
    EmailAdapter,
    ManualHandoffAdapter,
    RehearsalAdapter,
    get_adapter,
)
from govbid.submission.adapters.base import (
    Authorization,
    MailboxMismatch,
    NotSent,
    OutboundMessage,
    Unauthorized,
    Uncertain,
    build_message,
    issue,
    valid_address,
)

from .channel_helpers import set_channels
from .submission_helpers import LEGAL_NAME, SinkHandler

TO = "bids@dept.gc.ca"
FROM = "bids@company.example"


def message(**over) -> OutboundMessage:
    args = dict(
        sender=FROM,
        to=TO,
        copy_to=None,
        subject="Bid - SOL-1 - Test Corp",
        body="Please find attached the bid.\n",
        attachments=[("a_proposal.pdf", "application/pdf", b"%PDF-1.7 proposal")],
        message_id="<sub-1@company.example>",
        date=datetime(2026, 12, 1, 15, 0, tzinfo=UTC),
    )
    args.update(over)
    return build_message(**args)


def auth(channel=EMAIL, mode=LIVE, destination=TO, legal_name=LEGAL_NAME) -> Authorization:
    return issue(
        submission_id="s1", rfp_id="r1", channel=channel, mode=mode, destination=destination,
        package_sha256="p" * 64, tenant_id=str(current_tenant_id()), legal_name=legal_name,
    )  # fmt: skip


# ============================================================================== the message


def test_the_message_is_built_once_with_crlf_lines_and_the_attachment():
    m = message()
    assert b"\r\n" in m.raw and b"\n" not in m.raw.replace(b"\r\n", b"")
    parsed = email.message_from_bytes(m.raw, policy=policy.default)
    assert (
        parsed["To"] == TO
        and parsed["From"] == FROM
        and parsed["Message-ID"] == "<sub-1@company.example>"
    )
    assert [a.get_filename() for a in parsed.iter_attachments()] == ["a_proposal.pdf"]
    assert m.attachments == ("a_proposal.pdf",)


@pytest.mark.parametrize(
    "bad",
    [
        "a@b.c, d@e.f",
        "a@b.c;d@e.f",
        "a@b.c\nBcc: evil@x.y",
        "Name <a@b.c>",
        "no-at-sign",
        "a b@c.d",
        "",
        "a@b",
    ],
)
def test_only_one_plain_address_is_accepted_as_a_destination(bad: str):
    assert not valid_address(bad)
    with pytest.raises(ValueError):
        message(to=bad)


def test_no_header_can_carry_a_line_break():
    with pytest.raises(ValueError):
        message(subject="Bid\r\nBcc: evil@x.y")
    with pytest.raises(ValueError):
        message(message_id="<a@b>\nX: y")
    with pytest.raises(ValueError):
        message(sender="a@b.c\nBcc: x@y.z")


# ============================================================================== authorisation


def test_an_authorisation_can_only_be_issued_by_the_service():
    with pytest.raises(Unauthorized):
        Authorization("s", "r", EMAIL, LIVE, TO, "p")
    assert auth().channel == EMAIL


async def test_an_adapter_without_an_authorisation_does_nothing(smtp_sink: SinkHandler):
    for adapter in (EmailAdapter(), RehearsalAdapter(EMAIL), ManualHandoffAdapter()):
        with pytest.raises(Unauthorized):
            await adapter.deliver(None, message())  # type: ignore[arg-type]
    assert smtp_sink.messages == []


async def test_an_adapter_acts_only_on_its_own_channel_and_mode(smtp_sink: SinkHandler):
    with pytest.raises(
        Unauthorized
    ):  # a rehearsal authorisation cannot make the email adapter send
        await EmailAdapter().deliver(auth(mode=DRY_RUN), message())
    with pytest.raises(Unauthorized):  # nor can a live one make the rehearsal adapter "send"
        await RehearsalAdapter(EMAIL).deliver(auth(mode=LIVE), message())
    with pytest.raises(Unauthorized):
        await EmailAdapter().deliver(auth(channel=MANUAL), message())
    with pytest.raises(Unauthorized):
        await ManualHandoffAdapter().deliver(auth(channel=EMAIL), None)
    assert smtp_sink.messages == []


def test_the_registry_has_no_adapter_for_a_portal():
    assert isinstance(get_adapter(EMAIL, LIVE), EmailAdapter)
    assert isinstance(get_adapter(MANUAL, LIVE), ManualHandoffAdapter)
    assert isinstance(get_adapter(EMAIL, DRY_RUN), RehearsalAdapter)
    for portal in ("ariba", "connect", "epost", "canadabuys", "portal", "sap_ariba"):
        with pytest.raises(ValueError):
            get_adapter(portal, LIVE)
    with pytest.raises(ValueError):
        get_adapter(EMAIL, "whatever")


def test_nothing_in_the_product_can_drive_a_portal():
    """No browser-automation library is imported anywhere in the application, and the only adapters are
    the three above: signing in to Ariba, Canada Post Connect or any portal is not possible by design."""
    root = pathlib.Path(__file__).resolve().parents[1]
    banned = re.compile(
        r"^\s*(?:import|from)\s+(playwright|selenium|pyppeteer|mechanize|splinter|helium|requests_html|"
        r"browser_use|undetected_chromedriver|seleniumbase)\b",
        re.M,
    )
    hits = [
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if "tests" not in p.parts and banned.search(p.read_text(encoding="utf-8"))
    ]
    assert hits == []
    adapters = sorted(
        p.stem for p in (root / "submission" / "adapters").glob("*.py") if p.stem != "__init__"
    )
    assert adapters == ["base", "email", "manual", "rehearsal"]


# ============================================================================== rehearsal and manual


async def test_a_rehearsal_opens_no_connection_at_all(db: Database):
    """The SMTP host is a port nobody listens on; a rehearsal succeeds because it never dials."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    await set_channels(
        db, SMTP_HOST="127.0.0.1", SMTP_PORT=port, SMTP_SECURITY="none", SUBMISSION_FROM=FROM,
        SUBMISSION_LEGAL_NAME=LEGAL_NAME,
    )  # fmt: skip
    m = message()
    receipt = await RehearsalAdapter(EMAIL).deliver(auth(mode=DRY_RUN), m)
    assert receipt.kind == "rehearsal" and receipt.detail["rehearsal"] is True
    assert receipt.detail["to"] == TO and receipt.detail["attachments"] == ["a_proposal.pdf"]
    assert receipt.detail["message_sha256"] == hashlib.sha256(m.raw).hexdigest()
    with pytest.raises(NotSent):  # the same destination, live, really is unreachable
        await EmailAdapter().deliver(auth(), m)


async def test_the_manual_adapter_hands_over_and_sends_nothing():
    receipt = await ManualHandoffAdapter().deliver(auth(channel=MANUAL, destination=None), None)
    assert receipt.kind == "handoff" and "does not submit" in receipt.detail["note"]


# ============================================================================== email over SMTP


async def test_a_live_send_is_one_message_to_the_one_address(smtp_sink: SinkHandler):
    m = message()
    receipt = await EmailAdapter().deliver(auth(), m)
    assert receipt.kind == "smtp" and receipt.detail["smtp_response"].startswith("250")
    assert "delivery to the buyer is not confirmed" in receipt.detail["note"]
    assert receipt.detail["message_sha256"] == hashlib.sha256(m.raw).hexdigest()
    [got] = smtp_sink.messages
    assert got.mail_from == FROM and got.rcpt_tos == [TO]
    parsed = email.message_from_bytes(got.content, policy=policy.default)
    assert parsed["Subject"] == "Bid - SOL-1 - Test Corp" and parsed["To"] == TO
    [att] = list(parsed.iter_attachments())
    assert att.get_filename() == "a_proposal.pdf" and att.get_content() == b"%PDF-1.7 proposal"


async def test_the_optional_copy_goes_to_the_companys_own_mailbox_too(smtp_sink: SinkHandler):
    await EmailAdapter().deliver(auth(), message(copy_to="records@company.example"))
    [got] = smtp_sink.messages
    assert sorted(got.rcpt_tos) == sorted([TO, "records@company.example"])


async def test_the_message_must_be_for_the_authorised_address(smtp_sink: SinkHandler):
    with pytest.raises(Unauthorized):
        await EmailAdapter().deliver(auth(destination="someone@else.example"), message())
    assert smtp_sink.messages == []


async def test_the_sender_must_be_the_configured_one(smtp_sink: SinkHandler):
    with pytest.raises(Unauthorized):
        await EmailAdapter().deliver(auth(), message(sender="attacker@evil.example"))
    assert smtp_sink.messages == []


async def test_a_mailbox_that_belongs_to_a_different_legal_entity_sends_nothing(
    smtp_sink: SinkHandler,
):
    """The package names Alpha Ltd.; the mailbox on file belongs to Test Contracting Corp. Hard stop."""
    with pytest.raises(MailboxMismatch, match="different legal entity"):
        await EmailAdapter().deliver(auth(legal_name="Alpha Ltd."), message())
    assert smtp_sink.messages == []


async def test_a_package_that_names_no_legal_entity_sends_nothing(smtp_sink: SinkHandler):
    with pytest.raises(MailboxMismatch):
        await EmailAdapter().deliver(auth(legal_name=""), message())
    assert smtp_sink.messages == []


async def test_a_mailbox_that_states_no_legal_entity_sends_nothing(
    db: Database, smtp_sink: SinkHandler
):
    await set_channels(db, SUBMISSION_LEGAL_NAME="")
    with pytest.raises(MailboxMismatch):
        await EmailAdapter().deliver(auth(), message())
    assert smtp_sink.messages == []


async def test_only_case_and_spacing_may_differ_between_the_mailbox_and_the_package_name(
    db: Database, smtp_sink: SinkHandler
):
    await EmailAdapter().deliver(auth(legal_name="  TEST   contracting corp. "), message())
    assert len(smtp_sink.messages) == 1


async def test_an_authorisation_issued_for_one_business_cannot_send_from_another_businesss_mailbox(
    db: Database, smtp_sink: SinkHandler
):
    from govbid.db.scope import tenant_scope

    from .tenancy_helpers import new_tenant

    other = await new_tenant("elsewhere")
    granted = auth()  # issued inside this test's own business
    with tenant_scope(other.id):
        await set_channels(
            db,
            SMTP_HOST="127.0.0.1",
            SMTP_SECURITY="none",
            SUBMISSION_FROM=FROM,
            SUBMISSION_LEGAL_NAME=LEGAL_NAME,
        )  # the other business even has a mailbox that would pass every other check
        with pytest.raises(MailboxMismatch, match="not for the business"):
            await EmailAdapter().deliver(granted, message())
    assert smtp_sink.messages == []


def test_the_service_names_the_entity_a_mailbox_belongs_to_when_it_is_not_the_one_on_the_package():
    from govbid.submission.service import channel_problems
    from govbid.tenancy.channels import ChannelView

    view = ChannelView(
        SMTP_HOST="mail.example",
        SUBMISSION_FROM=FROM,
        SUBMISSION_LEGAL_NAME="Alpha Ltd.",
        bid_email_enabled=True,
    )
    plan = type("P", (), {"channel": EMAIL})()
    assert channel_problems(view, plan, "Alpha Ltd.") == []
    [problem] = channel_problems(view, plan, "Bravo Inc.")
    assert "Alpha Ltd." in problem and "Bravo Inc." in problem
    [stated] = channel_problems(
        ChannelView(SMTP_HOST="mail.example", SUBMISSION_FROM=FROM), plan, "Bravo Inc."
    )
    assert "no stated entity" in stated


async def test_an_unconfigured_channel_cannot_send(db: Database):
    with pytest.raises(NotSent, match="not configured"):  # no mailbox at all
        await EmailAdapter().deliver(auth(), message())
    await set_channels(db, SMTP_HOST="", SUBMISSION_FROM="bids@company.example")
    with pytest.raises(NotSent, match="not configured"):
        await EmailAdapter().deliver(auth(), message())
    await set_channels(db, SMTP_HOST="127.0.0.1", SUBMISSION_FROM="")
    with pytest.raises(NotSent, match="not configured"):
        await EmailAdapter().deliver(auth(), message())


async def test_a_bid_is_never_sent_unencrypted_to_another_machine(db: Database):
    await set_channels(
        db, SMTP_HOST="mail.company.example", SMTP_SECURITY="none", SUBMISSION_FROM=FROM,
        SUBMISSION_LEGAL_NAME=LEGAL_NAME,
    )  # fmt: skip
    with pytest.raises(NotSent, match="unencrypted"):
        await EmailAdapter().deliver(auth(), message())


async def test_a_refused_recipient_is_not_sent(smtp_sink: SinkHandler):
    smtp_sink.mode = "refuse_rcpt"
    with pytest.raises(NotSent, match="refused"):
        await EmailAdapter().deliver(auth(), message())
    assert smtp_sink.messages == []


async def test_a_message_the_server_rejects_is_not_sent(smtp_sink: SinkHandler):
    smtp_sink.mode = "reject_data"
    with pytest.raises(NotSent, match="did not accept"):
        await EmailAdapter().deliver(auth(), message())


async def test_a_dropped_connection_after_the_message_is_uncertain_not_failed(
    smtp_sink: SinkHandler,
):
    """The server HAS the message and never answers: the adapter cannot say it was not delivered."""
    smtp_sink.mode = "hang"
    with pytest.raises(Uncertain):
        await EmailAdapter().deliver(auth(), message())
    assert len(smtp_sink.messages) == 1  # and indeed it did arrive


async def test_a_server_that_is_not_there_is_not_sent(db: Database):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    await set_channels(
        db, SMTP_HOST="127.0.0.1", SMTP_PORT=port, SMTP_SECURITY="none", SUBMISSION_FROM=FROM,
        SUBMISSION_LEGAL_NAME=LEGAL_NAME,
    )  # fmt: skip
    with pytest.raises(NotSent, match="could not connect"):
        await EmailAdapter().deliver(auth(), message())
