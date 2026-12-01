"""Releasing a package: the one place a bid can leave the building.

``prepare`` is called when a bid reaches READY: it builds the package, works out the plan and either
reports what is missing (a person is told) or gives the engine the context for the "submission" gate.

``release`` runs as a ``submit`` job once an approved "submission" approval exists. Everything is checked
AGAIN at that moment, because the world moves between a click and a send:

    kill switch off; the approval is the live one, decided by a person (or by the owner's policy, which
    the database independently re-checks), for exactly this stage; the artifact still hashes to what the
    approver saw (the draft, the price, the package, the channel, the address, the mode); the closing
    time is known and not too close; the channel is configured; dry-run decides whether this is a
    rehearsal or the real thing.

A live send is recorded BEFORE it is attempted, in its own transaction, under a one-live-attempt-per-bid
unique index; the result is recorded after. A send whose outcome is not known is never retried: it keeps
its place, a person is told, and only a person can say what happened. A bid is 'submitted' only when a
live submission was sent: the database refuses the stage change otherwise.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from govbid.config import get_settings
from govbid.db import Database, Jsonb, get_db
from govbid.db.scope import require_tenant_id
from govbid.repo import approvals as approvals_repo
from govbid.repo import escalations as esc
from govbid.repo.bids import as_uuid
from govbid.repo.errors import Conflict, NotFound
from govbid.safety import artifacts, audit, controls
from govbid.submission import DRY_RUN, EMAIL, LIVE, MANUAL, POLICY_ACTOR, package
from govbid.submission.adapters import get_adapter
from govbid.submission.adapters.base import (
    MailboxMismatch,
    NotSent,
    OutboundMessage,
    Receipt,
    Uncertain,
    build_message,
    issue,
)
from govbid.submission.plan import Plan, make_plan
from govbid.tenancy.channels import ChannelView
from govbid.tenancy.channels import load as load_channels

logger = logging.getLogger(__name__)

ACTOR = "system:submission"
CHECKPOINT = "submission"


# ------------------------------------------------------------------------------ preparing


@dataclass
class Prepared:
    package: dict[str, Any]
    plan: Plan
    blockers: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blockers

    @property
    def context(self) -> dict[str, Any]:
        """What the approver sees, and what the database's policy guard reads."""
        files = self.package["manifest"].get("files", [])
        return {
            "submission": {
                **self.plan.as_context(),
                "package_id": str(self.package["id"]),
                "package_sha256": self.package["sha256"],
                "files": [
                    {k: f[k] for k in ("name", "role", "bytes", "sha256", "pages")} for f in files
                ],
                "email": self.package["manifest"].get("email"),
            }
        }


def channel_problems(s: ChannelView, plan: Plan, company: str | None = None) -> list[str]:
    """Why a LIVE send over this channel could not be made right now (empty if it could).

    ``s`` is the CURRENT business's own channels: it has no mailbox but its own. ``company`` is the legal
    name on the package; the mailbox must belong to that entity."""
    if plan.channel != EMAIL:
        return []
    out = []
    if not s.SMTP_HOST:
        out.append("the bid mailbox has no mail server set")
    if not s.SUBMISSION_FROM:
        out.append("the bid mailbox has no sending address")
    if company is not None and s.SUBMISSION_FROM:
        if (
            " ".join(s.SUBMISSION_LEGAL_NAME.split()).casefold()
            != " ".join(company.split()).casefold()
        ):
            out.append(
                f"the bid mailbox belongs to {s.SUBMISSION_LEGAL_NAME or 'no stated entity'!r}, "
                f"not to {company!r}, whose name is on the package"
            )
    return out


