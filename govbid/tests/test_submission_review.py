"""Phase 7: the gaps an independent security review found in the first version, each now closed and pinned.

* the approval covers every input of the package, not only the package row;
* the kill switch and dry-run are looked at again at the last moment before a send;
* the interplay of a slow send, a "this looks stuck" flag and a person cancelling cannot lose a sent
  bid or send it twice;
* a rejection cannot strand a bid whose send is in progress;
* the database guards (an attempt is never recorded as already sent, for the current package only, a
  policy release re-checked at the attempt, the stage guard picks the approval that was really sent);
* the size estimate is never below the real encoded message; a supporting file is not a form.
"""

from __future__ import annotations

from datetime import UTC, datetime

import psycopg
import pymupdf
import pytest

from govbid.db import Database
from govbid.documents import storage
from govbid.orchestrator import queue
from govbid.orchestrator.engine import BidOrchestrator
from govbid.orchestrator.worker import Worker
from govbid.repo import approvals
from govbid.repo.errors import Conflict
from govbid.safety import audit, controls
from govbid.submission import package, service
from govbid.submission.adapters.base import build_message
from govbid.submission.checks import OutFile, message_bytes

from .submission_helpers import (
    ADDRESS,
    HUMAN,
    SinkHandler,
    approve,
    ask_for_release,
    make_ready_bid,
)
from .test_submission_flow import live_bid, release, stage_of, submissions, unattended_bid


async def add_form(db: Database, bid: dict, *, kind: str = "form") -> dict:
    """A mandatory form requirement and a person's file for it."""
    req = await db.fetch_one(
        "INSERT INTO requirements (rfp_id, title, description, requirement_type, category) "
        "VALUES (%s, 'Form 1', 'Integrity Declaration', 'mandatory', 'form') RETURNING id",
        (bid["id"],),
    )
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "signed")
    data = doc.tobytes()
    key = storage.put(data)
    return await db.fetch_one(
        "INSERT INTO bid_attachments (rfp_id, requirement_id, kind, name, filename, media_type, sha256, "
        "storage_key, bytes, uploaded_by) VALUES (%s, %s, %s, 'Form', 'form.pdf', 'application/pdf', "
        "%s, %s, %s, 'ray') RETURNING id",
        (bid["id"], req["id"], kind, key, key, len(data)),
    )


async def age_the_attempt(db: Database) -> None:
    """Test SETUP: make the recorded attempt look old (its creation time is immutable in production)."""
    from govbid.db import Database as _Database

    owner = await _Database.connect(db.owner_dsn, min_size=1, max_size=1)  # type: ignore[attr-defined]
    try:
        async with owner.transaction() as conn:
            await conn.execute("ALTER TABLE submissions DISABLE TRIGGER trg_submissions_guard")
            await conn.execute("UPDATE submissions SET created_at = now() - interval '2 hours'")
            await conn.execute("ALTER TABLE submissions ENABLE TRIGGER trg_submissions_guard")
    finally:
        await owner.close()


# ============================================================================== inputs of the package


async def test_withdrawing_a_form_after_approval_voids_it(db: Database, smtp_sink: SinkHandler):
    """The approval covers every input the package was built from, not just its hash: a form withdrawn
    after approval must not still go out because nobody rebuilt the package."""
    bid = await live_bid(db)
    att = await add_form(db, bid)
    pending = await ask_for_release(db, bid["id"])
    assert any(f["role"] == "form" for f in pending["context"]["submission"]["files"])
    await approve(db, pending)
    await db.execute("UPDATE bid_attachments SET active = false WHERE id = %s", (att["id"],))
    report = await release(db)
    assert report is not None and report.outcome == "stale" and smtp_sink.messages == []


async def test_an_unverified_legal_name_after_approval_voids_it(
    db: Database, smtp_sink: SinkHandler
):
    from govbid.kb import service as kb

    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    fact = await db.fetch_one("SELECT id FROM kb_facts WHERE key = 'legal_name'")
    await kb.unverify("fact", fact["id"], actor="ray", reason="the name changed", db=db)
    report = await release(db)
    assert report is not None and report.outcome == "stale" and smtp_sink.messages == []


async def test_a_supporting_file_does_not_stand_in_for_a_mandatory_form(db: Database):
    bid = await make_ready_bid(db)
    await add_form(db, bid, kind="supporting")
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked" and "form_missing" in {i["code"] for i in pkg["issues"]}


# ============================================================================== the last moment


class Hook:
    """A lease that does something at the instant the worker is about to send: a person acting in the
    window between the attempt being recorded and the message being handed over."""

    def __init__(self, action):
        self.action = action
        self.calls = 0

    async def assert_held(self):
        self.calls += 1
        if self.calls == 1:
            await self.action()


