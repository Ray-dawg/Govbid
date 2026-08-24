"""
AwardIntelAgent — builds intelligence packages from historical awards.

Queries past contract awards by department and NAICS code, performs
semantic search against award descriptions, and assembles competitor
intelligence for bid strategy.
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


class AwardIntelAgent(BaseAgent):
    """Gathers competitive intelligence from historical award data."""

    def __init__(self) -> None:
        tools = SUPABASE_TOOLS + EMBED_TOOLS
        executors = {**SUPABASE_EXECUTORS, **EMBED_EXECUTORS}
        super().__init__(name="award_intel", tools=tools, executor_map=executors)

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Build input with department, NAICS code, and RFP details."""
        parts = [f"RFP ID: {rfp_id}"]

        # Surface key fields the agent needs for targeted award queries
        if "department" in context:
            parts.append(f"Department: {context['department']}")
        if "naics_code" in context:
            parts.append(f"NAICS Code: {context['naics_code']}")
        if "rfp_title" in context:
            parts.append(f"RFP Title: {context['rfp_title']}")
        if "rfp_description" in context:
            parts.append(f"RFP Description: {context['rfp_description']}")

        # Include remaining context
        for key, value in context.items():
            if key in ("department", "naics_code", "rfp_title", "rfp_description"):
                continue
            if isinstance(value, (dict, list)):
                parts.append(f"{key}:\n{json.dumps(value, indent=2, default=str)}")
            else:
                parts.append(f"{key}: {value}")

        return "\n\n".join(parts)
