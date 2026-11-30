"""
IngestionAgent — processes RFP PDFs or scraped opportunities.

Extracts content from PDF documents, generates embeddings for semantic
search, and stores structured RFP data in PostgreSQL.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from govbid.agents.base import BaseAgent
from govbid.tools.registry import build_toolset

logger = logging.getLogger(__name__)

# A tender PDF is never pasted into a prompt: real ones run to hundreds of kilobytes (the one the tests
# record is 780 KB) and would exceed the context window or cost a fortune. Tender documents are
# downloaded, stored and read by ``govbid.documents`` (no model involved). This ceiling only leaves
# room for a short snippet handed to the PDF tools.
MAX_INLINE_PDF_CHARS = 30_000


class IngestionAgent(BaseAgent):
    """Ingests RFP documents by extracting, embedding, and storing content."""

    def __init__(self) -> None:
        tools, executors, access = build_toolset("ingestion")
        super().__init__(name="ingestion", tools=tools, executor_map=executors, tool_access=access)

    def _build_input(self, rfp_id: str, context: dict[str, Any]) -> str:
        """Build input message, including PDF data or scrape URL if available.

        If ``context`` contains a ``pdf_base64`` key the agent is instructed
        to extract from the embedded PDF.  If ``scrape_url`` is present the
        agent is pointed at the remote document instead.
        """
        parts = [f"RFP ID: {rfp_id}"]

        if "pdf_base64" in context:
            if len(str(context["pdf_base64"])) > MAX_INLINE_PDF_CHARS:
                raise ValueError(
                    "this PDF is too large to put in a prompt; add it as a tender document "
                    "(govbid.documents) and let the document reader extract its text"
                )
            parts.append(
                "A PDF document has been provided as base64-encoded data. "
                "Use the pdf_extract tool to process it."
            )
            parts.append(f"pdf_base64: {context['pdf_base64']}")
        elif "scrape_url" in context:
            parts.append(
                "An RFP opportunity URL has been provided. "
                "Scrape and ingest the content from this source."
            )
            parts.append(f"scrape_url: {context['scrape_url']}")

        # Include any remaining context (e.g. title, department hints)
        for key, value in context.items():
            if key in ("pdf_base64", "scrape_url"):
                continue
            if isinstance(value, (dict, list)):
                parts.append(f"{key}:\n{json.dumps(value, indent=2, default=str)}")
            else:
                parts.append(f"{key}: {value}")

        return "\n\n".join(parts)
