"""
GovBid FastAPI application.

Security posture (Phase 1):
  * DEFAULT-CLOSED. Every router requires an authenticated session unless its module is listed in
    ``_PUBLIC_MODULES``. A new route module is therefore protected until someone deliberately
    opts it out. There is no shared key and no "open when unconfigured" mode.
  * Public modules: ``routes_health`` (liveness), ``routes_auth`` (login; its other routes
    require a session), ``routes_whatsapp`` (authenticated by Meta's HMAC signature + sender
    allowlist, not by a session).
  * Rate limits are ENFORCED (global default + stricter limits on login, LLM-starting endpoints
    and the webhook), per client address.
  * CORS lists explicit origins only; no wildcard, no credentials (the API uses bearer tokens).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from govbid.api.deps import RateLimiter, client_ip, require_user
from govbid.config import get_settings
from govbid.db import close_db, open_db
from govbid.observability import accept_request_id, metrics, request_id_var, route_template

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
        # which request, and which business's work, a line belongs to (ids only: never a name, never content)
        if rid := request_id_var.get():
            payload["request_id"] = rid
        from govbid.db.scope import current_scope

        scope = current_scope()
        if scope.tenant_id is not None:
            payload["tenant_id"] = str(scope.tenant_id)
        elif scope.platform:
            payload["scope"] = "platform"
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
    worker_task = None
    stop_worker = asyncio.Event()
    if settings.WORKER_ENABLED:
        from govbid.orchestrator.worker import Worker

        worker_task = asyncio.create_task(Worker().run_forever(stop_worker), name="orchestrator")
        logger.info("Orchestrator worker started in-process")
    try:
        yield
    finally:
        if worker_task is not None:
            stop_worker.set()
            try:
                await asyncio.wait_for(worker_task, timeout=30)
            except (TimeoutError, asyncio.CancelledError):
                worker_task.cancel()
        if scheduler_started:
            from govbid.orchestrator.scheduler import stop_scheduler

            stop_scheduler()
        await close_db()


# Routers are imported directly: a broken route module stops the app from starting.
_ROUTER_MODULES = (
    "routes_health",
    "routes_auth",
    "routes_bids",
    "routes_approvals",
    "routes_copilot",
    "routes_activity",
    "routes_analytics",
    "routes_controls",
    "routes_jobs",
    "routes_ingestion",
    "routes_documents",
    "routes_bidding",
    "routes_kb",
    "routes_submission",
    "routes_tracking",
    "routes_tenant",
    "routes_platform",
    "routes_whatsapp",
)

# Modules that do NOT get the blanket session requirement. Keep this list short and reviewed:
# the test suite asserts that every other route answers 401 without a valid session.
# (routes_platform authenticates its own staff, a separate kind of account, route by route.)
_PUBLIC_MODULES = frozenset({"routes_health", "routes_auth", "routes_whatsapp", "routes_platform"})


def create_app() -> FastAPI:
    import importlib

    settings = get_settings()
    docs_enabled = settings.APP_ENV in ("development", "test")
    app = FastAPI(
        title="GovBid",
        version="0.1.0",
        description="Autonomous bidding system for Government of Canada tenders.",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()],
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
        allow_credentials=False,
    )

    app.state.rate_limiter = RateLimiter()

    @app.middleware("http")
    async def global_rate_limit(request: Request, call_next) -> Response:
        if request.method != "OPTIONS" and not app.state.rate_limiter.allow(
            get_settings().RATE_LIMIT_DEFAULT, "global", client_ip(request)
        ):
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests"},
                headers={"Retry-After": "60"},
            )
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next) -> Response:
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.middleware("http")
    async def request_timing(request: Request, call_next) -> Response:
        # outermost: the request ID is set before anything else logs, and even a refused request is counted
        rid = accept_request_id(request.headers.get("x-request-id")) or uuid.uuid4().hex
        token = request_id_var.set(rid)
        start = time.perf_counter()
        status = 500
        try:
            response: Response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            seconds = time.perf_counter() - start
            metrics.observe_request(request.method, route_template(request.scope), status, seconds)
            logger.info(
                "method=%s path=%s status=%s duration_ms=%.1f",
                request.method,
                request.url.path,
                status,
                seconds * 1000,
            )
            request_id_var.reset(token)

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    for name in _ROUTER_MODULES:
        module = importlib.import_module(f"govbid.api.{name}")
        if name in _PUBLIC_MODULES:
            app.include_router(module.router, prefix="/api")
        else:
            app.include_router(module.router, prefix="/api", dependencies=[Depends(require_user)])

    return app


app = create_app()
