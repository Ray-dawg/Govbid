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
from functools import lru_cache
from typing import Literal

from pydantic import Field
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
    SCHEDULER_ENABLED: bool = False
    CORS_ORIGINS: str = "http://localhost:3000"

    # --- Database ----------------------------------------------------------
    # Direct PostgreSQL connection string (Supabase, RDS, local... any Postgres with
    # the pgvector extension). Required for the API/worker; there is no default.
    DATABASE_URL: str = ""
    DATABASE_POOL_MIN: int = Field(default=1, ge=1)
    DATABASE_POOL_MAX: int = Field(default=10, ge=1)

    # --- API access (replaced by users/roles in Phase 1) ---------------------
    API_KEY: str | None = None

    # --- LLM ---------------------------------------------------------------
    ANTHROPIC_API_KEY: str = ""
    # Never hard-coded. Empty means "no LLM configured": agents refuse to run.
    LLM_MODEL: str = ""
    LLM_MAX_TOKENS: int = Field(default=4096, ge=256)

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

    # --- Helpers -----------------------------------------------------------

    def require_database_url(self) -> str:
        if not self.DATABASE_URL:
            raise ConfigError("DATABASE_URL is not set.")
        return self.DATABASE_URL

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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached settings instance. Tests call ``get_settings.cache_clear()``."""
    return Settings()
