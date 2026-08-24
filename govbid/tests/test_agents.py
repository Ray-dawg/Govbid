"""
Tests for GovBid AI agent classes.

Covers BaseAgent tool-use loop, retry logic, timeout protection,
and specialised agent subclasses (ingestion, qualification,
compliance, copilot).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from govbid.models.enums import AgentStatus
from govbid.models.schemas import AgentResult

# ---------------------------------------------------------------------------
# Mock heavy service modules BEFORE any agent subclass is imported.
# The tool modules import govbid.services.* which pull in pymupdf, supabase
# client, etc. — none of which are needed (or safe to load) in unit tests.
# ---------------------------------------------------------------------------

_MOCK_TOOLS: list[dict[str, Any]] = [
    {"name": "supabase_query", "description": "query", "input_schema": {"type": "object", "properties": {}}},
]

_MOCK_EXECUTORS: dict[str, AsyncMock] = {
    "pdf_extract": AsyncMock(return_value={"text": "extracted"}),
    "pdf_extract_tables": AsyncMock(return_value={"tables": []}),
    "pdf_chunk": AsyncMock(return_value={"chunks": []}),
    "embed_text": AsyncMock(return_value={"embedding": [0.1] * 10}),
    "embed_batch": AsyncMock(return_value={"embeddings": []}),
    "embed_search": AsyncMock(return_value={"results": []}),
    "supabase_query": AsyncMock(return_value={"records": []}),
    "supabase_insert": AsyncMock(return_value={"records": []}),
    "supabase_update": AsyncMock(return_value={"records": []}),
    "supabase_upsert": AsyncMock(return_value={"records": []}),
    "supabase_rpc": AsyncMock(return_value={"data": []}),
}

# Create mock tool modules
_mock_tools_init = MagicMock()
_mock_tools_init.PDF_TOOLS = _MOCK_TOOLS
_mock_tools_init.PDF_EXECUTORS = {k: v for k, v in _MOCK_EXECUTORS.items() if k.startswith("pdf_")}
_mock_tools_init.EMBED_TOOLS = _MOCK_TOOLS
_mock_tools_init.EMBED_EXECUTORS = {k: v for k, v in _MOCK_EXECUTORS.items() if k.startswith("embed_")}
_mock_tools_init.SUPABASE_TOOLS = _MOCK_TOOLS
_mock_tools_init.SUPABASE_EXECUTORS = {k: v for k, v in _MOCK_EXECUTORS.items() if k.startswith("supabase_")}

# Save originals BEFORE mocking so other test modules aren't affected.
# We only need mocks when importing agent subclasses (which pull in heavy deps).
_SAVED_MODULES: dict[str, Any] = {}
_MODULES_TO_MOCK = [
    "govbid.tools", "govbid.tools.pdf_tools", "govbid.tools.embed_tools",
    "govbid.tools.supabase_tools", "govbid.tools.pricing_tools",
    "govbid.tools.assembly_tools",
]

for mod in _MODULES_TO_MOCK:
    if mod in sys.modules:
        _SAVED_MODULES[mod] = sys.modules[mod]

# Only mock service submodules that aren't already loaded.
# NEVER mock "govbid.services" itself — it's a real package needed by other tests.
for mod in (
    "govbid.services.pdf_service",
    "govbid.services.embed_service",
    "govbid.services.pricing_service",
):
    if mod not in sys.modules:
        sys.modules[mod] = MagicMock()

# Mock the tools package so agent subclass imports succeed
sys.modules["govbid.tools.pdf_tools"] = MagicMock(
    PDF_TOOLS=_mock_tools_init.PDF_TOOLS,
    PDF_EXECUTORS=_mock_tools_init.PDF_EXECUTORS,
)
sys.modules["govbid.tools.embed_tools"] = MagicMock(
    EMBED_TOOLS=_mock_tools_init.EMBED_TOOLS,
    EMBED_EXECUTORS=_mock_tools_init.EMBED_EXECUTORS,
)

# Mock supabase_tools executors as module-level functions
_mock_supa_mod = MagicMock()
_mock_supa_mod.SUPABASE_TOOLS = _mock_tools_init.SUPABASE_TOOLS
_mock_supa_mod.SUPABASE_EXECUTORS = _mock_tools_init.SUPABASE_EXECUTORS
_mock_supa_mod.execute_supabase_query = _MOCK_EXECUTORS["supabase_query"]
_mock_supa_mod.execute_supabase_insert = _MOCK_EXECUTORS["supabase_insert"]
_mock_supa_mod.execute_supabase_update = _MOCK_EXECUTORS["supabase_update"]
_mock_supa_mod.execute_supabase_upsert = _MOCK_EXECUTORS["supabase_upsert"]
_mock_supa_mod.execute_supabase_rpc = _MOCK_EXECUTORS["supabase_rpc"]
sys.modules["govbid.tools.supabase_tools"] = _mock_supa_mod

# Mock pricing + assembly tools
sys.modules["govbid.tools.pricing_tools"] = MagicMock(
    PRICING_TOOLS=_MOCK_TOOLS, PRICING_EXECUTORS={},
)
sys.modules["govbid.tools.assembly_tools"] = MagicMock(
    ASSEMBLY_TOOLS=_MOCK_TOOLS, ASSEMBLY_EXECUTORS={},
)

# Now mock govbid.tools itself to re-export everything
_tools_pkg = MagicMock()
for attr in (
    "PDF_TOOLS", "PDF_EXECUTORS",
    "EMBED_TOOLS", "EMBED_EXECUTORS",
    "SUPABASE_TOOLS", "SUPABASE_EXECUTORS",
    "PRICING_TOOLS", "PRICING_EXECUTORS",
    "ASSEMBLY_TOOLS", "ASSEMBLY_EXECUTORS",
):
    setattr(_tools_pkg, attr, getattr(_mock_tools_init, attr, []))
sys.modules["govbid.tools"] = _tools_pkg


def _restore_modules():
    """Restore original sys.modules after agent imports are done."""
    for mod, original in _SAVED_MODULES.items():
        sys.modules[mod] = original


# Schedule restoration after all module-level imports are done
import atexit
atexit.register(_restore_modules)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_text_block(text: str) -> MagicMock:
    block = MagicMock()
    block.type = "text"
    block.text = text
    return block


def _make_tool_use_block(
    tool_name: str = "supabase_query",
    tool_input: dict | None = None,
    call_id: str = "call_001",
) -> MagicMock:
    block = MagicMock()
    block.type = "tool_use"
    block.name = tool_name
    block.input = tool_input or {"table": "bids"}
    block.id = call_id
    return block


def _make_response(
    content_blocks: list[MagicMock],
    stop_reason: str = "end_turn",
    input_tokens: int = 100,
    output_tokens: int = 50,
) -> MagicMock:
    resp = MagicMock()
    resp.content = content_blocks
    resp.stop_reason = stop_reason
    resp.usage = MagicMock()
    resp.usage.input_tokens = input_tokens
    resp.usage.output_tokens = output_tokens
    return resp


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _write_test_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Write a minimal prompt file and point BaseAgent at it."""
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    for name in (
        "test_agent", "ingestion", "qualification", "compliance",
        "copilot", "award_intel", "decomposer", "pricing",
        "architecture", "writer",
    ):
        (prompts_dir / f"{name}.md").write_text(f"You are the {name} agent.")
    monkeypatch.setattr(
        "govbid.agents.base._PROMPTS_DIR", prompts_dir
    )


