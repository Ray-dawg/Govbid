"""
GovBid AI configuration — environment variable loading and client singletons.

Uses pydantic-settings for typed, validated env var loading with .env support.
All external clients (Supabase, Anthropic) are initialised lazily on first access.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Optional

from pydantic_settings import BaseSettings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class Settings(BaseSettings):
    """Typed application settings sourced from environment variables."""

    # Supabase
    SUPABASE_URL: str = ""
    SUPABASE_ANON_KEY: str = ""
    SUPABASE_SERVICE_KEY: str = ""

    # Anthropic
    ANTHROPIC_API_KEY: str = ""

    # Embedding
    EMBEDDING_MODEL: str = "voyage-3"

    # CanadaBuys scraper
    CANADABUYS_BASE_URL: str = "https://canadabuys.canada.ca"

    # CORS
    CORS_ORIGINS: str = "https://app.govbid.ai"

    # Logging
    LOG_LEVEL: str = "INFO"

    # Scheduler
    SCHEDULER_ENABLED: bool = True

    # API key auth (optional — if unset, auth middleware is bypassed)
    API_KEY: Optional[str] = None

    # WhatsApp (Meta Cloud API)
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_VERIFY_TOKEN: str = ""

    model_config = {"env_file": ".env"}


# ---------------------------------------------------------------------------
# Lazy singletons
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance (created once, reused thereafter)."""
    settings = Settings()
    logger.info("Settings loaded (log_level=%s)", settings.LOG_LEVEL)
    return settings


_supabase_client = None


def get_supabase():
    """Return a lazily-initialised Supabase client.

    Uses the service-role key so the backend can bypass RLS where needed.

    Returns:
        supabase.Client: The Supabase client instance.
    """
    global _supabase_client
    if _supabase_client is None:
        from supabase import create_client, Client  # noqa: F811

        settings = get_settings()
        _supabase_client = create_client(  # type: ignore[no-redef]
            settings.SUPABASE_URL,
            settings.SUPABASE_SERVICE_KEY or settings.SUPABASE_ANON_KEY,
        )
        logger.info("Supabase client initialised (%s)", settings.SUPABASE_URL)
    return _supabase_client


_anthropic_client = None


def get_anthropic():
    """Return a lazily-initialised async Anthropic client.

    Returns:
        anthropic.AsyncAnthropic: The async Anthropic client.
    """
    global _anthropic_client
    if _anthropic_client is None:
        import anthropic

        settings = get_settings()
        _anthropic_client = anthropic.AsyncAnthropic(
            api_key=settings.ANTHROPIC_API_KEY,
        )
        logger.info("Anthropic async client initialised")
    return _anthropic_client