async def prepare(db: Database, rfp_id: Any, *, created_by: str = package.ACTOR) -> Prepared:
    """Build the package and the plan; say what stands in the way. Keeps one queue item open while
    something does and closes it when nothing does."""
    rid = as_uuid(rfp_id)
    pkg = await package.build(db, rid, created_by=created_by)
    plan = await make_plan(db, rid)
    blockers = [f"{i['detail']}" for i in pkg["issues"]]
    if pkg["status"] == "ready" and plan.mode == LIVE:
        blockers += [
            f"the email channel cannot send: {p}"
            for p in channel_problems(
                await load_channels(db=db, with_secret=False), plan, pkg["manifest"].get("company")
            )
        ]
    prepared = Prepared(pkg, plan, blockers)
    async with db.transaction() as conn:
        if prepared.ok:
            await conn.execute(
                "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
                "WHERE rfp_id = %s AND kind = %s AND raised_by = %s AND resolved_at IS NULL",
                (
                    package.ACTOR,
                    "Closed automatically: the package is complete.",
                    rid,
                    esc.PACKAGE_INCOMPLETE,
                    package.ACTOR,
                ),
            )
        else:
            await esc.raise_escalation(
                conn,
                rfp_id=rid,
                kind=esc.PACKAGE_INCOMPLETE,
                reason="The bid cannot be assembled for submission: " + "; ".join(blockers)[:1700],
                raised_by=package.ACTOR,
                detail={
                    "codes": sorted({i["code"] for i in pkg["issues"]}),
                    "package": str(pkg["id"]),
                },
            )
    return prepared


async def live_snapshot(db: Database, rfp_id: Any) -> dict[str, Any]:
    """The part of the "submission" artifact that is not draft or price: which package, which channel,
    which address, for real or rehearsal. A change to any of them makes an earlier approval stale."""
    rid = as_uuid(rfp_id)
    pkg = await db.fetch_one(
        "SELECT id::text AS id, sha256, status FROM current_submission_packages WHERE rfp_id = %s",
        (rid,),
    )
    plan = await make_plan(db, rid)
    # the digest of EVERYTHING the package is built from (the sections, the price, the tender, the legal
    # name, a person's files and waivers, the limits): an uploaded form withdrawn, a name un-verified or a
    # limit that changed after approval voids it, whether or not anyone rebuilt the package since
    return {
        "package": pkg,
        "plan": plan.binding(),
        "inputs": await package.inputs_digest(db, rid),
    }


# ------------------------------------------------------------------------------ releasing


@dataclass
class Released:
    outcome: str  # sent | rehearsed | handed_off | failed | uncertain | stale | too_late | halted | nothing
    detail: str = ""
    submission_id: str | None = None


async def _closing_time(db: Any, rid: Any) -> datetime | None:
    """The EARLIER of the column and the feed's own record; None when neither is known."""
    row = await db.fetch_one("SELECT closing_date FROM rfps WHERE id = %s", (rid,))
    version = await db.fetch_one(
        "SELECT record->>'closing_at' AS closing_at FROM tender_versions WHERE rfp_id = %s "
        "ORDER BY id DESC LIMIT 1",
        (rid,),
    )
    times = [row["closing_date"]] if row and row["closing_date"] else []
    if version and version["closing_at"]:
        times.append(datetime.fromisoformat(version["closing_at"]))
    return min(times) if times else None


async def _stop_driving(conn: Any, rid: Any, why: str) -> None:
    cur = await conn.execute(
        "UPDATE bid_state SET autodrive = false WHERE rfp_id = %s AND autodrive", (rid,)
    )
    if cur.rowcount:
        await audit.record(
            "decision", ACTOR, rfp_id=rid, subject="autodrive",
            detail={"event": "autodrive_off", "why": why}, conn=conn,
        )  # fmt: skip


async def _consume(conn: Any, approval: dict[str, Any], note: str) -> None:
    await conn.execute(
        "UPDATE approval_queue SET applied_at = now(), apply_note = %s WHERE id = %s",
        (note[:500], approval["id"]),
    )