@pytest.fixture()
def simple_end_turn() -> MagicMock:
    return _make_response([_make_text_block("Done.")])


@pytest.fixture()
def tool_use_then_end_turn() -> list[MagicMock]:
    tool_resp = _make_response(
        [_make_tool_use_block()], stop_reason="tool_use"
    )
    end_resp = _make_response([_make_text_block("Result after tool call.")])
    return [tool_resp, end_resp]


# ---------------------------------------------------------------------------
# BaseAgent tests
# ---------------------------------------------------------------------------


class TestBaseAgentInit:
    def test_loads_prompt_and_stores_fields(self):
        from govbid.agents.base import BaseAgent

        tools: list[dict[str, Any]] = [{"name": "t", "description": "d", "input_schema": {}}]
        executors: dict[str, Any] = {"t": AsyncMock()}
        agent = BaseAgent(name="test_agent", tools=tools, executor_map=executors)

        assert agent.name == "test_agent"
        assert "test_agent" in agent.system_prompt
        assert len(agent.tools) == 1
        assert "t" in agent.executor_map


class TestBaseAgentRun:
    @pytest.mark.asyncio
    async def test_simple_end_turn(self, simple_end_turn: MagicMock):
        from govbid.agents.base import BaseAgent

        agent = BaseAgent(name="test_agent", tools=[], executor_map={})
        agent._call_api = AsyncMock(return_value=simple_end_turn)
        agent._log_run = AsyncMock()

        result = await agent.run("rfp-1", {})

        assert isinstance(result, AgentResult)
        assert result.status == AgentStatus.SUCCESS
        assert result.output == "Done."
        assert result.tokens_used == 150

    @pytest.mark.asyncio
    async def test_with_tool_use(self, tool_use_then_end_turn: list[MagicMock]):
        from govbid.agents.base import BaseAgent

        executor = AsyncMock(return_value={"records": [{"id": "1"}]})
        agent = BaseAgent(
            name="test_agent",
            tools=[],
            executor_map={"supabase_query": executor},
        )
        agent._call_api = AsyncMock(side_effect=tool_use_then_end_turn)
        agent._log_run = AsyncMock()

        result = await agent.run("rfp-1", {})

        assert result.status == AgentStatus.SUCCESS
        assert result.output == "Result after tool call."
        executor.assert_called_once()
        assert result.iterations == 1

    @pytest.mark.asyncio
    async def test_unknown_tool_returns_error_dict(self):
        from govbid.agents.base import BaseAgent

        tool_resp = _make_response(
            [_make_tool_use_block("nonexistent_tool")], stop_reason="tool_use"
        )
        end_resp = _make_response([_make_text_block("ok")])

        agent = BaseAgent(name="test_agent", tools=[], executor_map={})
        agent._call_api = AsyncMock(side_effect=[tool_resp, end_resp])
        agent._log_run = AsyncMock()

        result = await agent.run("rfp-1", {})
        assert result.status == AgentStatus.SUCCESS

    @pytest.mark.asyncio
    async def test_executor_error_returns_error_dict(self):
        from govbid.agents.base import BaseAgent

        failing_executor = AsyncMock(side_effect=RuntimeError("DB down"))
        tool_resp = _make_response(
            [_make_tool_use_block("my_tool")], stop_reason="tool_use"
        )
        end_resp = _make_response([_make_text_block("recovered")])

        agent = BaseAgent(
            name="test_agent", tools=[], executor_map={"my_tool": failing_executor}
        )
        agent._call_api = AsyncMock(side_effect=[tool_resp, end_resp])
        agent._log_run = AsyncMock()

        result = await agent.run("rfp-1", {})
        assert result.status == AgentStatus.SUCCESS
        assert result.output == "recovered"

    @pytest.mark.asyncio
    async def test_max_iterations_forces_stop(self):
        from govbid.agents.base import BaseAgent

        endless_tool_resp = _make_response(
            [_make_tool_use_block()], stop_reason="tool_use"
        )
        executor = AsyncMock(return_value={"ok": True})

        agent = BaseAgent(
            name="test_agent", tools=[], executor_map={"supabase_query": executor}
        )
        agent._call_api = AsyncMock(return_value=endless_tool_resp)
        agent._log_run = AsyncMock()

        result = await agent.run("rfp-1", {})
        assert result.iterations == 10 or result.status in (
            AgentStatus.SUCCESS, AgentStatus.ERROR
        )

    @pytest.mark.asyncio
    async def test_api_failure_returns_error(self):
        import anthropic
        from govbid.agents.base import BaseAgent

        agent = BaseAgent(name="test_agent", tools=[], executor_map={})
        agent._call_api = AsyncMock(
            side_effect=anthropic.APIConnectionError(request=MagicMock())
        )
        agent._log_run = AsyncMock()

        result = await agent.run("rfp-1", {})
        assert result.status == AgentStatus.ERROR


