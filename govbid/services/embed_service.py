"""
Embedding service for GovBid AI.

Handles all embedding operations including generation, batch processing,
and similarity search against pgvector columns in PostgreSQL.
Called directly as Python imports by tool executor functions (no HTTP).

Fail closed: a missing key, an unknown provider, or a vector whose width differs from the
database column (``EMBEDDING_DIMENSIONS``) raises; nothing is stored or searched with a
mismatched vector.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx
from pydantic import BaseModel, Field

from govbid.config import EMBEDDING_DIMENSIONS, get_settings
from govbid.db import get_db, vec_literal

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _provider() -> str:
    return get_settings().EMBEDDING_PROVIDER


def _model() -> str:
    return get_settings().EMBEDDING_MODEL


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
                logger.error("%s failed after %d attempts: %s", description, MAX_RETRIES, exc)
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

    api_key = get_settings().OPENAI_API_KEY
    if not api_key:
        raise ValueError("OPENAI_API_KEY is not set.")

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
    voyage_api_key = get_settings().VOYAGE_API_KEY
    if not voyage_api_key:
        raise ValueError("VOYAGE_API_KEY is not set.")

    # ------------------------------------------------------------------
    # Attempt 1: use the voyageai library
    # ------------------------------------------------------------------
    try:
        import voyageai  # type: ignore[import-untyped]

        vo = voyageai.AsyncClient(api_key=voyage_api_key)

        async def _call():
            return await vo.embed(texts, model=model)

        response = await _retry_with_backoff(_call, description=f"VoyageAI embed ({model})")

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

    data = await _retry_with_backoff(_http_call, description=f"VoyageAI HTTP embed ({model})")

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
    """Route embedding to the configured provider and validate vector width."""
    provider = _provider().lower()
    model = _model()
    if provider == "openai":
        results = await _embed_openai(texts, model)
    elif provider == "voyage":
        results = await _embed_voyage(texts, model)
    else:
        raise ValueError(f"Unknown EMBEDDING_PROVIDER '{provider}'. Supported: 'openai', 'voyage'.")
    for r in results:
        if len(r.vector) != EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"Embedding model '{model}' returned {len(r.vector)} dimensions; the database "
                f"column requires {EMBEDDING_DIMENSIONS}. Refusing to use it."
            )
    return results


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
        _provider(),
        _model(),
        len(text),
    )
    start = time.perf_counter()
    results = await _embed_texts([text])
    elapsed = time.perf_counter() - start
    logger.info("Embedding generated in %.3fs", elapsed)
    return results[0]


async def batch_embed(texts: list[str], batch_size: int = 100) -> list[list[float]]:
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
        _provider(),
        _model(),
    )
    start = time.perf_counter()

    all_vectors: list[list[float]] = []

    for batch_start in range(0, len(texts), batch_size):
        batch = texts[batch_start : batch_start + batch_size]
        batch_num = batch_start // batch_size + 1
        total_batches = (len(texts) + batch_size - 1) // batch_size
        logger.info("Processing batch %d/%d (%d texts)", batch_num, total_batches, len(batch))

        results = await _embed_texts(batch)
        all_vectors.extend([r.vector for r in results])

    elapsed = time.perf_counter() - start
    logger.info("Batch embedding complete: %d vectors in %.3fs", len(all_vectors), elapsed)
    return all_vectors


# Tables searchable by similarity: content expression, returned metadata columns.
_SEARCH_TABLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "rfps": (
        "COALESCE(raw_text, description, '')",
        ("title", "solicitation_number", "department", "naics_code", "status"),
    ),
    "awards": (
        "COALESCE(content, description, '')",
        ("title", "vendor_name", "department", "naics_code", "award_value", "solicitation_number"),
    ),
    "templates": ("content", ("title", "category", "verified")),
    "rfp_chunks": ("content", ("rfp_id", "chunk_index", "section", "page_start", "page_end")),
}


# Which rows of each searchable table the CURRENT business may see, written into the query itself (row-level
# security would also refuse the rest; this is the second lock, and it makes the intent readable):
#   rfps        shared tenders and this business's own private ones
#   awards      public award data
#   templates, rfp_chunks   this business's own, never anyone else's
_SEARCH_SCOPE: dict[str, str] = {
    "rfps": "(tenant_id IS NULL OR tenant_id = app_tenant())",
    "awards": "true",
    "templates": "tenant_id = app_tenant()",
    "rfp_chunks": "tenant_id = app_tenant()",
}


async def similarity_search(
    query_text: str,
    table: str,
    match_column: str = "embedding",
    match_count: int = 10,
    filter_dict: dict[str, Any] | None = None,
) -> list[SearchResult]:
    """Cosine-similarity search over a pgvector column. Raises on any failure.

    Args:
        query_text: Natural-language query to embed.
        table: One of ``rfps``, ``awards``, ``templates``, ``rfp_chunks``.
        match_column: Must be ``embedding``.
        match_count: Maximum results (1-200).
        filter_dict: Optional equality filters on the table's metadata columns.
    """
    if not query_text or not query_text.strip():
        raise ValueError("Cannot perform similarity search with empty query text.")
    if table not in _SEARCH_TABLES:
        raise ValueError(f"Similarity search is not supported on table '{table}'.")
    if match_column != "embedding":
        raise ValueError("Only the 'embedding' column can be searched.")
    content_expr, meta_cols = _SEARCH_TABLES[table]
    match_count = max(1, min(int(match_count), 200))

    from govbid.db.scope import ScopeError, current_tenant_id

    if _SEARCH_SCOPE[table] != "true" and current_tenant_id() is None:
        raise ScopeError(f"searching {table} needs a business, and none is set")
    clauses = ["embedding IS NOT NULL", _SEARCH_SCOPE[table]]
    params: list[Any] = []
    for key, value in (filter_dict or {}).items():
        if key not in meta_cols:
            raise ValueError(f"Cannot filter '{table}' on '{key}'.")
        clauses.append(f'"{key}" = %s')
        params.append(value)

    vector = (await generate_embedding(query_text)).vector
    lit = vec_literal(vector)
    cols = ", ".join(f'"{c}"' for c in meta_cols)
    sql = (
        f"SELECT id, {content_expr} AS content, {cols}, "
        f"1 - (embedding <=> %s::vector) AS similarity "
        f'FROM "{table}" WHERE {" AND ".join(clauses)} '
        f"ORDER BY embedding <=> %s::vector LIMIT %s"
    )
    start = time.perf_counter()
    rows = await get_db().fetch_all(sql, [lit, *params, lit, match_count])
    logger.info(
        "Similarity search on %s returned %d rows in %.3fs",
        table,
        len(rows),
        time.perf_counter() - start,
    )

    results = [
        SearchResult(
            id=str(r["id"]),
            content=str(r["content"] or ""),
            score=float(r["similarity"]),
            metadata={
                k: (str(v) if k == "rfp_id" else v)
                for k, v in r.items()
                if k not in ("id", "content", "similarity")
            },
        )
        for r in rows
    ]
    results.sort(key=lambda r: r.score, reverse=True)
    return results
