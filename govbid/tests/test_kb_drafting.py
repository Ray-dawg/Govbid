"""The knowledge base, evidence-backed drafts, readiness and rate-card pricing. Real PostgreSQL.

The exit test of Phase 6 is ``test_an_unverified_fact_cannot_appear_in_a_draft``: a company fact reaches a
draft only by being rendered from a record a person verified, and everything else that reads like a
claim is a blocking NEEDS INPUT item.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import httpx
import psycopg
import pytest

from govbid.db import Database
from govbid.drafting import readiness
from govbid.drafting.claims import CITE, DraftError, render
from govbid.kb import pricing
from govbid.kb import service as kb
from govbid.models.enums import AgentStatus
from govbid.models.schemas import AgentResult
from govbid.orchestrator.engine import BidOrchestrator, Outcome
from govbid.repo import escalations
from govbid.safety import artifacts, audit
from govbid.tools.catalog import CATALOG
from govbid.tools.framework import ToolInputError
from govbid.tools.registry import AGENT_TOOLS

from .conftest import force_stage, make_bid, make_biddable
from .test_tools import call, scoped

PERSON = "ray@example.test"
ISO = "The company holds ISO 9001:2015 certification issued by QMI-SAI Global."


async def new_fact(
    db: Database, statement: str = ISO, *, verified: bool = False, **kw: Any
) -> dict[str, Any]:
    fact = await kb.create_fact(
        kind=kw.pop("kind", "certification"), key=kw.pop("key", "iso 9001"),
        title=kw.pop("title", "ISO 9001"), statement=statement, created_by=PERSON, db=db, **kw,
    )  # fmt: skip
    if verified:
        fact = await kb.verify(
            "fact", fact["id"], actor=PERSON, source="Certificate 4411, QMI-SAI Global", db=db
        )
    return fact


async def save(
    db: Database, rfp_id: Any, content: str, *, number: str = "1", status: str = "draft"
):
    with scoped("writer", rfp_id):
        return await call(
            "save_proposal_sections",
            sections=[
                {
                    "section_number": number,
                    "title": "Approach",
                    "content": content,
                    "status": status,
                }
            ],
        )


async def section(db: Database, rfp_id: Any, number: str = "1") -> dict[str, Any] | None:
    return await db.fetch_one(
        "SELECT * FROM proposal_sections WHERE rfp_id = %s AND section_number = %s",
        (rfp_id, number),
    )


# ================================================================================ the knowledge base


async def test_a_new_record_is_unverified_and_unusable_until_a_person_verifies_it_with_a_source(
    db: Database,
):
    f = await new_fact(db)
    assert f["verified"] is False and f["verified_by"] is None
    assert await db.fetch_val("SELECT count(*) FROM kb_usable_facts") == 0
    with pytest.raises(ValueError, match="needs a source"):
        await kb.verify("fact", f["id"], actor=PERSON, source="   ", db=db)
    with pytest.raises(ValueError, match="in the past"):
        await kb.verify(
            "fact",
            f["id"],
            actor=PERSON,
            source="x",
            expires_at=date.today() - timedelta(days=1),
            db=db,
        )

    v = await kb.verify(
        "fact",
        f["id"],
        actor=PERSON,
        source="Certificate 4411",
        expires_at=date.today() + timedelta(days=30),
        db=db,
    )
    assert (
        v["verified"]
        and v["verified_by"] == PERSON
        and v["verified_at"]
        and v["source"] == "Certificate 4411"
    )
    assert [r["id"] for r in await db.fetch_all("SELECT id FROM kb_usable_facts")] == [f["id"]]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE kb_facts SET verified = true WHERE id = %s",  # no who, when or source
        "UPDATE kb_facts SET verified = true, verified_by = 'x', verified_at = now() WHERE id = %s",  # no source
        "UPDATE kb_facts SET verified = true, verified_by = 'x', verified_at = now(), source = '  ' WHERE id = %s",
    ],
)
async def test_the_database_refuses_a_verified_fact_without_who_when_and_where(
    db: Database, sql: str
):
    f = await new_fact(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(sql, (f["id"],))


async def test_editing_what_a_verified_fact_says_unverifies_it_in_the_database(db: Database):
    f = await new_fact(db, verified=True)
    # a raw UPDATE, bypassing the service: the trigger still un-verifies it
    await db.execute(
        "UPDATE kb_facts SET statement = 'The company holds ISO 9001:2008.' WHERE id = %s",
        (f["id"],),
    )
    after = await db.fetch_one("SELECT * FROM kb_facts WHERE id = %s", (f["id"],))
    assert (
        after["verified"] is False and after["verified_by"] is None and after["verified_at"] is None
    )
    assert after["version"] == f["version"] + 1
    assert await db.fetch_val("SELECT count(*) FROM kb_usable_facts") == 0


async def test_the_service_records_every_change_and_edits_are_visible_in_the_history(db: Database):
    f = await new_fact(db, verified=True)
    await kb.edit("fact", f["id"], actor=PERSON, changes={"title": "ISO 9001:2015"}, db=db)
    await kb.verify("fact", f["id"], actor=PERSON, source="Certificate 4411 (renewed)", db=db)
    await kb.set_active("fact", f["id"], False, actor=PERSON, db=db)
    await kb.set_active("fact", f["id"], True, actor=PERSON, db=db)
    events = [e["event"] for e in await kb.history("fact", f["id"], db=db)]
    assert events == [
        "created",
        "verified",
        "edited",
        "unverified",
        "verified",
        "deactivated",
        "reactivated",
    ]
    # a restored record is NOT verified again: a person must say so
    assert (await kb.get_record("fact", f["id"], db=db))["verified"] is False
    assert any(
        e["event_type"] == "knowledge"
        for e in await audit.list_events(event_type="knowledge", db=db)
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute("UPDATE kb_events SET actor = 'someone else'")


async def test_an_expired_or_retired_record_is_not_usable_and_a_retired_one_cannot_be_verified(
    db: Database,
    owner_db: Database,
):
    f = await new_fact(db, verified=True, expires_at=date.today() + timedelta(days=5))
    assert await db.fetch_val("SELECT count(*) FROM kb_usable_facts") == 1
    async with (
        owner_db.transaction() as conn
    ):  # simulate the calendar: only the date moves, not a person's edit
        await conn.execute("ALTER TABLE kb_facts DISABLE TRIGGER trg_kb_facts_unverify")
        await conn.execute(
            "UPDATE kb_facts SET expires_at = current_date - 1 WHERE id = %s", (f["id"],)
        )
        await conn.execute("ALTER TABLE kb_facts ENABLE TRIGGER trg_kb_facts_unverify")
    assert await db.fetch_val("SELECT count(*) FROM kb_usable_facts") == 0
    g = await new_fact(db, "Another claim about the company.", key="other", title="Other")
    await kb.set_active("fact", g["id"], False, actor=PERSON, db=db)
    with pytest.raises(Conflict):
        await kb.verify("fact", g["id"], actor=PERSON, source="x", db=db)


from govbid.repo.errors import Conflict  # noqa: E402

# ================================================================================ THE EXIT TEST


async def test_an_unverified_fact_cannot_appear_in_a_draft(db: Database):
    bid = await make_bid(db)
    unverified = await new_fact(
        db,
        "The company has delivered 40 federal projects since 2009.",
        key="projects",
        kind="past_performance",
        title="Federal projects",
    )
    verified = await new_fact(db, ISO, verified=True)

    # 1. citing a fact nobody verified is refused, and NOTHING is stored
    with pytest.raises(ToolInputError, match="not verified, sourced and unexpired"):
        await save(db, bid["id"], f"We offer a proven record. [[fact:{unverified['id']}]]")
    assert await section(db, bid["id"]) is None

    # 2. citing a verified fact writes the fact's OWN words, exactly, and records what it said
    await save(
        db,
        bid["id"],
        f"Quality management. [[fact:{verified['id']}]] This supports requirement [Ref: M1].",
    )
    row = await section(db, bid["id"])
    assert ISO in row["content"] and "[[fact" not in row["content"]
    assert row["fact_ids"] == [verified["id"]] and row["issues"] == [] and row["blocking"] is False
    assert row["fact_snapshots"][str(verified["id"])] == kb.claim_hash(ISO)

    # 3. the same claim written as prose, or paraphrased, is not a verified fact: it blocks the draft
    for prose in (
        "The company holds ISO 9001:2015 certification.",
        "We are an ISO 9001 certified organisation.",
        "We have delivered forty federal projects.",
        "The company has delivered 40 federal projects since 2009.",
        "Our team of 12 engineers has extensive experience.",
    ):
        await save(db, bid["id"], prose, number="2")
        stored = await section(db, bid["id"], "2")
        assert stored["blocking"] is True and stored["status"] == "draft", prose
        assert stored["issues"] and stored["issues"][0]["code"] == "unsupported_claim", prose

    # 4. withdrawing the verification (here by editing the fact) takes it out of every later draft
    await kb.edit(
        "fact",
        verified["id"],
        actor=PERSON,
        changes={"statement": "The company holds ISO 9001:2008."},
        db=db,
    )
    with pytest.raises(ToolInputError):
        await save(db, bid["id"], f"Quality. [[fact:{verified['id']}]]", number="3")
    assert await section(db, bid["id"], "3") is None
    # ...and a section that cited it earlier is no longer ready
    ready = await readiness.check(db, bid["id"])
    assert any(i["code"] == "fact_no_longer_usable" and i["section"] == "1" for i in ready.issues)

    # 5. the whole of what was ever stored contains no unverified statement
    unusable = ["The company has delivered 40 federal projects since 2009.", "ISO 9001:2008"]
    for r in await db.fetch_all(
        "SELECT content FROM proposal_sections WHERE rfp_id = %s AND blocking = false", (bid["id"],)
    ):
        assert not any(u in r["content"] for u in unusable)


# ================================================================================ citations and prose


async def test_a_citation_must_be_a_usable_fact_and_is_replaced_by_its_exact_words(db: Database):
    good = await new_fact(db, verified=True)
    retired = await new_fact(db, "Retired claim.", key="retired", title="Retired", verified=True)
    await kb.set_active("fact", retired["id"], False, actor=PERSON, db=db)
    for bad in (
        f"[[fact:{uuid.uuid4()}]]",
        f"[[fact:{retired['id']}]]",
        "[[fact:not-a-uuid-at-all-not-a-uuid-at-all-xx]]",
    ):
        with pytest.raises(DraftError):
            await render(db, f"Text. {bad}")
    r = await render(
        db,
        f"Intro line.\n- {'[[fact:' + str(good['id']) + ']]'}\n- [[fact:{good['id']}]]".replace(
            "{good['id']}", str(good["id"])
        ),
    )
    assert r.text.count(ISO) == 2 and CITE.search(r.text) is None
    assert r.fact_ids == [str(good["id"])] and r.snapshots == {str(good["id"]): kb.claim_hash(ISO)}


@pytest.mark.parametrize(
    "text",
    [
        "We will provide the services described in the statement of requirement.",  # a commitment
        "# 3.1 Technical approach",  # a heading
        "The approach addresses requirement [Ref: M3] and [Ref: R7].",
        "Delivery will be completed on or before January 29, 2027.",  # a date the tender states
        "The proposal follows the evaluation criteria in the request.",
    ],
)
async def test_ordinary_prose_that_claims_nothing_about_the_company_passes(db: Database, text: str):
    r = await render(db, text, tender_text="Closing January 29, 2027. Respond to Part 3, Annex B.")
    assert r.issues == [], text


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("Our firm is certified to ISO 14001.", "credential"),
        ("We hold a top secret facility security clearance.", "credential"),
        ("We have delivered similar systems for three departments.", "experience"),
        ("The team has over 15 years of experience.", "experience"),
        ("We have worked with federal clients since 2011.", "experience"),
        ("Our team consists of senior analysts.", "experience"),
        ("The work will be completed within 45 days of award.", "number"),
        ("This is a track record of successful delivery.", "experience"),
    ],
)
async def test_a_sentence_that_claims_something_uncited_is_flagged_blocking(
    db: Database, text: str, why: str
):
    r = await render(db, text, tender_text="Closing January 29, 2027.")
    assert r.blocking and r.issues[0]["code"] == "unsupported_claim", text
    assert r.issues[0]["sentence"].startswith(text[:20])


async def test_a_number_the_tender_itself_states_may_be_restated_and_a_needs_input_gap_is_explicit(
    db: Database,
):
    ok = await render(
        db,
        "The solution supports up to 500 concurrent users.",
        tender_text="Must support 500 concurrent users.",
    )
    assert ok.issues == []
    gap = await render(
        db, "Our key personnel are [NEEDS INPUT: names and clearances of the project lead]."
    )
    assert [i["code"] for i in gap.issues] == ["needs_input"] and "project lead" in gap.issues[0][
        "detail"
    ]
    assert gap.blocking


async def test_a_section_with_open_issues_is_a_draft_whatever_was_asked_and_the_database_agrees(
    db: Database,
):
    bid = await make_bid(db)
    out = await save(db, bid["id"], "We hold ISO 9001 certification.", status="review")
    row = await section(db, bid["id"])
    assert row["status"] == "draft" and row["blocking"] is True
    assert out["open_issues"][0]["section"] == "1"
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "UPDATE proposal_sections SET status = 'review' WHERE id = %s", (row["id"],)
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "UPDATE proposal_sections SET blocking = false WHERE id = %s", (row["id"],)
        )


# ================================================================================ agent tools


async def test_the_agents_see_only_usable_facts_and_rates_and_cannot_write_either(
    db: Database, owner_db: Database
):
    v = await new_fact(db, verified=True)
    await new_fact(db, "Unverified claim.", key="u", title="U")
    stale = await new_fact(db, "Expired claim.", key="e", title="E", verified=True)
    async with owner_db.transaction() as conn:
        await conn.execute("ALTER TABLE kb_facts DISABLE TRIGGER trg_kb_facts_unverify")
        await conn.execute(
            "UPDATE kb_facts SET expires_at = current_date - 1 WHERE id = %s", (stale["id"],)
        )
        await conn.execute("ALTER TABLE kb_facts ENABLE TRIGGER trg_kb_facts_unverify")
    rate_ok = await kb.create_rate(
        role="Senior analyst", unit="day", rate=1200.5, created_by=PERSON, db=db
    )
    await kb.verify("rate", rate_ok["id"], actor=PERSON, source="2026 rate sheet", db=db)
    await kb.create_rate(role="Unverified role", unit="day", rate=99, created_by=PERSON, db=db)

    with scoped("writer"):
        facts = await call("list_company_facts")
    assert [f["id"] for f in facts["facts"]] == [str(v["id"])] and facts["facts"][0][
        "statement"
    ] == ISO
    with scoped("pricing"):
        card = await call("list_rate_card")
    assert [r["role"] for r in card["rate_card"]] == ["Senior analyst"]

    assert (
        "list_company_facts" in AGENT_TOOLS["writer"]
        and "get_company_profile" not in AGENT_TOOLS["writer"]
    )
    assert AGENT_TOOLS["pricing"] == (
        "get_rfp",
        "list_requirements",
        "list_rate_card",
        "propose_price_lines",
    )
    for name in CATALOG:  # no agent tool can write the knowledge base, the rate card or a rate
        assert not name.startswith(("save_kb", "verify", "set_rate", "update_rate", "create_fact"))
    with pytest.raises(ToolInputError):  # the price line has no field for a rate
        with scoped("pricing", (await make_bid(db))["id"]):
            await call(
                "propose_price_lines",
                lines=[
                    {
                        "rate_card_id": str(rate_ok["id"]),
                        "quantity": 3,
                        "description": "x",
                        "rate": 1,
                    }
                ],
            )


# ================================================================================ prices


async def verified_rate(
    db: Database, role: str = "Senior analyst", unit: str = "day", rate: float = 1200.55
):
    r = await kb.create_rate(role=role, unit=unit, rate=rate, created_by=PERSON, db=db)
    return await kb.verify("rate", r["id"], actor=PERSON, source="2026 rate sheet", db=db)


async def test_with_no_rate_card_there_is_no_price_and_a_person_is_asked(db: Database):
    bid = await make_bid(db)
    row = await pricing.propose(
        bid["id"],
        [{"rate_card_id": str(uuid.uuid4()), "quantity": 5, "description": "Analyst"}],
        created_by="system:pricing",
        db=db,
    )
    assert row["status"] == "needs_input" and row["total"] is None
    assert {i["code"] for i in row["issues"]} >= {"no_rate_card", "rate_not_usable"}
    items = await db.fetch_all(
        "SELECT kind, raised_by FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL",
        (bid["id"],),
    )
    assert [(i["kind"], i["raised_by"]) for i in items] == [("pricing_input", "system:pricing")]


async def test_a_price_is_the_verified_rate_times_the_quantity_to_the_cent_and_nothing_else(
    db: Database,
):
    bid = await make_bid(db)
    analyst = await verified_rate(db, rate=1200.55)
    pm = await verified_rate(db, "Project manager", "hour", 150.0)
    row = await pricing.propose(
        bid["id"],
        [
            {"rate_card_id": str(analyst["id"]), "quantity": 7.5, "description": "Analyst effort"},
            {"rate_card_id": str(pm["id"]), "quantity": 40, "description": "Project management"},
        ],
        created_by="system:pricing", db=db,
    )  # fmt: skip
    assert row["status"] == "ready" and row["issues"] == []
    assert [line["extended"] for line in row["lines"]] == [
        "9004.13",
        "6000.00",
    ]  # 1200.55 x 7.5 = 9004.125, rounded half up
    assert str(row["total"]) == "15004.13" and row["currency"] == "CAD"
    assert (
        row["lines"][0]["rate"] == "1200.55"
    )  # copied from the card, never supplied by the caller
    assert (await pricing.current(bid["id"], db=db))["id"] == row["id"]
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL",
            (bid["id"],),
        )
        == 0
    )


async def test_every_way_a_line_cannot_be_priced_leaves_no_price(db: Database):
    bid = await make_bid(db)
    ok = await verified_rate(db)
    unverified = await kb.create_rate(
        role="Draft rate", unit="day", rate=500, created_by=PERSON, db=db
    )
    retired = await verified_rate(db, "Retired", "day", 300)
    await kb.set_active("rate", retired["id"], False, actor=PERSON, db=db)
    cases = {
        "an unverified rate": [
            {"rate_card_id": str(unverified["id"]), "quantity": 1, "description": "a"}
        ],
        "a retired rate": [{"rate_card_id": str(retired["id"]), "quantity": 1, "description": "a"}],
        "a bad id": [{"rate_card_id": "x" * 36, "quantity": 1, "description": "a"}],
        "no quantity": [{"rate_card_id": str(ok["id"]), "quantity": "lots", "description": "a"}],
        "zero": [{"rate_card_id": str(ok["id"]), "quantity": 0, "description": "a"}],
        "too many": [{"rate_card_id": str(ok["id"]), "quantity": 10**9, "description": "a"}],
        "one good, one bad": [
            {"rate_card_id": str(ok["id"]), "quantity": 2, "description": "good"},
            {"rate_card_id": str(unverified["id"]), "quantity": 1, "description": "bad"},
        ],
    }
    for name, lines in cases.items():
        row = await pricing.propose(bid["id"], lines, created_by="system:pricing", db=db)
        assert row["status"] == "needs_input" and row["total"] is None and row["issues"], name


async def test_editing_a_rate_unverifies_it_so_the_next_price_cannot_use_it(db: Database):
    bid = await make_bid(db)
    rate = await verified_rate(db)
    line = [{"rate_card_id": str(rate["id"]), "quantity": 2, "description": "Analyst"}]
    assert (await pricing.propose(bid["id"], line, created_by="x", db=db))["status"] == "ready"
    await kb.edit("rate", rate["id"], actor=PERSON, changes={"rate": 2000}, db=db)
    again = await pricing.propose(bid["id"], line, created_by="x", db=db)
    assert again["status"] == "needs_input" and again["issues"][0]["code"] in (
        "no_rate_card",
        "rate_not_usable",
    )
    await kb.verify("rate", rate["id"], actor=PERSON, source="Revised 2026 sheet", db=db)
    assert float((await pricing.propose(bid["id"], line, created_by="x", db=db))["total"]) == 4000.0


@pytest.mark.parametrize(
    "values",
    [("ready", "[]", None), ("ready", '[{"x": 1}]', "0"), ("needs_input", "[]", "10.00")],
)
async def test_the_database_refuses_a_price_that_contradicts_its_status(db: Database, values):
    bid = await make_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO price_proposals (rfp_id, status, lines, total, created_by) VALUES (%s, %s, %s::jsonb, %s, 't')",
            (bid["id"], values[0], values[1], values[2]),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO rate_card (role, unit, rate, created_by) VALUES ('x', 'day', 0, 't')"
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO rate_card (role, unit, rate, currency, created_by) VALUES ('x', 'day', 5, 'USD', 't')"
        )


# ================================================================================ readiness and the engine


async def make_ready(db: Database, bid: dict[str, Any]) -> dict[str, Any]:
    """A bid with one clean cited section and a price from a verified rate."""
    fact = await new_fact(db, verified=True)
    await save(db, bid["id"], f"Quality management. [[fact:{fact['id']}]]")
    rate = await verified_rate(db)
    await pricing.propose(
        bid["id"],
        [{"rate_card_id": str(rate["id"]), "quantity": 3, "description": "Analyst"}],
        created_by="system:pricing",
        db=db,
    )
    return {"fact": fact, "rate": rate}


async def test_a_draft_is_ready_only_when_nothing_is_missing(db: Database):
    bid = await make_bid(db)
    assert {i["code"] for i in (await readiness.check(db, bid["id"])).issues} == {
        "no_draft",
        "no_price",
    }
    built = await make_ready(db, bid)
    assert (await readiness.check(db, bid["id"])).ready

    await save(db, bid["id"], "Our key staff are [NEEDS INPUT: names of the leads].", number="2")
    r = await readiness.check(db, bid["id"])
    assert (
        not r.ready
        and [i["code"] for i in r.issues] == ["needs_input"]
        and r.issues[0]["section"] == "2"
    )
    await db.execute(
        "DELETE FROM proposal_sections WHERE rfp_id = %s AND section_number = '2'", (bid["id"],)
    )

    await kb.edit(
        "fact", built["fact"]["id"], actor=PERSON, changes={"title": "ISO 9001 (renamed)"}, db=db
    )
    assert [i["code"] for i in (await readiness.check(db, bid["id"])).issues] == [
        "fact_no_longer_usable"
    ]
    await kb.verify("fact", built["fact"]["id"], actor=PERSON, source="Re-checked", db=db)
    assert (
        await readiness.check(db, bid["id"])
    ).ready  # same words, re-verified: still what the section said

    await kb.edit(
        "fact",
        built["fact"]["id"],
        actor=PERSON,
        changes={"statement": ISO.replace("2015", "2008")},
        db=db,
    )
    await kb.verify("fact", built["fact"]["id"], actor=PERSON, source="Re-checked again", db=db)
    assert [i["code"] for i in (await readiness.check(db, bid["id"])).issues] == ["fact_changed"]


async def test_the_tenders_page_limit_is_enforced_against_the_draft(db: Database):
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await db.execute(
        "UPDATE rfps SET description = 'The technical proposal shall not exceed 1 pages.' WHERE id = %s",
        (bid["id"],),
    )
    await make_ready(db, bid)
    with scoped("writer", bid["id"]):
        await call(
            "save_proposal_sections",
            sections=[
                {
                    "section_number": "2",
                    "title": "Long",
                    "content": "Delivery is described in detail here. " * 120,
                }
            ],
        )
    r = await readiness.check(db, bid["id"])
    assert [i["code"] for i in r.issues] == ["over_page_limit"] and "1-page limit" in r.issues[0][
        "detail"
    ]


async def test_the_queue_item_for_an_unfinished_draft_is_one_and_closes_itself(db: Database):
    bid = await make_bid(db)
    await readiness.check_and_queue(db, bid["id"])
    await readiness.check_and_queue(db, bid["id"])
    rows = await db.fetch_all(
        "SELECT kind, reason FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL",
        (bid["id"],),
    )
    assert [r["kind"] for r in rows] == [
        escalations.DRAFT_NEEDS_INPUT
    ] and "no drafted section" in rows[0]["reason"]
    await make_ready(db, bid)
    assert (await readiness.check_and_queue(db, bid["id"])).ready
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL",
            (bid["id"],),
        )
        == 0
    )


class _Agent:
    calls: list[str] = []

    async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
        _Agent.calls.append(rfp_id)
        return AgentResult(
            agent_name="compliance", rfp_id=rfp_id, status=AgentStatus.SUCCESS, summary="checked"
        )


async def test_the_engine_does_not_ask_for_a_review_of_a_draft_that_is_not_ready(db: Database):
    _Agent.calls = []
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await force_stage(db, bid["id"], "drafting")
    o = BidOrchestrator()
    o._agent_cache["ComplianceAgent"] = lambda: _Agent()

    blocked = await o.run_stage(str(bid["id"]))
    assert blocked.outcome is Outcome.BLOCKED and "draft not ready" in blocked.reason
    assert _Agent.calls == [] and await db.fetch_val("SELECT count(*) FROM approval_queue") == 0
    assert escalations.DRAFT_NEEDS_INPUT in [
        r["kind"]
        for r in await db.fetch_all(
            "SELECT kind FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL", (bid["id"],)
        )
    ]

    await make_ready(db, bid)
    ok = await o.run_stage(str(bid["id"]))
    assert ok.outcome is Outcome.AWAITING_APPROVAL and _Agent.calls == [str(bid["id"])]


async def test_a_fact_withdrawn_after_drafting_stops_the_final_review_too(db: Database):
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    built = await make_ready(db, bid)
    await force_stage(db, bid["id"], "review")
    await kb.unverify(
        "fact", built["fact"]["id"], actor=PERSON, reason="The certificate lapsed", db=db
    )
    result = await BidOrchestrator().run_stage(str(bid["id"]))
    assert result.outcome is Outcome.BLOCKED and "no longer verified" in result.reason
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 0


async def test_an_approval_covers_the_draft_and_the_price_it_was_given_and_goes_stale_when_either_changes(
    db: Database,
):
    bid = await make_bid(db)
    built = await make_ready(db, bid)
    first = await artifacts.live_snapshot(bid["id"], "review", db=db)
    again = await artifacts.live_snapshot(bid["id"], "review", db=db)
    assert artifacts.canonical(first) == artifacts.canonical(again)
    await pricing.propose(
        bid["id"],
        [{"rate_card_id": str(built["rate"]["id"]), "quantity": 4, "description": "Analyst"}],
        created_by="x",
        db=db,
    )
    assert artifacts.canonical(
        await artifacts.live_snapshot(bid["id"], "review", db=db)
    ) != artifacts.canonical(first)
    assert "fact_snapshots" in first["sections"][0] and first["price_proposal"]["status"] == "ready"


# ================================================================================ the API


async def test_the_knowledge_base_api_is_closed_to_anonymous_callers_and_validates(
    client: httpx.AsyncClient, anon_client: httpx.AsyncClient
):
    for method, path in [("get", "/api/kb/facts"), ("post", "/api/kb/facts"), ("get", "/api/kb/rates"), ("post", "/api/kb/rates"),
                         ("post", f"/api/kb/facts/{uuid.uuid4()}/verify"), ("get", f"/api/bids/{uuid.uuid4()}/readiness")]:  # fmt: skip
        assert (await getattr(anon_client, method)(path)).status_code == 401, path
    body = {"kind": "certification", "title": "ISO 9001", "statement": ISO}
    assert (await client.post("/api/kb/facts", json={**body, "surprise": 1})).status_code == 422
    assert (await client.post("/api/kb/facts", json={**body, "kind": "rumour"})).status_code == 422
    assert (
        await client.post("/api/kb/rates", json={"role": "x", "unit": "day", "rate": 0})
    ).status_code == 422
    assert (await client.get("/api/kb/facts/not-an-id")).status_code == 404
    assert (
        await client.post(f"/api/kb/facts/{uuid.uuid4()}/verify", json={"source": "a source"})
    ).status_code == 404


async def test_a_person_creates_verifies_edits_and_retires_a_fact_over_the_api(
    client: httpx.AsyncClient, db: Database
):
    created = await client.post(
        "/api/kb/facts",
        json={"kind": "certification", "key": "ISO 9001", "title": "ISO 9001", "statement": ISO},
    )
    assert (
        created.status_code == 201
        and created.json()["verified"] is False
        and created.json()["key"] == "iso 9001"
    )
    fid = created.json()["id"]
    assert (await client.get("/api/kb/facts", params={"usable": True})).json()["count"] == 0
    assert (
        await client.post(f"/api/kb/facts/{fid}/verify", json={"source": "no"})
    ).status_code == 422  # too short a source
    ok = await client.post(
        f"/api/kb/facts/{fid}/verify", json={"source": "Certificate 4411, sighted by R. G."}
    )
    assert (
        ok.status_code == 200
        and ok.json()["verified"]
        and ok.json()["verified_by"] == "operator@example.test"
    )
    assert (await client.get("/api/kb/facts", params={"usable": True})).json()["count"] == 1

    edited = await client.put(f"/api/kb/facts/{fid}", json={"statement": ISO + " Renewed 2026."})
    assert edited.json()["verified"] is False  # the person who edits has not re-checked it
    assert (await client.put(f"/api/kb/facts/{fid}", json={})).status_code == 422
    shown = (await client.get(f"/api/kb/facts/{fid}")).json()
    assert [h["event"] for h in shown["history"]] == ["created", "verified", "edited", "unverified"]
    assert (await client.post(f"/api/kb/facts/{fid}/retire")).json()["active"] is False
    assert (await client.get("/api/kb/facts")).json()["count"] == 0


async def test_the_rate_card_api_and_a_persons_price(client: httpx.AsyncClient, db: Database):
    bid = await make_bid(db)
    rate = (
        await client.post("/api/kb/rates", json={"role": "Analyst", "unit": "day", "rate": 1000})
    ).json()
    assert rate["verified"] is False
    refused = await client.post(
        f"/api/bids/{bid['id']}/price",
        json={"lines": [{"rate_card_id": rate["id"], "quantity": 2, "description": "Analyst"}]},
    )
    assert (
        refused.status_code == 201 and refused.json()["status"] == "needs_input"
    )  # recorded, with the reason
    assert (
        await client.post(f"/api/kb/rates/{rate['id']}/verify", json={"source": "2026 rate sheet"})
    ).status_code == 200
    priced = (
        await client.post(
            f"/api/bids/{bid['id']}/price",
            json={"lines": [{"rate_card_id": rate["id"], "quantity": 2, "description": "Analyst"}]},
        )
    ).json()
    assert priced["status"] == "ready" and float(priced["total"]) == 2000.0
    assert (await client.get(f"/api/bids/{bid['id']}/price")).json()["price"]["status"] == "ready"
    no_rate_field = await client.post(
        f"/api/bids/{bid['id']}/price",
        json={
            "lines": [{"rate_card_id": rate["id"], "quantity": 2, "description": "x", "rate": 1}]
        },
    )
    assert no_rate_field.status_code == 422  # a person cannot type a rate either


async def test_a_person_edits_a_section_under_the_same_rules(
    client: httpx.AsyncClient, db: Database
):
    bid = await make_bid(db)
    fact = await new_fact(db, verified=True)
    unverified = await new_fact(db, "A claim nobody checked.", key="c", title="C")
    base = f"/api/bids/{bid['id']}/sections/4.1"
    assert (
        await client.put(
            base, json={"content": f"See [[fact:{unverified['id']}]]", "expected_version": 0}
        )
    ).status_code == 422
    assert (
        await client.put(
            base,
            json={
                "content": "We hold ISO 9001 certification.",
                "status": "final",
                "expected_version": 0,
            },
        )
    ).status_code == 422
    ok = await client.put(
        base,
        json={
            "title": "Quality",
            "content": f"Quality: [[fact:{fact['id']}]]",
            "status": "review",
            "expected_version": 0,
        },
    )
    assert ok.status_code == 200 and ok.json()["issues"] == [] and ok.json()["status"] == "review"
    listed = (await client.get(f"/api/bids/{bid['id']}/sections")).json()["sections"]
    assert (
        len(listed) == 1
        and ISO in listed[0]["content"]
        and listed[0]["agent_id"] == "operator@example.test"
    )
    gap = await client.put(
        base, json={"content": "Staff: [NEEDS INPUT: names].", "expected_version": 1}
    )
    assert (
        gap.status_code == 200
        and gap.json()["status"] == "draft"
        and gap.json()["issues"][0]["code"] == "needs_input"
    )
    r = (await client.get(f"/api/bids/{bid['id']}/readiness")).json()
    assert r["ready"] is False and {i["code"] for i in r["issues"]} >= {"needs_input", "no_price"}


# ================================================================================ real tender text


async def test_a_draft_for_a_real_tender_restates_its_requirements_but_cannot_claim_for_the_company(
    db: Database,
):
    """Real NRC notice and a real Word document with numbered criteria M1 to M10."""
    from govbid.bidding.requirements import extract_requirements

    from .test_prepare import DOCX, NPP, host_with, ingest, nrc_direct, prepare

    rfp = (await ingest(db, [nrc_direct(NPP["url"], DOCX["url"])]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP, DOCX))
    await extract_requirements(db, rfp["id"], use_model=False)
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM requirements WHERE rfp_id = %s AND criterion_id = 'M3'",
            (rfp["id"],),
        )
        == 1
    )

    ok = await save(
        db, rfp["id"],
        "Requirement [Ref: M3] asks for brand new vehicles. We will supply only the latest model, as the "
        "solicitation requires.\nAll deliverables will be received on or before March 31, 2027.",
    )  # fmt: skip
    assert ok["open_issues"] == []
    bad = await save(
        db, rfp["id"], "We have supplied vehicles to embassies for 12 years.", number="2"
    )
    assert bad["open_issues"][0]["code"] == "unsupported_claim"
    assert (await section(db, rfp["id"], "2"))["blocking"] is True


# ================================================================================ review hardening


async def test_a_citation_does_not_launder_the_words_around_it(db: Database):
    fact = await new_fact(db, verified=True)
    cite = f"[[fact:{fact['id']}]]"
    for smuggled in (
        f"We have delivered 40 federal projects, {cite}",
        f"The company has over 20 years of experience and {cite}",
        f"We hold a top secret clearance, as shown here: {cite}",
    ):
        r = await render(db, smuggled)
        assert r.blocking and r.issues[0]["code"] == "unsupported_claim", smuggled
    # a plain lead-in that only points at the cited fact is fine, and so is a credential the fact itself names
    for fine in (
        f"Our certification: {cite}",
        f"ISO 9001 certification: {cite}",
        f"Quality. {cite}",
    ):
        assert (await render(db, fine)).issues == [], fine
    # numbers the cited fact states are supported by it
    assert (await render(db, f"Since 2015, see: {cite}")).issues == []


async def test_what_the_cited_facts_and_priced_rates_are_today_is_part_of_what_a_person_approves(
    db: Database,
    owner_db: Database,
):
    bid = await make_bid(db)
    built = await make_ready(db, bid)
    before = artifacts.canonical(await artifacts.live_snapshot(bid["id"], "review", db=db))

    await kb.unverify("fact", built["fact"]["id"], actor=PERSON, reason="lapsed", db=db)
    after_fact = artifacts.canonical(await artifacts.live_snapshot(bid["id"], "review", db=db))
    assert after_fact != before
    await kb.verify("fact", built["fact"]["id"], actor=PERSON, source="Renewed certificate", db=db)
    assert artifacts.canonical(await artifacts.live_snapshot(bid["id"], "review", db=db)) == before

    # an expiry arriving by the calendar (the trigger is off only to simulate time passing)
    async with owner_db.transaction() as conn:
        await conn.execute("ALTER TABLE rate_card DISABLE TRIGGER trg_rate_card_unverify")
        await conn.execute(
            "UPDATE rate_card SET expires_at = current_date - 1 WHERE id = %s",
            (built["rate"]["id"],),
        )
        await conn.execute("ALTER TABLE rate_card ENABLE TRIGGER trg_rate_card_unverify")
    assert artifacts.canonical(await artifacts.live_snapshot(bid["id"], "review", db=db)) != before


async def test_a_price_is_ready_only_while_its_rates_are_usable_unchanged_and_the_tender_is_the_same(
    db: Database,
):
    bid = await make_bid(db)
    built = await make_ready(db, bid)
    assert (await readiness.check(db, bid["id"])).ready

    await kb.unverify("rate", built["rate"]["id"], actor=PERSON, reason="under review", db=db)
    assert [i["code"] for i in (await readiness.check(db, bid["id"])).issues] == [
        "rate_no_longer_usable"
    ]

    # edited and verified again at a different rate: usable, but not the rate the price was built from
    await kb.edit("rate", built["rate"]["id"], actor=PERSON, changes={"rate": 1500}, db=db)
    await kb.verify("rate", built["rate"]["id"], actor=PERSON, source="Revised sheet", db=db)
    assert [i["code"] for i in (await readiness.check(db, bid["id"])).issues] == ["rate_changed"]

    await pricing.propose(
        bid["id"],
        [{"rate_card_id": str(built["rate"]["id"]), "quantity": 3, "description": "Analyst"}],
        created_by="x",
        db=db,
    )
    assert (await readiness.check(db, bid["id"])).ready
    await db.execute("UPDATE rfps SET content_hash = 'amended-version' WHERE id = %s", (bid["id"],))
    assert [i["code"] for i in (await readiness.check(db, bid["id"])).issues] == ["price_stale"]