def _message_for(
    pkg: dict[str, Any], plan: Plan, submission_id: str, s: ChannelView
) -> OutboundMessage | None:
    """The one email this package would be: built once, and every adapter is handed these exact bytes."""
    if plan.channel != EMAIL or plan.destination is None:
        return None
    email = pkg["manifest"]["email"]
    attachments = [
        (f["name"], f["media_type"], package.file_bytes(pkg, f["name"]))
        for f in pkg["manifest"]["files"]
        if f["send"]
    ]
    sender = s.SUBMISSION_FROM or "unconfigured@localhost.invalid"  # only ever used in a rehearsal
    domain = sender.rsplit("@", 1)[-1]
    return build_message(
        sender=sender,
        to=plan.destination,
        copy_to=s.SUBMISSION_COPY_TO or None,
        subject=email["subject"],
        body=email["body"],
        attachments=attachments,
        message_id=f"<{submission_id}@{domain}>",
        date=datetime.now(UTC),
    )


async def _store_evidence(db: Any, message: OutboundMessage | None) -> str | None:
    if message is None:
        return None
    from govbid.documents import storage

    return storage.put(message.raw)


async def release(rfp_id: Any, *, lease: Any = None, db: Database | None = None) -> Released:
    """Act on the bid's approved "submission" approval, if there is one. Idempotent and safe to repeat."""
    db = db or get_db()
    rid = as_uuid(rfp_id)
    s = get_settings()
    ch = await load_channels(
        db=db, with_secret=False
    )  # this business's own mailbox, never another's
    try:
        ctl = await controls.assert_running(db=db)
    except controls.ControlsError as exc:
        return Released("halted", str(exc))

    # ---- transaction 1: every check, then the record of the attempt
    async with db.transaction() as conn:
        cur = await conn.execute(
            "SELECT current_stage FROM bid_state WHERE rfp_id = %s FOR UPDATE", (rid,)
        )
        state = await cur.fetchone()
        cur = await conn.execute(
            "SELECT * FROM approval_queue WHERE rfp_id = %s AND checkpoint_type = %s "
            "AND status = 'approved' AND applied_at IS NULL ORDER BY decided_at LIMIT 1 FOR UPDATE",
            (rid, CHECKPOINT),
        )
        approval = await cur.fetchone()
        if state is None or approval is None:
            return Released("nothing", "there is no approved submission to act on")
        cur = await conn.execute(
            "SELECT 1 FROM submissions WHERE approval_id = %s", (approval["id"],)
        )
        if await cur.fetchone():
            return Released("nothing", "this approval was already acted on")

        if state["current_stage"] != "ready":
            await _consume(conn, approval, f"stale: the bid is at '{state['current_stage']}'")
            return Released("stale", "the bid is no longer ready")
        live_hash = await artifacts.current_hash_for_row(approval, db=conn)
        if live_hash != approval["artifact_hash"]:
            await _consume(conn, approval, "stale: what was approved has changed; nothing was sent")
            await audit.record(
                "submission", ACTOR, rfp_id=rid, subject=str(approval["id"]),
                detail={"event": "stale_approval", "why": "the artifact changed after approval"}, conn=conn,
            )  # fmt: skip
            return Released("stale", "what was approved has changed; nothing was sent")

        pkg = await db.fetch_one(
            "SELECT * FROM current_submission_packages WHERE rfp_id = %s", (rid,)
        )
        plan = await make_plan(db, rid)
        bound = (approval["context"] or {}).get("submission", {})
        if (
            pkg is None
            or pkg["status"] != "ready"
            or bound.get("package_sha256") != pkg["sha256"]
            or bound.get("channel") != plan.channel
            or bound.get("destination") != plan.destination
            or bound.get("mode") != plan.mode
        ):
            await _consume(
                conn,
                approval,
                "stale: package, channel, address or mode differ from what was approved",
            )
            return Released("stale", "the package, channel, address or mode changed")

        closing = await _closing_time(db, rid)
        margin = timedelta(minutes=s.SUBMISSION_MIN_MINUTES_BEFORE_CLOSE)
        if closing is None or datetime.now(UTC) + margin >= closing:
            why = (
                "the closing time is not known"
                if closing is None
                else f"the tender closes {closing.isoformat()}, too close to send safely"
            )
            await _consume(conn, approval, f"not sent: {why}")
            await esc.raise_escalation(
                conn, rfp_id=rid, kind=esc.SUBMISSION_TOO_LATE, reason=f"Not sent: {why}.",
                raised_by=ACTOR, detail={"closing": closing.isoformat() if closing else None},
            )  # fmt: skip
            await _stop_driving(conn, rid, "too late to send")
            return Released("too_late", why)

        by_policy = approval["decided_by"].startswith("policy:")
        if by_policy and not plan.unattended:
            await _consume(
                conn, approval, "not sent: the unattended-release conditions no longer hold"
            )
            await _stop_driving(conn, rid, "unattended release no longer applies")
            return Released("stale", "the unattended-release conditions no longer hold")

        submission_id = str(
            (await (await conn.execute("SELECT gen_random_uuid() AS g")).fetchone())["g"]
        )
        message = _message_for(pkg, plan, submission_id, ch)
        limit = pkg["manifest"]["limits"]["max_message_bytes"]
        if message is not None and len(message.raw) > limit:
            # the size estimate at assembly can fall a little short of the real encoded message: never
            # send one over the limit the package was checked against
            await _consume(
                conn, approval, f"not sent: the message is {len(message.raw)} bytes, over {limit}"
            )
            return Released("stale", "the built message is over the size limit")
        eml_key = await _store_evidence(db, message)
        authorisation = "policy" if by_policy else "human"
        common = (
            submission_id, rid, pkg["id"], approval["id"], plan.channel, plan.destination,
            authorisation, approval["decided_by"],
        )  # fmt: skip

        if plan.mode == DRY_RUN or ctl.dry_run:
            receipt = await get_adapter(plan.channel, DRY_RUN).deliver(
                _auth(common, plan, pkg, DRY_RUN), message
            )
            detail = {
                **receipt.detail,
                "message_evidence": eml_key,
                "would_send_live": not channel_problems(ch, plan, pkg["manifest"].get("company")),
            }
            await conn.execute(
                "INSERT INTO submissions (id, rfp_id, package_id, approval_id, channel, destination, "
                "authorisation, authorised_by, mode, status, receipt, finished_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'dry_run', 'rehearsed', %s, now())",
                (*common, Jsonb(detail)),
            )
            await _consume(conn, approval, "rehearsal only: nothing was sent")
            await _stop_driving(conn, rid, "a rehearsal ends unattended driving")
            await audit.record(
                "submission", ACTOR, rfp_id=rid, subject=submission_id,
                detail={"event": "rehearsed", "channel": plan.channel, "approval": str(approval["id"])}, conn=conn,
            )  # fmt: skip
            return Released("rehearsed", "rehearsal recorded; nothing was sent", submission_id)

        if plan.channel == MANUAL:
            receipt = await get_adapter(MANUAL, LIVE).deliver(_auth(common, plan, pkg, LIVE), None)
            await conn.execute(
                "INSERT INTO submissions (id, rfp_id, package_id, approval_id, channel, destination, "
                "authorisation, authorised_by, mode, status, receipt) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'live', 'awaiting_confirmation', %s)",
                (*common, Jsonb(receipt.detail)),
            )
            await _stop_driving(conn, rid, "handed to a person to submit")
            await audit.record(
                "submission", ACTOR, rfp_id=rid, subject=submission_id,
                detail={"event": "handed_off", "approval": str(approval["id"])}, conn=conn,
            )  # fmt: skip
            return Released("handed_off", "handed to a person to submit", submission_id)

        # live email: record the attempt first
        await conn.execute(
            "INSERT INTO submissions (id, rfp_id, package_id, approval_id, channel, destination, "
            "authorisation, authorised_by, mode, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'live', 'sending')",
            common,
        )
        await audit.record(
            "submission", ACTOR, rfp_id=rid, subject=submission_id,
            detail={"event": "sending", "channel": EMAIL, "to": plan.destination,
                    "package": pkg["sha256"], "by": authorisation, "approval": str(approval["id"])}, conn=conn,
        )  # fmt: skip
        auth = _auth(common, plan, pkg, LIVE)
        approval_id = approval["id"]

    # ---- the send itself, outside any transaction
    receipt: Receipt | None = None
    failure: tuple[str, str] | None = None
    try:
        if lease is not None:
            await lease.assert_held()
        # the owner may have pressed the kill switch (or turned dry-run on) since the attempt was
        # recorded: look again at the last moment, and if so, do not send
        controls.assert_live_allowed(await controls.get_controls(db=db), "send a bid")
        # ...and that the mailbox still belongs to the business whose name is on the package, and that the
        # name is still the one this business has VERIFIED
        mismatch = channel_problems(
            await load_channels(db=db, with_secret=False), plan, pkg["manifest"].get("company")
        )
        verified = await package.legal_name(db)
        if (
            verified is None
            or " ".join(verified.split()).casefold()
            != " ".join(str(pkg["manifest"].get("company") or "").split()).casefold()
        ):
            mismatch.append(
                "the legal name on the package is no longer this business's verified name"
            )
        if mismatch:
            raise MailboxMismatch("; ".join(mismatch))
    except Exception as exc:  # noqa: BLE001 - a lost lease, a stop, a control: nothing was handed over
        failure = ("failed", f"stopped before sending: {exc}")
    if failure is None:
        try:
            receipt = await get_adapter(EMAIL, LIVE).deliver(auth, message)
        except NotSent as exc:
            failure = ("failed", str(exc))
        except Uncertain as exc:
            failure = ("unknown", str(exc))
        except Exception as exc:  # noqa: BLE001 - anything unexpected after the handover began is uncertain
            logger.exception("unexpected error while sending submission %s", submission_id)
            failure = ("unknown", f"unexpected {type(exc).__name__}: {exc}")

    # ---- transaction 2: the result
    return await _finish(db, rid, submission_id, approval_id, receipt, failure, eml_key)


