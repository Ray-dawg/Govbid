"""
PricingAgent — builds pricing models with benchmark data.

Queries historical awards and internal cost data to construct
competitive pricing strategies for bid proposals.  Uses semantic
search to find comparable contracts and Supabase for rate lookups.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.tools import (
    EMBED_EXECUTORS,
    EMBED_TOOLS,
    PRICING_EXECUTORS,
    PRICING_TOOLS,
    SUPABASE_EXECUTORS,
    SUPABASE_TOOLS,
)

logger = logging.getLogger(__name__)


class PricingAgent(BaseAgent):
    """Builds pricing models and competitive cost estimates for bids."""

    def __init__(self) -> None:
        tools = SUPABASE_TOOLS + EMBED_TOOLS + PRICING_TOOLS
        executors = {**SUPABASE_EXECUTORS, **EMBED_EXECUTORS, **PRICING_EXECUTORS}
        super().__init__(name="pricing", tools=tools, executor_map=executors)

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Build input with requirements, NAICS code, and department info.

        The pricing agent needs structured requirements to cost each
        line item, plus department and NAICS context for benchmark
        comparisons against historical awards.
        """
        parts = [f"RFP ID: {rfp_id}"]

        # Key fields for pricing benchmarks
        if "naics_code" in context:
            parts.append(f"NAICS Code: {context['naics_code']}")
        if "department" in context:
            parts.append(f"Department: {context['department']}")
        if "estimated_value" in context:
            parts.append(f"Estimated Value: {context['estimated_value']}")

        # Structured requirements are the primary pricing input
        if "requirements" in context:
            reqs = context["requirements"]
            if isinstance(reqs, list):
                parts.append(f"Requirements ({len(reqs)} items):")
                parts.append(json.dumps(reqs, indent=2, default=str))
            else:
                parts.append(f"Requirements: {reqs}")

        # Include remaining context
        for key, value in context.items():
            if key in ("naics_code", "department", "estimated_value", "requirements"):
                continue
            if isinstance(value, (dict, list)):
                parts.append(f"{key}:\n{json.dumps(value, indent=2, default=str)}")
            else:
                parts.append(f"{key}: {value}")

        return "\n\n".join(parts)