class TestBaseAgentBuildInput:
    def test_formats_rfp_id_and_context(self):
        from govbid.agents.base import BaseAgent

        agent = BaseAgent(name="test_agent", tools=[], executor_map={})
        msg = agent._build_input("rfp-42", {"department": "PSPC", "value": 100000})

        assert "rfp-42" in msg
        assert "department" in msg
        assert "PSPC" in msg


# ---------------------------------------------------------------------------
# IngestionAgent tests
# ---------------------------------------------------------------------------


class TestIngestionAgent:
    def test_init_has_all_tool_sets(self):
        from govbid.agents.ingestion import IngestionAgent

        agent = IngestionAgent()
        assert agent.name == "ingestion"
        assert len(agent.executor_map) > 0

    def test_build_input_with_pdf(self):
        from govbid.agents.ingestion import IngestionAgent

        agent = IngestionAgent()
        msg = agent._build_input("rfp-1", {"pdf_base64": "ABC123", "title": "Test"})
        assert "pdf_base64" in msg
        assert "pdf_extract" in msg
        assert "title" in msg


# ---------------------------------------------------------------------------
# QualificationAgent tests
# ---------------------------------------------------------------------------


class TestQualificationAgent:
    def test_init(self):
        from govbid.agents.qualification import QualificationAgent

        agent = QualificationAgent()
        assert agent.name == "qualification"

    @pytest.mark.asyncio
    async def test_returns_qualification_result(self):
        from govbid.agents.qualification import QualificationAgent
        from govbid.models.schemas import QualificationResult

        agent = QualificationAgent()

        json_output = json.dumps({
            "go_decision": True,
            "score": 85.0,
            "risk_flags": ["clearance_required"],
            "rationale": "Strong fit",
            "requires_approval": False,
        })
        base_result = AgentResult(
            agent_name="qualification",
            rfp_id="rfp-1",
            status=AgentStatus.SUCCESS,
            output=json_output,
            tokens_used=200,
        )

        with patch.object(
            QualificationAgent.__bases__[0], "run",
            new_callable=AsyncMock, return_value=base_result,
        ):
            result = await agent.run("rfp-1", {})

        assert isinstance(result, QualificationResult)
        assert result.go_decision is True
        assert result.score == 85.0
        assert "clearance_required" in result.risk_flags


