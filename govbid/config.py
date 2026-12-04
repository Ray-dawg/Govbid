"""
GovBid configuration: the single source of truth for every environment variable.

Every setting the application reads is a field on :class:`Settings`. Nothing else in
the codebase may call ``os.getenv`` / ``os.environ`` for application settings;
``tests/test_config.py`` enforces that and also checks that every field is documented
in ``.env.example``.

Fail-closed conventions:
  * Settings that gate behaviour default to the *safe* value (empty / off).
  * Anything that is required to do real work is validated at the point of use through
    the ``require_*`` helpers, which raise :class:`ConfigError` instead of guessing.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# The embedding column width in migration 004. Changing it requires a new migration.
EMBEDDING_DIMENSIONS = 1536


class ConfigError(RuntimeError):
    """A required setting is missing or invalid. Callers must stop, not fall back."""


class Settings(BaseSettings):
    """Typed application settings sourced from the environment (and ``.env``)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Application -------------------------------------------------------
    APP_ENV: Literal["development", "test", "production"] = "development"
    LOG_LEVEL: str = "INFO"
    # The secret a metrics scraper presents (Authorization: Bearer ...) to read /api/metrics. Unset = the metrics are
    # not served at all (they are counts and timings of the service, never any business's content).
    METRICS_TOKEN: str = ""
    # Where the PostgreSQL client tools (pg_dump, pg_restore) are, for `python -m govbid.ops.backup`. Empty = the PATH.
    PG_BIN_DIR: str = ""
    # The key that signs every backup (HMAC over the dump and its manifest). Keep it OFF the backup store: anyone who
    # can write the store but does not hold the key cannot make a backup that restores. Empty = backups are unsigned
    # and a restore refuses them unless the operator says to trust where they were kept.
    BACKUP_SIGNING_KEY: str = ""
    SCHEDULER_ENABLED: bool = False
    CORS_ORIGINS: str = "http://localhost:3000"

    # --- Orchestrator worker (durable job queue) -------------------------------
    # Run the stage-driving worker inside the API process. Production normally runs it as its own
    # process instead: ``python -m govbid.orchestrator.worker``. Several workers are safe.
    WORKER_ENABLED: bool = False
    WORKER_POLL_SECONDS: float = Field(default=2.0, gt=0)
    # A file the worker touches whenever the database answered (after a whole tick, and during a long job). The
    # container health check (`python -m govbid.orchestrator.worker --health`) fails when it is missing or stale.
    WORKER_HEARTBEAT_FILE: str = "var/worker.heartbeat"
    # A running job holds a lease; a worker that stops heartbeating loses it after this long and
    # the job is retried by another worker. Must comfortably exceed one heartbeat interval.
    JOB_LEASE_SECONDS: int = Field(default=120, ge=10)
    # Attempts per job (a crash that expires the lease also counts), then the bid is escalated.
    JOB_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    JOB_RETRY_BASE_SECONDS: int = Field(default=30, ge=1)
    JOB_RETRY_MAX_SECONDS: int = Field(default=900, ge=1)
    # While the kill switch or a budget halts work, a job is re-checked this often (free: no attempt
    # is consumed and no agent runs).
    JOB_HALT_RECHECK_SECONDS: int = Field(default=60, ge=1)

    # --- Open-tender ingestion (CanadaBuys open data; Phase 3) ---------------------
    # The feed URLs are NOT settings: they are fixed to the official https://canadabuys.canada.ca
    # open-data files so a changed environment can never point the fetcher somewhere else.
    # Scheduled ingestion is off until the operator turns it on; `python -m govbid.ingestion` and
    # POST /api/ingestion/runs always work.
    INGEST_ENABLED: bool = False
    INGEST_INTERVAL_MINUTES: int = Field(default=60, ge=15)
    # Sent with every request. Add a contact address or URL so the site operator can reach you.
    INGEST_USER_AGENT: str = "GovBid-ingest/1.0 (public open-data client)"
    # Minimum pause between two requests to the same host (politeness).
    INGEST_MIN_REQUEST_INTERVAL_SECONDS: float = Field(default=5.0, ge=1.0)
    INGEST_TIMEOUT_SECONDS: float = Field(default=120.0, gt=0)
    INGEST_MAX_BYTES: int = Field(default=150 * 1024 * 1024, ge=1024)
    # Fail closed on a suspicious feed: fewer rows than this share of the previous snapshot, or more
    # rejected rows than this share of the file, stops the run before anything is applied.
    INGEST_MIN_ROWS_RATIO: float = Field(default=0.5, ge=0, le=1)
    INGEST_MAX_REJECT_RATIO: float = Field(default=0.05, ge=0, le=1)
    # The legacy contract-AWARDS scrapers read CanadaBuys web pages (not the open-data files) and
    # feed price benchmarks that the bidding flow no longer uses. Off unless an operator wants them.
    AWARDS_SCRAPE_ENABLED: bool = False

    # --- Tender documents and classification (Phase 4) -----------------------------
    # Which hosts documents may be fetched from is fixed in code (``govbid.documents.fetch``), like the
    # feed host. On top of that every host's robots.txt is honoured: a URL it disallows for this client
    # is recorded as "blocked" and goes to the human queue with a link. Both hosts that carry tender
    # attachments publish ``Disallow: /`` for generic clients at the time of writing (OPEN_QUESTIONS 36),
    # so out of the box nothing is downloaded automatically. Setting this true is the OWNER's decision,
    # after the legal review (W25); every fetch made under it is audited.
    DOCUMENT_FETCH_IGNORE_ROBOTS: bool = False
    # Where original documents are kept (content-addressed, local disk). Object storage is a swap of
    # ``govbid.documents.storage`` and is not wired here.
    DOCUMENT_STORE_DIR: str = "var/documents"
    DOCUMENT_MAX_BYTES: int = Field(default=60 * 1024 * 1024, ge=1024)
    # Archive (zip) limits, against zip bombs: members, total unpacked bytes, nesting depth.
    DOCUMENT_MAX_ARCHIVE_MEMBERS: int = Field(default=200, ge=1)
    DOCUMENT_MAX_UNPACKED_BYTES: int = Field(default=300 * 1024 * 1024, ge=1024)
    DOCUMENT_MAX_ARCHIVE_DEPTH: int = Field(default=2, ge=0, le=5)
    DOCUMENT_MAX_PAGES: int = Field(default=1500, ge=1)
    # OCR for scanned pages. An engine must also be installed (``rapidocr-onnxruntime``); with none,
    # a scanned document is recorded as unreadable and the tender goes to the human queue.
    DOCUMENT_OCR_ENABLED: bool = True
    DOCUMENT_OCR_MAX_PAGES: int = Field(default=80, ge=1)
    # Scheduled preparation (download, parse, classify) of tenders that need it; off until turned on.
    # ``python -m govbid.documents prepare`` and POST /api/bids/{id}/prepare always work.
    PREPARE_ENABLED: bool = False
    PREPARE_INTERVAL_MINUTES: int = Field(default=30, ge=5)
    PREPARE_BATCH_SIZE: int = Field(default=10, ge=1, le=100)
    # The language-model second stage of the classifier. Rules always run first. Off by default; it
    # also needs LLM_MODEL / ANTHROPIC_API_KEY and a non-zero budget, and with any of those missing the
    # tender simply stays UNKNOWN for a human.
    CLASSIFY_LLM_ENABLED: bool = False

    # --- Bid / no-bid hard stops and requirement extraction (Phase 5) ---------------
    # A tender closing sooner than this many hours from now is not bid on (preparing a real bid takes
    # longer). The feed's closing times are in a fixed UTC-05:00, so keep a margin.
    BID_MIN_HOURS_TO_CLOSE: int = Field(default=72, ge=1)
    # The model stage of requirement extraction (typed, every item quote-verified). Off by default; it
    # also needs LLM_MODEL / ANTHROPIC_API_KEY and a non-zero budget.
    REQUIREMENTS_LLM_ENABLED: bool = False
    # Most document windows (about 14 000 characters each) one extraction will send. A tender with more
    # relevant text than this is recorded as incompletely extracted, never silently truncated.
    REQUIREMENTS_MAX_WINDOWS: int = Field(default=15, ge=1, le=100)

    # --- Assembly and submission (Phase 7) -----------------------------------------
    # The size of the finished email (attachments are encoded, which makes them about a third larger)
    # may not exceed this. A tender that states a smaller limit wins; the smaller of the two applies.
    SUBMISSION_MAX_MESSAGE_MB: float = Field(default=10.0, gt=0, le=100)
    # No single file may exceed this many MB.
    SUBMISSION_MAX_FILE_MB: float = Field(default=8.0, gt=0, le=100)
    # A bid is never sent in the last minutes before closing: it may not arrive in time.
    SUBMISSION_MIN_MINUTES_BEFORE_CLOSE: int = Field(default=15, ge=1)
    # The email channel is NOT configured here any more: each tenant has its own bid mailbox, sending
    # address and credentials (stored encrypted, never returned by the API; see ``tenant_channels``).
    # Only the timeout is a platform setting.
    SMTP_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    # A business's mail server must resolve only to PUBLIC addresses, on a mail submission port (25, 465, 587,
    # 2525), checked again when connecting. Setting this true removes the check: local development and tests
    # only (a mail server on this machine is not a public address). Refused when APP_ENV is production.
    SMTP_ALLOW_PRIVATE_HOSTS: bool = False

    # --- Deadlines, notifications and tracking (Phase 8) -----------------------------
    # Every notification is always kept in the tenant's in-app inbox. It is ALSO sent by email and/or
    # WhatsApp only when the TENANT has configured a recipient (its own settings), dry-run is off and its
    # kill switch is off. Recipients never come from tender text or from another tenant.
    # Only notifications at or above this severity leave the system ("info" < "attention" < "urgent").
    NOTIFY_EXTERNAL_MIN_SEVERITY: Literal["info", "attention", "urgent"] = "attention"
    # At most this many alerts per channel in 24 hours leave the system; the rest stay in the inbox.
    NOTIFY_MAX_EXTERNAL_PER_DAY: int = Field(default=20, ge=1)
    # An alert older than this is never sent outside (it stays in the inbox): when a kill switch, a setup
    # problem or a refusal holds one back, it must not go out later as if it were news.
    NOTIFY_MAX_AGE_HOURS: int = Field(default=24, ge=1)
    # How far back the sweep looks for tender changes it has not yet told you about.
    NOTIFY_EVENT_LOOKBACK_HOURS: int = Field(default=48, ge=1)
    # Hours before the closing time at which a bid still in progress raises a reminder.
    DEADLINE_REMINDER_HOURS: str = "168,72,24,4,1"
    # How often a worker looks for things to tell you about (and sends what is due).
    TRACKING_SWEEP_SECONDS: int = Field(default=60, ge=5)
    # A bid sent by email with no acknowledgement recorded after this long is raised. Receipt by the
    # sending mail server is not receipt by the buyer.
    ACK_EXPECTED_HOURS: int = Field(default=24, ge=1)
    # A submitted bid with no outcome recorded this many days after closing is raised once.
    OUTCOME_FOLLOWUP_DAYS: int = Field(default=30, ge=1)
    # The WhatsApp Cloud API endpoint (overridable so tests talk to a loopback server).
    WHATSAPP_API_BASE: str = "https://graph.facebook.com/v21.0"

    # --- Database ----------------------------------------------------------
    # Direct PostgreSQL connection string (Supabase, RDS, local... any Postgres with
    # the pgvector extension). Required for the API/worker; there is no default.
    # The application connects as the ``govbid_app`` role: not a table owner, no BYPASSRLS, so the
    # database enforces tenant isolation whatever the application code does. The API and the worker
    # REFUSE TO START as a superuser, a table owner or a role with BYPASSRLS (see DB_ALLOW_PRIVILEGED_ROLE).
    DATABASE_URL: str = ""
    # The connection string migrations run under (a role that owns the tables). Empty = DATABASE_URL.
    DATABASE_MIGRATION_URL: str = ""
    DATABASE_POOL_MIN: int = Field(default=1, ge=1)
    DATABASE_POOL_MAX: int = Field(default=10, ge=1)
    # Local development only: let the application run as a privileged role (row-level security is then NOT
    # enforced on that connection). Refused when APP_ENV is production.
    DB_ALLOW_PRIVILEGED_ROLE: bool = False

    # --- Tenants (Phase 9M) ------------------------------------------------------------
    # The key that encrypts a tenant's mailbox password at rest (a Fernet key: 32 url-safe base64 bytes;
    # ``python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"``).
    # Empty = a mailbox password cannot be stored at all (fail closed).
    CREDENTIAL_ENCRYPTION_KEY: str = ""
    # The session cookie. HttpOnly and SameSite=Strict always; Secure unless this is turned off for plain-http
    # local development.
    SESSION_COOKIE_SECURE: bool = True
    # Platform staff sessions are shorter than a tenant's.
    PLATFORM_SESSION_TTL_HOURS: int = Field(default=8, ge=1, le=24 * 7)
    # The longest a tenant may let platform staff look at its data in one grant.
    SUPPORT_GRANT_MAX_HOURS: int = Field(
        default=72, ge=1, le=72
    )  # the database refuses more than 72

    # --- Second factor (TOTP) -----------------------------------------------------------
    # Required of every platform staff member, every business owner and everyone who holds the release permission
    # (govbid.auth.mfa). The name an authenticator app shows next to the code.
    MFA_ISSUER: str = "GovBid"
    # How long a sign-in that has shown its password may take to show its second factor.
    MFA_CHALLENGE_SECONDS: int = Field(default=300, ge=60, le=900)
    # Local development and tests only: a person who is REQUIRED to have a factor but has not set one up may sign in
    # with the password alone. (A person who has set one up is always asked.) Refused when APP_ENV is production.
    MFA_ALLOW_UNENROLLED: bool = False

    # --- Authentication and abuse protection ----------------------------------
    # Users and sessions live in the database (see govbid.auth). There is NO shared key and no
    # default-open mode: every route except /api/health, /api/auth/login and the signed
    # WhatsApp webhook requires a valid session.
    SESSION_TTL_HOURS: int = Field(default=12, ge=1, le=24 * 30)
    LOGIN_MAX_FAILURES: int = Field(default=5, ge=1)
    LOGIN_LOCKOUT_MINUTES: int = Field(default=15, ge=1)
    # slowapi limit strings, enforced per client address.
    RATE_LIMIT_DEFAULT: str = "120/minute"
    RATE_LIMIT_LOGIN: str = "5/minute"
    RATE_LIMIT_EXPENSIVE: str = "10/minute"  # anything that can start an LLM run
    RATE_LIMIT_WEBHOOK: str = "60/minute"
    # Number of reverse proxies in front of the API whose X-Forwarded-For entry is trusted.
    # 0 (default) ignores the header entirely, so a client cannot spoof its address.
    TRUSTED_PROXY_HOPS: int = Field(default=0, ge=0, le=5)

    # --- LLM ---------------------------------------------------------------
    ANTHROPIC_API_KEY: str = ""
    # Never hard-coded. Empty means "no LLM configured": agents refuse to run.
    LLM_MODEL: str = ""
    LLM_MAX_TOKENS: int = Field(default=4096, ge=256)
    # Per-million-token prices (USD) used to measure spend. 0 = unknown: a spend budget then
    # refuses to run rather than guessing. Never defaulted to a made-up price.
    LLM_INPUT_USD_PER_MTOK: float = Field(default=0.0, ge=0)
    LLM_OUTPUT_USD_PER_MTOK: float = Field(default=0.0, ge=0)
    # Day boundary for the "per day" budgets (an IANA zone name).
    BUDGET_TIMEZONE: str = "America/Toronto"

    # --- Embeddings --------------------------------------------------------
    EMBEDDING_PROVIDER: Literal["openai", "voyage"] = "openai"
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENAI_API_KEY: str = ""
    VOYAGE_API_KEY: str = ""

    # --- Pricing -----------------------------------------------------------
    # Interim. Phase 6 removes this: pricing will use the company rate card only.
    COST_MULTIPLIER: float = Field(default=0.65, gt=0, le=1)

    # --- Data sources ------------------------------------------------------
    CANADABUYS_BASE_URL: str = "https://canadabuys.canada.ca"

    # --- WhatsApp (Meta Cloud API) ------------------------------------------
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_VERIFY_TOKEN: str = ""
    # Meta app secret: the HMAC key for X-Hub-Signature-256. Empty = the webhook refuses everything.
    WHATSAPP_APP_SECRET: str = ""
    # Numbers allowed to talk to the system are registered per tenant (its own ``whatsapp`` channel);
    # one number belongs to at most one tenant, and a message from any other number is ignored.

    @model_validator(mode="after")
    def _production_keeps_its_guards(self) -> Settings:
        if self.APP_ENV == "production":
            for name in (
                "SMTP_ALLOW_PRIVATE_HOSTS",
                "DB_ALLOW_PRIVILEGED_ROLE",
                "MFA_ALLOW_UNENROLLED",
            ):
                if getattr(self, name):
                    raise ValueError(f"{name} must not be set in production")
        return self

    @field_validator("BUDGET_TIMEZONE")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"BUDGET_TIMEZONE {value!r} is not a known IANA time zone") from None
        return value

    @field_validator("DEADLINE_REMINDER_HOURS")
    @classmethod
    def _reminder_hours(cls, value: str) -> str:
        parts = [p.strip() for p in value.split(",") if p.strip()]
        try:
            hours = [int(p) for p in parts]
        except ValueError:
            raise ValueError(
                "DEADLINE_REMINDER_HOURS must be whole hours, e.g. 168,72,24,4,1"
            ) from None
        if not hours or any(h < 1 or h > 24 * 90 for h in hours):
            raise ValueError("DEADLINE_REMINDER_HOURS needs at least one value between 1 and 2160")
        return value

    @field_validator("CORS_ORIGINS")
    @classmethod
    def _no_wildcard_origins(cls, value: str) -> str:
        origins = [o.strip() for o in value.split(",") if o.strip()]
        if any(o == "*" or "*" in o for o in origins):
            raise ValueError("CORS_ORIGINS must list explicit origins; wildcards are not allowed")
        return value

    # --- Helpers -----------------------------------------------------------

    def deadline_reminder_hours(self) -> tuple[int, ...]:
        """The reminder thresholds, largest first, without duplicates."""
        return tuple(
            sorted(
                {int(p) for p in self.DEADLINE_REMINDER_HOURS.split(",") if p.strip()}, reverse=True
            )
        )

    def require_database_url(self) -> str:
        if not self.DATABASE_URL:
            raise ConfigError("DATABASE_URL is not set.")
        return self.DATABASE_URL

    def migration_database_url(self) -> str:
        """The owner connection migrations run under (falls back to DATABASE_URL)."""
        url = self.DATABASE_MIGRATION_URL or self.DATABASE_URL
        if not url:
            raise ConfigError("DATABASE_MIGRATION_URL (or DATABASE_URL) is not set.")
        return url

    def require_llm(self) -> tuple[str, str]:
        """Return ``(api_key, model)`` or raise. Never substitutes a default model."""
        if not self.ANTHROPIC_API_KEY:
            raise ConfigError("ANTHROPIC_API_KEY is not set; agents cannot run.")
        if not self.LLM_MODEL:
            raise ConfigError(
                "LLM_MODEL is not set; agents cannot run. The model id is "
                "configuration and is intentionally never defaulted in code."
            )
        return self.ANTHROPIC_API_KEY, self.LLM_MODEL


def process_environment() -> dict[str, str]:
    """A copy of the process's environment, for a program the service starts (the one place that reads it)."""
    return dict(os.environ)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached settings instance. Tests call ``get_settings.cache_clear()``."""
    return Settings()
