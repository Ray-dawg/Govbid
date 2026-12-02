"""Phase 9M exit criteria, end to end: two businesses, one tender, every stage, at the same time.

* both businesses run the SAME shared tender through every stage in dry-run, concurrently, with different
  facts and rate cards, and nothing one of them wrote, priced, drafted or was shown by a model contains
  anything of the other;
* the platform records that two businesses are bidding on one solicitation, neither of them can see that,
  and the bid is kept off the unattended path while a business on a different tender is not;
* a suspension, a business's own kill switch and the platform's kill switch each stop work that is already
  running, and only the work they are meant to stop.

The real agents, tools, repositories, queue, worker and orchestrator run on a real database. Only the model is
a scripted fake, and it answers each business with that business's own words so a leak is visible.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from govbid.db import Database
from govbid.db.scope import platform_scope, tenant_scope
from govbid.ingestion import reactions
from govbid.kb import pricing
from govbid.kb import service as kb
from govbid.orchestrator import driver
from govbid.repo import bids
from govbid.safety import audit, controls
from govbid.submission import service as submission
from govbid.tenancy import registry
from govbid.tenancy import service as tenants

from .channel_helpers import set_channels
from .conftest import (
    FakeAnthropic,
    force_stage,
    make_biddable_bid,
    make_eligible,
    make_priced,
    text_message,
    tool_use_message,
)
from .pipeline import ScriptedPipeline, drain, human_decides
from .submission_helpers import ADDRESS, add_legal_name, classify, go_live
from .tenancy_helpers import new_tenant

SOLICITATION = "W8486-260042/A"
ALPHA = SimpleNamespace(
    slug="alpha",
    marker="zq-alpha-7781",
    legal="Alpha Quantum Holdings Ltd.",
    rate=1187.35,
    secret="Quantum",
)
BRAVO = SimpleNamespace(
    slug="bravo",
    marker="zq-bravo-4402",
    legal="Bravo Nebula Incorporated",
    rate=2243.65,
    secret="Nebula",
)


# ------------------------------------------------------------------------------ a model that is a business's own


def _script(name: str, marker: str) -> list[Any]:
    """What the model says for ONE business: every sentence carries that business's marker."""
    return {
        "QualificationAgent": [
            tool_use_message(
                "submit_result",
                {"go_decision": True, "score": 82, "rationale": f"{marker} within scope"},
            )
        ],
        "DecomposerAgent": [
            tool_use_message(
                "save_requirements",
                {
                    "requirements": [
                        {"description": f"{marker} managed hosting", "section_number": "4.1"},
                        {"description": f"{marker} bilingual desk", "section_number": "4.2"},
                    ]
                },
            ),
            text_message(f"{marker} requirements saved"),
        ],
        "PricingAgent": [text_message(f"{marker} priced from our own rate card")],
        "ArchitectureAgent": [
            tool_use_message(
                "save_proposal_sections",
                {
                    "sections": [
                        {
                            "section_number": "1",
                            "title": f"{marker} approach",
                            "content": f"{marker} will host it.",
                        }
                    ]
                },
            ),
            text_message(f"{marker} architecture drafted"),
        ],
        "WriterAgent": [
            tool_use_message(
                "save_proposal_sections",
                {
                    "sections": [
                        {
                            "section_number": "2",
                            "title": f"{marker} team",
                            "content": f"{marker} staff the desk.",
                        }
                    ]
                },
            ),
            text_message(f"{marker} sections written"),
        ],
        "ComplianceAgent": [
            tool_use_message(
                "submit_result",
                {
                    "mandatory_met": 2,
                    "mandatory_total": 2,
                    "findings": [],
                    "summary": f"{marker} all mandatory requirements covered",
                },
            )
        ],
    }[name]


class TwoBusinessPipeline(ScriptedPipeline):
    """The scripted pipeline, except the model answers as whichever business the job belongs to, and what
    the model was shown on every run is kept per business."""

    def __init__(self, markers: dict[Any, str]) -> None:
        super().__init__()
        self.markers = markers  # tenant id -> that business's marker
        self.seen: dict[str, list[str]] = defaultdict(list)

    def _wrap(self, name: str, cls: type) -> type:
        pipeline = self

        class Scripted(cls):  # type: ignore[misc, valid-type]
            def __init__(self) -> None:
                super().__init__()
                self.client = None

            async def run(self, rfp_id: str, context: dict[str, Any]) -> Any:
                from govbid.db.scope import current_tenant_id

                marker = pipeline.markers[current_tenant_id()]
                pipeline.runs[(name, marker)] += 1
                self.client = FakeAnthropic(_script(name, marker))
                pipeline.seen[marker].append(json.dumps(context, default=str))
                try:
                    return await super().run(rfp_id, context)
                finally:
                    for call in self.client.messages.calls:
                        pipeline.seen[marker].append(str(call["messages"]))

        return Scripted


