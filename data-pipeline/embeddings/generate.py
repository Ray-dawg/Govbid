"""
Embedding generator for GovBid AI (B14).

Reads records from Supabase that lack embeddings (``embedding IS NULL``),
builds embedding text by concatenating key fields, calls the embed service
in batches, and stores the resulting vectors back into Supabase.

Supports both the ``awards`` and ``templates`` tables.

Usage:
    from data_pipeline.embeddings.generate import generate_all_embeddings

    await generate_all_embeddings(table="awards", batch_size=100)
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from supabase import Client, create_client

from govbid.services.embed_service import batch_embed

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Supabase client (lazy singleton)
# ---------------------------------------------------------------------------

_supabase_client: Client | None = None


def _get_client() -> Client:
    """Lazily create and return a Supabase client singleton."""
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
    logger.info("Supabase client initialised for %s", url)
    return _supabase_client


# ---------------------------------------------------------------------------
# Text builders per table
# ---------------------------------------------------------------------------

def _build_award_text(row: dict[str, Any]) -> str:
    """Concatenate key award fields into a single embedding text."""
    parts = [
        row.get("title") or "",
        row.get("description") or "",
        row.get("department") or "",
        row.get("vendor_name") or "",
        row.get("naics_code") or "",
    ]
    return " ".join(p.strip() for p in parts if p.strip())


def _build_template_text(row: dict[str, Any]) -> str:
    """Concatenate key template fields into a single embedding text."""
    parts = [
        row.get("title") or "",
        row.get("description") or "",
        row.get("category") or "",
        row.get("content") or "",
    ]
    return " ".join(p.strip() for p in parts if p.strip())


_TEXT_BUILDERS: dict[str, Any] = {
    "awards": _build_award_text,
    "templates": _build_template_text,
}

# ---------------------------------------------------------------------------
# Fetch helpers
# ---------------------------------------------------------------------------

# Supabase PostgREST does not natively support ``IS NULL`` via the Python
# client's ``.eq()`` filter.  We use ``.is_("embedding", "null")`` instead.

_PAGE_SIZE = 1000  # rows per fetch page (Supabase default max)


def _fetch_unembedded(client: Client, table: str) -> list[dict[str, Any]]:
    """Fetch all rows from *table* where ``embedding IS NULL``.

    Paginates through the table in chunks of ``_PAGE_SIZE``.
    """
    all_rows: list[dict[str, Any]] = []
    offset = 0

    while True:
        response = (
            client.table(table)
            .select("*")
            .is_("embedding", "null")
            .limit(_PAGE_SIZE)
            .offset(offset)
            .execute()
        )
        rows = response.data or []
        all_rows.extend(rows)
        if len(rows) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE

    logger.info("Fetched %d un-embedded rows from %s", len(all_rows), table)
    return all_rows


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def generate_all_embeddings(
    table: str = "awards",
    batch_size: int = 100,
) -> dict[str, Any]:
    """Generate and store embeddings for all un-embedded rows in *table*.

    Args:
        table: The Supabase table to process (``"awards"`` or ``"templates"``).
        batch_size: Number of rows to embed per API call.  Defaults to 100.

    Returns:
        A summary dict with keys ``total``, ``embedded``, ``skipped``, ``errors``.

    Raises:
        ValueError: If *table* is not supported or env vars are missing.
    """
    if table not in _TEXT_BUILDERS:
        raise ValueError(
            f"Unsupported table '{table}'. Supported: {list(_TEXT_BUILDERS.keys())}"
        )

    text_builder = _TEXT_BUILDERS[table]
    client = _get_client()

    # 1. Fetch rows missing embeddings
    rows = _fetch_unembedded(client, table)
    total = len(rows)

    if total == 0:
        logger.info("No un-embedded rows found in %s. Nothing to do.", table)
        return {"total": 0, "embedded": 0, "skipped": 0, "errors": 0}

    logger.info("Starting embedding generation: %d rows in %s", total, table)

    embedded_count = 0
    skipped_count = 0
    error_count = 0

    # 2. Process in batches
    for batch_start in range(0, total, batch_size):
        batch_rows = rows[batch_start : batch_start + batch_size]
        batch_num = batch_start // batch_size + 1
        total_batches = (total + batch_size - 1) // batch_size

        # Build texts
        texts: list[str] = []
        valid_rows: list[dict[str, Any]] = []
        for row in batch_rows:
            text = text_builder(row)
            if not text.strip():
                logger.warning(
                    "Skipping row %s in %s: empty embedding text",
                    row.get("id", "?"),
                    table,
                )
                skipped_count += 1
                continue
            texts.append(text)
            valid_rows.append(row)

        if not texts:
            continue

        # Call embed service
        try:
            vectors = await batch_embed(texts, batch_size=batch_size)
        except Exception as exc:
            logger.error(
                "Batch %d/%d failed for %s: %s",
                batch_num,
                total_batches,
                table,
                exc,
            )
            error_count += len(texts)
            continue

        # Store vectors back to Supabase
        for row, vector in zip(valid_rows, vectors):
            row_id = row.get("id")
            if not row_id:
                logger.warning("Row missing id in %s, skipping update", table)
                skipped_count += 1
                continue
            try:
                client.table(table).update({"embedding": vector}).eq(
                    "id", row_id
                ).execute()
                embedded_count += 1
            except Exception as exc:
                logger.error(
                    "Failed to store embedding for %s.id=%s: %s",
                    table,
                    row_id,
                    exc,
                )
                error_count += 1

        logger.info(
            "Batch %d/%d: embedded %d/%d rows in %s",
            batch_num,
            total_batches,
            len(vectors),
            len(texts),
            table,
        )

    summary = {
        "total": total,
        "embedded": embedded_count,
        "skipped": skipped_count,
        "errors": error_count,
    }
    logger.info("Embedding generation complete for %s: %s", table, summary)
    return summary


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    async def _main():
        # Embed awards
        awards_result = await generate_all_embeddings(table="awards", batch_size=100)
        print(f"Awards: {awards_result}")

        # Embed templates
        templates_result = await generate_all_embeddings(
            table="templates", batch_size=100
        )
        print(f"Templates: {templates_result}")

    asyncio.run(_main())
