"""
Anthropic tool-use schemas and executor functions for embedding operations.

Defines JSON schemas for Claude tool-use and async executor functions that
call the embed_service directly as Python imports. Each executor converts
service results to plain dicts suitable for tool-use responses.
"""

from __future__ import annotations

import logging
from typing import Any

from govbid.services.embed_service import (
    batch_embed,
    generate_embedding,
    similarity_search,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool schemas (Anthropic tool-use format)
# ---------------------------------------------------------------------------

EMBED_TEXT_SCHEMA: dict[str, Any] = {
    "name": "embed_text",
    "description": (
        "Generate an embedding vector for a single text string. "
        "Returns the vector, model name, dimensions, and token count."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "description": "The text to generate an embedding for.",
            },
        },
        "required": ["text"],
    },
}

EMBED_BATCH_SCHEMA: dict[str, Any] = {
    "name": "embed_batch",
    "description": (
        "Generate embedding vectors for multiple texts in batches. "
        "Returns a list of vectors and the total count."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "texts": {
                "type": "array",
                "items": {"type": "string"},
                "description": "List of text strings to embed.",
            },
            "batch_size": {
                "type": "integer",
                "description": (
                    "Maximum number of texts per API call. Defaults to 100."
                ),
                "default": 100,
            },
        },
        "required": ["texts"],
    },
}

EMBED_SEARCH_SCHEMA: dict[str, Any] = {
    "name": "embed_search",
    "description": (
        "Search for similar records in a Supabase table using semantic "
        "similarity (pgvector cosine distance). Returns matching records "
        "ranked by similarity score."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Natural-language query to search for.",
            },
            "table": {
                "type": "string",
                "description": "The Supabase table containing embeddings.",
            },
            "match_count": {
                "type": "integer",
                "description": (
                    "Maximum number of results to return. Defaults to 10."
                ),
                "default": 10,
            },
            "filters": {
                "type": "object",
                "description": (
                    "Optional key-value filters applied to the query "
                    "(e.g. {\"status\": \"active\"})."
                ),
            },
        },
        "required": ["query", "table"],
    },
}

# ---------------------------------------------------------------------------
# Executor functions
# ---------------------------------------------------------------------------


async def execute_embed_text(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the embed_text tool.

    Generates a single embedding vector for the provided text.

    Args:
        input_data: Tool input containing ``text``.

    Returns:
        A dict with ``vector``, ``model``, ``dimensions``, and ``token_count``,
        or an ``error`` key on failure.
    """
    try:
        text: str = input_data["text"]
        logger.info("execute_embed_text: text_len=%d", len(text))

        result = await generate_embedding(text)
        return result.model_dump()

    except Exception as exc:
        logger.error("execute_embed_text failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


async def execute_embed_batch(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the embed_batch tool.

    Generates embedding vectors for multiple texts.

    Args:
        input_data: Tool input containing ``texts`` and optional ``batch_size``.

    Returns:
        A dict with ``vectors`` (list of embedding vectors) and ``count``,
        or an ``error`` key on failure.
    """
    try:
        texts: list[str] = input_data["texts"]
        batch_size: int = input_data.get("batch_size", 100)
        logger.info(
            "execute_embed_batch: num_texts=%d, batch_size=%d",
            len(texts),
            batch_size,
        )

        vectors = await batch_embed(texts, batch_size=batch_size)
        return {"vectors": vectors, "count": len(vectors)}

    except Exception as exc:
        logger.error("execute_embed_batch failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


async def execute_embed_search(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the embed_search tool.

    Performs a semantic similarity search against a Supabase table.

    Args:
        input_data: Tool input containing ``query``, ``table``, and optional
            ``match_count`` and ``filters``.

    Returns:
        A dict with ``results`` (list of dicts with ``id``, ``content``,
        ``score``, ``metadata``), or an ``error`` key on failure.
    """
    try:
        query: str = input_data["query"]
        table: str = input_data["table"]
        match_count: int = input_data.get("match_count", 10)
        filters: dict[str, Any] | None = input_data.get("filters")
        logger.info(
            "execute_embed_search: table=%s, match_count=%d, has_filters=%s",
            table,
            match_count,
            filters is not None,
        )

        search_results = await similarity_search(
            query_text=query,
            table=table,
            match_count=match_count,
            filter_dict=filters,
        )

        # Return results without the embedding vector (too large for tool responses).
        results = [
            {
                "id": r.id,
                "content": r.content,
                "score": r.score,
                "metadata": r.metadata,
            }
            for r in search_results
        ]
        return {"results": results}

    except Exception as exc:
        logger.error("execute_embed_search failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

EMBED_TOOLS: list[dict[str, Any]] = [
    EMBED_TEXT_SCHEMA,
    EMBED_BATCH_SCHEMA,
    EMBED_SEARCH_SCHEMA,
]

EMBED_EXECUTORS: dict[str, Any] = {
    "embed_text": execute_embed_text,
    "embed_batch": execute_embed_batch,
    "embed_search": execute_embed_search,
}
