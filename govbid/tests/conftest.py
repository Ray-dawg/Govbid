"""
Shared test infrastructure.

Principles (enforced by ``test_hygiene.py``):
  * The database is REAL PostgreSQL 16 + pgvector. Never mocked.
  * The import system is never rewritten (hygiene test enforces this) and nothing is mocked at module level.
  * External services (LLM, embedding providers, HTTP) are replaced by explicit fakes that
    are injected as attributes/arguments, never by rewriting the import system.

Where the database comes from:
  * ``GOVBID_TEST_DATABASE_URL`` (a superuser DSN) if set; CI points this at a pgvector service
    container.
  * Otherwise an embedded PostgreSQL is started with ``pgserver`` (local development).

Isolation: the schema is migrated ONCE into a template database; every test gets its own
database cloned from the template (``CREATE DATABASE ... TEMPLATE``) and dropped afterwards.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

import govbid.db as govbid_db
from govbid.config import Settings, get_settings
from govbid.db import Database
from govbid.db.migrate import migrate_up
from govbid.tests.pdf_fixtures import (  # noqa: F401  (re-exported fixtures)
    sample_text_with_page_markers,
    test_pdf_base64,
    test_pdf_bytes,
)

TEMPLATE_DB = "govbid_template"

# --------------------------------------------------------------------------- environment


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Tests never see the developer's environment or .env file."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("APP_ENV", "test")
    # Documents a test stores go to a private directory, never into the working tree.
    monkeypatch.setenv("DOCUMENT_STORE_DIR", str(tmp_path / "documents"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite never touches the internet: the feed downloader must be given a test transport."""
    from govbid.ingestion import fetch

    original = fetch.PoliteFetcher._http

    def guarded(self: fetch.PoliteFetcher) -> Any:
        if self._client is None:
            raise AssertionError("a test tried to open a real HTTP client")
        return original(self)

    monkeypatch.setattr(fetch.PoliteFetcher, "_http", guarded)


@pytest.fixture
def llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_MODEL", "test-model-id")
    get_settings.cache_clear()


# --------------------------------------------------------------------------- database


@pytest.fixture(scope="session")
def admin_dsn() -> Iterator[str]:
    """A superuser DSN for creating/dropping per-test databases."""
    env = os.environ.get("GOVBID_TEST_DATABASE_URL")
    if env:
        yield env
        return
    import pgserver

    data_dir = tempfile.mkdtemp(prefix="govbid_pg_")
    server = pgserver.get_server(data_dir, cleanup_mode="delete")
    try:
        yield server.get_uri()
    finally:
        server.cleanup()


def dsn_for(admin: str, dbname: str) -> str:
    return make_conninfo(admin, dbname=dbname)


def _admin_exec(admin: str, statement: sql.Composable) -> None:
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(statement)


@pytest.fixture(scope="session")
def template_dsn(admin_dsn: str) -> str:
    """Migrated template database (built once per session)."""
    _admin_exec(
        admin_dsn,
        sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(TEMPLATE_DB)),
    )
    _admin_exec(admin_dsn, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEMPLATE_DB)))
    dsn = dsn_for(admin_dsn, TEMPLATE_DB)
    asyncio.run(migrate_up(dsn))
    return dsn


@pytest.fixture
def db_name(admin_dsn: str, template_dsn: str) -> Iterator[str]:
    name = f"t_{uuid.uuid4().hex[:12]}"
    _admin_exec(
        admin_dsn,
        sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(name), sql.Identifier(TEMPLATE_DB)
        ),
    )
    try:
        yield name
    finally:
        _admin_exec(
            admin_dsn,
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)),
        )


@pytest.fixture
def db_dsn(admin_dsn: str, db_name: str, monkeypatch: pytest.MonkeyPatch) -> str:
    dsn = dsn_for(admin_dsn, db_name)
    monkeypatch.setenv("DATABASE_URL", dsn)
    get_settings.cache_clear()
    return dsn


