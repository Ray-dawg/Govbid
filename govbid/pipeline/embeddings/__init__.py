"""Embedding generation: fill NULL ``embedding`` columns in batches."""

from __future__ import annotations

import logging
from typing import Any

from govbid.db import Database, get_db, vec_literal
from govbid.services.embed_service import batch_embed

logger = logging.getLogger(__name__)

__all__ = ["generate_all_embeddings", "EMBEDDABLE_TABLES"]

# table -> SQL expression yielding the text to embed
EMBEDDABLE_TABLES: dict[str, str] = {
    "awards": (
        "concat_ws(' | ', title, department, vendor_name, naics_code, "
        "coalesce(content, description))"
    ),
    "templates": "concat_ws(E'\\n', title, content)",
    "rfps": "concat_ws(E'\\n', title, coalesce(raw_text, description))",
    "rfp_chunks": "content",
}


async def generate_all_embeddings(
    table: str = "awards",
    batch_size: int = 100,
    *,
    db: Database | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Embed every row of ``table`` whose ``embedding`` is NULL.

    Fail closed: if a batch cannot be embedded or stored the exception propagates; rows already
    stored stay stored, and re-running continues where it stopped.
    """
    if table not in EMBEDDABLE_TABLES:
        raise ValueError(f"Unsupported table '{table}'. Supported: {sorted(EMBEDDABLE_TABLES)}")
    db = db or get_db()
    text_expr = EMBEDDABLE_TABLES[table]

    rows = await db.fetch_all(
        f'SELECT id, {text_expr} AS text FROM "{table}" WHERE embedding IS NULL '
        "ORDER BY created_at, id" + (" LIMIT %s" if limit else ""),
        (limit,) if limit else None,
    )
    total = len(rows)
    embedded = skipped = 0
    for start in range(0, total, batch_size):
        batch = rows[start : start + batch_size]
        usable = [r for r in batch if (r["text"] or "").strip()]
        skipped += len(batch) - len(usable)
        if not usable:
            continue
        vectors = await batch_embed([r["text"] for r in usable], batch_size=batch_size)
        if len(vectors) != len(usable):
            raise RuntimeError("embedding provider returned a different number of vectors")
        async with db.transaction() as conn:
            for row, vec in zip(usable, vectors, strict=True):
                await conn.execute(
                    f'UPDATE "{table}" SET embedding = %s::vector WHERE id = %s',
                    (vec_literal(vec), row["id"]),
                )
        embedded += len(usable)
        logger.info("embedded %d/%d rows of %s", embedded, total, table)
    return {"total": total, "embedded": embedded, "skipped": skipped, "errors": 0}