# ------------------------------------------------------------------------------ the two businesses and the tender


async def furnish(db: Database, tenant: Any, biz: SimpleNamespace) -> dict[str, Any]:
    """The business's own legal name, a capability, a rate card, and its own bid mailbox (all verified)."""
    with tenant_scope(tenant.id):
        await add_legal_name(db, biz.legal)
        fact = await kb.create_fact(
            kind="capability",
            key=f"cap-{biz.slug}",
            title=f"{biz.marker} capability",
            statement=f"{biz.marker} operates its own data centre ({biz.secret}).",
            data={},
            created_by="test-setup",
            db=db,
        )
        await kb.verify("fact", fact["id"], actor="test-setup", source="test setup", db=db)
        rate = await kb.create_rate(
            role=f"{biz.marker} analyst", unit="day", rate=biz.rate, created_by="test-setup", db=db
        )
        await kb.verify("rate", rate["id"], actor="test-setup", source="test setup", db=db)
        await set_channels(
            db,
            SMTP_HOST="127.0.0.1",
            SMTP_PORT=2525,
            SMTP_SECURITY="none",
            SUBMISSION_FROM=f"bids@{biz.slug}.example",
            SUBMISSION_LEGAL_NAME=biz.legal,
        )
        return rate


async def shared_tender(db: Database, *, solicitation: str, title: str) -> dict[str, Any]:
    """A notice as ingestion leaves it: shared, read once, classified DIRECT to one mailbox."""
    with platform_scope():
        rfp = await db.fetch_one(
            "INSERT INTO rfps (title, description, source, reference_number, solicitation_number, "
            "status, content_hash, scope_status, closing_date, department, naics_code, estimated_value, attachment_urls) "
            "VALUES (%s, 'Managed hosting for a federal department.', 'canadabuys', %s, %s, 'active', "
            "%s, 'in_scope', now() + interval '60 days', 'Shared Services Canada', '541512', 250000, ARRAY['feed:test']) "
            "RETURNING *",
            (title, f"REF-{solicitation}", solicitation, f"hash-{solicitation}"),
        )
        await db.execute(
            "INSERT INTO tender_documents (rfp_id, origin, source_url, name, status, sha256, storage_key, "
            "detected_type, text, text_chars, parse_method, language) "
            "VALUES (%s, 'feed', 'feed:test', 'tender.txt', 'parsed', %s, %s, 'txt', "
            "'A requirement to supply managed hosting services.', 50, 'text', 'en')",
            (rfp["id"], solicitation[:8].ljust(64, "0"), solicitation[:8].ljust(64, "0")),
        )
        await classify(db, rfp["id"], emails=(ADDRESS,))
    return rfp


async def take_the_tender(
    db: Database, tenant: Any, rate: dict[str, Any], marker: str
) -> dict[str, Any]:
    """What the business's own matching and the operator's opt-in do: a bid, a price, unattended driving."""
    with tenant_scope(tenant.id):
        made = await reactions.match_tenders(db=db)
        assert made == {"bids_created": 1}, made
        bid = await db.fetch_one("SELECT * FROM bid_state")
        await pricing.propose(
            bid["rfp_id"],
            [
                {
                    "rate_card_id": str(rate["id"]),
                    "quantity": 2,
                    "description": f"{marker} analyst effort",
                }
            ],
            created_by="test-setup",
            db=db,
        )
        await bids.set_autodrive(bid["rfp_id"], True, db=db)
        await driver.continue_driving(bid["rfp_id"], requested_by="system:driver", db=db)
        return bid


async def decide_everything_pending(db: Database, *tenants_: Any) -> int:
    done = 0
    for t in tenants_:
        with tenant_scope(t.id):
            done += len(await human_decides(db, by=t.email))
    return done


