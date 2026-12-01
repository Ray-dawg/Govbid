"""Phase 7 exit criteria, end to end on a real database and a real (loopback) SMTP conversation.

* the bid reaches READY, is assembled, and asks a person for the final approval, bound to the package,
  the channel, the address and whether it is real;
* dry-run is a rehearsal: nothing is sent, the exact message is kept, the bid stays at READY;
* a live approved bid is sent exactly once and only then is it 'submitted';
* every refusal holds at the moment of release: kill switch, a changed artifact, a flipped mode, a
  closing time too close, an unconfigured channel, a policy that no longer applies;
* a send of unknown outcome is never retried: a person says what happened;
* nothing goes without a person unless the owner enabled the channel AND the value is within the cap.
"""

from __future__ import annotations

import email
from email import policy

import psycopg
import pytest

from govbid.config import get_settings
from govbid.db import Database
from govbid.orchestrator import queue
from govbid.orchestrator.engine import BidOrchestrator, Outcome
from govbid.orchestrator.worker import Worker
from govbid.repo import approvals, bids
from govbid.safety import audit, controls
from govbid.submission import service

from .conftest import force_stage
from .submission_helpers import (
    ADDRESS,
    HUMAN,
    LEGAL_NAME,
    SinkHandler,
    approve,
    ask_for_release,
    classify,
    go_live,
    make_ready_bid,
    pending_submission,
)

pytestmark = pytest.mark.asyncio


async def submissions(db: Database, bid: dict) -> list[dict]:
    return await db.fetch_all(
        "SELECT * FROM submissions WHERE rfp_id = %s ORDER BY created_at", (bid["id"],)
    )


async def stage_of(db: Database, bid: dict) -> str:
    return (await bids.get_stage_state(bid["id"], db=db))["stage"].value


async def release(db: Database):
    """Let a worker act on whatever was approved."""
    return await Worker(db=db).tick()


# ============================================================================== the gate


async def test_reaching_ready_assembles_the_bid_and_asks_for_the_final_approval(db: Database):
    bid = await make_ready_bid(db)
    pending = await ask_for_release(db, bid["id"])
    ctx = pending["context"]["submission"]
    assert (pending["stage_from"], pending["stage_to"]) == ("ready", "submitted")
    assert ctx["channel"] == "email" and ctx["destination"] == ADDRESS and ctx["mode"] == "dry_run"
    assert ctx["unattended"] is False and ctx["bid_value"] == 250_000.0
    assert {f["role"] for f in ctx["files"]} == {"proposal", "pricing"}
    assert ctx["package_sha256"] and pending["artifact_hash"]
    assert ctx["email"]["subject"] == f"Bid - {bid['solicitation_number']} - {LEGAL_NAME}"
    assert await stage_of(db, bid) == "ready"  # asking is not submitting
    assert await submissions(db, bid) == []


async def test_asking_twice_is_one_approval(db: Database):
    bid = await make_ready_bid(db)
    first = await ask_for_release(db, bid["id"])
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert out.outcome is Outcome.AWAITING_APPROVAL
    assert (await pending_submission(db, bid["id"]))["id"] == first["id"]


async def test_an_unfinished_bid_is_not_put_in_front_of_a_person(db: Database):
    bid = await make_ready_bid(db, legal_name=None)
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert out.outcome is Outcome.BLOCKED and "legal_name" in out.reason
    assert (
        await db.fetch_val("SELECT count(*) FROM approval_queue WHERE rfp_id = %s", (bid["id"],))
        == 0
    )
    [item] = await db.fetch_all("SELECT * FROM escalations WHERE rfp_id = %s", (bid["id"],))
    assert item["kind"] == "package_incomplete"


async def test_the_queue_item_closes_itself_when_the_package_is_complete(db: Database):
    from .submission_helpers import add_legal_name

    bid = await make_ready_bid(db, legal_name=None)
    await BidOrchestrator().run_stage(str(bid["id"]))
    assert await db.fetch_val("SELECT count(*) FROM escalations WHERE resolved_at IS NULL") == 1
    await add_legal_name(db)
    await db.execute(
        "UPDATE escalations SET resolved_at = now(), resolved_by = 'ray', resolution = 'fixed'"
    )
    await ask_for_release(db, bid["id"])  # assembles cleanly now
    assert await db.fetch_val("SELECT count(*) FROM escalations WHERE resolved_at IS NULL") == 0


async def test_a_package_that_cannot_be_sent_live_is_not_offered(db: Database):
    """Live mode with no SMTP host configured: asking a person to approve a send that cannot happen
    would be theatre. It is blocked, with the reason."""
    bid = await make_ready_bid(db)
    await go_live(db)
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert out.outcome is Outcome.BLOCKED and "the bid mailbox has no mail server set" in out.reason