async def test_the_kill_switch_pressed_after_the_attempt_is_recorded_stops_the_send(
    db: Database, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))

    async def press():
        await controls.update_controls({"kill_switch": True}, updated_by="ray", db=db)

    out = await service.release(bid["id"], lease=Hook(press), db=db)
    assert out.outcome == "failed" and "kill switch" in out.detail
    assert smtp_sink.messages == []
    [sub] = await submissions(db, bid)
    assert sub["status"] == "failed" and "stopped before sending" in sub["error"]
    assert await stage_of(db, bid) == "ready"


async def test_dry_run_turned_on_after_the_attempt_is_recorded_stops_the_send(
    db: Database, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))

    async def rehearse():
        await controls.update_controls({"dry_run": True}, updated_by="ray", db=db)

    out = await service.release(bid["id"], lease=Hook(rehearse), db=db)
    assert out.outcome == "failed" and smtp_sink.messages == []


# ============================================================================== slow sends and people


async def test_a_send_that_finishes_after_it_was_cancelled_is_never_lost_or_repeated(
    db: Database, smtp_sink: SinkHandler
):
    """The worst timing: the attempt is flagged unknown, a person cancels it ("not sent"), and then the
    slow send completes. The bid HAS gone: the system says so loudly, keeps the receipt, and will not send
    it again."""
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))

    async def flag_then_cancel():
        await age_the_attempt(db)
        assert await service.recover_stuck(db) == 1
        await service.cancel(bid["id"], cancelled_by="ray", reason="it looked stuck")

    out = await service.release(bid["id"], lease=Hook(flag_then_cancel), db=db)
    assert out.outcome == "uncertain" and "after it was recorded as not sent" in out.detail
    assert len(smtp_sink.messages) == 1  # it WAS sent
    [sub] = await submissions(db, bid)
    assert sub["status"] == "failed"
    events = await audit.list_events(event_type="submission", db=db, limit=50)
    sent = [e for e in events if e["detail"].get("event") == "sent_after_cancel"]
    assert sent and sent[0]["detail"]["receipt"]["smtp_response"].startswith("250")
    [item] = await db.fetch_all(
        "SELECT * FROM escalations WHERE kind = 'submission_uncertain' AND resolved_at IS NULL"
    )
    assert "WAS sent" in item["reason"]
    for _ in range(3):  # however often the worker runs, it is not sent again
        await release(db)
    assert len(smtp_sink.messages) == 1


async def test_a_send_that_finishes_after_being_flagged_unknown_closes_its_own_alarm(
    db: Database, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))

    async def flag():
        await age_the_attempt(db)
        assert await service.recover_stuck(db) == 1

    out = await service.release(bid["id"], lease=Hook(flag), db=db)
    assert out.outcome == "sent" and len(smtp_sink.messages) == 1
    assert await stage_of(db, bid) == "submitted"
    assert await db.fetch_val("SELECT count(*) FROM escalations WHERE resolved_at IS NULL") == 0


async def test_a_person_cannot_cancel_a_send_that_is_still_running(
    db: Database, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    smtp_sink.mode = "hang"
    report = await Worker(db=db).tick()  # uncertain: the row is 'unknown' and no job is running
    assert report is not None and report.outcome == "uncertain"
    await queue.enqueue(bid["id"], kind=queue.SUBMIT, requested_by="system:submission", db=db)
    job = await queue.claim_next("test-worker", db=db)  # a send job is now running for this bid
    assert job is not None and job.kind == queue.SUBMIT
    with pytest.raises(Conflict, match="still in progress"):
        await service.cancel(bid["id"], cancelled_by="ray", reason="x", db=db)


async def test_a_rejection_does_not_strand_a_bid_whose_send_is_in_progress(db: Database):
    """A second approval rejected while the first one's hand-off waits for a person must not send the bid
    back to review: the attempt is resolved first."""
    bid = await live_bid(db, label="ARIBA")
    first = await ask_for_release(db, bid["id"])
    await approve(db, first)
    assert (await release(db)).outcome == "handed_off"
    second, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="submission", requested_by="t", context={},
        stage_from="ready", stage_to="submitted", db=db,
    )  # fmt: skip
    await approvals.decide(second, status="rejected", decided_by=HUMAN, notes="no", db=db)
    await Worker(db=db).tick()
    assert await stage_of(db, bid) == "ready"
    assert "in progress" in (await approvals.get(second, db=db))["apply_note"]
    result = await service.confirm(bid["id"], confirmed_by="ray", reference="receipt 7", db=db)
    assert result["status"] == "sent" and await stage_of(db, bid) == "submitted"


# ============================================================================== the database guards


