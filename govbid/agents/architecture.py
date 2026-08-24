"""
ArchitectureAgent — designs proposal structure for an RFP.

Analyses requirements, evaluation criteria, and RFP metadata to produce
a structured proposal outline with section ordering and page allocations.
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


class ArchitectureAgent(BaseAgent):
    """Designs the proposal structure given RFP requirements and eval criteria."""

    def __init__(self) -> None:
        tools = SUPABASE_TOOLS + EMBED_TOOLS
        executors = {**SUPABASE_EXECUTORS, **EMBED_EXECUTORS}
        super().__init__(name="architecture", tools=tools, executor_map=executors)

    # ------------------------------------------------------------------
    # Custom input formatting
    # ------------------------------------------------------------------

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Include requirements, evaluation criteria, and RFP metadata."""
        parts = [f"RFP ID: {rfp_id}"]

        if "rfp_metadata" in context:
            parts.append(
                f"RFP Metadata:\n{json.dumps(context['rfp_metadata'], indent=2, default=str)}"
            )

        if "requirements" in context:
            parts.append(
                f"Requirements:\n{json.dumps(context['requirements'], indent=2, default=str)}"
            )

        if "evaluation_criteria" in context:
            parts.append(
                f"Evaluation Criteria:\n{json.dumps(context['evaluation_criteria'], indent=2, default=str)}"
            )

        # Pass through any remaining context keys
        for key, value in context.items():
            if key in ("rfp_metadata", "requirements", "evaluation_criteria"):
                continue
            if isinstance(value, (dict, list)):
                parts.append(f"{key}:\n{json.dumps(value, indent=2, default=str)}")
            else:
                parts.append(f"{key}: {value}")

        return "\n\n".join(parts)
