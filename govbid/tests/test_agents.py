"""Agent tests: the real BaseAgent loop against a scripted client and a real database."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any

import anthropic
import httpx
import psycopg
import pytest

from govbid.agents.base import BaseAgent
from govbid.agents.compliance import ComplianceAgent
from govbid.agents.copilot import CopilotAgent
from govbid.agents.ingestion import IngestionAgent
from govbid.agents.qualification import QualificationAgent
from govbid.config import ConfigError
from govbid.db import Database
from govbid.models.enums import AgentStatus
from govbid.repo import approvals

from .conftest import FakeAnthropic, make_bid, text_message, tool_use_message


def agent_with(script: list[Any], executors: dict[str, Any] | None = None, cls=BaseAgent, **kw):
    if cls is BaseAgent:
        agent = BaseAgent(name="copilot", tools=[], executor_map=executors or {})
    else:
        agent = cls(**kw)
    agent.client = FakeAnthropic(script)
    return agent


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch: pytest.MonkeyPatch):
    async def instant(_: float) -> None:
        return None

    monkeypatch.setattr("govbid.agents.base.asyncio.sleep", instant)


# ----------------------------------------------------------------------------- configuration


def test_agent_refuses_to_exist_without_llm_configuration():
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        BaseAgent(name="copilot", tools=[], executor_map={})


def test_agent_refuses_to_exist_without_a_model_id(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    from govbid.config import get_settings

    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="LLM_MODEL"):
        BaseAgent(name="copilot", tools=[], executor_map={})


def test_no_model_id_is_hard_coded_in_source():
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    offenders = [
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if "tests" not in p.parts
        and re.search(r"claude-(?:sonnet|opus|haiku|\d)", p.read_text("utf-8"))
    ]
    assert offenders == []


def test_prompt_is_loaded_and_missing_prompt_is_an_error(llm_env):
    agent = BaseAgent(name="copilot", tools=[], executor_map={})
    assert "CopilotAgent" in agent.system_prompt
    with pytest.raises(FileNotFoundError):
        BaseAgent(name="no_such_agent", tools=[], executor_map={})


# ----------------------------------------------------------------------------- the loop


async def test_simple_turn_returns_output_and_writes_audit_row(llm_env, db: Database):
    bid = await make_bid(db)
    agent = agent_with([text_message("Done.", tokens=150)])
    result = await agent.run(str(bid["id"]), {})
    assert result.status == AgentStatus.SUCCESS and result.output == "Done."
    assert result.tokens_used == 150
    call = agent.client.messages.calls[0]
    assert call["model"] == "test-model-id"  # from configuration, never hard-coded
    row = await db.fetch_one("SELECT * FROM agent_logs WHERE action = 'agent_run'")
    assert (row["agent_name"], row["status"], row["token_count"]) == ("copilot", "completed", 150)
    assert row["rfp_id"] == bid["id"] and row["duration_ms"] >= 0


async def test_tool_use_round_trip_with_non_json_native_results(llm_env, db: Database):
    seen: list[dict] = []

    async def lookup(args: dict) -> dict:
        seen.append(args)
        return {"id": uuid.uuid4(), "at": dt.datetime.now(dt.UTC), "n": 3}

    agent = agent_with(
        [tool_use_message("lookup", {"q": "x"}), text_message("Result after tool call.")],
        {"lookup": lookup},
    )
    result = await agent.run("", {})
    assert result.status == AgentStatus.SUCCESS and result.iterations == 1
    assert seen == [{"q": "x"}]
    sent = agent.client.messages.calls[1]["messages"][-1]["content"][0]
    assert sent["type"] == "tool_result" and json.loads(sent["content"])["n"] == 3


async def test_unknown_tool_is_reported_to_the_model(llm_env, db: Database):
    agent = agent_with([tool_use_message("nonexistent"), text_message("ok")])
    result = await agent.run("", {})
    sent = agent.client.messages.calls[1]["messages"][-1]["content"][0]["content"]
    assert result.status == AgentStatus.SUCCESS and "not available" in sent


async def test_tool_exception_is_reported_to_the_model_not_swallowed_silently(
    llm_env, db: Database
):
    async def broken(_: dict) -> dict:
        raise RuntimeError("DB down")

    agent = agent_with([tool_use_message("t"), text_message("recovered")], {"t": broken})
    result = await agent.run("", {})
    sent = agent.client.messages.calls[1]["messages"][-1]["content"][0]["content"]
    assert result.output == "recovered" and "DB down" in sent


async def test_transient_api_errors_are_retried(llm_env, db: Database):
    req = httpx.Request("POST", "https://api.example.invalid")
    flaky = anthropic.APIConnectionError(request=req)
    agent = agent_with([flaky, flaky, text_message("finally")])
    result = await agent.run("", {})
    assert result.status == AgentStatus.SUCCESS and result.output == "finally"
    assert len(agent.client.messages.calls) == 3


async def test_exhausted_retries_become_an_error_result_and_a_failed_audit_row(
    llm_env, db: Database
):
    req = httpx.Request("POST", "https://api.example.invalid")
    agent = agent_with([anthropic.APIConnectionError(request=req)] * 3)
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR
    row = await db.fetch_one("SELECT * FROM agent_logs WHERE action = 'agent_run'")
    assert row["status"] == "failed" and row["error_message"]


async def test_non_retryable_api_error_fails_immediately(llm_env, db: Database):
    resp = httpx.Response(400, request=httpx.Request("POST", "https://x.invalid"))
    bad = anthropic.BadRequestError("nope", response=resp, body=None)
    agent = agent_with([bad, text_message("never reached")])
    result = await agent.run("", {})
    assert result.status == AgentStatus.ERROR and len(agent.client.messages.calls) == 1


async def test_audit_failure_is_not_silent(llm_env, db: Database):
    """A run that cannot be audited must not look like it succeeded."""
    await db.execute("DROP TABLE agent_logs CASCADE")
    agent = agent_with([text_message("hi")])
    with pytest.raises(psycopg.errors.UndefinedTable):
        await agent.run("", {})


async def test_loop_stops_at_the_iteration_ceiling(llm_env, db: Database):
    calls: list[int] = []

    async def t(_: dict) -> dict:
        calls.append(1)
        return {"ok": True}

    agent = agent_with([tool_use_message("t", tool_id=f"id{i}") for i in range(30)], {"t": t})
    await agent.run("", {})
    assert len(calls) == 10


# Known defects, specified now and fixed in Phase 1 ("fail-closed parsers"). strict=True makes
# the suite fail the moment one is fixed, forcing this marker to be removed.


@pytest.mark.xfail(strict=True, reason="Phase 1: hitting the iteration ceiling must be an error")
async def test_iteration_ceiling_is_an_error(llm_env, db: Database):
    async def t(_: dict) -> dict:
        return {}

    agent = agent_with([tool_use_message("t", tool_id=f"id{i}") for i in range(30)], {"t": t})
    assert (await agent.run("", {})).status == AgentStatus.ERROR


@pytest.mark.xfail(
    strict=True, reason="Phase 1: a truncated (max_tokens) response must be an error"
)
async def test_truncated_response_is_an_error(llm_env, db: Database):
    msg = text_message("half a sentence and")
    msg.stop_reason = "max_tokens"
    assert (await agent_with([msg]).run("", {})).status == AgentStatus.ERROR


def test_build_input_formats_context(llm_env):
    agent = BaseAgent(name="copilot", tools=[], executor_map={})
    out = agent._build_input("rfp-1", {"note": "hello", "data": {"a": 1}, "items": [1, 2]})
    assert "RFP ID: rfp-1" in out and "note: hello" in out and '"a": 1' in out


# ----------------------------------------------------------------------------- specific agents


def test_ingestion_agent_tool_sets(llm_env):
    names = set(IngestionAgent().executor_map)
    assert {"pdf_extract", "pdf_chunk", "embed_text", "supabase_query"} <= names


def test_ingestion_input_includes_pdf_or_url(llm_env):
    a = IngestionAgent()
    assert "pdf_base64: QUJD" in a._build_input("r", {"pdf_base64": "QUJD"})
    assert "scrape_url: http://x" in a._build_input("r", {"scrape_url": "http://x"})


def test_copilot_input_formats_history_and_message(llm_env):
    out = CopilotAgent()._build_input(
        "r1", {"message": "status?", "history": [{"role": "user", "content": "hi"}]}
    )
    assert "[user]: hi" in out and "User message: status?" in out and "Active RFP ID: r1" in out


QUAL_JSON = {"go_decision": True, "score": 78.5, "risk_flags": ["tight"], "rationale": "fits"}


async def test_qualification_parses_verdict_and_requests_the_gate(llm_env, db: Database):
    bid = await make_bid(db)
    reply = "```json\n" + json.dumps(QUAL_JSON) + "\n```"
    agent = agent_with([text_message(reply)], cls=QualificationAgent)
    result = await agent.run(str(bid["id"]), {})
    assert result.go_decision is True and result.score == 78.5
    assert result.status == AgentStatus.AWAITING_APPROVAL
    [row] = await approvals.list_pending(db=db)
    assert (row["checkpoint_type"], row["stage_from"], row["stage_to"]) == (
        "qualification",
        "discovered",
        "qualified",
    )


async def test_unparseable_qualification_is_no_go_and_still_needs_a_human(llm_env, db: Database):
    bid = await make_bid(db)
    result = await agent_with([text_message("I think maybe?")], cls=QualificationAgent).run(
        str(bid["id"]), {}
    )
    assert result.go_decision is False and result.score == 0
    assert result.status == AgentStatus.AWAITING_APPROVAL


async def test_qualification_fails_closed_when_the_approval_cannot_be_recorded(
    llm_env, db: Database
):
    reply = "```json\n" + json.dumps(QUAL_JSON) + "\n```"
    agent = agent_with([text_message(reply)], cls=QualificationAgent)
    result = await agent.run("not-a-real-bid-id", {})  # approval insert is impossible
    assert result.status == AgentStatus.ERROR
    assert "could not record approval" in " ".join(result.errors)


async def test_compliance_with_findings_requests_the_gate(llm_env, db: Database):
    bid = await make_bid(db)
    verdict = {
        "passed": False,
        "mandatory_met": 3,
        "mandatory_total": 4,
        "findings": [{"requirement_id": "M4", "status": "not_met", "notes": "missing"}],
    }
    result = await agent_with([text_message(json.dumps(verdict))], cls=ComplianceAgent).run(
        str(bid["id"]), {}
    )
    assert result.passed is False and len(result.findings) == 1
    assert result.status == AgentStatus.AWAITING_APPROVAL
    [row] = await approvals.list_pending(db=db)
    assert (row["checkpoint_type"], row["stage_to"]) == ("compliance", "review")


async def test_compliance_without_findings_does_not_request_approval(llm_env, db: Database):
    bid = await make_bid(db)
    verdict = {"passed": True, "mandatory_met": 4, "mandatory_total": 4, "findings": []}
    result = await agent_with([text_message(json.dumps(verdict))], cls=ComplianceAgent).run(
        str(bid["id"]), {}
    )
    assert result.status == AgentStatus.SUCCESS and result.passed is True
    assert await approvals.list_pending(db=db) == []


# Phase 1 items, specified now.


@pytest.mark.xfail(strict=True, reason="Phase 1: unparseable compliance output must fail closed")
async def test_prose_wrapped_compliance_json_must_not_pass(llm_env, db: Database):
    bid = await make_bid(db)
    reply = 'Here is my review:\n{"passed": false, "findings": [{"requirement_id": "M1", "status": "not_met"}]}'
    result = await agent_with([text_message(reply)], cls=ComplianceAgent).run(str(bid["id"]), {})
    assert result.passed is not True


@pytest.mark.xfail(strict=True, reason="Phase 1: the copilot must be read-only in code")
def test_copilot_has_no_write_tools(llm_env):
    assert set(CopilotAgent().executor_map) <= {"supabase_query", "embed_search", "embed_text"}


def test_agents_cannot_reach_protected_tables_through_their_tools(llm_env):
    """Interim guard until Phase 1: no tool call can write approvals, stage state or audit."""
    from govbid.tools import db_tools

    protected = {
        "approval_queue",
        "bid_state",
        "agent_logs",
        "company_profile",
        "templates",
        "user_preferences",
        "awards",
        "schema_migrations",
    }
    assert protected.isdisjoint(db_tools.WRITABLE_TABLES)