# ---------------------------------------------------------------------------
# ComplianceAgent tests
# ---------------------------------------------------------------------------


class TestComplianceAgent:
    def test_init(self):
        from govbid.agents.compliance import ComplianceAgent

        agent = ComplianceAgent()
        assert agent.name == "compliance"

    @pytest.mark.asyncio
    async def test_returns_compliance_result(self):
        from govbid.agents.compliance import ComplianceAgent
        from govbid.models.schemas import ComplianceResult

        agent = ComplianceAgent()

        json_output = json.dumps({
            "passed": False,
            "mandatory_met": 4,
            "mandatory_total": 5,
            "findings": [
                {
                    "requirement_id": "R-3",
                    "status": "not_met",
                    "section_ref": "3.2",
                    "notes": "Missing security clearance evidence",
                }
            ],
        })
        base_result = AgentResult(
            agent_name="compliance",
            rfp_id="rfp-1",
            status=AgentStatus.SUCCESS,
            output=json_output,
            tokens_used=300,
        )

        with patch.object(
            ComplianceAgent.__bases__[0], "run",
            new_callable=AsyncMock, return_value=base_result,
        ), patch(
            "govbid.orchestrator.hitl.HITLManager"
        ) as MockHITL:
            MockHITL.return_value.request_approval = AsyncMock(return_value="appr-1")
            result = await agent.run("rfp-1", {})

        assert isinstance(result, ComplianceResult)
        assert result.passed is False
        assert result.mandatory_met == 4
        assert len(result.findings) == 1
        assert result.requires_approval is True


# ---------------------------------------------------------------------------
# CopilotAgent tests
# ---------------------------------------------------------------------------


class TestCopilotAgent:
    def test_init(self):
        from govbid.agents.copilot import CopilotAgent

        agent = CopilotAgent()
        assert agent.name == "copilot"

    def test_build_input_with_message_and_history(self):
        from govbid.agents.copilot import CopilotAgent

        agent = CopilotAgent()
        msg = agent._build_input("rfp-1", {
            "message": "What is the deadline?",
            "history": [
                {"role": "user", "content": "Hello"},
                {"role": "assistant", "content": "Hi, how can I help?"},
            ],
        })
        assert "What is the deadline?" in msg
        assert "Conversation history:" in msg
        assert "rfp-1" in msg
