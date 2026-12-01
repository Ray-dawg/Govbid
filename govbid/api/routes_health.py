"""GET /health: a health check that can actually fail."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from govbid.db import get_db

logger = logging.getLogger(__name__)
router = APIRouter()

_START_TIME = time.monotonic()
_VERSION = "0.1.0"


@router.get("/health")
async def health_check():
    """Database reachability, pgvector, and migration state. 503 when the database is unusable."""
    from govbid.db.migrate import discover

    body: dict = {
        "version": _VERSION,
        "uptime_seconds": round(time.monotonic() - _START_TIME, 2),
        "timestamp": datetime.now(UTC).isoformat(),
        "database": False,
        "pgvector": False,
        "migrations_pending": None,
    }
    try:
        db = get_db()
        await db.fetch_val("SELECT 1")
        body["database"] = True
        body["pgvector"] = bool(
            await db.fetch_val("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        )
        applied = {
            r["version"] for r in await db.fetch_all("SELECT applied_migrations() AS version")
        }
        body["migrations_pending"] = sorted(
            m.version for m in discover() if m.version not in applied
        )
    except Exception:
        logger.exception("health check failed")
        body["status"] = "unhealthy"
        return JSONResponse(status_code=503, content=body)

    ok = body["pgvector"] and not body["migrations_pending"]
    body["status"] = "healthy" if ok else "degraded"
    return JSONResponse(status_code=200 if ok else 503, content=body)
