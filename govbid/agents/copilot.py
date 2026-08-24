"""
CopilotAgent — interactive AI assistant for the GovBid dashboard.

Unlike pipeline agents, the copilot takes a user chat ``message`` instead
of processing a pipeline stage.  It returns the assistant's text response
directly for streaming to the frontend.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.models.schemas import AgentResult
from govbid.tools import (
    EMBED_EXECUTORS,
    EMBED_TOOLS,
    SUPABASE_EXECUTORS,
    SUPABASE_TOOLS,
)

logger = logging.getLogger(__name__)


class CopilotAgent(BaseAgent):
    """Interactive assistant that answers user questions about bids."""

    def __init__(self) -> None:
        tools = SUPABASE_TOOLS + EMBED_TOOLS
        executors = {**SUPABASE_EXECUTORS, **EMBED_EXECUTORS}
        super().__init__(name="copilot", tools=tools, executor_map=executors)

    # ------------------------------------------------------------------
    # Custom input formatting
    # ------------------------------------------------------------------

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Format the user's chat message with optional conversation history."""
        parts: list[str] = []

        # Conversation history (prior turns) for continuity
        history = context.get("history", [])
        if history:
            parts.append("Conversation history:")
            for turn in history:
                role = turn.get("role", "user")
                text = turn.get("content", "")
                parts.append(f"  [{role}]: {text}")
            parts.append("")  # blank line separator

        # Current user message
        message = context.get("message", "")
        parts.append(f"User message: {message}")

        # Optional active RFP context
        if rfp_id:
            parts.append(f"\nActive RFP ID: {rfp_id}")

        return "\n".join(parts)

    # ------------------------------------------------------------------
    # Overridden run — return text response directly
    # ------------------------------------------------------------------

    async def run(self, rfp_id: str, context: dict[str, Any]) -> AgentResult:
        """Run the copilot and return the assistant's text response."""
        result = await super().run(rfp_id, context)

        # For the copilot, the output text IS the response to the user.
        # Ensure status reflects a clean conversational turn.
        logger.info(
            "[copilot] Responded to message for rfp_id=%s (%d tokens)",
            rfp_id,
            result.tokens_used,
        )
        return result