async def test_a_tender_that_is_not_direct_goes_to_a_person_with_the_finished_package(db: Database):
    bid = await make_ready_bid(db, label="ARIBA")
    pending = await ask_for_release(db, bid["id"])
    ctx = pending["context"]["submission"]
    assert ctx["channel"] == "manual" and ctx["destination"] is None
    assert any("ARIBA" in r for r in ctx["reasons"])


@pytest.mark.parametrize(
    "emails,why",
    [((), "0 addresses"), (("a@dept.gc.ca", "b@dept.gc.ca"), "2 addresses")],
)
async def test_a_tender_naming_no_or_many_addresses_is_not_emailed(db: Database, emails, why):
    bid = await make_ready_bid(db, emails=emails)
    pending = await ask_for_release(db, bid["id"])
    assert pending["context"]["submission"]["channel"] == "manual"
    assert any(why in r for r in pending["context"]["submission"]["reasons"])


async def test_a_tender_amended_after_classification_is_not_emailed(db: Database):
    bid = await make_ready_bid(db)
    # the newest classification was decided on an older version of the tender
    await db.execute(
        "INSERT INTO classifications (rfp_id, content_hash, docs_digest, label, method, rules_version, "
        "rationale, evidence, documents_complete, language, autonomous_eligible, decided_by) "
        "SELECT rfp_id, 'an-older-version', docs_digest, label, method, rules_version, rationale, evidence, "
        "documents_complete, language, autonomous_eligible, decided_by FROM classifications WHERE rfp_id = %s",
        (bid["id"],),
    )
    pending = await ask_for_release(db, bid["id"])
    assert pending["context"]["submission"]["channel"] == "manual"
    assert any(
        "changed after it was classified" in r for r in pending["context"]["submission"]["reasons"]
    )


# ============================================================================== dry-run is a rehearsal


async def test_an_approved_dry_run_is_a_rehearsal_and_nothing_is_sent(
    db: Database, smtp_sink: SinkHandler
):
    bid = await make_ready_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    report = await release(db)
    assert report is not None and report.outcome == "rehearsed"
    assert smtp_sink.messages == []  # not one byte left the building
    [sub] = await submissions(db, bid)
    assert (sub["mode"], sub["status"], sub["channel"]) == ("dry_run", "rehearsed", "email")
    assert sub["authorisation"] == "human" and sub["authorised_by"] == HUMAN
    assert sub["receipt"]["rehearsal"] and sub["receipt"]["to"] == ADDRESS
    assert sub["receipt"]["would_send_live"] is True  # SMTP is configured, so a live send could go
    # the exact message that would have been sent is kept, and is a real email with the real files
    from govbid.documents import storage

    parsed = email.message_from_bytes(
        storage.get(sub["receipt"]["message_evidence"]), policy=policy.default
    )
    assert parsed["To"] == ADDRESS and len(list(parsed.iter_attachments())) == 2
    assert await stage_of(db, bid) == "ready"
    spent = await approvals.get(pending["id"], db=db)
    assert spent["applied_at"] is not None and "rehearsal" in spent["apply_note"]
    assert await audit.verify_chain(db=db) == []


async def test_a_rehearsal_approval_can_never_become_a_live_send(
    db: Database, smtp_sink: SinkHandler
):
    """Approved while dry-run was on; the owner turns dry-run off before the worker acts. The approval
    was for a rehearsal (the mode is part of what was approved): nothing is sent."""
    bid = await make_ready_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await go_live(db)
    report = await release(db)
    assert report is not None and report.outcome == "stale"
    assert smtp_sink.messages == [] and await submissions(db, bid) == []
    assert await stage_of(db, bid) == "ready"
    # reaching READY again asks for a NEW approval, this time for the real thing
    again = await ask_for_release(db, bid["id"])
    assert again["id"] != pending["id"] and again["context"]["submission"]["mode"] == "live"