@pytest_asyncio.fixture
async def db(db_dsn: str, request: pytest.FixtureRequest) -> AsyncIterator[Database]:
    """A fresh, fully migrated database for this test, installed as the process-wide db.

    The shipped defaults are deliberately restrictive (budgets 0: nothing may spend). Tests get
    generous budgets so agents can run; mark a test ``@pytest.mark.default_controls`` to keep the
    shipped defaults (used by the tests that prove them).
    """
    database = await Database.connect(db_dsn, min_size=1, max_size=5)
    govbid_db.set_db(database)
    if request.node.get_closest_marker("default_controls") is None:
        await database.execute(
            "UPDATE system_controls SET daily_token_budget = 10000000, "
            "per_bid_token_budget = 10000000, updated_by = 'test-fixture'"
        )
    try:
        yield database
    finally:
        govbid_db.set_db(None)
        await database.close()


ADMIN_EMAIL = "operator@example.test"
ADMIN_PASSWORD = "correct horse battery staple 42"


def make_app():
    from govbid.main import create_app

    return create_app()


@pytest_asyncio.fixture
async def anon_client(db: Database) -> AsyncIterator[httpx.AsyncClient]:
    """In-process HTTP client for the real FastAPI app, with NO credentials."""
    transport = httpx.ASGITransport(app=make_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def client(db: Database) -> AsyncIterator[httpx.AsyncClient]:
    """In-process client already logged in as the test administrator (real login, real session)."""
    from govbid.auth import service

    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="admin", db=db)
    transport = httpx.ASGITransport(app=make_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
        assert r.status_code == 200, r.text
        c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        yield c


async def force_stage(db: Database, rfp_id: Any, stage: str) -> None:
    """Test SETUP only: put a bid in ``stage`` bypassing the stage guard.

    Production code cannot do this (the guard is a database trigger); tests that need a bid
    to start in a later stage use this instead of walking it through real approvals.
    """
    async with db.transaction() as conn:
        await conn.execute("ALTER TABLE bid_state DISABLE TRIGGER trg_bid_state_guard_stage")
        await conn.execute(
            "UPDATE bid_state SET current_stage = %s WHERE rfp_id = %s", (stage, rfp_id)
        )
        await conn.execute("ALTER TABLE bid_state ENABLE TRIGGER trg_bid_state_guard_stage")


async def make_biddable(db: Database, rfp_id: Any) -> None:
    """Test SETUP: a bid that passes every hard stop (in scope, closing in 60 days, one document read).

    The hard stops run before any model is asked, so tests of the stage machinery start from a bid
    that clears them. Tests of the hard stops themselves build their own tenders instead.
    """
    await db.execute(
        # A tender that came from the feed keeps its own scope and closing time.
        "UPDATE rfps SET scope_status = CASE WHEN scope_status = 'unknown' THEN 'in_scope' "
        "ELSE scope_status END, closing_date = COALESCE(closing_date, now() + interval '60 days') "
        "WHERE id = %s",
        (rfp_id,),
    )
    await db.execute(
        """
        INSERT INTO tender_documents (rfp_id, origin, source_url, name, status, sha256, storage_key,
            detected_type, text, text_chars, parse_method, language)
        VALUES (%s, 'upload', 'upload:test-setup', 'tender.txt', 'parsed', %s, %s, 'txt',
                'A requirement to supply managed hosting services.', 50, 'text', 'en')
        ON CONFLICT DO NOTHING
        """,
        (rfp_id, "0" * 64, "0" * 64),
    )


async def make_biddable_bid(db: Database, **overrides: Any) -> dict[str, Any]:
    bid = await make_bid(db, **overrides)
    await make_biddable(db, bid["id"])
    return bid


async def make_priced(db: Database, rfp_id: Any) -> None:
    """Test SETUP: the bid has a price built from a verified rate-card entry.

    The drafting gate wants a price before a person is asked to review. Tests of the stage machinery
    start from a bid that has one; tests of pricing itself never use this.
    """
    from govbid.kb import pricing
    from govbid.kb import service as kb

    rate = await kb.create_rate(
        role="Test analyst", unit="day", rate=1000, created_by="test-setup", db=db
    )
    await kb.verify("rate", rate["id"], actor="test-setup", source="test setup", db=db)
    await pricing.propose(
        rfp_id,
        [{"rate_card_id": str(rate["id"]), "quantity": 2, "description": "Analyst effort"}],
        created_by="test-setup",
        db=db,
    )


async def make_draftable(db: Database, rfp_id: Any) -> None:
    """Test SETUP: ``make_priced`` plus one clean drafted section."""
    await make_priced(db, rfp_id)
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status, word_count) "
        "VALUES (%s, '1', 'Approach', 'We will provide the services described.', 'draft', 6)",
        (rfp_id,),
    )