def _auth(common: tuple[Any, ...], plan: Plan, pkg: dict[str, Any], mode: str) -> Any:
    return issue(
        submission_id=str(common[0]),
        rfp_id=str(common[1]),
        channel=plan.channel,
        mode=mode,
        destination=plan.destination,
        package_sha256=pkg["sha256"],
        tenant_id=str(require_tenant_id()),
        legal_name=str(pkg["manifest"].get("company") or ""),
    )


async def _finish(
    db: Database,
    rid: Any,
    submission_id: str,
    approval_id: Any,
    receipt: Receipt | None,
    failure: tuple[str, str] | None,
    eml_key: str | None,
) -> Released:
    async with db.transaction() as conn:
        if receipt is not None:
            detail = {**receipt.detail, "message_evidence": eml_key}
            cur = await conn.execute(
                "UPDATE submissions SET status = 'sent', receipt = %s, finished_at = now() "
                "WHERE id = %s AND status IN ('sending', 'unknown')",
                (Jsonb(detail), submission_id),
            )
            if cur.rowcount == 0:
                # A person recorded this attempt as NOT sent while it was in flight, and it was sent. The
                # row is final and cannot say so; an open item (which stops any release) and the audit
                # log do, with the receipt, so nobody sends it a second time.
                await esc.raise_escalation(
                    conn, rfp_id=rid, kind=esc.SUBMISSION_UNCERTAIN,
                    reason="The bid WAS sent, after a person had recorded the attempt as not sent. Do "
                    "not send it again: confirm it with the reference in the audit log.",
                    raised_by=ACTOR, detail={"submission": submission_id},
                )  # fmt: skip
                await _stop_driving(conn, rid, "a send finished after it was cancelled")
                await audit.record(
                    "submission", ACTOR, rfp_id=rid, subject=submission_id,
                    detail={"event": "sent_after_cancel", "receipt": detail}, conn=conn,
                )  # fmt: skip
                return Released(
                    "uncertain", "sent after it was recorded as not sent", submission_id
                )
            await conn.execute(
                "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
                "WHERE rfp_id = %s AND kind = %s AND resolved_at IS NULL AND detail ->> 'submission' = %s",
                (
                    ACTOR,
                    "Closed automatically: the send that was flagged as interrupted did finish.",
                    rid,
                    esc.SUBMISSION_UNCERTAIN,
                    submission_id,
                ),
            )
            cur = await conn.execute(
                "UPDATE bid_state SET current_stage = 'submitted', stage_entered_at = now() "
                "WHERE rfp_id = %s AND current_stage = 'ready'",
                (rid,),
            )
            if cur.rowcount == 1:
                await _consume(conn, {"id": approval_id}, "sent: the bid is submitted")
            else:  # it WAS sent; the bid moved meanwhile. Say so loudly.
                await esc.raise_escalation(
                    conn, rfp_id=rid, kind=esc.SUBMISSION_UNCERTAIN,
                    reason="The bid was sent but it is no longer at READY; check its state.",
                    raised_by=ACTOR, detail={"submission": submission_id},
                )  # fmt: skip
            await audit.record(
                "submission", ACTOR, rfp_id=rid, subject=submission_id,
                detail={"event": "sent", "smtp": detail.get("smtp_response"), "message_id": detail.get("message_id")},
                conn=conn,
            )  # fmt: skip
            return Released("sent", "sent", submission_id)

        assert failure is not None
        status, error = failure
        cur = await conn.execute(
            "UPDATE submissions SET status = %s, error = %s, finished_at = now() "
            "WHERE id = %s AND status = 'sending'",
            (status, error[:1000], submission_id),
        )
        if cur.rowcount == 0:  # already flagged or resolved by someone else: nothing more to record
            await audit.record(
                "submission", ACTOR, rfp_id=rid, subject=submission_id,
                detail={"event": f"{status}_after_resolution", "error": error}, conn=conn,
            )  # fmt: skip
            return Released("uncertain", error, submission_id)
        if status == "failed":
            await _consume(conn, {"id": approval_id}, f"attempt failed, nothing was sent: {error}")
            kind, reason = esc.SUBMISSION_FAILED, f"The bid was NOT sent: {error}"
        else:
            kind = esc.SUBMISSION_UNCERTAIN
            reason = (
                "The bid MAY have been sent and the system cannot tell: check the sending mailbox, "
                f"then confirm or cancel the submission. ({error})"
            )
        await esc.raise_escalation(
            conn, rfp_id=rid, kind=kind, reason=reason, raised_by=ACTOR,
            detail={"submission": submission_id},
        )  # fmt: skip
        await _stop_driving(conn, rid, "a send did not complete")
        await audit.record(
            "submission", ACTOR, rfp_id=rid, subject=submission_id,
            detail={"event": status, "error": error}, conn=conn,
        )  # fmt: skip
        return Released("failed" if status == "failed" else "uncertain", error, submission_id)


