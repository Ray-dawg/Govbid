"""
DecomposerAgent — breaks an RFP into structured requirements.

Reads ingested RFP content (metadata and chunked text), identifies
mandatory, rated, and informational requirements, and stores them
as structured records in Supabase.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.tools import (
    EMBED_EXECUTORS,
    EMBED_TOOLS,
    PDF_EXECUTORS,
    PDF_TOOLS,
    SUPABASE_EXECUTORS,
    SUPABASE_TOOLS,
)

logger = logging.getLogger(__name__)


class DecomposerAgent(BaseAgent):
    """Decomposes an RFP into structured, categorised requirements."""

    def __init__(self) -> None:
        tools = SUPABASE_TOOLS + EMBED_TOOLS + PDF_TOOLS
        executors = {**SUPABASE_EXECUTORS, **EMBED_EXECUTORS, **PDF_EXECUTORS}
        super().__init__(name="decomposer", tools=tools, executor_map=executors)

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Build input with RFP metadata and any pre-existing text chunks.

        The decomposer benefits from seeing the full RFP metadata
        alongside previously-chunked content so it can cross-reference
        section headers with requirement text.
        """
        parts = [f"RFP ID: {rfp_id}"]

        # Surface RFP metadata prominently
        if "rfp_metadata" in context:
            meta = context["rfp_metadata"]
            if isinstance(meta, dict):
                parts.append(f"RFP Metadata:\n{json.dumps(meta, indent=2, default=str)}")
            else:
                parts.append(f"RFP Metadata: {meta}")

        # Include existing text chunks for cross-referencing
        if "chunks" in context:
            chunks = context["chunks"]
            if isinstance(chunks, list):
                parts.append(f"Existing Chunks ({len(chunks)} total):")
                for i, chunk in enumerate(chunks[:20], 1):
                    text = chunk if isinstance(chunk, str) else json.dumps(chunk, default=str)
                    parts.append(f"  Chunk {i}: {text[:300]}")
            else:
                parts.append(f"Chunks: {chunks}")

        # Include remaining context
        for key, value in context.items():
            if key in ("rfp_metadata", "chunks"):
                continue
            if isinstance(value, (dict, list)):
                parts.append(f"{key}:\n{json.dumps(value, indent=2, default=str)}")
            else:
                parts.append(f"{key}: {value}")

        return "\n\n".join(parts)