async def make_eligible(db: Database, rfp_id: Any) -> None:
    """Test SETUP: record that this bid's tender is classified DIRECT with every document read.

    Tests of the driving machinery are not about classification; they start from a bid the
    autonomous path is open for. Tests of classification itself never use this: they run the
    real classifier on real notices.
    """
    await make_biddable(db, rfp_id)
    await db.execute(
        """
        INSERT INTO classifications (rfp_id, content_hash, docs_digest, label, method,
            rules_version, rationale, evidence, documents_complete, language,
            autonomous_eligible, decided_by)
        SELECT id, content_hash, 'test-setup', 'DIRECT', 'rules', 'test-setup',
               'test setup', '[{"label": "DIRECT", "rule": "test-setup"}]'::jsonb,
               true, 'en', true, 'test-setup'
          FROM rfps WHERE id = %s
        """,
        (rfp_id,),
    )


def conninfo_dbname(dsn: str) -> str:
    return conninfo_to_dict(dsn)["dbname"]


# --------------------------------------------------------------------------- data factories


async def make_bid(db: Database, **overrides: Any) -> dict[str, Any]:
    """Create an rfp + bid_state through the repository."""
    from govbid.repo import bids

    fields: dict[str, Any] = {
        "title": "Cloud Infrastructure Modernization",
        "solicitation_number": f"SOL-{uuid.uuid4().hex[:6]}",
        "department": "Shared Services Canada",
        "naics_code": "541512",
        "estimated_value": 250_000.0,
    }
    fields.update(overrides)
    return await bids.create_bid(db=db, **fields)


# --------------------------------------------------------------------------- LLM fake


class FakeMessages:
    def __init__(self, script: list[Any]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if not self._script:
            raise AssertionError("FakeAnthropic script exhausted")
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class FakeAnthropic:
    """Scripted stand-in for ``anthropic.AsyncAnthropic`` (assigned to ``agent.client``)."""

    def __init__(self, script: list[Any]) -> None:
        self.messages = FakeMessages(script)


def text_message(text: str, *, tokens: int = 20) -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=tokens // 2, output_tokens=tokens // 2),
    )


def tool_use_message(
    name: str, tool_input: dict[str, Any] | None = None, *, tool_id: str = "tu_1"
) -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="tool_use", id=tool_id, name=name, input=tool_input or {})],
        stop_reason="tool_use",
        usage=SimpleNamespace(input_tokens=10, output_tokens=10),
    )


def multi_tool_use_message(calls: list[tuple[str, dict[str, Any]]]) -> Any:
    """One assistant turn that requests several tools at once."""
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="tool_use", id=f"tu_{i}", name=name, input=args)
            for i, (name, args) in enumerate(calls)
        ],
        stop_reason="tool_use",
        usage=SimpleNamespace(input_tokens=10, output_tokens=10),
    )


# The loopback SMTP sink fixture lives with the Phase 7 helpers, which themselves use the factories above;
# it is imported last so the two modules never wait on each other.
from govbid.tests.submission_helpers import smtp_sink  # noqa: E402, F401  (re-exported fixture)
from govbid.tests.tracking_helpers import whatsapp_sink  # noqa: E402, F401  (re-exported fixture)
