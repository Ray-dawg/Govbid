"""
BaseAgent — the core foundation class that all GovBid AI domain agents inherit from.

Implements the agentic tool-use loop against Anthropic's Messages API with:
  - Automatic system prompt loading from govbid/prompts/{agent_name}.md
  - Tool dispatch via an executor map (tool name -> async function)
  - Retry logic with exponential backoff for transient API errors
  - A hard ceiling on tool-use iterations (reaching it is an ERROR, never a success)
  - Fail-closed stop reasons: a truncated, refused or otherwise abnormal response is an error
  - Kill switch + token/spend budgets checked before every model call; usage is recorded
  - Every tool call (request AND outcome) and every model call is written to the append-only
    audit log; if the audit write fails the run stops
  - Optional terminal ``submit_result`` tool: structured output is validated against a pydantic
    model and prose is never parsed
  - A shared safety preamble (tender text is untrusted data) is prepended to every prompt
  - Structured run logging to the agent_logs table (via govbid.repo.audit)

The model id and API key come from configuration (``LLM_MODEL`` / ``ANTHROPIC_API_KEY``); an
agent refuses to be constructed without them. Nothing here hard-codes a model.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from govbid.config import get_settings
from govbid.models.schemas import AgentResult
from govbid.repo import audit as audit_repo
from govbid.safety import audit as safety_audit
from govbid.safety import controls
from govbid.tools.framework import (
    ToolExecutionError,
    ToolInputError,
    current_run,
    new_run_context,
    run_scope,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_MAX_TOOL_ITERATIONS = 10
_MAX_RETRIES = 3
_RETRY_BASE_DELAY = 1.0  # seconds

# Root of the govbid package (two levels up from this file)
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
_PROMPTS_DIR = _PACKAGE_ROOT / "prompts"

# Anthropic API error types that warrant a retry
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 529}

# Stop reasons that mean "the model finished normally". Anything else (max_tokens, refusal,
# pause_turn, ...) is treated as a failed run.
_NORMAL_STOP_REASONS = {"end_turn", "stop_sequence"}

# A tool result bigger than this is refused instead of silently truncated.
_MAX_TOOL_RESULT_CHARS = 60_000

SUBMIT_TOOL_NAME = "submit_result"

# Type alias matching the executor convention used in govbid/tools/
ExecutorFn = Callable[[dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]


class BaseAgent:
    """Foundation class for all GovBid AI domain agents.

    Subclasses only need to supply a name (matching a prompt file), the tool
    schemas they require, and an executor map that dispatches tool calls to
    async handler functions.

    Example::

        from govbid.tools.registry import build_toolset

        class DiscoveryAgent(BaseAgent):
            def __init__(self) -> None:
                tools, executors, access = build_toolset("discovery")  # policy table
                super().__init__(
                    name="discovery", tools=tools, executor_map=executors, tool_access=access
                )
    """

    def __init__(
        self,
        name: str,
        tools: list[dict[str, Any]],
        executor_map: dict[str, ExecutorFn],
        *,
        tool_access: dict[str, str] | None = None,
        output_model: type[BaseModel] | None = None,
    ) -> None:
        """Initialise the agent.

        Args:
            name: Agent identifier. Must correspond to a prompt file at
                ``govbid/prompts/{name}.md``.
            tools: Anthropic tool-use JSON schema dicts this agent may call.
            executor_map: Mapping of tool name to the async function that executes it.
            tool_access: Optional ``name -> "read" | "write"`` map used in the audit trail.
            output_model: When given, the agent must finish by calling the terminal
                ``submit_result`` tool with input that validates against this model. Free text
                is never parsed into a result.
        """
        self.name = name
        self.output_model = output_model
        self.tools = list(tools)
        if output_model is not None:
            schema = output_model.model_json_schema()
            schema.pop("title", None)
            self.tools.append(
                {
                    "name": SUBMIT_TOOL_NAME,
                    "description": (
                        "Submit your final structured result. Call this exactly once, last. "
                        "Your task is not complete until this call is accepted."
                    ),
                    "input_schema": schema,
                }
            )
        self.executor_map = executor_map
        self.tool_access = tool_access or {}
        self.system_prompt = self._load_system_prompt(name)
        settings = get_settings()
        api_key, self.model = settings.require_llm()  # raises ConfigError if unset
        self.max_tokens = settings.LLM_MAX_TOKENS
        self.client = anthropic.AsyncAnthropic(api_key=api_key)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
        """Execute the full agentic loop for a given RFP.

        Fail closed: every abnormal ending (kill switch, exhausted budget, failed audit write,
        failed tool, truncated or refused response, iteration ceiling, missing structured
        result) produces ``status="error"``. A run is a success only if the model finished
        normally and, where an ``output_model`` is required, submitted a valid result.
        """
        start_time = time.monotonic()
        tokens_used = 0
        iterations = 0
        submitted: dict[str, Any] | None = None
        ctx = new_run_context(self.name, rfp_id or None)
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": self._build_input(rfp_id, context)},
        ]

        try:
            with run_scope(ctx):
                response = await self._call_api(messages)
                tokens_used += self._count_tokens(response)

                while response.stop_reason == "tool_use" and iterations < _MAX_TOOL_ITERATIONS:
                    iterations += 1
                    assistant_content = response.content
                    messages.append({"role": "assistant", "content": assistant_content})

                    tool_results: list[dict[str, Any]] = []
                    for block in assistant_content:
                        if block.type != "tool_use":
                            continue
                        if block.name == SUBMIT_TOOL_NAME and self.output_model is not None:
                            content, accepted = await self._accept_submission(block.input)
                            if accepted is not None:
                                submitted = accepted
                        else:
                            content = await self._execute_tool(block.name, block.input)
                        tool_results.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps(content, default=str),
                            }
                        )

                    if submitted is not None:
                        break  # accepted: the run is complete, no further model call is made
                    messages.append({"role": "user", "content": tool_results})
                    response = await self._call_api(messages)
                    tokens_used += self._count_tokens(response)

                if submitted is None:
                    if response.stop_reason == "tool_use":
                        raise ToolExecutionError(
                            f"hit the tool-use iteration ceiling ({_MAX_TOOL_ITERATIONS}) "
                            "without finishing"
                        )
                    if response.stop_reason not in _NORMAL_STOP_REASONS:
                        raise ToolExecutionError(
                            f"model stopped abnormally (stop_reason={response.stop_reason!r}); "
                            "the response is incomplete and was discarded"
                        )
                    if self.output_model is not None:
                        raise ToolExecutionError(
                            f"the model finished without calling {SUBMIT_TOOL_NAME}; "
                            "no structured result was produced"
                        )

                output_text = self._extract_text(response) if submitted is None else ""
                result = AgentResult(
                    agent_name=self.name,
                    rfp_id=rfp_id,
                    status="success",
                    output=output_text,
                    data=submitted or {},
                    tokens_used=tokens_used,
                    iterations=iterations,
                )

        except Exception as exc:
            logger.exception("[%s] Run failed for rfp_id=%s", self.name, rfp_id)
            result = AgentResult(
                agent_name=self.name,
                rfp_id=rfp_id,
                status="error",
                output=f"{type(exc).__name__}: {exc}",
                errors=[f"{type(exc).__name__}: {exc}"],
                tokens_used=tokens_used,
                iterations=iterations,
            )

        # Audit the run. Raises on failure: an unaudited run must not look successful.
        elapsed = time.monotonic() - start_time
        await self._log_run(rfp_id, result, elapsed, tokens_used)

        return result

    # ------------------------------------------------------------------
    # Structured output
    # ------------------------------------------------------------------

    async def _accept_submission(
        self, raw: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Validate a ``submit_result`` call. Returns ``(tool_result, accepted_or_None)``."""
        assert self.output_model is not None
        try:
            parsed = self.output_model.model_validate(raw)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'result'}: {e['msg']}"
                for e in exc.errors()
            )
            await self._audit_tool(
                SUBMIT_TOOL_NAME, "write", raw, "rejected", {"validation_errors": problems}
            )
            return {
                "error": f"submit_result rejected: {problems}. Fix the fields and call it again."
            }, None
        accepted = parsed.model_dump(mode="json")
        await self._audit_tool(SUBMIT_TOOL_NAME, "write", raw, "accepted", {})
        return {"status": "accepted"}, accepted

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------

    async def _audit_tool(
        self,
        tool_name: str,
        access: str,
        tool_input: Any,
        phase: str,
        extra: dict[str, Any],
    ) -> None:
        ctx = current_run()
        await safety_audit.record(
            "tool_call",
            f"agent:{self.name}",
            rfp_id=ctx.rfp_id,
            subject=tool_name,
            detail={
                "run_id": ctx.run_id,
                "access": access,
                "phase": phase,
                "input": safety_audit.clip(tool_input, 1500),
                **extra,
            },
        )

    async def _execute_tool(self, tool_name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a tool call.

        * unknown tool / invalid input (``ToolInputError``): reported back to the model, audited
        * anything else raised by the tool: the run is aborted (the exception propagates)
        * every call is audited BEFORE it runs and again with its outcome; if the audit write
          fails the tool is not run / the run stops.
        """
        await controls.assert_running()  # the kill switch is checked before every tool, too
        executor = self.executor_map.get(tool_name)
        access = self.tool_access.get(tool_name, "unknown")
        if executor is None:
            logger.error("[%s] Unknown tool requested: %s", self.name, tool_name)
            await self._audit_tool(
                tool_name, access, tool_input, "denied", {"reason": "not_available"}
            )
            return {
                "error": f"Tool '{tool_name}' is not available. "
                f"Available tools: {', '.join(sorted(self.executor_map.keys()))}"
            }

        await self._audit_tool(tool_name, access, tool_input, "requested", {})
        try:
            result = await executor(tool_input)
        except ToolInputError as exc:
            await self._audit_tool(
                tool_name, access, tool_input, "rejected_input", {"error": str(exc)}
            )
            return {"error": str(exc)}
        except Exception as exc:
            await self._audit_tool(
                tool_name, access, tool_input, "failed", {"error": f"{type(exc).__name__}: {exc}"}
            )
            raise

        encoded = json.dumps(result, default=str)
        if len(encoded) > _MAX_TOOL_RESULT_CHARS:
            await self._audit_tool(
                tool_name, access, tool_input, "rejected_input", {"error": "result too large"}
            )
            return {
                "error": f"Tool '{tool_name}' produced {len(encoded)} characters, which exceeds "
                f"the {_MAX_TOOL_RESULT_CHARS} limit. Narrow the request (filters, limit, offset)."
            }
        await self._audit_tool(
            tool_name,
            access,
            tool_input,
            "completed",
            {"output": safety_audit.preview(result, 600)},
        )
        return result

    # ------------------------------------------------------------------
    # Message building
    # ------------------------------------------------------------------

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Build the initial user message content from the RFP ID and context.

        Args:
            rfp_id: The RFP identifier.
            context: Arbitrary orchestrator context.

        Returns:
            A formatted string suitable for the user message.
        """
        parts = [f"RFP ID: {rfp_id}"]
        for key, value in context.items():
            if isinstance(value, (dict, list)):
                parts.append(f"{key}:\n{json.dumps(value, indent=2, default=str)}")
            else:
                parts.append(f"{key}: {value}")
        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    async def _log_run(
        self,
        rfp_id: str,
        result: AgentResult,
        elapsed_seconds: float,
        tokens_used: int,
    ) -> None:
        """Write the run to ``agent_logs``. Raises on failure: no silent audit gaps."""
        failed = result.status == "error"
        await audit_repo.log_agent_run(
            agent_name=self.name,
            rfp_id=rfp_id,
            action="agent_run",
            status="failed" if failed else "completed",
            input_summary=f"rfp_id={rfp_id}",
            output_summary=None if failed else (result.output or ""),
            error_message=(result.output or "")[:2000] if failed else None,
            duration_ms=int(elapsed_seconds * 1000),
            token_count=tokens_used,
        )

    # ------------------------------------------------------------------
    # Anthropic API helpers
    # ------------------------------------------------------------------

    async def _call_api(self, messages: list[dict[str, Any]]) -> anthropic.types.Message:
        """Call the Anthropic Messages API with retry logic.

        Retries up to ``_MAX_RETRIES`` times with exponential backoff for
        rate-limit (429) and server (5xx) errors.

        Args:
            messages: The conversation messages list.

        Returns:
            The API response ``Message`` object.

        Raises:
            anthropic.APIError: If all retry attempts are exhausted.
        """
        last_exc: Exception | None = None
        ctx = current_run()
        # Raises KillSwitchEngaged / BudgetExceeded: no model call is made (and none is retried).
        await controls.assert_can_spend(ctx.rfp_id)

        for attempt in range(_MAX_RETRIES):
            try:
                response = await self.client.messages.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    system=self.system_prompt,
                    tools=self.tools,
                    messages=messages,
                )
                await self._record_call(ctx.rfp_id, response)
                return response

            except anthropic.APIStatusError as exc:
                last_exc = exc
                if exc.status_code in _RETRYABLE_STATUS_CODES:
                    delay = _RETRY_BASE_DELAY * (2**attempt)
                    logger.warning(
                        "[%s] API error %d on attempt %d/%d, retrying in %.1fs: %s",
                        self.name,
                        exc.status_code,
                        attempt + 1,
                        _MAX_RETRIES,
                        delay,
                        exc.message,
                    )
                    await asyncio.sleep(delay)
                else:
                    # Non-retryable status (e.g. 400, 401) — fail immediately
                    raise

            except anthropic.APIConnectionError as exc:
                last_exc = exc
                delay = _RETRY_BASE_DELAY * (2**attempt)
                logger.warning(
                    "[%s] Connection error on attempt %d/%d, retrying in %.1fs: %s",
                    self.name,
                    attempt + 1,
                    _MAX_RETRIES,
                    delay,
                    exc,
                )
                await asyncio.sleep(delay)

        # All retries exhausted
        raise last_exc  # type: ignore[misc]

    async def _record_call(self, rfp_id: str | None, response: anthropic.types.Message) -> None:
        """Ledger + audit for one model call. Raises if either write fails."""
        usage = response.usage
        input_tokens = int(usage.input_tokens or 0)
        output_tokens = int(usage.output_tokens or 0)
        await controls.record_usage(
            agent_name=self.name,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            rfp_id=rfp_id,
        )
        await safety_audit.record(
            "llm_call",
            f"agent:{self.name}",
            rfp_id=rfp_id,
            subject=self.model,
            detail={
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "stop_reason": response.stop_reason,
            },
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _load_system_prompt(name: str) -> str:
        """Load the system prompt markdown file for the given agent name.

        Args:
            name: Agent name (e.g. ``"discovery"``). The file is expected at
                ``govbid/prompts/{name}.md``.

        Returns:
            The prompt file contents as a string.

        Raises:
            FileNotFoundError: If the prompt file does not exist.
        """
        prompt_path = _PROMPTS_DIR / f"{name}.md"
        if not prompt_path.exists():
            raise FileNotFoundError(f"System prompt not found for agent '{name}': {prompt_path}")
        preamble = (_PROMPTS_DIR / "_safety.md").read_text(encoding="utf-8")
        return preamble + prompt_path.read_text(encoding="utf-8")

    @staticmethod
    def _extract_text(response: anthropic.types.Message) -> str:
        """Extract concatenated text from an API response's content blocks.

        Args:
            response: The Anthropic ``Message`` object.

        Returns:
            All text blocks joined with newlines, or an empty string if none.
        """
        parts: list[str] = []
        for block in response.content:
            if hasattr(block, "text"):
                parts.append(block.text)
        return "\n".join(parts)

    @staticmethod
    def _count_tokens(response: anthropic.types.Message) -> int:
        """Sum input and output token usage from an API response.

        Args:
            response: The Anthropic ``Message`` object.

        Returns:
            Total tokens consumed (input + output).
        """
        usage = response.usage
        return (usage.input_tokens or 0) + (usage.output_tokens or 0)