def everything_of(owner_dsn: str, tenant_id: Any) -> str:
    """Every row a business owns, in every table, as one string (read as the table owner)."""
    out: list[str] = []
    with psycopg.connect(owner_dsn, autocommit=True) as c:
        for table in sorted(registry.TENANT | registry.MIXED):
            if table == "tenants":
                continue
            for (row,) in c.execute(
                f"SELECT row_to_json(t)::text FROM {table} t WHERE tenant_id = %s",  # noqa: S608
                (tenant_id,),
            ):
                out.append(f"{table}: {row}")
    return "\n".join(out)


# ------------------------------------------------------------------------------ the whole pipeline, twice at once


async def test_two_businesses_take_one_tender_through_every_stage_and_never_meet(
    llm_env, db: Database, owner_dsn: str
):
    a = await new_tenant("alpha", ALPHA.legal)
    b = await new_tenant("bravo", BRAVO.legal)
    rate_a, rate_b = await furnish(db, a, ALPHA), await furnish(db, b, BRAVO)
    rfp = await shared_tender(db, solicitation=SOLICITATION, title="Managed hosting")
    pipe = TwoBusinessPipeline({a.id: ALPHA.marker, b.id: BRAVO.marker})
    await take_the_tender(db, a, rate_a, ALPHA.marker)
    await take_the_tender(db, b, rate_b, BRAVO.marker)

    wa, wb = pipe.worker(db, "wa"), pipe.worker(db, "wb")
    for _ in range(5):  # qualification, compliance, review, the release: a person at each gate
        await asyncio.gather(drain(wa), drain(wb))
        await decide_everything_pending(db, a, b)
    await asyncio.gather(drain(wa), drain(wb))

    for t, biz in ((a, ALPHA), (b, BRAVO)):
        with tenant_scope(t.id):
            state = await bids.get_stage_state(rfp["id"], db=db)
            assert state["stage"].value == "ready", (
                biz.slug,
                state,
                await db.fetch_all("SELECT kind, left(reason, 300) AS r FROM escalations"),
                await db.fetch_all("SELECT status, outcome, last_error, requested_by FROM jobs"),
                await db.fetch_all("SELECT checkpoint_type, status FROM approval_queue"),
            )
            [sub] = await db.fetch_all("SELECT * FROM submissions")
            assert (sub["mode"], sub["status"]) == ("dry_run", "rehearsed")  # nothing was sent
            assert sub["receipt"]["rehearsal"]
            assert {
                a_["checkpoint_type"] for a_ in await db.fetch_all("SELECT * FROM approval_queue")
            } == {
                "qualification",
                "compliance",
                "review",
                "submission",
            }
            assert (await controls.get_controls(db=db)).dry_run is True
            assert await audit.verify_chain(db=db) == []
    assert {k for k in pipe.runs if k[1] == ALPHA.marker} == {
        (n, ALPHA.marker)
        for n in (
            "QualificationAgent",
            "DecomposerAgent",
            "PricingAgent",
            "ArchitectureAgent",
            "WriterAgent",
            "ComplianceAgent",
        )
    }
    assert all(
        n == 1 for n in pipe.runs.values()
    )  # every agent ran once per business, not once in all

    # --- nothing of the other, anywhere a business has a row, or anywhere its model looked -----------
    mine = {
        ALPHA.marker: everything_of(owner_dsn, a.id),
        BRAVO.marker: everything_of(owner_dsn, b.id),
    }
    for biz, other in ((ALPHA, BRAVO), (BRAVO, ALPHA)):
        text = mine[biz.marker]
        assert biz.marker in text and biz.legal in text  # the evidence is not vacuous
        for needle in (
            other.marker,
            other.legal,
            other.secret,
            f"bids@{other.slug}.example",
            f"{other.rate:.2f}",
        ):
            assert needle not in text, f"{biz.slug} holds {needle!r}"
        seen = "\n".join(pipe.seen[biz.marker])
        assert biz.marker in seen
        for needle in (other.marker, other.legal, other.secret):
            assert needle not in seen, f"{biz.slug}'s model was shown {needle!r}"
    # the shared tender stayed shared: no business wrote anything of its own into it
    with psycopg.connect(owner_dsn, autocommit=True) as c:
        for table in sorted(registry.MIXED):
            rows = [
                r[0]
                for r in c.execute(
                    f"SELECT row_to_json(t)::text FROM {table} t WHERE tenant_id IS NULL"
                )  # noqa: S608
            ]
            assert not any(m in r for r in rows for m in (ALPHA.marker, BRAVO.marker)), table

    # --- the platform knows two businesses are on one solicitation; neither of them can tell ---------
    with platform_scope():
        found = await tenants.overlaps(db=db)  # one row per key the notice is known by
        assert found and all(
            {a.id, b.id} <= set(o["tenant_ids"]) for o in found
        )  # (the fixture business matched it too)
        events = await db.fetch_all("SELECT * FROM platform_audit_log WHERE event_type = 'overlap'")
        assert events and all(
            e["detail"]["policy"].startswith("unattended release is excluded") for e in events
        )
    for t in (a, b):
        with tenant_scope(t.id):
            assert (
                await db.fetch_val("SELECT bid_overlap(%s)", (rfp["id"],)) is True
            )  # yes, nothing more
            assert await db.fetch_all("SELECT * FROM audit_log WHERE event_type = 'overlap'") == []
            assert (
                await db.fetch_all("SELECT * FROM tender_bid_registry") == []
            )  # no row is theirs to see
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await db.fetch_all("SELECT * FROM platform_overlaps()")