async def test_a_rehearsal_ends_unattended_driving_so_it_is_not_asked_again_forever(db: Database):
    from govbid.orchestrator import driver

    bid = await make_ready_bid(db)
    await bids.set_autodrive(bid["id"], True, db=db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await release(db)
    assert (await db.fetch_one("SELECT autodrive FROM bid_state"))["autodrive"] is False
    assert await driver.sweep(db=db) == []


# ============================================================================== the real send


async def live_bid(db: Database, **kw):
    bid = await make_ready_bid(db, **kw)
    await go_live(db)
    return bid


async def test_a_live_approved_bid_is_sent_once_and_only_then_is_it_submitted(
    db: Database, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    assert pending["context"]["submission"]["mode"] == "live"
    assert await stage_of(db, bid) == "ready" and smtp_sink.messages == []

    await approve(db, pending)
    # approving does not move the bid: the send does
    assert await stage_of(db, bid) == "ready"
    report = await release(db)
    assert report is not None and report.outcome == "sent"

    [got] = smtp_sink.messages
    assert got.rcpt_tos == [ADDRESS] and got.mail_from == "bids@company.example"
    parsed = email.message_from_bytes(got.content, policy=policy.default)
    names = sorted(a.get_filename() for a in parsed.iter_attachments())
    assert names == sorted(f["name"] for f in pending["context"]["submission"]["files"])
    assert LEGAL_NAME in parsed.get_body().get_content()

    [sub] = await submissions(db, bid)
    assert (sub["mode"], sub["status"]) == ("live", "sent")
    assert sub["receipt"]["smtp_response"].startswith("250") and sub["receipt"]["message_evidence"]
    assert sub["authorisation"] == "human" and sub["authorised_by"] == HUMAN
    assert await stage_of(db, bid) == "submitted"
    assert (await approvals.get(pending["id"], db=db))["applied_at"] is not None

    # nothing more happens, however often the worker runs
    for _ in range(3):
        await release(db)
    assert len(smtp_sink.messages) == 1 and len(await submissions(db, bid)) == 1
    events = [
        e["detail"]["event"]
        for e in await audit.list_events(event_type="submission", db=db, limit=50)
    ]
    assert "sending" in events and "sent" in events
    assert await audit.verify_chain(db=db) == []


async def test_the_receipt_says_what_it_does_not_prove(db: Database, smtp_sink: SinkHandler):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await release(db)
    [sub] = await submissions(db, bid)
    assert "not confirmed" in sub["receipt"]["note"]


async def test_the_database_will_not_call_a_bid_submitted_without_a_sent_submission(db: Database):
    """Replaces the 'ready -> submitted' row of the old gate matrix, more strictly: an approved,
    artifact-bound 'submission' approval is permission to send, not proof that anything was."""
    bid = await make_ready_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    move = ("UPDATE bid_state SET current_stage = 'submitted' WHERE rfp_id = %s", (bid["id"],))
    with pytest.raises(psycopg.errors.CheckViolation, match="live submission was sent"):
        await db.execute(*move)
    assert await stage_of(db, bid) == "ready"


async def test_a_rehearsal_does_not_unlock_submitted_either(db: Database):
    bid = await make_ready_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await db.execute(
        "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, destination, authorisation, "
        "authorised_by, mode, status, receipt, finished_at) "
        "SELECT %s, (SELECT id FROM current_submission_packages WHERE rfp_id = %s), %s, 'email', %s, "
        "'human', %s, 'dry_run', 'rehearsed', '{}'::jsonb, now()",
        (bid["id"], bid["id"], pending["id"], ADDRESS, HUMAN),
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "UPDATE bid_state SET current_stage = 'submitted' WHERE rfp_id = %s", (bid["id"],)
        )


# ============================================================================== refusals at the moment of release


async def test_the_kill_switch_stops_an_approved_release(db: Database, smtp_sink: SinkHandler):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await controls.update_controls({"kill_switch": True}, updated_by="ray", db=db)
    assert await release(db) is None  # a halted worker claims nothing
    assert smtp_sink.messages == [] and await submissions(db, bid) == []
    # the release job, if one was already queued, defers without sending
    await queue.enqueue(bid["id"], kind=queue.SUBMIT, requested_by="system:submission", db=db)
    assert (await service.release(bid["id"], db=db)).outcome == "halted"
    assert smtp_sink.messages == []
    await controls.update_controls({"kill_switch": False}, updated_by="ray", db=db)
    await db.execute(
        "UPDATE jobs SET status = 'cancelled', finished_at = now() WHERE status = 'queued'"
    )
    report = await release(db)
    assert report is not None and report.outcome == "sent" and len(smtp_sink.messages) == 1


async def test_a_draft_edited_after_approval_is_not_sent(db: Database, smtp_sink: SinkHandler):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await db.execute(
        "UPDATE proposal_sections SET content = 'We will provide something else.', version = version + 1"
    )
    report = await release(db)
    assert report is not None and report.outcome == "stale"
    assert smtp_sink.messages == [] and await stage_of(db, bid) == "ready"
    assert "changed" in (await approvals.get(pending["id"], db=db))["apply_note"]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE rate_card SET rate = rate + 1",  # the price's rate
        "UPDATE rate_card SET expires_at = current_date - 1",  # a rate that lapsed
        "UPDATE rfps SET estimated_value = 1",  # the tender record
    ],
)
async def test_a_change_to_what_was_priced_or_tendered_voids_the_approval(
    db: Database, smtp_sink: SinkHandler, change: str
):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await db.execute(change)
    report = await release(db)
    assert report is not None and report.outcome == "stale" and smtp_sink.messages == []


