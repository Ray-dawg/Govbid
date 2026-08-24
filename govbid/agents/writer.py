"""
WriterAgent — drafts proposal sections using semantic retrieval.

Processes multiple proposal sections, each with its own instructions,
page budget, and related requirements.  Uses embedding search to pull
in relevant past-performance and knowledge-base content.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.tools import (
    EMBED_EXECUTORS,
    EMBED_TOOLS,
    SUPABASE_EXECUTORS,
    SUPABASE_TOOLS,
)

logger = logging.getLogger(__name__)


class WriterAgent(BaseAgent):
    """Drafts proposal sections with semantic retrieval support."""

    def __init__(self) -> None:
        tools = SUPABASE_TOOLS + EMBED_TOOLS
        executors = {**SUPABASE_EXECUTORS, **EMBED_EXECUTORS}
        super().__init__(name="writer", tools=tools, executor_map=executors)

    # ------------------------------------------------------------------
    # Custom input formatting
    # ------------------------------------------------------------------

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Include section list, per-section instructions, page budgets, and requirements."""
        parts = [f"RFP ID: {rfp_id}"]

        # Section list with instructions and page budgets
        sections = context.get("sections", [])
        if sections:
            section_block = "Sections to draft:\n"
            for idx, section in enumerate(sections, 1):
                title = section.get("title", f"Section {idx}")
                page_budget = section.get("page_budget", "N/A")
                instructions = section.get("instructions", "")
                section_block += (
                    f"\n--- Section {idx}: {title} ---\n"
                    f"Page budget: {page_budget}\n"
                    f"Instructions: {instructions}\n"
                )
                # Per-section requirements
                reqs = section.get("requirements", [])
                if reqs:
                    section_block += (
                        f"Related requirements:\n{json.dumps(reqs, indent=2, default=str)}\n"
                    )
            parts.append(section_block)

        # Global requirements context
        if "requirements" in context:
            parts.append(
                f"All Requirements:\n{json.dumps(context['requirements'], indent=2, default=str)}"
            )

        # Pass through remaining context
        for key, value in context.items():
            if key in ("sections", "requirements"):
                continue
            if isinstance(value, (dict, list)):
                parts.append(f"{key}:\n{json.dumps(value, indent=2, default=str)}")
            else:
                parts.append(f"{key}: {value}")

        return "\n\n".join(parts)
