"""Shared setup for the Phase 7 tests.

Nothing here can send anything real: the email adapter is pointed at a SMTP server this process starts on
127.0.0.1 (aiosmtpd), which keeps what it was sent so a test can look at it. Every bid is built through the
real repositories, the real knowledge base, the real price and the real package builder.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from aiosmtpd.controller import Controller

from govbid.config import get_settings
from govbid.db import Database
from govbid.kb import service as kb
from govbid.repo import approvals
from govbid.safety import controls

from .channel_helpers import set_channels
from .conftest import force_stage, make_biddable_bid, make_priced

HUMAN = "ray@example.test"
ADDRESS = "bids@dept.gc.ca"
LEGAL_NAME = "Test Contracting Corp."


# ------------------------------------------------------------------------------ a loopback SMTP sink


class SinkHandler:
    """Keeps what it receives. ``mode`` makes it misbehave the way real servers do."""

    def __init__(self) -> None:
        self.messages: list[Any] = []
        self.mode = "accept"  # accept | refuse_rcpt | reject_data | hang
        self.hung = threading.Event()

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if self.mode == "refuse_rcpt":
            return "550 5.1.1 no such mailbox"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        if self.mode == "reject_data":
            return "554 5.7.1 message refused"
        self.messages.append(envelope)  # it HAS the message...
        if self.mode == "hang":
            self.hung.set()
            await asyncio.sleep(30)  # ...and never says so
        return "250 2.0.0 OK queued as TEST123"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest_asyncio.fixture
async def smtp_sink(db: Database, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[SinkHandler]:
    """A loopback mail server, and THIS test's business pointed at it as its own bid mailbox."""
    handler = SinkHandler()
    port = _free_port()
    controller = Controller(handler, hostname="127.0.0.1", port=port)
    controller.start()
    monkeypatch.setenv("SMTP_TIMEOUT_SECONDS", "2")
    get_settings.cache_clear()
    await set_channels(
        db,
        SMTP_HOST="127.0.0.1",
        SMTP_PORT=port,
        SMTP_SECURITY="none",
        SUBMISSION_FROM="bids@company.example",
        SUBMISSION_LEGAL_NAME=LEGAL_NAME,
    )
    try:
        yield handler
    finally:
        controller.stop()
        get_settings.cache_clear()


# ------------------------------------------------------------------------------ a bid ready to go


async def add_legal_name(db: Database, name: str = LEGAL_NAME) -> dict[str, Any]:
    fact = await kb.create_fact(
        kind="corporate",
        key="legal_name",
        title="Legal name",
        statement=f"The company's legal name is {name}.",
        data={"value": name},
        created_by="test-setup",
        db=db,
    )
    return await kb.verify("fact", fact["id"], actor="test-setup", source="test setup", db=db)


async def classify(
    db: Database,
    rfp_id: Any,
    *,
    label: str = "DIRECT",
    emails: tuple[str, ...] = (ADDRESS,),
    eligible: bool | None = None,
) -> None:
    evidence = [{"label": label, "rule": "test-setup", "emails": list(emails), "negated": False}]
    eligible = (label == "DIRECT") if eligible is None else eligible
    await db.execute(
        """
        INSERT INTO classifications (rfp_id, content_hash, docs_digest, label, method, rules_version,
            rationale, evidence, documents_complete, language, autonomous_eligible, decided_by)
        SELECT id, content_hash, 'test-setup', %s, 'rules', 'test-setup', 'test setup', %s::jsonb,
               true, 'en', %s, 'test-setup' FROM rfps WHERE id = %s
        """,
        (label, json.dumps(evidence), eligible, rfp_id),
    )


async def make_ready_bid(
    db: Database,
    *,
    label: str = "DIRECT",
    emails: tuple[str, ...] = (ADDRESS,),
    legal_name: str | None = LEGAL_NAME,
    **overrides: Any,
) -> dict[str, Any]:
    """A bid at READY with everything a person approved: a final section, a price from a verified rate,
    a verified legal name, a classification. Dry-run is on (the default), the cap is 0."""
    bid = await make_biddable_bid(db, **overrides)
    rid = bid["id"]
    await make_priced(db, rid)
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status, word_count) "
        "VALUES (%s, '1', 'Approach', 'We will provide the services described.', 'final', 6)",
        (rid,),
    )
    await classify(db, rid, label=label, emails=emails)
    if legal_name:
        await add_legal_name(db, legal_name)
    await force_stage(db, rid, "ready")
    return bid


async def go_live(db: Database) -> None:
    """Switch dry-run off, as the owner would at the end of full testing."""
    await controls.update_controls({"dry_run": False}, updated_by="test-setup", db=db)


async def pending_submission(db: Database, rfp_id: Any) -> dict[str, Any]:
    rows = await db.fetch_all(
        "SELECT * FROM approval_queue WHERE rfp_id = %s AND checkpoint_type = 'submission' "
        "AND status = 'pending'",
        (rfp_id,),
    )
    assert len(rows) == 1, rows
    return rows[0]


async def approve(db: Database, approval: dict[str, Any], by: str = HUMAN) -> dict[str, Any]:
    return await approvals.decide(
        approval["id"],
        status="approved",
        decided_by=by,
        artifact_hash=approval["artifact_hash"],
        db=db,
    )


async def ask_for_release(db: Database, rfp_id: Any) -> dict[str, Any]:
    """Run the READY stage once: assemble, and request the submission approval."""
    from govbid.orchestrator.engine import BidOrchestrator, Outcome

    outcome = await BidOrchestrator().run_stage(str(rfp_id))
    assert outcome.outcome is Outcome.AWAITING_APPROVAL, (outcome.outcome, outcome.reason)
    return await pending_submission(db, rfp_id)