# ------------------------------------------------------------------------------ a person resolves


async def confirm(
    rfp_id: Any, *, confirmed_by: str, reference: str, notes: str | None = None,
    db: Database | None = None,
) -> dict[str, Any]:  # fmt: skip
    """A person says the bid WAS submitted (by hand, or an uncertain send did arrive)."""
    if not reference.strip():
        raise ValueError(
            "a confirmation reference is required: what the buyer or the portal gave you"
        )
    db = db or get_db()
    rid = as_uuid(rfp_id)
    async with db.transaction() as conn:
        cur = await conn.execute(
            "SELECT * FROM submissions WHERE rfp_id = %s AND mode = 'live' "
            "AND status IN ('awaiting_confirmation', 'unknown') FOR UPDATE",
            (rid,),
        )
        sub = await cur.fetchone()
        if sub is None:
            raise Conflict("there is no submission waiting for a person to confirm it")
        cur = await conn.execute(
            "SELECT * FROM approval_queue WHERE id = %s AND applied_at IS NULL FOR UPDATE",
            (sub["approval_id"],),
        )
        approval = await cur.fetchone()
        if approval is None:
            raise Conflict("the approval for this submission was already consumed")
        receipt = {
            **(sub["receipt"] or {}),
            "confirmed_by": confirmed_by,
            "confirmation_reference": reference.strip(),
            "confirmation_notes": (notes or "").strip(),
            "confirmed_at": datetime.now(UTC).isoformat(),
        }
        await conn.execute(
            "UPDATE submissions SET status = 'sent', receipt = %s, finished_at = now(), resolved_by = %s "
            "WHERE id = %s",
            (Jsonb(receipt), confirmed_by, sub["id"]),
        )
        cur = await conn.execute(
            "UPDATE bid_state SET current_stage = 'submitted', stage_entered_at = now() "
            "WHERE rfp_id = %s AND current_stage = 'ready'",
            (rid,),
        )
        if cur.rowcount != 1:
            raise Conflict("the bid is not at READY")
        await _consume(conn, approval, f"confirmed by {confirmed_by}")
        await conn.execute(
            "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
            "WHERE rfp_id = %s AND kind = %s AND resolved_at IS NULL",
            (
                confirmed_by,
                f"Confirmed as sent: {reference.strip()}",
                rid,
                esc.SUBMISSION_UNCERTAIN,
            ),
        )
        await audit.record(
            "submission", confirmed_by, rfp_id=rid, subject=str(sub["id"]),
            detail={"event": "confirmed", "reference": reference.strip()}, conn=conn,
        )  # fmt: skip
    return {"submission_id": str(sub["id"]), "status": "sent"}


