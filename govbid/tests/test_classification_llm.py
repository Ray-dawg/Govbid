"""The model stage of classification: verified, narrow, and unable to say DIRECT.

The model is scripted (``FakeAnthropic``); everything else (rules, parser, database, budgets, the
audit log) is real. The stage runs only when the rules found no statement at all.
"""

from __future__ import annotations

from typing import Any

import pytest

from govbid.classification import DIRECT, OTHER, UNKNOWN
from govbid.classification import llm as llm_stage
from govbid.classification import rules as R
from govbid.classification.llm import ClassifierAgent, ClassifierVerdict
from govbid.config import get_settings
from govbid.db import Database
from govbid.safety import audit
from govbid.tools.registry import AGENT_TOOLS

from .conftest import FakeAnthropic, tool_use_message
from .test_prepare import (
    NPP,
    current,
    host_with,
    ingest,
    nrc_direct,
    prepare,
    queue,
)

SILENT = (
    "The Canada Revenue Agency requires a data migration. Offers must be entered into the Zycus "
    "sourcing platform before the closing date and time. Contact the contracting authority for questions."
)
QUOTE = "Offers must be entered into the Zycus sourcing platform before the closing date and time."


def silent_row() -> dict[str, str]:
    return nrc_direct(NPP["url"], description=SILENT, description_fr="")


def agent_saying(**answer: Any) -> ClassifierAgent:
    agent = ClassifierAgent()
    agent.client = FakeAnthropic([tool_use_message("submit_result", answer)])
    return agent


@pytest.fixture
def llm_on(llm_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLASSIFY_LLM_ENABLED", "true")
    get_settings.cache_clear()


# ---------------------------------------------------------------------------------- the agent


def test_the_classifier_has_no_tools_and_only_the_typed_answer(llm_env: None):
    agent = ClassifierAgent()
    assert AGENT_TOOLS["classifier"] == () and agent.executor_map == {}
    assert [t["name"] for t in agent.tools] == ["submit_result"]
    labels = agent.tools[0]["input_schema"]["properties"]["label"]["enum"]
    assert set(labels) == {"ARIBA", "CONNECT_BRU", "OTHER", "DIRECT", "UNKNOWN"}


def test_passages_are_only_sentences_about_submission_and_are_bounded():
    text = (
        "Lovely weather. " * 50 + "Bids must be uploaded to the portal. " + "Filler sentence. " * 50
    )
    passages = llm_stage.select_passages([R.Source("s1", "Description", text)])
    assert len(passages) == 1 and "uploaded to the portal" in passages[0]["text"]
    assert "weather" not in passages[0]["text"]
    huge = [
        R.Source(f"s{i}", f"d{i}", "Bids are submitted somewhere. " * 40 + f"unique{i}.")
        for i in range(60)
    ]
    assert sum(len(p["text"]) for p in llm_stage.select_passages(huge)) <= 14_000


# ---------------------------------------------------------------------------------- verification


def sources() -> list[R.Source]:
    return [R.Source("feed:description_en", "Tender description (English)", SILENT)]


def verdict(**kw: Any) -> ClassifierVerdict:
    base = {
        "label": "OTHER",
        "source_id": "feed:description_en",
        "quote": QUOTE,
        "reason": "a platform",
    }
    return ClassifierVerdict(**{**base, **kw})


def test_a_verbatim_quotation_is_accepted_even_with_other_spacing_and_case():
    d, why = llm_stage.verify(verdict(quote=QUOTE.upper().replace(" ", "  ")), sources())
    assert d is not None and d.label == OTHER and d.evidence[0].rule == "llm" and why == ""


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"label": "DIRECT"}, "only the rules"),
        ({"label": "UNKNOWN"}, "could not tell"),
        ({"quote": "Offers must be sent to the Zycus platform by courier"}, "not in the passage"),
        ({"quote": ""}, "not in the passage"),
        ({"quote": "short"}, "not in the passage"),
        ({"source_id": "doc:made-up"}, "not in the tender"),
        ({"injection_suspected": True}, "instructions"),
    ],
)
def test_an_answer_that_cannot_be_checked_is_thrown_away(change: dict[str, Any], why: str):
    d, reason = llm_stage.verify(verdict(**change), sources())
    assert d is None and why in reason


# ---------------------------------------------------------------------------------- in the pipeline


