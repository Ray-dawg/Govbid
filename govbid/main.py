"""
GovBid AI — FastAPI application entry point.

Wires up CORS, API-key auth, rate limiting, structured logging,
request-timing middleware, and the background scheduler.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from govbid.config import get_settings


# ---------------------------------------------------------------------------
# Structured logging
# ---------------------------------------------------------------------------


def _configure_logging() -> None:
    """Set up structured JSON-like logging for the application."""
    settings = get_settings()
    log_format = (
        '{"time":"%(asctime)s","level":"%(levelname)s",'
        '"logger":"%(name)s","message":"%(message)s"}'
    )
    logging.basicConfig(
        level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
        format=log_format,
        datefmt="%Y-%m-%dT%H:%M:%S",
        force=True,
    )


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifespan — scheduler start / stop
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application lifespan: start scheduler on startup, stop on shutdown."""
    _configure_logging()
    settings = get_settings()

    scheduler = None
    if settings.SCHEDULER_ENABLED:
        from govbid.orchestrator.scheduler import start_scheduler, stop_scheduler

        scheduler = start_scheduler()
        logger.info("Background scheduler started")

    yield

    if scheduler is not None:
        stop_scheduler()
        logger.info("Background scheduler stopped")


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------

app = FastAPI(
    title="GovBid AI",
    version="0.1.0",
    description=(
        "AI-powered Canadian government procurement platform. "
        "Provides opportunity discovery, bid orchestration, and analytics."
    ),
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# CORS middleware (D13)
# ---------------------------------------------------------------------------

settings = get_settings()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    allow_credentials=True,
)


# ---------------------------------------------------------------------------
# Rate limiting (slowapi)
# ---------------------------------------------------------------------------

from slowapi import Limiter, _rate_limit_exceeded_handler  # noqa: E402
from slowapi.errors import RateLimitExceeded  # noqa: E402
from slowapi.util import get_remote_address  # noqa: E402

limiter = Limiter(key_func=get_remote_address, default_limits=["60/minute"])
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# API key auth middleware (D12)
# ---------------------------------------------------------------------------

_AUTH_SKIP_PATHS: set[str] = {"/api/health", "/api/whatsapp/webhook", "/docs", "/openapi.json"}


@app.middleware("http")
async def api_key_auth(request: Request, call_next) -> Response:
    """Validate X-API-Key header.

    Skips authentication for health-check, docs, and OpenAPI schema endpoints.
    If ``API_KEY`` is not configured (dev mode), all requests are allowed.
    """
    cfg = get_settings()

    # Dev mode — no API key configured, skip auth entirely
    if cfg.API_KEY is None:
        return await call_next(request)

    # Skip auth for whitelisted paths
    if request.url.path in _AUTH_SKIP_PATHS:
        return await call_next(request)

    provided_key = request.headers.get("X-API-Key")
    if provided_key != cfg.API_KEY:
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid or missing API key"},
        )

    return await call_next(request)


# ---------------------------------------------------------------------------
# Request timing middleware (D22)
# ---------------------------------------------------------------------------


@app.middleware("http")
async def request_timing(request: Request, call_next) -> Response:
    """Log method, path, status code, and duration for every request."""
    start = time.perf_counter()
    response: Response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000

    logger.info(
        "method=%s path=%s status=%s duration_ms=%.1f",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
    )
    return response


# ---------------------------------------------------------------------------
# Global exception handler
# ---------------------------------------------------------------------------


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return a structured JSON error response for unhandled exceptions."""
    logger.exception(
        "Unhandled exception on %s %s: %s",
        request.method,
        request.url.path,
        exc,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


# ---------------------------------------------------------------------------
# Route registration (lazy imports to tolerate missing route modules)
# ---------------------------------------------------------------------------

_ROUTE_MODULES: list[str] = [
    "govbid.api.routes_health",
    "govbid.api.routes_bids",
    "govbid.api.routes_approvals",
    "govbid.api.routes_copilot",
    "govbid.api.routes_ingest",
    "govbid.api.routes_activity",
    "govbid.api.routes_analytics",
    "govbid.api.routes_whatsapp",
]


def _register_routes() -> None:
    """Import route modules and include their routers under /api.

    Uses lazy imports so the app still starts even if some route
    modules have not been implemented yet.
    """
    import importlib

    for module_path in _ROUTE_MODULES:
        try:
            mod = importlib.import_module(module_path)
            router = getattr(mod, "router", None)
            if router is not None:
                app.include_router(router, prefix="/api")
                logger.info("Registered router from %s", module_path)
            else:
                logger.warning("Module %s has no 'router' attribute", module_path)
        except ImportError:
            logger.debug("Route module %s not found — skipping", module_path)
        except Exception:
            logger.exception("Failed to load route module %s", module_path)


_register_routes()
