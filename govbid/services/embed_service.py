"""
Embedding service for GovBid AI.

Handles all embedding operations including generation, batch processing,
and similarity search against pgvector-enabled Supabase tables.
Called directly as Python imports by tool executor functions (no HTTP).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

import httpx
from pydantic import BaseModel, Field
from supabase import Client, create_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

EMBEDDING_PROVIDER: str = os.getenv("EMBEDDING_PROVIDER", "openai")
EMBEDDING_MODEL: str = os.getenv(
    "EMBEDDING_MODEL",
    "text-embedding-3-small" if os.getenv("EMBEDDING_PROVIDER", "openai") == "openai" else "voyage-3",
)

# Dimension lookup per known model
_MODEL_DIMENSIONS: dict[str, int] = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
    "voyage-3": 1024,
    "voyage-3-lite": 512,
    "voyage-2": 1024,
}

# Retry settings
MAX_RETRIES: int = 5
RETRY_BASE_DELAY: float = 1.0  # seconds
RETRY_MAX_DELAY: float = 60.0  # seconds

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class EmbeddingResult(BaseModel):
    """Result of a single embedding operation."""

    vector: list[float]
    model: str
    dimensions: int
    token_count: int


class SearchResult(BaseModel):
    """A single result from a similarity search."""

    id: str
    content: str
    score: float
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Supabase client (lazy singleton)
# ---------------------------------------------------------------------------

_supabase_client: Client | None = None


def _get_supabase_client() -> Client:
    """Lazily create and return a Supabase client singleton.

    Uses SUPABASE_URL and SUPABASE_SERVICE_KEY environment variables.

    Returns:
        A configured Supabase client instance.

    Raises:
        ValueError: If required environment variables are missing.
    """
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client

    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_KEY")

    if not url or not key:
        raise ValueError(
            "SUPABASE_URL and SUPABASE_SERVICE_KEY environment variables must be set."
        )

    _supabase_client = create_client(url, key)
    logger.info("Supabase client initialized for %s", url)
    return _supabase_client


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


async def _retry_with_backoff(coro_factory, *, description: str = "API call"):
    """Execute an async callable with exponential backoff on failure.

    Args:
        coro_factory: A zero-argument callable that returns a new coroutine each
            invocation.  This is required because a coroutine object can only be
            awaited once.
        description: Human-readable label for log messages.

    Returns:
        The return value of the coroutine.

    Raises:
        The last exception encountered after all retries are exhausted.
    """
    last_exception: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return await coro_factory()
        except Exception as exc:
            last_exception = exc
            if attempt == MAX_RETRIES:
                logger.error(
                    "%s failed after %d attempts: %s", description, MAX_RETRIES, exc
                )
                raise
            delay = min(RETRY_BASE_DELAY * (2 ** (attempt - 1)), RETRY_MAX_DELAY)
            logger.warning(
                "%s attempt %d/%d failed (%s). Retrying in %.1fs…",
                description,
                attempt,
                MAX_RETRIES,
                exc,
                delay,
            )
            await asyncio.sleep(delay)

    # Should not be reachable, but keeps type checkers happy.
    raise last_exception  # type: ignore[misc]


async def _embed_openai(texts: list[str], model: str) -> list[EmbeddingResult]:
    """Generate embeddings via the OpenAI API.

    Args:
        texts: List of strings to embed.
        model: OpenAI embedding model name.

    Returns:
        List of EmbeddingResult objects in the same order as *texts*.
    """
    import openai

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY environment variable must be set.")

    client = openai.AsyncOpenAI(api_key=api_key)

    async def _call():
        return await client.embeddings.create(input=texts, model=model)

    response = await _retry_with_backoff(_call, description=f"OpenAI embed ({model})")

    dimensions = _MODEL_DIMENSIONS.get(model, len(response.data[0].embedding))
    total_tokens = response.usage.total_tokens if response.usage else 0

    # OpenAI returns items with an index field – sort to guarantee order.
    sorted_data = sorted(response.data, key=lambda d: d.index)

    results: list[EmbeddingResult] = []
    per_text_tokens = total_tokens // max(len(texts), 1)
    for item in sorted_data:
        results.append(
            EmbeddingResult(
                vector=item.embedding,
                model=model,
                dimensions=dimensions,
                token_count=per_text_tokens,
            )
        )
    logger.debug(
        "OpenAI embedded %d texts (%d total tokens) with model %s",
        len(texts),
        total_tokens,
        model,
    )
    return results


async def _embed_voyage(texts: list[str], model: str) -> list[EmbeddingResult]:
    """Generate embeddings via the VoyageAI API (Anthropic partner).

    Tries the ``voyageai`` library first.  If it is not installed, falls back to
    a direct HTTP call using ``httpx``.

    Args:
        texts: List of strings to embed.
        model: Voyage model name (e.g. ``voyage-3``).

    Returns:
        List of EmbeddingResult objects in the same order as *texts*.
    """
    voyage_api_key = os.getenv("VOYAGE_API_KEY", os.getenv("ANTHROPIC_API_KEY", ""))
    if not voyage_api_key:
        raise ValueError(
            "VOYAGE_API_KEY (or ANTHROPIC_API_KEY) environment variable must be set "
            "when using the Anthropic/Voyage embedding provider."
        )

    # ------------------------------------------------------------------
    # Attempt 1: use the voyageai library
    # ------------------------------------------------------------------
    try:
        import voyageai  # type: ignore[import-untyped]

        vo = voyageai.AsyncClient(api_key=voyage_api_key)

        async def _call():
            return await vo.embed(texts, model=model)

        response = await _retry_with_backoff(
            _call, description=f"VoyageAI embed ({model})"
        )

        dimensions = _MODEL_DIMENSIONS.get(model, len(response.embeddings[0]))
        total_tokens = getattr(response, "total_tokens", 0)
        per_text_tokens = total_tokens // max(len(texts), 1)

        results = [
            EmbeddingResult(
                vector=emb,
                model=model,
                dimensions=dimensions,
                token_count=per_text_tokens,
            )
            for emb in response.embeddings
        ]
        logger.debug(
            "VoyageAI (library) embedded %d texts (%d total tokens) with model %s",
            len(texts),
            total_tokens,
            model,
        )
        return results

    except ImportError:
        logger.info(
            "voyageai library not installed; falling back to direct HTTP for Voyage embeddings."
        )

    # ------------------------------------------------------------------
    # Attempt 2: direct HTTP fallback
    # ------------------------------------------------------------------
    url = "https://api.voyageai.com/v1/embeddings"
    headers = {
        "Authorization": f"Bearer {voyage_api_key}",
        "Content-Type": "application/json",
    }
    payload = {"input": texts, "model": model}

    async def _http_call():
        async with httpx.AsyncClient(timeout=120.0) as http_client:
            resp = await http_client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()

    data = await _retry_with_backoff(
        _http_call, description=f"VoyageAI HTTP embed ({model})"
    )

    embeddings_data = sorted(data["data"], key=lambda d: d["index"])
    usage = data.get("usage", {})
    total_tokens = usage.get("total_tokens", 0)
    per_text_tokens = total_tokens // max(len(texts), 1)
    dimensions = _MODEL_DIMENSIONS.get(model, len(embeddings_data[0]["embedding"]))

    results = [
        EmbeddingResult(
            vector=item["embedding"],
            model=model,
            dimensions=dimensions,
            token_count=per_text_tokens,
        )
        for item in embeddings_data
    ]
    logger.debug(
        "VoyageAI (HTTP) embedded %d texts (%d total tokens) with model %s",
        len(texts),
        total_tokens,
        model,
    )
    return results


async def _embed_texts(texts: list[str]) -> list[EmbeddingResult]:
    """Route embedding to the configured provider.

    Args:
        texts: Texts to embed.

    Returns:
        List of EmbeddingResult objects.

    Raises:
        ValueError: If the configured provider is unknown.
    """
    provider = EMBEDDING_PROVIDER.lower()
    model = EMBEDDING_MODEL

    if provider == "openai":
        return await _embed_openai(texts, model)
    elif provider in ("anthropic", "voyage", "voyageai"):
        return await _embed_voyage(texts, model)
    else:
        raise ValueError(
            f"Unknown EMBEDDING_PROVIDER '{provider}'. "
            "Supported values: 'openai', 'anthropic', 'voyage'."
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def generate_embedding(text: str) -> EmbeddingResult:
    """Generate a single embedding vector.

    Uses the provider and model specified by the ``EMBEDDING_PROVIDER`` and
    ``EMBEDDING_MODEL`` environment variables (defaults to OpenAI
    ``text-embedding-3-small``).

    Args:
        text: The text to embed.

    Returns:
        An ``EmbeddingResult`` containing the vector, model name, dimensions,
        and token count.

    Raises:
        ValueError: If required environment variables are missing or the
            provider is unsupported.
    """
    if not text or not text.strip():
        raise ValueError("Cannot generate an embedding for empty text.")

    logger.info(
        "Generating embedding (provider=%s, model=%s, text_len=%d)",
        EMBEDDING_PROVIDER,
        EMBEDDING_MODEL,
        len(text),
    )
    start = time.perf_counter()
    results = await _embed_texts([text])
    elapsed = time.perf_counter() - start
    logger.info("Embedding generated in %.3fs", elapsed)
    return results[0]


async def batch_embed(
    texts: list[str], batch_size: int = 100
) -> list[list[float]]:
    """Generate embeddings for multiple texts in batches.

    Processes texts in chunks of *batch_size* to stay under API rate limits.
    Returns vectors in the same order as the input list.

    Args:
        texts: List of texts to embed.
        batch_size: Maximum number of texts per API call. Defaults to 100.

    Returns:
        A list of embedding vectors (``list[float]``) in the same order as
        *texts*.

    Raises:
        ValueError: If *texts* is empty or a required environment variable is
            missing.
    """
    if not texts:
        raise ValueError("Cannot batch-embed an empty list of texts.")

    logger.info(
        "Batch embedding %d texts (batch_size=%d, provider=%s, model=%s)",
        len(texts),
        batch_size,
        EMBEDDING_PROVIDER,
        EMBEDDING_MODEL,
    )
    start = time.perf_counter()

    all_vectors: list[list[float]] = []

    for batch_start in range(0, len(texts), batch_size):
        batch = texts[batch_start : batch_start + batch_size]
        batch_num = batch_start // batch_size + 1
        total_batches = (len(texts) + batch_size - 1) // batch_size
        logger.info(
            "Processing batch %d/%d (%d texts)", batch_num, total_batches, len(batch)
        )

        results = await _embed_texts(batch)
        all_vectors.extend([r.vector for r in results])

    elapsed = time.perf_counter() - start
    logger.info(
        "Batch embedding complete: %d vectors in %.3fs", len(all_vectors), elapsed
    )
    return all_vectors


async def similarity_search(
    query_text: str,
    table: str,
    match_column: str = "embedding",
    match_count: int = 10,
    filter_dict: dict[str, Any] | None = None,
) -> list[SearchResult]:
    """Run a pgvector cosine similarity search against a Supabase table.

    Generates an embedding for *query_text*, then calls a Supabase RPC function
    named ``match_{table}`` (convention) to perform the vector search.  If the
    RPC does not exist, falls back to a raw SQL query via the ``rpc`` method
    with the generic ``match_documents`` function.

    Args:
        query_text: Natural-language query to embed and search for.
        table: The Supabase table containing the embeddings.
        match_column: Column name that stores the embedding vector.
            Defaults to ``"embedding"``.
        match_count: Maximum number of results to return. Defaults to 10.
        filter_dict: Optional key-value filters applied to the query (e.g.
            ``{"status": "active"}``).

    Returns:
        A list of ``SearchResult`` objects ranked by descending similarity
        score.

    Raises:
        ValueError: If *query_text* is empty or required env vars are missing.
    """
    if not query_text or not query_text.strip():
        raise ValueError("Cannot perform similarity search with empty query text.")

    logger.info(
        "Similarity search: table=%s, match_column=%s, match_count=%d, filters=%s",
        table,
        match_column,
        match_count,
        filter_dict,
    )

    # 1. Generate query embedding
    embedding_result = await generate_embedding(query_text)
    query_vector = embedding_result.vector

    # 2. Call Supabase RPC for pgvector similarity search
    client = _get_supabase_client()

    rpc_function = f"match_{table}"
    rpc_params: dict[str, Any] = {
        "query_embedding": query_vector,
        "match_count": match_count,
    }
    if filter_dict:
        rpc_params["filter"] = filter_dict

    logger.info("Calling Supabase RPC: %s", rpc_function)
    start = time.perf_counter()

    try:
        response = client.rpc(rpc_function, rpc_params).execute()
    except Exception as exc:
        # Fall back to the generic match_documents RPC if the table-specific
        # one does not exist.
        logger.warning(
            "RPC %s failed (%s). Falling back to match_documents.", rpc_function, exc
        )
        rpc_params["table_name"] = table
        rpc_params["match_column"] = match_column
        response = client.rpc("match_documents", rpc_params).execute()

    elapsed = time.perf_counter() - start
    logger.info("Supabase RPC completed in %.3fs", elapsed)

    # 3. Parse results
    rows = response.data if response.data else []
    results: list[SearchResult] = []
    for row in rows:
        # Build metadata from all columns except the ones we explicitly map.
        metadata = {
            k: v
            for k, v in row.items()
            if k not in ("id", "content", "similarity", match_column)
        }
        results.append(
            SearchResult(
                id=str(row.get("id", "")),
                content=str(row.get("content", "")),
                score=float(row.get("similarity", 0.0)),
                metadata=metadata,
            )
        )

    # Sort descending by score (should already be sorted by the RPC, but be safe).
    results.sort(key=lambda r: r.score, reverse=True)

    logger.info(
        "Similarity search returned %d results (top score=%.4f)",
        len(results),
        results[0].score if results else 0.0,
    )
    return results