async def test_the_model_runs_only_when_the_rules_found_nothing_and_its_answer_is_checked(
    db: Database, llm_on: None
):
    rfp = (await ingest(db, [silent_row()]))["cb-197-36066706"]
    agent = agent_saying(
        label="OTHER", source_id="feed:description_en", quote=QUOTE, reason="Zycus"
    )
    await prepare(db, rfp["id"], host_with(NPP), llm=agent)

    cls = await current(db, rfp["id"])
    assert cls["label"] == OTHER and cls["method"] == "llm" and not cls["autonomous_eligible"]
    assert cls["evidence"][0]["quote"] == QUOTE and cls["evidence"][0]["rule"] == "llm"
    sent = agent.client.messages.calls[0]["messages"][0]["content"]
    assert '<passage id="feed:description_en"' in sent and "untrusted data" in sent
    assert "Canada Revenue Agency requires" not in sent, "only the submission sentences are sent"
    assert "llm_call" in {e["event_type"] for e in await audit.list_events(rfp_id=rfp["id"], db=db)}
    assert await queue(db, rfp["id"]) == ["third_party_submission"]


async def test_a_made_up_quotation_leaves_the_tender_unknown_and_says_why(
    db: Database, llm_on: None
):
    rfp = (await ingest(db, [silent_row()]))["cb-197-36066706"]
    agent = agent_saying(
        label="OTHER",
        source_id="feed:description_en",
        quote="Bids go by carrier pigeon to the roof",
        reason="x",
    )
    await prepare(db, rfp["id"], host_with(NPP), llm=agent)
    cls = await current(db, rfp["id"])
    assert cls["label"] == UNKNOWN and cls["method"] == "rules"
    assert (
        "the model stage did not decide" in cls["rationale"]
        and "not in the passage" in cls["rationale"]
    )
    assert await queue(db, rfp["id"]) == ["classification_unknown"]


async def test_a_model_can_never_make_a_tender_direct(db: Database, llm_on: None):
    rfp = (await ingest(db, [silent_row()]))["cb-197-36066706"]
    agent = agent_saying(
        label="DIRECT", source_id="feed:description_en", quote=QUOTE, reason="email"
    )
    await prepare(db, rfp["id"], host_with(NPP), llm=agent)
    cls = await current(db, rfp["id"])
    assert cls["label"] == UNKNOWN and not cls["autonomous_eligible"]
    assert DIRECT not in {
        r["label"]
        for r in await db.fetch_all("SELECT label FROM classifications WHERE method = 'llm'")
    }


async def test_the_model_is_not_asked_when_the_rules_already_decided(db: Database, llm_on: None):
    rfp = (await ingest(db, [nrc_direct(NPP["url"])]))["cb-197-36066706"]
    agent = ClassifierAgent()
    agent.client = FakeAnthropic([])
    await prepare(db, rfp["id"], host_with(NPP), llm=agent)
    assert agent.client.messages.calls == [] and (await current(db, rfp["id"]))["label"] == DIRECT


async def test_the_model_is_off_unless_switched_on(db: Database, llm_env: None):
    rfp = (await ingest(db, [silent_row()]))["cb-197-36066706"]
    agent = ClassifierAgent()
    agent.client = FakeAnthropic([])
    await prepare(db, rfp["id"], host_with(NPP), llm=agent)
    assert agent.client.messages.calls == [] and (await current(db, rfp["id"]))["label"] == UNKNOWN


@pytest.mark.default_controls
async def test_with_no_budget_the_model_does_not_run_and_the_tender_stays_unknown(
    db: Database, llm_on: None
):
    # The shipped defaults are budgets of 0: nothing may spend until the owner sets one.
    rfp = (await ingest(db, [silent_row()]))["cb-197-36066706"]
    agent = agent_saying(label="OTHER", source_id="feed:description_en", quote=QUOTE, reason="x")
    await prepare(db, rfp["id"], host_with(NPP), llm=agent)
    cls = await current(db, rfp["id"])
    assert cls["label"] == UNKNOWN and "did not decide" in cls["rationale"]
    assert agent.client.messages.calls == []


async def test_without_a_model_configured_the_stage_fails_closed(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("CLASSIFY_LLM_ENABLED", "true")  # but no LLM_MODEL / ANTHROPIC_API_KEY
    get_settings.cache_clear()
    rfp = (await ingest(db, [silent_row()]))["cb-197-36066706"]
    r = await prepare(db, rfp["id"], host_with(NPP))
    assert r.status == "done" and r.label == UNKNOWN
    assert "the model stage is unavailable" in (await current(db, rfp["id"]))["rationale"]
