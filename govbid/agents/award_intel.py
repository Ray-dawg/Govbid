"""
AwardIntelAgent: builds an advisory intelligence package from historical awards.

Queries past contract awards by department and NAICS code, performs semantic search against award
descriptions, and assembles competitor intelligence for a person to read.

It is read-only (see ``tools/registry.py``), it can only finish by submitting a validated
``IntelligencePackage`` (free text is never parsed), and nothing reads its output back into drafting,
pricing or a bid / no-bid decision. The orchestrator runs it after a bid is submitted
(``govbid.tracking.intel``); it is not a pipeline stage.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.models.schemas import IntelligencePackage
from govbid.tools.registry import build_toolset

logger = logging.getLogger(__name__)


class AwardIntelAgent(BaseAgent):
    """Gathers competitive intelligence from historical award data."""

    def __init__(self) -> None:
        tools, executors, access = build_toolset("award_intel")
        super().__init__(
            name="award_intel",
            tools=tools,
            executor_map=executors,
            tool_access=access,
            output_model=IntelligencePackage,
        )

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