async def test_a_submission_cannot_be_recorded_as_already_sent(
    db: Database, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    with pytest.raises(psycopg.errors.CheckViolation, match="never as already sent"):
        await db.execute(
            "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, destination, "
            "authorisation, authorised_by, mode, status, receipt, finished_at) "
            "SELECT %s, (SELECT id FROM current_submission_packages WHERE rfp_id = %s), %s, 'email', "
            "%s, 'human', %s, 'live', 'sent', '{}'::jsonb, now()",
            (bid["id"], bid["id"], pending["id"], ADDRESS, HUMAN),
        )
    with pytest.raises(psycopg.errors.CheckViolation):  # so 'submitted' is out of reach too
        await db.execute(
            "UPDATE bid_state SET current_stage = 'submitted' WHERE rfp_id = %s", (bid["id"],)
        )


async def test_a_submission_must_be_for_the_current_package(db: Database, smtp_sink: SinkHandler):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    old = await db.fetch_val(
        "SELECT id FROM current_submission_packages WHERE rfp_id = %s", (bid["id"],)
    )
    await db.execute(
        "UPDATE proposal_sections SET content = 'We will provide the described services.', "
        "version = version + 1"
    )
    newer = await package.build(db, bid["id"])
    assert newer["id"] != old
    with pytest.raises(psycopg.errors.CheckViolation, match="current, ready package"):
        await db.execute(
            "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, destination, "
            "authorisation, authorised_by, mode, status) "
            "VALUES (%s, %s, %s, 'email', %s, 'human', %s, 'live', 'sending')",
            (bid["id"], old, pending["id"], ADDRESS, HUMAN),
        )


async def test_the_database_rechecks_a_policy_release_at_the_moment_of_the_attempt(
    db: Database, smtp_sink: SinkHandler
):
    bid = await unattended_bid(db)
    await BidOrchestrator().run_stage(str(bid["id"]))
    row = await db.fetch_one("SELECT * FROM approval_queue WHERE checkpoint_type = 'submission'")
    assert row["decided_by"] == "policy:unattended-release"
    await controls.update_controls({"unattended_value_cap": 0.0}, updated_by="owner", db=db)
    with pytest.raises(psycopg.errors.CheckViolation, match="unattended limits"):
        await db.execute(
            "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, destination, "
            "authorisation, authorised_by, mode, status) SELECT %s, (SELECT id FROM "
            "current_submission_packages WHERE rfp_id = %s), %s, 'email', %s, 'policy', "
            "'policy:unattended-release', 'live', 'sending'",
            (bid["id"], bid["id"], row["id"], ADDRESS),
        )
    assert smtp_sink.messages == []


async def test_the_stage_guard_picks_the_approval_that_was_actually_sent(
    db: Database, smtp_sink: SinkHandler
):
    """Two approved, unapplied submission approvals: the one with the sent submission unlocks 'submitted'."""
    bid = await live_bid(db)
    first = await ask_for_release(db, bid["id"])
    await approve(db, first)
    await db.execute(
        "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, destination, "
        "authorisation, authorised_by, mode, status) SELECT %s, (SELECT id FROM "
        "current_submission_packages WHERE rfp_id = %s), %s, 'email', %s, 'human', %s, 'live', "
        "'sending'",
        (bid["id"], bid["id"], first["id"], ADDRESS, HUMAN),
    )
    await db.execute(
        "UPDATE submissions SET status = 'sent', receipt = '{}'::jsonb, finished_at = now()"
    )
    second, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="submission", requested_by="t", context={},
        stage_from="ready", stage_to="submitted", db=db,
    )  # fmt: skip
    await approve(db, await approvals.get(second, db=db))
    await db.execute(
        "UPDATE bid_state SET current_stage = 'submitted' WHERE rfp_id = %s", (bid["id"],)
    )
    assert await stage_of(db, bid) == "submitted"


# ============================================================================== size


def test_the_size_estimate_is_never_below_the_real_encoded_message():
    for kb in (1, 17, 300, 2048, 6000):
        data = (b"%PDF-1.7 " + bytes(range(256)) * 40)[:1024]
        data = (data * (kb + 1))[: kb * 1024]
        files = [
            OutFile("a.pdf", "proposal", data),
            OutFile("b.pdf", "pricing", data[: len(data) // 2]),
        ]
        real = build_message(
            sender="a@b.ca", to="c@d.ca", copy_to=None, subject="s", body="body\n",
            attachments=[(f.name, "application/pdf", f.data) for f in files],
            message_id="<x@b.ca>", date=datetime(2026, 1, 1, tzinfo=UTC),
        )  # fmt: skip
        assert message_bytes(files, "body\n") >= len(real.raw), kb
