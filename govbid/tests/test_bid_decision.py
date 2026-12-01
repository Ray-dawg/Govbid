"""The bid / no-bid decision and requirement extraction, on a real PostgreSQL.

Real notices and real documents; only the model is scripted. What must hold: a hard stop is recorded
with its quotation and keeps every model out of the loop, the human queue says why, the decision flips
by itself when time or the controls change, and every stored requirement can be traced to words in a
document.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest

from govbid.bidding import NEEDS_INPUT, NO_BID, PROCEED
from govbid.bidding import extractor as X
from govbid.bidding.requirements import extract_requirements
from govbid.bidding.service import evaluate_bid
from govbid.classification import rules as R
from govbid.config import get_settings
from govbid.db import Database
from govbid.documents.service import add_upload
from govbid.models.enums import AgentStatus, PipelineStage
from govbid.models.schemas import AgentResult
from govbid.orchestrator.engine import BidOrchestrator, Outcome
from govbid.repo import approvals, bids, escalations
from govbid.safety import audit, controls

from .conftest import (
    FakeAnthropic,
    make_bid,
    make_biddable,
    make_eligible,
    shared_execute,
    tool_use_message,
)
from .test_prepare import (
    DOCX,
    NPP,
    RFP,
    current,
    doc_bytes,
    host_with,
    ingest,
    nrc_direct,
    prepare,
)

FRESH = "2035-06-30T14:00:00"


async def prepared_nrc(db: Database, **changes: str) -> dict[str, Any]:
    rfp = (await ingest(db, [nrc_direct(NPP["url"], DOCX["url"], **changes)]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP, DOCX))
    return rfp


async def open_items(db: Database, rfp_id: Any) -> list[str]:
    rows = await db.fetch_all(
        "SELECT kind FROM escalations WHERE rfp_id = %s AND resolved_at IS NULL ORDER BY kind",
        (rfp_id,),
    )
    return [r["kind"] for r in rows]


# ================================================================================ persistence


async def test_a_clean_direct_tender_proceeds_and_is_recorded_once(db: Database):
    rfp = await prepared_nrc(db)
    first = await evaluate_bid(db, rfp["id"])
    assert first.verdict.verdict == PROCEED and first.decision["stops"] == []
    assert first.decision["controls"]["min_hours_to_close"] == 72
    assert first.decision["controls"]["company_facts_verified"] is False
    again = await evaluate_bid(db, rfp["id"])
    assert again.decision["id"] == first.decision["id"] and not again.created
    assert (
        await db.fetch_val("SELECT count(*) FROM bid_decisions WHERE rfp_id = %s", (rfp["id"],))
        == 1
    )
    assert await open_items(db, rfp["id"]) == []


async def test_a_clearance_is_a_recorded_stop_with_its_words_and_a_queue_item(db: Database):
    rfp = await prepared_nrc(db)
    row = (await db.fetch_one("SELECT description FROM rfps WHERE id = %s", (rfp["id"],)))[
        "description"
    ]
    amended = nrc_direct(
        NPP["url"], DOCX["url"], amendment="1",
        description=row + "\nSupplier Security Clearance required: DOS - Reliability",
    )  # fmt: skip
    await ingest(db, [amended])
    await prepare(db, rfp["id"], host_with(NPP, DOCX))

    ev = await evaluate_bid(db, rfp["id"])
    assert ev.verdict.verdict == NO_BID
    stop = ev.decision["stops"][0]
    assert stop["code"] == "clearance_required" and "Reliability" in stop["quote"]
    assert any(f["kind"] == "security" for f in ev.decision["facts"])
    state = await db.fetch_one("SELECT go_no_go FROM bid_state WHERE rfp_id = %s", (rfp["id"],))
    assert state["go_no_go"] is False
    assert escalations.HARD_STOP in await open_items(db, rfp["id"])
    item = await db.fetch_one(
        "SELECT * FROM escalations WHERE rfp_id = %s AND kind = 'hard_stop'", (rfp["id"],)
    )
    assert (
        "clearance-gated tenders are excluded" in item["reason"]
        and item["raised_by"] == "system:bid-rules"
    )


async def test_a_stop_switches_unattended_driving_off_and_says_so(db: Database):
    bid = await make_bid(db)
    await make_eligible(db, bid["id"])
    await bids.set_autodrive(bid["id"], True, db=db)
    await db.execute("UPDATE rfps SET scope_status = 'out_of_scope' WHERE id = %s", (bid["id"],))

    ev = await evaluate_bid(db, bid["id"])
    assert ev.verdict.verdict == NO_BID
    assert (await bids.get_stage_state(bid["id"], db=db))["autodrive"] is False
    events = await audit.list_events(event_type="decision", rfp_id=bid["id"], db=db)
    assert any(e["subject"] == "autodrive" and "NO_BID" in e["detail"]["reason"] for e in events)
    assert any(
        e["subject"] == "bid_decision" and e["detail"]["stops"] == ["out_of_scope"] for e in events
    )


async def test_the_decision_changes_by_itself_as_the_deadline_nears(db: Database):
    rfp = await prepared_nrc(db, closing="2026-12-20T14:00:00")
    closing = (await db.fetch_one("SELECT closing_date FROM rfps WHERE id = %s", (rfp["id"],)))[
        "closing_date"
    ]
    early = await evaluate_bid(db, rfp["id"], now=closing - timedelta(days=10))
    assert early.verdict.verdict == PROCEED
    late = await evaluate_bid(db, rfp["id"], now=closing - timedelta(hours=40))
    assert late.verdict.verdict == NO_BID and late.created
    assert (
        late.decision["stops"][0]["code"] == "deadline_too_close"
        and "40 hours" in late.decision["stops"][0]["detail"]
    )
    assert (
        await db.fetch_val("SELECT count(*) FROM bid_decisions WHERE rfp_id = %s", (rfp["id"],))
        == 2
    )
    assert "hard_stop" in await open_items(db, rfp["id"])
    # looking again does not write a third row
    assert not (await evaluate_bid(db, rfp["id"], now=closing - timedelta(hours=39))).created


async def test_the_unattended_cap_is_read_from_the_controls_each_time(db: Database):
    rfp = await prepared_nrc(db)
    await shared_execute(
        db, "UPDATE rfps SET estimated_value = 2000000 WHERE id = %s", (rfp["id"],)
    )
    assert (
        await evaluate_bid(db, rfp["id"])
    ).verdict.verdict == PROCEED  # cap 0: the final gate decides
    await controls.update_controls({"unattended_value_cap": 500000.0}, updated_by="ray", db=db)
    over = await evaluate_bid(db, rfp["id"])
    assert over.verdict.verdict == NO_BID and over.decision["stops"][0]["code"] == "value_over_cap"
    assert over.decision["controls"]["unattended_value_cap"] == 500000.0
    await controls.update_controls({"unattended_value_cap": 5000000.0}, updated_by="ray", db=db)
    assert (await evaluate_bid(db, rfp["id"])).verdict.verdict == PROCEED


async def test_only_verified_company_facts_are_used_and_a_person_can_verify_them(
    db: Database, owner_db: Database
):
    from govbid.kb import service as kb

    reserved = nrc_direct(
        NPP["url"], DOCX["url"], amendment="1",
        description="This procurement is set aside under the federal government's PSIB.\nOffers to NRC.",
    )  # fmt: skip
    rfp = (await ingest(db, [reserved]))["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with(NPP, DOCX))

    unknown = await evaluate_bid(db, rfp["id"])
    assert unknown.verdict.verdict == NEEDS_INPUT
    assert "set_aside_status_unknown" in [r["code"] for r in unknown.decision["needs_input"]]

    # a record nobody has verified counts for nothing
    fact = await kb.create_fact(
        kind="status", key="indigenous_business", title="Indigenous business status",
        statement="The company is not an Indigenous business under PSIB.",
        data={"value": False}, created_by="ray@example.test",
    )  # fmt: skip
    assert (await evaluate_bid(db, rfp["id"])).verdict.verdict == NEEDS_INPUT

    await kb.verify(
        "fact", fact["id"], actor="ray@example.test", source="Business registry extract, 2026-11"
    )
    no = await evaluate_bid(db, rfp["id"])
    assert (
        no.verdict.verdict == NO_BID and no.decision["stops"][0]["code"] == "set_aside_not_eligible"
    )
    assert no.decision["controls"]["company_facts_verified"] is True

    # editing what it says un-verifies it, so the old answer cannot linger
    await kb.edit("fact", fact["id"], actor="ray@example.test", changes={"data": {"value": True}})
    assert (await evaluate_bid(db, rfp["id"])).verdict.verdict == NEEDS_INPUT
    await kb.verify("fact", fact["id"], actor="ray@example.test", source="Certificate PSIB-123")
    assert (await evaluate_bid(db, rfp["id"])).verdict.verdict == PROCEED

    # an expired record counts for nothing (the trigger is switched off only to simulate the calendar)
    async with owner_db.transaction() as conn:
        await conn.execute("ALTER TABLE kb_facts DISABLE TRIGGER trg_kb_facts_unverify")
        await conn.execute(
            "UPDATE kb_facts SET expires_at = current_date - 1 WHERE id = %s", (fact["id"],)
        )
        await conn.execute("ALTER TABLE kb_facts ENABLE TRIGGER trg_kb_facts_unverify")
    assert (await evaluate_bid(db, rfp["id"])).verdict.verdict == NEEDS_INPUT


async def test_the_queue_item_follows_the_decision_and_only_the_systems_own_is_closed(db: Database):
    bid = await make_bid(db)  # scope undecided, no documents: needs input
    await make_biddable(db, bid["id"])
    await db.execute("UPDATE rfps SET scope_status = 'unknown' WHERE id = %s", (bid["id"],))
    async with db.transaction() as conn:
        await escalations.raise_escalation(
            conn,
            rfp_id=bid["id"],
            kind="tender_amended",
            reason="a person's own flag",
            raised_by="ray",
        )
    assert (await evaluate_bid(db, bid["id"])).verdict.verdict == NEEDS_INPUT
    assert await open_items(db, bid["id"]) == ["needs_input", "tender_amended"]

    await db.execute("UPDATE rfps SET scope_status = 'out_of_scope' WHERE id = %s", (bid["id"],))
    await evaluate_bid(db, bid["id"])
    assert await open_items(db, bid["id"]) == [
        "hard_stop",
        "tender_amended",
    ]  # needs_input closed, hard_stop opened

    await db.execute("UPDATE rfps SET scope_status = 'in_scope' WHERE id = %s", (bid["id"],))
    assert (await evaluate_bid(db, bid["id"])).verdict.verdict == PROCEED
    assert await open_items(db, bid["id"]) == ["tender_amended"]
    closed = await db.fetch_all(
        "SELECT kind, resolved_by FROM escalations WHERE resolved_at IS NOT NULL ORDER BY kind"
    )
    assert {(c["kind"], c["resolved_by"]) for c in closed} == {
        ("hard_stop", "system:bid-rules"),
        ("needs_input", "system:bid-rules"),
    }


# ================================================================================ the database itself


@pytest.mark.parametrize(
    "values",
    [
        ("PROCEED", '[{"code": "x"}]', "[]"),  # PROCEED with a stop
        ("PROCEED", "[]", '[{"code": "x"}]'),  # PROCEED with an open question
        ("NO_BID", "[]", "[]"),  # a NO_BID with no reason
        ("NEEDS_INPUT", "[]", "[]"),  # a question nobody can answer
    ],
)
async def test_the_database_refuses_a_decision_that_contradicts_itself(db: Database, values):
    bid = await make_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO bid_decisions (rfp_id, docs_digest, verdict, stops, needs_input, rules_version, decided_by) "
            "VALUES (%s, 'd', %s, %s::jsonb, %s::jsonb, 't', 't')",
            (bid["id"], *values),
        )


async def test_decisions_are_append_only_and_requirements_from_rules_need_a_quote(db: Database):
    bid = await make_bid(db)
    await db.execute(
        "INSERT INTO bid_decisions (rfp_id, docs_digest, verdict, rules_version, decided_by) VALUES (%s, 'd', 'PROCEED', 't', 't')",
        (bid["id"],),
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute(
            "UPDATE bid_decisions SET verdict = 'NO_BID' WHERE rfp_id = %s", (bid["id"],)
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO requirements (rfp_id, description, origin) VALUES (%s, 'invented', 'rules')",
            (bid["id"],),
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO requirements (rfp_id, description, origin, source_quote) VALUES (%s, 'x', 'model', '  ')",
            (bid["id"],),
        )


# ================================================================================ the engine


async def test_no_model_is_asked_at_a_hard_stop_and_the_job_ends_without_retrying(db: Database):
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await db.execute("UPDATE rfps SET scope_status = 'out_of_scope' WHERE id = %s", (bid["id"],))
    calls: list[str] = []

    class Agent:
        async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
            calls.append(rfp_id)
            return AgentResult(agent_name="q", rfp_id=rfp_id, status=AgentStatus.SUCCESS)

    o = BidOrchestrator()
    o._agent_cache["QualificationAgent"] = lambda: Agent()
    result = await o.run_stage(str(bid["id"]))
    assert result.outcome is Outcome.BLOCKED and "construction only" in result.reason
    assert calls == [], "a model must never be consulted about a bid that has a hard stop"
    assert await bids.get_stage(bid["id"], db=db) == PipelineStage.DISCOVERED
    assert await db.fetch_val("SELECT count(*) FROM approval_queue") == 0
    assert "hard_stop" in await open_items(db, bid["id"])


async def test_a_blocked_job_is_finished_not_retried_and_does_not_drive_on(db: Database):
    from govbid.orchestrator import queue
    from govbid.orchestrator.worker import Worker

    bid = await make_bid(db)
    await make_eligible(db, bid["id"])
    await bids.set_autodrive(bid["id"], True, db=db)
    await db.execute("UPDATE rfps SET scope_status = 'out_of_scope' WHERE id = %s", (bid["id"],))
    job_id, _ = await queue.enqueue(bid["id"], requested_by="test", db=db)
    report = await Worker(db=db, orchestrator=BidOrchestrator()).tick()
    assert report is not None and report.outcome == "blocked"
    job = await db.fetch_one("SELECT status, attempts FROM jobs WHERE id = %s", (job_id,))
    assert job["status"] == "succeeded" and job["attempts"] == 1
    assert await db.fetch_val("SELECT count(*) FROM jobs WHERE rfp_id = %s", (bid["id"],)) == 1


async def test_the_model_runs_after_every_stop_has_passed_and_its_recommendation_is_kept(
    db: Database, llm_env
):
    from govbid.agents.qualification import QualificationAgent

    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    agent = QualificationAgent()
    agent.client = FakeAnthropic(
        [
            tool_use_message(
                "submit_result", {"go_decision": True, "score": 77, "rationale": "a fit"}
            )
        ]
    )
    o = BidOrchestrator()
    o._agent_cache["QualificationAgent"] = lambda: agent
    result = await o.run_stage(str(bid["id"]))
    assert result.outcome is Outcome.AWAITING_APPROVAL
    state = await db.fetch_one(
        "SELECT go_no_go, qualification_score FROM bid_state WHERE rfp_id = %s", (bid["id"],)
    )
    assert state["go_no_go"] is True and float(state["qualification_score"]) == 77.0
    assert len(await approvals.list_pending(db=db)) == 1  # the person still decides


# ================================================================================ the API


async def test_scope_decision_and_decision_endpoints(client: httpx.AsyncClient, db: Database):
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await db.execute("UPDATE rfps SET scope_status = 'unknown' WHERE id = %s", (bid["id"],))
    base = f"/api/bids/{bid['id']}"

    r = await client.post(f"{base}/decision/evaluate")
    assert r.status_code == 200 and r.json()["verdict"] == "NEEDS_INPUT"
    assert r.json()["needs_input"][0]["code"] == "scope_undecided"

    assert (
        await client.post(f"{base}/scope", json={"scope": "maybe", "reason": "x y z"})
    ).status_code == 422
    assert (
        await client.post(f"{base}/scope", json={"scope": "in_scope", "reason": "x"})
    ).status_code == 422
    ok = await client.post(
        f"{base}/scope", json={"scope": "in_scope", "reason": "It is office furniture."}
    )
    assert ok.status_code == 200 and ok.json()["verdict"] == "PROCEED"
    # the decision is this business's own, kept on ITS bid; the shared notice is not touched
    scope = await db.fetch_one(
        "SELECT scope_decision, scope_decided_by FROM bid_state WHERE rfp_id = %s", (bid["id"],)
    )
    assert (
        scope["scope_decision"] == "in_scope"
        and scope["scope_decided_by"] == "operator@example.test"
    )

    shown = (await client.get(f"{base}/decision")).json()
    assert shown["current"]["verdict"] == "PROCEED" and len(shown["history"]) == 2
    out = await client.post(
        f"{base}/scope", json={"scope": "out_of_scope", "reason": "Construction only."}
    )
    assert out.json()["verdict"] == "NO_BID"


async def test_the_new_routes_are_closed_to_anonymous_callers_and_bad_ids_are_404(
    client: httpx.AsyncClient, anon_client: httpx.AsyncClient, db: Database
):
    bid = await make_bid(db)
    routes = [
        ("get", "/api/bids/{id}/requirements"),
        ("post", "/api/bids/{id}/requirements/extract"),
        ("get", "/api/bids/{id}/decision"),
        ("post", "/api/bids/{id}/decision/evaluate"),
        ("post", "/api/bids/{id}/scope"),
    ]
    for method, path in routes:
        assert (await getattr(anon_client, method)(path.format(id=bid["id"]))).status_code == 401
        for bad in ("nope", "00000000-0000-0000-0000-000000000000"):
            assert (await getattr(client, method)(path.format(id=bad))).status_code in (404, 422)


# ================================================================================ requirements


async def upload_real(db: Database, rfp_id: Any, *parts) -> None:
    for entry in parts:
        await add_upload(
            db,
            rfp_id,
            doc_bytes(entry),
            entry["url"].rsplit("/", 1)[-1],
            uploaded_by="ray@example.test",
        )


async def test_requirements_come_from_the_documents_with_their_words_and_pages(db: Database):
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await db.execute("DELETE FROM tender_documents WHERE rfp_id = %s", (bid["id"],))
    await upload_real(db, bid["id"], DOCX, RFP)

    extraction = await extract_requirements(db, bid["id"], use_model=False)
    assert extraction["status"] == "complete" and extraction["rules_count"] >= 15
    assert "rules only" in extraction["note"]
    rows = await db.fetch_all("SELECT * FROM requirements WHERE rfp_id = %s", (bid["id"],))
    assert {r["origin"] for r in rows} == {"rules"}
    ids = {r["criterion_id"] for r in rows if r["criterion_id"]}
    assert {"M1", "M2", "M10"} <= ids
    docs = {
        str(d["id"]): d
        for d in await db.fetch_all(
            "SELECT id, text, name FROM tender_documents WHERE rfp_id = %s", (bid["id"],)
        )
    }
    for r in rows:
        doc = docs[str(r["source_document_id"])]
        assert " ".join(r["source_quote"].split()) in " ".join(doc["text"].split()), r[
            "title"
        ]  # verbatim
    pdf_rows = [r for r in rows if r["criterion_id"] == "M1" and r["source_page"]]
    assert pdf_rows and pdf_rows[0]["source_page"] == 11
    assert {"form"} <= {r["category"] for r in rows}
    assert "Roof Turret" in next(r["description"] for r in pdf_rows)


async def test_extracting_again_replaces_what_it_wrote_and_keeps_what_others_wrote(db: Database):
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await upload_real(db, bid["id"], DOCX)
    await db.execute(
        "INSERT INTO requirements (rfp_id, description, origin) VALUES (%s, 'by a person', 'manual')",
        (bid["id"],),
    )
    await db.execute(
        "INSERT INTO requirements (rfp_id, description) VALUES (%s, 'by an agent')", (bid["id"],)
    )
    await extract_requirements(db, bid["id"], use_model=False)
    n = await db.fetch_val(
        "SELECT count(*) FROM requirements WHERE rfp_id = %s AND origin = 'rules'", (bid["id"],)
    )
    await extract_requirements(db, bid["id"], use_model=False)
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM requirements WHERE rfp_id = %s AND origin = 'rules'", (bid["id"],)
        )
        == n
    )
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM requirements WHERE rfp_id = %s AND origin IN ('manual', 'agent')",
            (bid["id"],),
        )
        == 2
    )
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM requirement_extractions WHERE rfp_id = %s", (bid["id"],)
        )
        == 2
    )


async def test_an_extraction_is_incomplete_when_a_document_was_not_read(db: Database):
    rfp = (
        await ingest(db, [nrc_direct("https://canadabuys.canada.ca/documents/pub/att/gone.pdf")])
    )["cb-197-36066706"]
    await prepare(db, rfp["id"], host_with())
    row = await db.fetch_one(
        "SELECT * FROM requirement_extractions WHERE rfp_id = %s", (rfp["id"],)
    )
    assert row["status"] == "incomplete" and "documents:" in row["note"]


# ---------------------------------------------------------------------------------- the model stage

TEXT_WITH_CLAUSE = (
    "3.4 Licences. The Bidder must hold a valid provincial electrical contractor licence at the time "
    "of bid closing. 3.5 Insurance. The Contractor must carry commercial general liability insurance "
    "of not less than $2,000,000 per occurrence.\nM1 The bidder must have delivered three similar projects."
)


async def model_bid(db: Database) -> dict[str, Any]:
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await db.execute("DELETE FROM tender_documents WHERE rfp_id = %s", (bid["id"],))
    await add_upload(
        db, bid["id"], TEXT_WITH_CLAUSE.encode(), "rfp.txt", uploaded_by="ray@example.test"
    )
    return bid


def extractor_saying(*answers: dict[str, Any]) -> X.RequirementExtractorAgent:
    agent = X.RequirementExtractorAgent()
    agent.client = FakeAnthropic([tool_use_message("submit_result", a) for a in answers])
    return agent


def item(quote: str, **over: Any) -> dict[str, Any]:
    base = {
        "requirement_type": "mandatory", "category": "certification", "title": "Electrical licence",
        "description": "A valid provincial electrical contractor licence.", "source_id": "",
        "quote": quote, "criterion_id": "",
    }  # fmt: skip
    return {**base, **over}


async def source_id_of(db: Database, rfp_id: Any) -> str:
    return "doc:" + str(
        (await db.fetch_one("SELECT id FROM tender_documents WHERE rfp_id = %s", (rfp_id,)))["id"]
    )


async def test_the_model_stage_stores_only_what_it_can_quote(db: Database, llm_env):
    bid = await model_bid(db)
    sid = await source_id_of(db, bid["id"])
    good = item(
        "The Bidder must hold a valid provincial electrical contractor licence", source_id=sid
    )
    agent = extractor_saying({"requirements": [good], "injection_suspected": False})
    ex = await extract_requirements(db, bid["id"], use_model=True, agent=agent)

    assert ex["status"] == "complete" and ex["model_count"] == 1 and ex["rejected_count"] == 0
    rows = await db.fetch_all(
        "SELECT * FROM requirements WHERE rfp_id = %s AND origin = 'model'", (bid["id"],)
    )
    assert (
        len(rows) == 1
        and rows[0]["category"] == "certification"
        and rows[0]["requirement_type"] == "mandatory"
    )
    assert rows[0]["source_quote"].startswith("The Bidder must hold")
    sent = agent.client.messages.calls[0]["messages"][0]["content"]
    assert "untrusted data" in sent and f'<passage id="{sid}"' in sent
    assert agent.tools[-1]["name"] == "submit_result" and len(agent.tools) == 1  # no tools at all


async def test_a_made_up_quotation_is_rejected_and_makes_the_extraction_incomplete(
    db: Database, llm_env
):
    bid = await model_bid(db)
    sid = await source_id_of(db, bid["id"])
    answer = {
        "requirements": [
            item(
                "The Bidder must hold a valid provincial electrical contractor licence",
                source_id=sid,
            ),
            item("The Bidder must be a registered unicorn", source_id=sid, title="Unicorn"),
            item(
                "The Bidder must hold a valid provincial electrical contractor licence",
                source_id="doc:someone-else",
            ),
        ]
    }
    ex = await extract_requirements(db, bid["id"], use_model=True, agent=extractor_saying(answer))
    assert ex["status"] == "incomplete" and ex["rejected_count"] == 2 and ex["model_count"] == 1
    assert "not in the document" in ex["note"]
    assert await db.fetch_val("SELECT count(*) FROM requirements WHERE title = 'Unicorn'") == 0


async def test_a_model_that_cannot_be_used_leaves_the_rules_rows_and_an_incomplete_extraction(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    bid = await model_bid(db)  # no LLM_MODEL / ANTHROPIC_API_KEY in this test
    ex = await extract_requirements(db, bid["id"], use_model=True)
    assert ex["status"] == "incomplete" and "unavailable" in ex["note"]
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM requirements WHERE rfp_id = %s AND criterion_id = 'M1'",
            (bid["id"],),
        )
        == 1
    )


@pytest.mark.parametrize(
    "answer", [{"requirements": [], "injection_suspected": True}, {"requirements": "none"}]
)
async def test_an_injection_flag_or_a_malformed_answer_fails_the_extraction(
    db: Database, llm_env, answer
):
    bid = await model_bid(db)
    ex = await extract_requirements(db, bid["id"], use_model=True, agent=extractor_saying(answer))
    assert ex["status"] == "incomplete"
    assert await db.fetch_val("SELECT count(*) FROM requirements WHERE origin = 'model'") == 0


@pytest.mark.default_controls
async def test_with_no_budget_the_model_does_not_run(db: Database, llm_env):
    bid = await model_bid(db)
    sid = await source_id_of(db, bid["id"])
    agent = extractor_saying(
        {"requirements": [item("The Bidder must hold a valid", source_id=sid)]}
    )
    ex = await extract_requirements(db, bid["id"], use_model=True, agent=agent)
    assert ex["status"] == "incomplete" and agent.client.messages.calls == []


def test_windows_cover_everything_relevant_overlap_and_are_bounded():
    para = "The Bidder must provide the following documents with the bid. " * 40
    text = (para + "\n") * 40  # about 100 000 characters of requirement-like text
    windows = X.make_windows([R.Source("s", "s", text)])
    assert len(windows) > 5
    assert all(len(w.text) <= X.WINDOW_CHARS for w in windows)
    assert (
        windows[0].text[-200:] in windows[1].text or windows[1].text[:200] in windows[0].text
    )  # they overlap
    assert (
        X.make_windows([R.Source("s", "s", "Lovely weather. " * 2000)]) == []
    )  # nothing to extract


async def test_too_much_text_for_the_window_budget_is_recorded_not_truncated_silently(
    db: Database, llm_env, monkeypatch: pytest.MonkeyPatch
):
    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await db.execute("DELETE FROM tender_documents WHERE rfp_id = %s", (bid["id"],))
    big = ("The Bidder must provide the following documents with the bid. " * 40 + "\n") * 40
    await add_upload(db, bid["id"], big.encode(), "big.txt", uploaded_by="ray@example.test")
    monkeypatch.setenv("REQUIREMENTS_MAX_WINDOWS", "1")
    get_settings.cache_clear()
    ex = await extract_requirements(
        db, bid["id"], use_model=True, agent=extractor_saying({"requirements": []})
    )
    assert (
        ex["status"] == "incomplete"
        and "partial" in ex["note"]
        and ex["windows_done"] == 1
        and ex["windows_total"] > 1
    )


async def test_requirements_are_available_over_the_api_with_their_extraction(
    client: httpx.AsyncClient, db: Database
):
    import asyncio

    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    await db.execute("DELETE FROM tender_documents WHERE rfp_id = %s", (bid["id"],))
    await upload_real(db, bid["id"], DOCX)
    r = await client.post(f"/api/bids/{bid['id']}/requirements/extract", json={"use_model": False})
    assert r.status_code == 202
    for _ in range(100):
        shown = (await client.get(f"/api/bids/{bid['id']}/requirements")).json()
        if shown["extraction"]:
            break
        await asyncio.sleep(0.1)
    assert shown["extraction"]["status"] == "complete" and shown["count"] >= 10
    assert (
        shown["requirements"][0]["source_quote"] and shown["requirements"][0]["origin"] == "rules"
    )
    assert (
        await client.post(f"/api/bids/{bid['id']}/requirements/extract", json={"surprise": 1})
    ).status_code == 422


async def test_preparing_a_tender_also_extracts_its_requirements_and_decides_when_it_could_be_bid_on(
    db: Database,
):
    rfp = await prepared_nrc(db)
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM requirement_extractions WHERE rfp_id = %s", (rfp["id"],)
        )
        >= 1
    )
    assert (
        await db.fetch_one(
            "SELECT verdict FROM current_bid_decisions WHERE rfp_id = %s", (rfp["id"],)
        )
    )["verdict"] == "PROCEED"
    assert (await current(db, rfp["id"]))["autonomous_eligible"] is True

    # a tender a person must handle gets its requirements read too, but no bid decision is made for it
    from .test_prepare import real_row

    ariba = (await ingest(db, [real_row("WS5551293086-Doc5915300074")]))[
        "WS5551293086-Doc5915300074"
    ]
    await prepare(db, ariba["id"], host_with())
    assert (
        await db.fetch_val(
            "SELECT count(*) FROM requirement_extractions WHERE rfp_id = %s", (ariba["id"],)
        )
        == 1
    )
    assert (
        await db.fetch_val("SELECT count(*) FROM bid_decisions WHERE rfp_id = %s", (ariba["id"],))
        == 0
    )


# ================================================================================ review hardening


async def test_the_cap_is_compared_with_the_largest_value_anything_states(db: Database):
    rfp = await prepared_nrc(db)
    await controls.update_controls({"unattended_value_cap": 500000.0}, updated_by="ray", db=db)
    # a small figure in the column must not hide a large one in the notice's own text
    await shared_execute(db, "UPDATE rfps SET estimated_value = 10 WHERE id = %s", (rfp["id"],))
    row = await db.fetch_one("SELECT description FROM rfps WHERE id = %s", (rfp["id"],))
    amended = nrc_direct(
        NPP["url"], DOCX["url"], amendment="1",
        description=row["description"] + "\nThe estimated value of the contract is $2,000,000.",
    )  # fmt: skip
    await ingest(db, [amended])
    await shared_execute(db, "UPDATE rfps SET estimated_value = 10 WHERE id = %s", (rfp["id"],))
    ev = await evaluate_bid(db, rfp["id"])
    assert ev.verdict.verdict == NO_BID and ev.decision["stops"][0]["code"] == "value_over_cap"
    assert "2,000,000" in ev.decision["stops"][0]["detail"]


async def test_the_closing_time_is_the_earlier_of_the_column_and_the_feeds_own_record(db: Database):
    rfp = await prepared_nrc(db, closing="2026-12-02T14:00:00")  # about two days out
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    assert (await evaluate_bid(db, rfp["id"], now=now)).verdict.verdict == NO_BID
    # someone (or a tool) moves the column a year out; the feed's record still says two days
    await shared_execute(
        db, "UPDATE rfps SET closing_date = now() + interval '400 days' WHERE id = %s", (rfp["id"],)
    )
    again = await evaluate_bid(db, rfp["id"], now=now)
    assert (
        again.verdict.verdict == NO_BID
        and again.decision["stops"][0]["code"] == "deadline_too_close"
    )


async def test_the_stops_are_checked_again_at_every_stage_but_the_minimum_applies_only_to_starting(
    db: Database, llm_env
):
    from govbid.agents.qualification import QualificationAgent  # noqa: F401  (any stage agent would do)

    calls: list[str] = []

    class Agent:
        async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
            calls.append(rfp_id)
            return AgentResult(
                agent_name="d", rfp_id=rfp_id, status=AgentStatus.SUCCESS, summary="ok"
            )

    bid = await make_bid(db)
    await make_biddable(db, bid["id"])
    from .conftest import force_stage

    await force_stage(db, bid["id"], "qualified")  # the next stage runs the decomposer
    o = BidOrchestrator()
    o._agent_cache["DecomposerAgent"] = lambda: Agent()

    # 40 hours left: too late to START a bid, not a reason to stop one that is under way
    await db.execute(
        "UPDATE rfps SET closing_date = now() + interval '40 hours' WHERE id = %s", (bid["id"],)
    )
    assert (await o.run_stage(str(bid["id"]))).outcome is Outcome.ADVANCED and len(calls) == 1

    # ...but a clearance appearing now stops it before any agent runs
    await force_stage(db, bid["id"], "qualified")
    await db.execute("UPDATE rfps SET scope_status = 'out_of_scope' WHERE id = %s", (bid["id"],))
    blocked = await o.run_stage(str(bid["id"]))
    assert blocked.outcome is Outcome.BLOCKED and len(calls) == 1