async def test_a_new_address_after_approval_is_not_sent_to(db: Database, smtp_sink: SinkHandler):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await classify(
        db, bid["id"], emails=("other@dept.gc.ca",)
    )  # a newer classification names another
    report = await release(db)
    assert report is not None and report.outcome == "stale"
    assert smtp_sink.messages == []


async def test_a_bid_moved_back_by_a_rejection_is_not_sent(db: Database, smtp_sink: SinkHandler):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await force_stage(db, bid["id"], "review")  # somebody sent it back before the worker acted
    report = await release(db)
    assert report is not None and report.outcome == "stale" and smtp_sink.messages == []


async def test_too_close_to_closing_is_not_sent(db: Database, smtp_sink: SinkHandler, monkeypatch):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    monkeypatch.setenv(
        "SUBMISSION_MIN_MINUTES_BEFORE_CLOSE", str(60 * 24 * 90)
    )  # closes in 60 days
    get_settings.cache_clear()
    report = await release(db)
    assert report is not None and report.outcome == "too_late"
    assert smtp_sink.messages == [] and await stage_of(db, bid) == "ready"
    assert (
        await db.fetch_val("SELECT count(*) FROM escalations WHERE kind = 'submission_too_late'")
        == 1
    )


async def test_a_closing_time_that_disappears_voids_the_approval(
    db: Database, smtp_sink: SinkHandler
):
    """The closing time is part of what was approved: take it away and the approval is stale, so nothing
    is sent on a deadline the approver never saw."""
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await db.execute("UPDATE rfps SET closing_date = NULL")
    report = await release(db)
    assert report is not None and report.outcome == "stale" and smtp_sink.messages == []


async def test_the_closing_time_is_the_earlier_of_the_column_and_the_feeds_record(db: Database):
    bid = await make_ready_bid(db)
    assert await service._closing_time(db, bid["id"]) is not None
    await db.execute("UPDATE rfps SET closing_date = NULL WHERE id = %s", (bid["id"],))
    assert await service._closing_time(db, bid["id"]) is None  # unknown stays unknown, never "open"
    from govbid.db.scope import platform_scope

    with platform_scope():  # a tender's version history is shared tender data
        await db.execute(
            "INSERT INTO tender_versions (rfp_id, content_hash, record, raw) "
            "VALUES (%s, 'h', %s::jsonb, '{}'::jsonb)",
            (bid["id"], '{"closing_at": "2030-01-01T12:00:00+00:00"}'),
        )
    assert (await service._closing_time(db, bid["id"])).year == 2030


async def test_an_open_item_in_the_human_queue_holds_an_approved_release(
    db: Database, smtp_sink: SinkHandler
):
    from govbid.repo import escalations

    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn, rfp_id=bid["id"], kind="tender_amended", reason="check this", raised_by="t"
        )
    assert await release(db) is None  # nothing is even queued
    assert smtp_sink.messages == []


async def test_nothing_is_released_twice_even_if_two_workers_race(
    db: Database, smtp_sink: SinkHandler
):
    import asyncio

    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    results = await asyncio.gather(*[service.release(bid["id"], db=db) for _ in range(4)])
    assert sorted(r.outcome for r in results).count("sent") == 1
    assert len(smtp_sink.messages) == 1 and len(await submissions(db, bid)) == 1


# ============================================================================== when a send goes wrong


async def test_a_refused_send_is_recorded_as_not_sent_and_a_person_is_told(
    db: Database, smtp_sink: SinkHandler
):
    smtp_sink.mode = "refuse_rcpt"
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    report = await release(db)
    assert report is not None and report.outcome == "failed"
    [sub] = await submissions(db, bid)
    assert sub["status"] == "failed" and "refused" in sub["error"]
    assert await stage_of(db, bid) == "ready"
    [item] = await db.fetch_all("SELECT * FROM escalations WHERE kind = 'submission_failed'")
    assert "NOT sent" in item["reason"]
    assert (await approvals.get(pending["id"], db=db))["applied_at"] is not None  # spent: ask again
    # the person fixes it and the bid is asked about again, with a NEW approval and a free slot
    smtp_sink.mode = "accept"
    await db.execute(
        "UPDATE escalations SET resolved_at = now(), resolved_by = 'ray', resolution = 'ok'"
    )
    again = await ask_for_release(db, bid["id"])
    assert again["id"] != pending["id"]
    await approve(db, again)
    assert (await release(db)).outcome == "sent" and len(smtp_sink.messages) == 1