async def cancel(
    rfp_id: Any, *, cancelled_by: str, reason: str, db: Database | None = None
) -> dict[str, Any]:
    """A person says the bid was NOT submitted. The approval is spent; a new one is needed to try again."""
    if not reason.strip():
        raise ValueError("a reason is required")
    db = db or get_db()
    rid = as_uuid(rfp_id)
    async with db.transaction() as conn:
        cur = await conn.execute(
            "SELECT * FROM submissions WHERE rfp_id = %s AND mode = 'live' "
            "AND status IN ('awaiting_confirmation', 'unknown') FOR UPDATE",
            (rid,),
        )
        sub = await cur.fetchone()
        if sub is None:
            raise Conflict("there is no submission waiting for a person to resolve it")
        cur = await conn.execute(
            "SELECT 1 FROM jobs WHERE rfp_id = %s AND kind = 'submit' AND status = 'running'",
            (rid,),
        )
        if await cur.fetchone():
            raise Conflict("a send is still in progress for this bid; wait for it to finish")
        await conn.execute(
            "UPDATE submissions SET status = 'failed', error = %s, finished_at = now(), resolved_by = %s "
            "WHERE id = %s",
            (f"cancelled by {cancelled_by}: {reason.strip()}", cancelled_by, sub["id"]),
        )
        cur = await conn.execute(
            "SELECT * FROM approval_queue WHERE id = %s AND applied_at IS NULL FOR UPDATE",
            (sub["approval_id"],),
        )
        approval = await cur.fetchone()
        if approval is not None:
            await _consume(conn, approval, f"cancelled by {cancelled_by}: {reason.strip()}")
        await conn.execute(
            "UPDATE escalations SET resolved_at = now(), resolved_by = %s, resolution = %s "
            "WHERE rfp_id = %s AND kind = %s AND resolved_at IS NULL",
            (cancelled_by, f"Cancelled: {reason.strip()}", rid, esc.SUBMISSION_UNCERTAIN),
        )
        await audit.record(
            "submission", cancelled_by, rfp_id=rid, subject=str(sub["id"]),
            detail={"event": "cancelled", "reason": reason.strip()}, conn=conn,
        )  # fmt: skip
    return {"submission_id": str(sub["id"]), "status": "failed"}