async def test_a_bid_that_overlaps_another_business_is_kept_off_the_unattended_path(
    db: Database, owner_dsn: str
):
    """Both businesses are live, opted in and within their cap, on a Government address: it would go without a
    person. Because another business is bidding on the same solicitation, it does not. A business on a
    tender nobody else bids on still can."""
    a = await new_tenant("alpha", ALPHA.legal)
    b = await new_tenant("bravo", BRAVO.legal)
    c = await new_tenant("gamma", "Gamma Works Ltd.")
    rfp = await shared_tender(db, solicitation=SOLICITATION, title="Managed hosting")
    own = await shared_tender(db, solicitation="W0000-999999/Z", title="Something only gamma wants")
    unattended = {"autonomous_channels": ["email"], "unattended_value_cap": 1_000_000.0}
    plans: dict[str, Any] = {}
    allowed: dict[str, bool] = {}
    for t, tender in ((a, rfp), (b, rfp), (c, own)):
        with tenant_scope(t.id):
            await db.execute(
                "INSERT INTO bid_state (rfp_id, current_stage) VALUES (%s, 'discovered')",
                (tender["id"],),
            )
            await make_priced(db, tender["id"])
            await force_stage(db, tender["id"], "ready")
            await controls.update_controls(unattended, updated_by="test-setup", db=db)
            await go_live(db)
            await bids.set_autodrive(tender["id"], True, db=db)
    for t, tender in ((a, rfp), (b, rfp), (c, own)):  # plan only once every bid exists
        with tenant_scope(t.id):
            plans[t.slug] = await submission.make_plan(db, tender["id"])
            allowed[t.slug] = await db.fetch_val(
                "SELECT policy_release_allowed(%s, %s::jsonb)",
                (tender["id"], json.dumps({"submission": {"channel": "email", "bid_value": 1000}})),
            )
    for slug in ("alpha", "bravo"):
        assert plans[slug].channel == "email" and plans[slug].unattended is False
        assert "platform policy: a person releases this bid" in plans[slug].reasons
        assert allowed[slug] is False  # and the database refuses it too
    assert plans["gamma"].unattended is True and allowed["gamma"] is True
    # what a business is told says nothing about who else is bidding
    for slug in ("alpha", "bravo"):
        said = " ".join(plans[slug].reasons).lower()
        assert not any(
            w in said for w in ("bravo", "alpha", "another business", "other business", "tenant")
        )
    with platform_scope():
        keys = {o["solicitation_key"] for o in await tenants.overlaps(db=db)}
    # the platform sees the solicitation under both numbers the notice carries, and not gamma's own tender
    assert keys == {SOLICITATION.lower(), f"ref-{SOLICITATION.lower()}"}


# ------------------------------------------------------------------------------ stopping work that is running


async def a_queued_bid(db: Database, tenant: Any) -> dict[str, Any]:
    with tenant_scope(tenant.id):
        bid = await make_biddable_bid(db)
        await force_stage(db, bid["id"], "qualified")
        await make_priced(db, bid["id"])
        await make_eligible(db, bid["id"])
        await bids.set_autodrive(bid["id"], True, db=db)
        await driver.continue_driving(bid["id"], requested_by="system:driver", db=db)
    return bid


async def stage_in(db: Database, tenant: Any, bid: dict[str, Any]) -> str:
    with tenant_scope(tenant.id):
        return (await bids.get_stage_state(bid["id"], db=db))["stage"].value