async def test_a_send_of_unknown_outcome_is_never_retried(db: Database, smtp_sink: SinkHandler):
    smtp_sink.mode = "hang"
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    report = await release(db)
    assert report is not None and report.outcome == "uncertain"
    assert len(smtp_sink.messages) == 1  # it did arrive, and the system cannot know
    [sub] = await submissions(db, bid)
    assert sub["status"] == "unknown"
    assert await stage_of(db, bid) == "ready"
    [item] = await db.fetch_all("SELECT * FROM escalations WHERE kind = 'submission_uncertain'")
    assert "MAY have been sent" in item["reason"]
    # however often the worker runs, and even once the item is closed, it is never sent again
    smtp_sink.mode = "accept"
    await db.execute(
        "UPDATE escalations SET resolved_at = now(), resolved_by = 'ray', resolution = 'looked'"
    )
    for _ in range(3):
        await release(db)
    assert len(smtp_sink.messages) == 1 and len(await submissions(db, bid)) == 1
    # and the database holds the slot: even a second, properly approved attempt cannot be recorded
    second, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="submission", requested_by="t", context={},
        stage_from="ready", stage_to="submitted", db=db,
    )  # fmt: skip
    await approve(db, await approvals.get(second, db=db))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db.execute(
            "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, destination, authorisation, "
            "authorised_by, mode, status) SELECT %s, package_id, %s, 'email', %s, 'human', %s, 'live', "
            "'sending' FROM submissions",
            (bid["id"], second, ADDRESS, HUMAN),
        )


async def test_a_person_confirms_an_unknown_send_and_the_bid_is_submitted(
    db: Database, client, smtp_sink: SinkHandler
):
    smtp_sink.mode = "hang"
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await release(db)
    r = await client.post(f"/api/bids/{bid['id']}/submission/confirm", json={"reference": ""})
    assert r.status_code == 422  # a reference is required
    r = await client.post(
        f"/api/bids/{bid['id']}/submission/confirm",
        json={"reference": "auto-reply 2026-12-01 15:04", "notes": "found it in the sent folder"},
    )
    assert r.status_code == 200, r.text
    assert await stage_of(db, bid) == "submitted"
    [sub] = await submissions(db, bid)
    assert sub["status"] == "sent" and sub["receipt"]["confirmation_reference"].startswith(
        "auto-reply"
    )
    assert sub["resolved_by"] == "operator@example.test"
    assert await db.fetch_val("SELECT count(*) FROM escalations WHERE resolved_at IS NULL") == 0
    assert (
        await client.post(f"/api/bids/{bid['id']}/submission/confirm", json={"reference": "x"})
    ).status_code == 409


async def test_a_person_cancels_an_unknown_send_and_may_ask_again(
    db: Database, client, smtp_sink: SinkHandler
):
    smtp_sink.mode = "hang"
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await release(db)
    r = await client.post(
        f"/api/bids/{bid['id']}/submission/cancel", json={"reason": "it never arrived"}
    )
    assert r.status_code == 200
    [sub] = await submissions(db, bid)
    assert sub["status"] == "failed" and "never arrived" in sub["error"]
    assert await stage_of(db, bid) == "ready"
    smtp_sink.mode = "accept"
    again = await ask_for_release(db, bid["id"])
    assert again["id"] != pending["id"]


async def test_a_send_interrupted_by_a_crash_becomes_unknown_not_failed(
    db: Database, smtp_sink: SinkHandler
):
    """The process died after the attempt was recorded and before the result: the bid MAY have gone."""
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    await db.execute(
        "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, destination, authorisation, "
        "authorised_by, mode, status, created_at) "
        "SELECT %s, (SELECT id FROM current_submission_packages WHERE rfp_id = %s), %s, 'email', %s, "
        "'human', %s, 'live', 'sending', now() - interval '1 hour'",
        (bid["id"], bid["id"], pending["id"], ADDRESS, HUMAN),
    )
    assert await service.recover_stuck(db) == 1
    [sub] = await submissions(db, bid)
    assert sub["status"] == "unknown" and "stopped while sending" in sub["error"]
    assert (
        await db.fetch_val("SELECT count(*) FROM escalations WHERE kind = 'submission_uncertain'")
        == 1
    )


# ============================================================================== a person submits (portals)


