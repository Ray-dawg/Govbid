"""
GovBid FastAPI application.

Phase 0 scope: wiring, a real database lifespan, valid JSON logs, loud route registration.
Phase 1 replaces the shared API key with users/roles and enforces rate limits.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from govbid.config import get_settings
from govbid.db import close_db, open_db

logger = logging.getLogger(__name__)


class JsonFormatter(logging.Formatter):
    """One valid JSON object per line (the old format string broke on quotes in messages)."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(getattr(logging, get_settings().LOG_LEVEL.upper(), logging.INFO))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings = get_settings()
    # Fail closed: no database, no service.
    await open_db(
        settings.require_database_url(),
        min_size=settings.DATABASE_POOL_MIN,
        max_size=settings.DATABASE_POOL_MAX,
    )
    scheduler_started = False
    if settings.SCHEDULER_ENABLED:
        from govbid.orchestrator.scheduler import start_scheduler

        start_scheduler()
        scheduler_started = True
        logger.info("Background scheduler started")
    try:
        yield
    finally:
        if scheduler_started:
            from govbid.orchestrator.scheduler import stop_scheduler

            stop_scheduler()
        await close_db()


_AUTH_SKIP_PATHS: set[str] = {"/api/health", "/api/whatsapp/webhook", "/docs", "/openapi.json"}

# Routers are imported directly: a broken route module stops the app from starting.
_ROUTER_MODULES = (
    "routes_health",
    "routes_bids",
    "routes_approvals",
    "routes_copilot",
    "routes_activity",
    "routes_analytics",
    "routes_whatsapp",
)


def create_app() -> FastAPI:
    import importlib

    settings = get_settings()
    app = FastAPI(
        title="GovBid",
        version="0.1.0",
        description="Autonomous bidding system for Government of Canada tenders.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        allow_credentials=True,
    )

    # NOTE: configured but NOT yet enforced; enforcement is a Phase 1 item.
    limiter = Limiter(key_func=get_remote_address, default_limits=["60/minute"])
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]

    @app.middleware("http")
    async def api_key_auth(request: Request, call_next) -> Response:
        cfg = get_settings()
        if cfg.API_KEY is None:  # dev mode; replaced by real auth in Phase 1
            return await call_next(request)
        if request.url.path in _AUTH_SKIP_PATHS:
            return await call_next(request)
        if request.headers.get("X-API-Key") != cfg.API_KEY:
            return JSONResponse(status_code=401, content={"detail": "Invalid or missing API key"})
        return await call_next(request)

    @app.middleware("http")
    async def request_timing(request: Request, call_next) -> Response:
        start = time.perf_counter()
        response: Response = await call_next(request)
        logger.info(
            "method=%s path=%s status=%s duration_ms=%.1f",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - start) * 1000,
        )
        return response

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    for name in _ROUTER_MODULES:
        module = importlib.import_module(f"govbid.api.{name}")
        app.include_router(module.router, prefix="/api")

    return app


app = create_app()
