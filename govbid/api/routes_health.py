"""GET /health — service health check."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from fastapi import APIRouter

logger = logging.getLogger(__name__)
router = APIRouter()

_START_TIME = time.monotonic()
_VERSION = "0.1.0"


@router.get("/health")
async def health_check():
    """Service health check with Supabase connectivity test."""
    from govbid.tools.supabase_tools import execute_supabase_query

    uptime = round(time.monotonic() - _START_TIME, 2)
    supabase_ok = True

    try:
        await execute_supabase_query({"table": "bids", "limit": 1})
    except Exception as exc:
        logger.warning("Supabase health check failed: %s", exc)
        supabase_ok = False

    return {
        "status": "healthy" if supabase_ok else "degraded",
        "version": _VERSION,
        "uptime_seconds": uptime,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "supabase_connected": supabase_ok,
    }