async def test_a_third_party_tender_is_handed_to_a_person_and_never_sent(
    db: Database, client, smtp_sink: SinkHandler
):
    bid = await live_bid(db, label="ARIBA")
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    report = await release(db)
    assert report is not None and report.outcome == "handed_off"
    assert smtp_sink.messages == []
    [sub] = await submissions(db, bid)
    assert (sub["channel"], sub["status"], sub["destination"]) == (
        "manual",
        "awaiting_confirmation",
        None,
    )
    assert await stage_of(db, bid) == "ready"  # not submitted until a person says they submitted it
    # the person submits it in the portal themselves, then tells the system what they were given
    r = await client.post(
        f"/api/bids/{bid['id']}/submission/confirm",
        json={"reference": "Ariba event 12345, receipt #99"},
    )
    assert r.status_code == 200
    assert await stage_of(db, bid) == "submitted"
    [sub] = await submissions(db, bid)
    assert sub["status"] == "sent" and sub["receipt"]["confirmation_reference"].startswith("Ariba")
    assert smtp_sink.messages == []


async def test_a_manual_submission_cannot_be_released_by_a_policy(db: Database):
    bid = await live_bid(db, label="ARIBA")
    pending = await ask_for_release(db, bid["id"])
    await approve(db, pending)
    with pytest.raises(
        psycopg.errors.CheckViolation,
        match="only_a_person_hands_off|policy_is_named|unattended limits",
    ):
        await db.execute(
            "INSERT INTO submissions (rfp_id, package_id, approval_id, channel, authorisation, authorised_by, "
            "mode, status) SELECT %s, (SELECT id FROM current_submission_packages WHERE rfp_id = %s), %s, "
            "'manual', 'policy', %s, 'live', 'awaiting_confirmation'",
            (bid["id"], bid["id"], pending["id"], HUMAN),
        )


# ============================================================================== rejection


async def test_rejecting_the_final_gate_returns_the_bid_to_review_with_the_feedback(
    db: Database, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    await approvals.decide(
        pending["id"], status="rejected", decided_by=HUMAN, notes="the price is wrong", db=db
    )
    await Worker(db=db).tick()
    assert await stage_of(db, bid) == "review"
    [fb] = await db.fetch_all("SELECT * FROM bid_feedback WHERE rfp_id = %s", (bid["id"],))
    assert fb["gate"] == "submission" and fb["feedback"] == "the price is wrong"
    assert (fb["from_stage"], fb["to_stage"]) == ("ready", "review")
    assert smtp_sink.messages == [] and await submissions(db, bid) == []


# ============================================================================== the approval of review finalizes sections


async def test_approving_the_review_gate_makes_the_clean_sections_final(db: Database):
    from .conftest import make_biddable_bid, make_draftable

    bid = await make_biddable_bid(db)
    await make_draftable(db, bid["id"])
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status, issues, blocking) "
        "VALUES (%s, '2', 'T', 'x', 'draft', %s::jsonb, true)",
        (bid["id"], '[{"code": "needs_input", "detail": "d"}]'),
    )
    await force_stage(db, bid["id"], "review")
    from govbid.orchestrator.hitl import HITLManager

    aid, _ = await approvals.request(
        rfp_id=bid["id"], checkpoint_type="review", requested_by="t", context={},
        stage_from="review", stage_to="ready", db=db,
    )  # fmt: skip
    await approve(db, await approvals.get(aid, db=db))
    await HITLManager(db).apply_all_approved()
    assert await stage_of(db, bid) == "ready"
    rows = {
        r["section_number"]: r["status"]
        for r in await db.fetch_all("SELECT * FROM proposal_sections")
    }
    assert rows == {"1": "final", "2": "draft"}  # a section with an open issue is never made final


# ============================================================================== unattended release


UNATTENDED = {"autonomous_channels": ["email"], "unattended_value_cap": 1_000_000.0}


async def unattended_bid(db: Database, **kw):
    bid = await make_ready_bid(db, **kw)
    await go_live(db)
    await controls.update_controls(UNATTENDED, updated_by="owner", db=db)
    await bids.set_autodrive(bid["id"], True, db=db)
    return bid


async def test_by_default_nothing_goes_without_a_person(db: Database, smtp_sink: SinkHandler):
    """The owner's defaults: no autonomous channel, cap 0. Even a live, opted-in, eligible bid waits."""
    bid = await make_ready_bid(db)
    await go_live(db)
    await bids.set_autodrive(bid["id"], True, db=db)
    pending = await ask_for_release(db, bid["id"])
    assert (
        pending["status"] == "pending" and pending["context"]["submission"]["unattended"] is False
    )
    assert await release(db) is None and smtp_sink.messages == []