# ------------------------------------------------------------------------------ sweeps


async def enqueue_released(db: Database | None = None) -> list[str]:
    """Queue a ``submit`` job for every approved submission nobody has acted on. Level-triggered, so a
    crash between approving and queueing loses nothing."""
    from govbid.orchestrator import queue

    db = db or get_db()
    rows = await db.fetch_all(
        "SELECT DISTINCT a.rfp_id FROM approval_queue a WHERE a.checkpoint_type = %s "
        "AND a.status = 'approved' AND a.applied_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM submissions s WHERE s.approval_id = a.id) "
        "AND NOT EXISTS (SELECT 1 FROM escalations e WHERE e.rfp_id = a.rfp_id AND e.resolved_at IS NULL)",
        (CHECKPOINT,),
    )
    queued = []
    for r in rows:
        job_id, created = await queue.enqueue(
            r["rfp_id"], kind=queue.SUBMIT, requested_by=ACTOR, db=db
        )
        if created:
            queued.append(job_id)
    return queued


async def recover_stuck(db: Database | None = None) -> int:
    """A send that was recorded but never finished (the process died mid-send) is UNKNOWN, not failed:
    it may have gone. Mark it so, tell a person, and never retry it."""
    db = db or get_db()
    s = get_settings()
    # longer than any send can take: the timeout applies to each step of the conversation, not the whole
    wait = max(int(s.SMTP_TIMEOUT_SECONDS * 10), s.JOB_LEASE_SECONDS * 4, 600)
    rows = await db.fetch_all(
        "SELECT id, rfp_id FROM submissions WHERE status = 'sending' "
        "AND created_at < now() - make_interval(secs => %s)",
        (wait,),
    )
    for r in rows:
        async with db.transaction() as conn:
            cur = await conn.execute(
                "UPDATE submissions SET status = 'unknown', finished_at = now(), "
                "error = 'the process stopped while sending; it may have been delivered' "
                "WHERE id = %s AND status = 'sending'",
                (r["id"],),
            )
            if cur.rowcount:
                await esc.raise_escalation(
                    conn, rfp_id=r["rfp_id"], kind=esc.SUBMISSION_UNCERTAIN,
                    reason="A send was interrupted: the bid MAY have been delivered. Check the "
                    "sending mailbox, then confirm or cancel the submission.",
                    raised_by=ACTOR, detail={"submission": str(r["id"])},
                )  # fmt: skip
                await _stop_driving(conn, r["rfp_id"], "a send was interrupted")
                await audit.record(
                    "submission", ACTOR, rfp_id=r["rfp_id"], subject=str(r["id"]),
                    detail={"event": "unknown", "why": "process stopped while sending"}, conn=conn,
                )  # fmt: skip
    return len(rows)


