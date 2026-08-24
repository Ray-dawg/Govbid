"""
BaseAgent — the core foundation class that all GovBid AI domain agents inherit from.

Implements the agentic tool-use loop against Anthropic's Messages API with:
  - Automatic system prompt loading from govbid/prompts/{agent_name}.md
  - Tool dispatch via an executor map (tool name -> async function)
  - Retry logic with exponential backoff for transient API errors
  - Timeout protection (max 10 tool-use iterations)
  - Structured run logging to Supabase agent_logs table
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Coroutine

import anthropic

from govbid.models.schemas import AgentResult

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_MODEL = "claude-sonnet-4-20250514"
_MAX_TOKENS = 4096
_MAX_TOOL_ITERATIONS = 10
_MAX_RETRIES = 3
_RETRY_BASE_DELAY = 1.0  # seconds

# Root of the govbid package (two levels up from this file)
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
_PROMPTS_DIR = _PACKAGE_ROOT / "prompts"

# Anthropic API error types that warrant a retry
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 529}

# Type alias matching the executor convention used in govbid/tools/
ExecutorFn = Callable[[dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]


class BaseAgent:
    """Foundation class for all GovBid AI domain agents.

    Subclasses only need to supply a name (matching a prompt file), the tool
    schemas they require, and an executor map that dispatches tool calls to
    async handler functions.

    Example::

        from govbid.tools.supabase_tools import SUPABASE_TOOLS, SUPABASE_EXECUTORS

        class DiscoveryAgent(BaseAgent):
            def __init__(self) -> None:
                super().__init__(
                    name="discovery",
                    tools=SUPABASE_TOOLS,
                    executor_map=SUPABASE_EXECUTORS,
                )
    """

    def __init__(
        self,
        name: str,
        tools: list[dict[str, Any]],
        executor_map: dict[str, ExecutorFn],
    ) -> None:
        """Initialise the agent.

        Args:
            name: Agent identifier. Must correspond to a prompt file at
                ``govbid/prompts/{name}.md``.
            tools: List of Anthropic tool-use JSON schema dicts that this
                agent is allowed to call.
            executor_map: Mapping of tool name to the async function that
                executes it. Keys must match the ``name`` field inside each
                tool schema.
        """
        self.name = name
        self.tools = tools
        self.executor_map = executor_map
        self.system_prompt = self._load_system_prompt(name)
        self.client = anthropic.AsyncAnthropic()  # reads ANTHROPIC_API_KEY from env

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
        """Execute the full agentic loop for a given RFP.

        Builds an initial user message, calls Claude with tools enabled,
        and iterates through tool-use rounds until Claude signals end_turn
        or the iteration limit is reached.

        Args:
            rfp_id: The RFP identifier to process.
            context: Arbitrary key-value context passed from the orchestrator
                (e.g. prior agent outputs, user instructions).

        Returns:
            An ``AgentResult`` with the agent's output, status, and metadata.
        """
        start_time = time.monotonic()
        tokens_used = 0
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": self._build_input(rfp_id, context)},
        ]

        try:
            response = await self._call_api(messages)
            tokens_used += self._count_tokens(response)
            iterations = 0

            while response.stop_reason == "tool_use" and iterations < _MAX_TOOL_ITERATIONS:
                iterations += 1

                # Collect all tool_use blocks from the assistant turn
                assistant_content = response.content
                messages.append({"role": "assistant", "content": assistant_content})

                # Execute each tool call and build tool-result blocks
                tool_results: list[dict[str, Any]] = []
                for block in assistant_content:
                    if block.type == "tool_use":
                        result = await self._execute_tool(block.name, block.input)
                        tool_results.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps(result),
                            }
                        )

                messages.append({"role": "user", "content": tool_results})
                response = await self._call_api(messages)
                tokens_used += self._count_tokens(response)

            # Warn if we hit the iteration ceiling
            if iterations >= _MAX_TOOL_ITERATIONS:
                logger.warning(
                    "[%s] Hit max tool-use iterations (%d) for rfp_id=%s",
                    self.name,
                    _MAX_TOOL_ITERATIONS,
                    rfp_id,
                )

            # Extract the final text output
            output_text = self._extract_text(response)

            result = AgentResult(
                agent_name=self.name,
                rfp_id=rfp_id,
                status="success",
                output=output_text,
                tokens_used=tokens_used,
                iterations=iterations,
            )

        except Exception as exc:
            logger.exception("[%s] Run failed for rfp_id=%s", self.name, rfp_id)
            result = AgentResult(
                agent_name=self.name,
                rfp_id=rfp_id,
                status="error",
                output=str(exc),
                tokens_used=tokens_used,
                iterations=0,
            )

        # Log the run to Supabase (best-effort; never crash the return)
        elapsed = time.monotonic() - start_time
        await self._log_run(rfp_id, result, elapsed, tokens_used)

        return result

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------

    async def _execute_tool(
        self, tool_name: str, tool_input: dict[str, Any]
    ) -> dict[str, Any]:
        """Dispatch a tool call to the matching executor function.

        If the tool name is not found in the executor map, returns a
        descriptive error dict instead of raising — this lets Claude see the
        error and adjust its behaviour.

        Args:
            tool_name: The name of the tool being invoked.
            tool_input: The parsed input arguments for the tool.

        Returns:
            A dict containing the tool result or an error description.
        """
        executor = self.executor_map.get(tool_name)
        if executor is None:
            logger.error(
                "[%s] Unknown tool requested: %s", self.name, tool_name
            )
            return {
                "error": f"Tool '{tool_name}' is not available. "
                f"Available tools: {', '.join(sorted(self.executor_map.keys()))}"
            }

        try:
            logger.debug(
                "[%s] Executing tool %s with input keys: %s",
                self.name,
                tool_name,
                list(tool_input.keys()),
            )
            result = await executor(tool_input)
            return result
        except Exception as exc:
            logger.exception(
                "[%s] Tool execution error for %s", self.name, tool_name
            )
            return {"error": f"Tool '{tool_name}' failed: {exc}"}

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
        """Log the completed agent run to the Supabase ``agent_logs`` table.

        This is best-effort — errors are logged but never propagated so
        they cannot interfere with returning results to the caller.

        Args:
            rfp_id: The RFP identifier.
            result: The final ``AgentResult``.
            elapsed_seconds: Wall-clock time for the run.
            tokens_used: Total tokens consumed (input + output).
        """
        try:
            from govbid.tools.supabase_tools import execute_supabase_insert

            await execute_supabase_insert(
                {
                    "table": "agent_logs",
                    "records": [
                        {
                            "agent_name": self.name,
                            "rfp_id": rfp_id,
                            "status": result.status,
                            "output_preview": (result.output or "")[:500],
                            "tokens_used": tokens_used,
                            "duration_seconds": round(elapsed_seconds, 2),
                            "iterations": result.iterations,
                        }
                    ],
                }
            )
        except Exception:
            logger.warning(
                "[%s] Failed to log run to agent_logs for rfp_id=%s",
                self.name,
                rfp_id,
                exc_info=True,
            )

    # ------------------------------------------------------------------
    # Anthropic API helpers
    # ------------------------------------------------------------------

    async def _call_api(
        self, messages: list[dict[str, Any]]
    ) -> anthropic.types.Message:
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

        for attempt in range(_MAX_RETRIES):
            try:
                response = await self.client.messages.create(
                    model=_MODEL,
                    max_tokens=_MAX_TOKENS,
                    system=self.system_prompt,
                    tools=self.tools,
                    messages=messages,
                )
                return response

            except anthropic.APIStatusError as exc:
                last_exc = exc
                if exc.status_code in _RETRYABLE_STATUS_CODES:
                    delay = _RETRY_BASE_DELAY * (2 ** attempt)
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
                delay = _RETRY_BASE_DELAY * (2 ** attempt)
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
            raise FileNotFoundError(
                f"System prompt not found for agent '{name}': {prompt_path}"
            )
        return prompt_path.read_text(encoding="utf-8")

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