async def test_an_enabled_channel_and_a_value_within_the_cap_may_go_without_a_person(
    db: Database, smtp_sink: SinkHandler
):
    bid = await unattended_bid(db)
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert (
        out.outcome is Outcome.AWAITING_APPROVAL and out.result.data["released_by_policy"] is True
    )
    row = await db.fetch_one("SELECT * FROM approval_queue WHERE checkpoint_type = 'submission'")
    assert row["status"] == "approved" and row["decided_by"] == "policy:unattended-release"
    report = await release(db)
    assert report is not None and report.outcome == "sent"
    [got] = smtp_sink.messages
    assert got.rcpt_tos == [ADDRESS]
    [sub] = await submissions(db, bid)
    assert sub["authorisation"] == "policy" and sub["authorised_by"] == "policy:unattended-release"
    assert await stage_of(db, bid) == "submitted"
    assert any(
        e["detail"].get("event") == "unattended_release"
        for e in await audit.list_events(event_type="decision", db=db, limit=50)
    )


@pytest.mark.parametrize(
    "spoil",
    [
        pytest.param({"autonomous_channels": []}, id="channel-not-enabled"),
        pytest.param({"autonomous_channels": ["manual"]}, id="another-channel-enabled"),
        pytest.param({"unattended_value_cap": 0.0}, id="cap-zero"),
        pytest.param({"dry_run": True}, id="dry-run-on"),
    ],
)
async def test_any_one_condition_missing_leaves_it_to_a_person(
    db: Database, smtp_sink: SinkHandler, spoil: dict
):
    bid = await unattended_bid(db)
    await controls.update_controls(spoil, updated_by="owner", db=db)
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert out.outcome is Outcome.AWAITING_APPROVAL and "released_by_policy" not in out.result.data
    assert (await pending_submission(db, bid["id"]))["status"] == "pending"
    assert await release(db) is None and smtp_sink.messages == []


async def test_a_value_over_the_cap_is_a_hard_stop_before_anything_is_assembled(db: Database):
    """The Phase 5 hard stop: with a cap set, a bid worth more than it is not bid on by the system."""
    bid = await unattended_bid(db)
    await controls.update_controls({"unattended_value_cap": 100_000.0}, updated_by="owner", db=db)
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert out.outcome is Outcome.BLOCKED and "over the unattended cap" in out.reason
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 0


@pytest.mark.parametrize(
    "address,federal",
    [
        ("bids@dept.gc.ca", True),
        ("Bids@Sub.Dept.GC.CA", True),
        ("bids@gc.ca", True),
        ("bids@canada.ca", True),
        ("bids@evilgc.ca", False),
        ("bids@gc.ca.evil.com", False),
        ("bids@elections.ca", False),
        ("bids@example.com", False),
    ],
)
async def test_an_unattended_release_goes_only_to_a_federal_mailbox(
    db: Database, address: str, federal: bool
):
    """The address comes from the tender's own words. With no person at the gate it must at least be a
    Government of Canada domain; anything else is not refused, it is simply a person's to release."""
    from govbid.submission.plan import is_federal

    assert is_federal(address) is federal
    bid = await unattended_bid(db, emails=(address.lower(),))
    plan = await service.make_plan(db, bid["id"])
    assert plan.channel == "email" and plan.unattended is federal
    if not federal:
        assert any("Government of Canada" in r for r in plan.reasons)


async def test_an_unattended_release_needs_the_bid_opted_in_and_no_open_item(
    db: Database, smtp_sink: SinkHandler
):
    from govbid.repo import escalations

    bid = await unattended_bid(db)
    await bids.set_autodrive(bid["id"], False, db=db)
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert "released_by_policy" not in out.result.data
    await db.execute("DELETE FROM approval_queue")
    await bids.set_autodrive(bid["id"], True, db=db)
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn, rfp_id=bid["id"], kind="tender_amended", reason="r", raised_by="t"
        )
    plan = await service.make_plan(db, bid["id"])
    assert plan.unattended is False and any("human queue" in r for r in plan.reasons)


async def test_a_value_the_tender_states_above_the_cap_keeps_it_with_a_person(db: Database):
    """The cap is compared against the LARGEST value anywhere, never the smallest."""
    bid = await unattended_bid(db)
    await db.execute("UPDATE rfps SET estimated_value = 50000 WHERE id = %s", (bid["id"],))
    await db.execute(
        "UPDATE rfps SET description = 'The total contract value is $5,000,000.' WHERE id = %s",
        (bid["id"],),
    )
    plan = await service.make_plan(db, bid["id"])
    assert plan.bid_value == 5_000_000 and plan.unattended is False


async def test_an_unknown_value_is_never_within_a_cap(db: Database):
    bid = await unattended_bid(db)
    await db.execute("UPDATE rfps SET estimated_value = NULL WHERE id = %s", (bid["id"],))
    await db.execute("DELETE FROM price_proposals")
    plan = await service.make_plan(db, bid["id"])
    assert plan.bid_value is None and plan.unattended is False