# ------------------------------------------------------------------------------ unattended release


async def policy_release(db: Database, rfp_id: Any, approval_id: str) -> bool:
    """Decide the pending approval AS THE OWNER'S POLICY, when (and only when) the plan says the owner's
    settings allow this bid to go without a person. The database refuses the decision unless they do."""
    rid = as_uuid(rfp_id)
    plan = await make_plan(db, rid)
    if not plan.unattended:
        return False
    row = await approvals_repo.get(approval_id, db=db)
    try:
        await approvals_repo.decide(
            approval_id,
            status="approved",
            decided_by=POLICY_ACTOR,
            notes="released under the owner's unattended-release settings: "
            f"channel {plan.channel} enabled, value {plan.bid_value} within the cap",
            artifact_hash=row["artifact_hash"],
            db=db,
        )
    except (Conflict, ValueError, NotFound) as exc:
        logger.info("unattended release not applied: %s", exc)
        return False
    except Exception:  # the database's own guard said no: stay a human's decision
        logger.exception("the database refused an unattended release for %s", rid)
        return False
    await audit.record(
        "decision", ACTOR, rfp_id=rid, subject=approval_id,
        detail={"event": "unattended_release", "channel": plan.channel, "value": plan.bid_value}, db=db,
    )  # fmt: skip
    return True