async def job_of(db: Database, tenant: Any, bid: dict[str, Any]) -> dict[str, Any]:
    with tenant_scope(tenant.id):
        return await db.fetch_one("SELECT * FROM jobs WHERE rfp_id = %s", (bid["id"],))


def switch_off_for_a(kind: str, db: Database, a: Any):
    """The three ways work is stopped from outside, done at the moment an agent is mid-way through a run."""

    async def hook() -> None:
        if kind == "tenant_kill_switch":
            with tenant_scope(a.id):
                await controls.update_controls({"kill_switch": True}, updated_by="owner", db=db)
        elif kind == "platform_kill_switch":
            with platform_scope():
                await db.execute("UPDATE platform_controls SET kill_switch = true")
        else:
            with platform_scope():
                await tenants.suspend_tenant(a.id, by="staff", reason="test", db=db)

    return hook


@pytest.mark.parametrize("kind", ["tenant_kill_switch", "platform_kill_switch", "suspend"])
async def test_each_way_of_stopping_a_business_stops_work_already_running(
    llm_env, db: Database, kind: str
):
    a = await new_tenant("alpha", ALPHA.legal)
    b = await new_tenant("bravo", BRAVO.legal)
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid_a = await a_queued_bid(db, a)

    pipe.hooks["DecomposerAgent"] = switch_off_for_a(
        kind, db, a
    )  # flips while the agent is mid-run
    report = await worker.tick()
    assert report is not None and report.outcome == "halted", report
    assert await stage_in(db, a, bid_a) == "qualified"  # nothing moved after the stop
    job = await job_of(db, a, bid_a)
    assert (
        job["status"] == "queued"
        and job["attempts"] == 0
        and job["last_error"].startswith("halted:")
    )
    with tenant_scope(a.id):
        assert await db.fetch_all("SELECT * FROM escalations") == []  # a pause is not a failure
        assert await db.fetch_all("SELECT * FROM approval_queue") == []

    # the same worker, a moment later, for the OTHER business
    bid_b = await a_queued_bid(db, b)
    reports = await drain(worker)
    if kind == "platform_kill_switch":
        assert {r.outcome for r in reports} == {"halted"}  # the platform's switch stops everyone
        assert await stage_in(db, b, bid_b) == "qualified"
    else:
        assert [r.outcome for r in reports][0] == "advanced"  # only A was stopped
        assert await stage_in(db, b, bid_b) == "drafting"
        assert await stage_in(db, a, bid_a) == "qualified"

    # lifting it resumes the work, and nobody paid twice for the finished step
    if kind == "tenant_kill_switch":
        with tenant_scope(a.id):
            await controls.update_controls({"kill_switch": False}, updated_by="owner", db=db)
    elif kind == "platform_kill_switch":
        with platform_scope():
            await db.execute("UPDATE platform_controls SET kill_switch = false")
    else:
        with platform_scope():
            await tenants.resume_tenant(a.id, by="staff", db=db)
    for t in (a, b):
        with tenant_scope(t.id):
            await db.execute("UPDATE jobs SET run_after = now() WHERE status = 'queued'")
    await drain(worker)
    assert await stage_in(db, a, bid_a) == "drafting" and await stage_in(db, b, bid_b) == "drafting"
    # A started and was stopped once; each business then ran the step once. Nothing was run or billed twice.
    assert pipe.runs["DecomposerAgent"] == 3


async def test_a_suspended_business_is_not_offered_to_a_worker_at_all(llm_env, db: Database):
    a = await new_tenant("alpha", ALPHA.legal)
    b = await new_tenant("bravo", BRAVO.legal)
    pipe = ScriptedPipeline()
    worker = pipe.worker(db)
    bid_a = await a_queued_bid(db, a)
    with platform_scope():
        await tenants.suspend_tenant(a.id, by="staff", reason="payment dispute", db=db)
        assert [t for t in await db.fetch_all("SELECT * FROM tenants_with_runnable_jobs()")] == []
    assert await worker.tick() is None  # claimable work exists, and it is not touched
    assert pipe.runs == {}
    bid_b = await a_queued_bid(db, b)
    assert [r.outcome for r in await drain(worker)][0] == "advanced"
    assert (
        await stage_in(db, b, bid_b) == "drafting" and await stage_in(db, a, bid_a) == "qualified"
    )
    with platform_scope():
        await tenants.resume_tenant(a.id, by="staff", db=db)
    assert [r.outcome for r in await drain(worker)][0] == "advanced"
    assert await stage_in(db, a, bid_a) == "drafting"