async def test_the_database_itself_refuses_a_policy_approval_outside_the_owners_limits(
    db: Database,
):
    """Even code that tried: a policy actor may decide a submission only inside the owner's limits."""
    bid = await make_ready_bid(db)  # dry-run on, nothing enabled, cap 0
    pending = await ask_for_release(db, bid["id"])
    with pytest.raises(psycopg.errors.CheckViolation, match="unattended limits"):
        await approvals.decide(
            pending["id"], status="approved", decided_by="policy:unattended-release",
            artifact_hash=pending["artifact_hash"], db=db,
        )  # fmt: skip
    with pytest.raises(psycopg.errors.CheckViolation, match="unattended limits"):
        await db.execute(
            "INSERT INTO approval_queue (rfp_id, checkpoint_type, status, stage_from, stage_to, decided_by, "
            "artifact_hash, decided_artifact_hash, context) VALUES (%s, 'submission', 'approved', 'ready', "
            "'submitted', 'policy:forged', 'h', 'h', '{\"submission\": {\"channel\": \"email\", \"bid_value\": 1}}')",
            (bid["id"],),
        )


async def test_the_policy_release_is_re_checked_when_the_job_runs(
    db: Database, smtp_sink: SinkHandler
):
    bid = await unattended_bid(db)
    await BidOrchestrator().run_stage(str(bid["id"]))
    await controls.update_controls(
        {"autonomous_channels": []}, updated_by="owner", db=db
    )  # owner changed their mind
    report = await release(db)
    assert report is not None and report.outcome == "stale" and smtp_sink.messages == []
    assert await stage_of(db, bid) == "ready"


# ============================================================================== API


async def test_the_package_api_shows_what_a_person_is_approving(db: Database, client):
    bid = await make_ready_bid(db)
    r = await client.get(f"/api/bids/{bid['id']}/package")
    assert r.status_code == 200 and r.json()["package"] is None
    r = await client.post(f"/api/bids/{bid['id']}/package")
    assert r.status_code == 200 and r.json()["ready"] is True
    names = [f["name"] for f in r.json()["package"]["manifest"]["files"]]
    got = await client.get(f"/api/bids/{bid['id']}/package")
    assert got.json()["package"]["status"] == "ready" and got.json()["plan"]["channel"] == "email"
    f = await client.get(f"/api/bids/{bid['id']}/package/files/{names[0]}")
    assert f.status_code == 200 and f.content.startswith(b"%PDF-")
    assert (
        f.headers["x-content-type-options"] == "nosniff"
        and "attachment" in f.headers["content-disposition"]
    )
    assert (await client.get(f"/api/bids/{bid['id']}/package/files/nope.pdf")).status_code == 404
    assert (await client.get(f"/api/bids/{bid['id']}/package/files/..%2F..%2Fx")).status_code == 404


async def test_the_submission_api_lists_attempts(db: Database, client, smtp_sink: SinkHandler):
    bid = await live_bid(db)
    await approve(db, await ask_for_release(db, bid["id"]))
    await release(db)
    r = await client.get(f"/api/bids/{bid['id']}/submission")
    body = r.json()
    assert body["stage"] == "submitted" and body["submissions"][0]["status"] == "sent"


async def test_approving_through_the_api_queues_the_release(
    db: Database, client, smtp_sink: SinkHandler
):
    bid = await live_bid(db)
    pending = await ask_for_release(db, bid["id"])
    r = await client.post(
        f"/api/approvals/{pending['id']}/approve", json={"artifact_hash": pending["artifact_hash"]}
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    jobs = await db.fetch_all("SELECT kind, status FROM jobs WHERE rfp_id = %s", (bid["id"],))
    assert [(j["kind"], j["status"]) for j in jobs if j["kind"] == "submit"] == [
        ("submit", "queued")
    ]
    assert smtp_sink.messages == []  # queued, not sent: the worker sends


async def test_every_submission_route_needs_a_session(db: Database, anon_client):
    bid = await make_ready_bid(db)
    for method, path in [
        ("GET", f"/api/bids/{bid['id']}/package"),
        ("POST", f"/api/bids/{bid['id']}/package"),
        ("GET", f"/api/bids/{bid['id']}/package/files/x.pdf"),
        ("GET", f"/api/bids/{bid['id']}/attachments"),
        ("GET", f"/api/bids/{bid['id']}/submission"),
        ("POST", f"/api/bids/{bid['id']}/submission/confirm"),
        ("POST", f"/api/bids/{bid['id']}/submission/cancel"),
    ]:
        r = await anon_client.request(method, path)
        assert r.status_code == 401, (method, path, r.status_code)
