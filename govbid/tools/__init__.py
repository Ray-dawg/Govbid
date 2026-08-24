"""Tool schemas and executors for GovBid AI agent system.

Each tool module exports:
- *_TOOLS: list of Anthropic tool-use JSON schemas
- *_EXECUTORS: dict mapping tool name -> async executor function
"""

from govbid.tools.pdf_tools import PDF_EXECUTORS, PDF_TOOLS
from govbid.tools.embed_tools import EMBED_EXECUTORS, EMBED_TOOLS
from govbid.tools.supabase_tools import SUPABASE_EXECUTORS, SUPABASE_TOOLS
from govbid.tools.pricing_tools import PRICING_EXECUTORS, PRICING_TOOLS
from govbid.tools.assembly_tools import ASSEMBLY_EXECUTORS, ASSEMBLY_TOOLS

# Master registry of all available tools
ALL_TOOLS: list[dict] = (
    PDF_TOOLS + EMBED_TOOLS + SUPABASE_TOOLS + PRICING_TOOLS + ASSEMBLY_TOOLS
)
ALL_EXECUTORS: dict = {
    **PDF_EXECUTORS,
    **EMBED_EXECUTORS,
    **SUPABASE_EXECUTORS,
    **PRICING_EXECUTORS,
    **ASSEMBLY_EXECUTORS,
}

__all__ = [
    "ALL_TOOLS",
    "ALL_EXECUTORS",
    "PDF_TOOLS",
    "PDF_EXECUTORS",
    "EMBED_TOOLS",
    "EMBED_EXECUTORS",
    "SUPABASE_TOOLS",
    "SUPABASE_EXECUTORS",
    "PRICING_TOOLS",
    "PRICING_EXECUTORS",
    "ASSEMBLY_TOOLS",
    "ASSEMBLY_EXECUTORS",
]
