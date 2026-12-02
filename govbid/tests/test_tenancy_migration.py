"""Phase 9M: the forward migration, tested on a populated database.

The single-operator system (migrations 000-018) is rebuilt in a scratch database, filled with the kinds of rows
a year of use leaves behind, and then migration 019 is applied to it. Everything the operator had becomes
tenant number one's; nothing private becomes shared; the audit trail still verifies; a second business created
afterwards sees none of it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from psycopg import sql

from govbid.db import Database
from govbid.db.migrate import migrate_up, status
from govbid.db.scope import Scope, set_ambient_scope_for_tests, tenant_scope
from govbid.safety import audit, controls
from govbid.tenancy import registry
from govbid.tenancy import service as tenants

from .conftest import _admin_exec, app_dsn_for, dsn_for

ONE = uuid.UUID("00000000-0000-4000-8000-000000000001")
LEGAL = "Legacy Operator Corp."
LAST_SINGLE_OPERATOR = "018_tracking_notifications"


def populate(owner_dsn: str) -> dict[str, Any]:
    """What the single operator had, written the way the old code wrote it (no tenant anywhere)."""
    ids: dict[str, Any] = {}
    with psycopg.connect(owner_dsn, autocommit=True) as c:

        def one(statement: str, params: tuple = ()) -> Any:
            return c.execute(statement, params).fetchone()[0]

        ids["feed"] = one(
            "INSERT INTO rfps (title, source, reference_number, solicitation_number, status, scope_status, "
            "scope_reason, content_hash, attachment_urls) VALUES ('Feed tender', 'canadabuys', 'REF-LEG-1', "
            "'SOL-LEG-1', 'active', 'in_scope', 'decided by ray: fits', 'h-feed', ARRAY['feed:legacy']) RETURNING id"
        )
        ids["private"] = one(
            "INSERT INTO rfps (title, source, solicitation_number, status, scope_status, content_hash) "
            "VALUES ('A PDF the operator forwarded', 'manual', 'SOL-PRIV-1', 'active', 'in_scope', 'h-priv') "
            "RETURNING id"
        )
        ids["clean"] = one(
            "INSERT INTO rfps (title, source, reference_number, solicitation_number, status, scope_status, "
            "content_hash, attachment_urls) VALUES ('Clean feed tender', 'canadabuys', 'REF-LEG-2', "
            "'SOL-LEG-2', 'active', 'in_scope', 'h-clean', ARRAY['feed:clean']) RETURNING id"
        )
        for rid in (ids["feed"], ids["private"]):
            c.execute(
                "INSERT INTO bid_state (rfp_id, current_stage, priority) VALUES (%s, 'discovered', 'MEDIUM')",
                (rid,),
            )
        doc = (
            "INSERT INTO tender_documents (rfp_id, origin, source_url, name, status, sha256, storage_key, "
            "detected_type, text, text_chars, parse_method, language) VALUES (%s, %s, %s, %s, 'parsed', %s, %s, "
            "'txt', 'text', 4, 'text', 'en')"
        )
        c.execute(doc, (ids["feed"], "feed", "feed:legacy", "notice.txt", "1" * 64, "1" * 64))
        c.execute(doc, (ids["feed"], "upload", "upload:mine", "my-quote.txt", "2" * 64, "2" * 64))
        c.execute(
            doc, (ids["private"], "upload", "upload:pdf", "forwarded.pdf", "3" * 64, "3" * 64)
        )
        c.execute(doc, (ids["clean"], "feed", "feed:clean", "clean-notice.txt", "5" * 64, "5" * 64))
        # a zip the operator uploaded was unpacked: its member is 'archive', not 'upload', yet carries the upload's text
        c.execute(
            "INSERT INTO tender_documents (rfp_id, parent_id, origin, source_url, name, status, sha256, "
            "storage_key, detected_type, text, text_chars, parse_method, language) "
            "SELECT rfp_id, id, 'archive', 'upload:mine!inner.txt', 'inner.txt', 'parsed', %s, %s, "
            "'txt', 'text', 4, 'text', 'en' FROM tender_documents WHERE name = 'my-quote.txt'",
            ("4" * 64, "4" * 64),
        )
        c.execute(
            "INSERT INTO requirements (rfp_id, description, category, origin, source_quote) "
            "VALUES (%s, 'rule from my upload', 'technical', 'rules', 'the quote')",
            (ids["feed"],),
        )
        c.execute(
            "INSERT INTO requirements (rfp_id, description, category, origin, source_quote) "
            "VALUES (%s, 'clean rule', 'technical', 'rules', 'another quote')",
            (ids["clean"],),
        )
        c.execute(
            "INSERT INTO requirements (rfp_id, description, category, origin) "
            "VALUES (%s, 'my own requirement', 'technical', 'manual')",
            (ids["feed"],),
        )
        cls = (
            "INSERT INTO classifications (rfp_id, content_hash, docs_digest, label, method, rules_version, "
            "rationale, evidence, documents_complete, language, autonomous_eligible, decided_by) "
            "VALUES (%s, %s, 'd', 'DIRECT', %s, 'v1', 'because', %s::jsonb, true, 'en', %s, %s)"
        )
        for key in ("feed", "clean", "private"):
            c.execute(
                "INSERT INTO tender_preparations (rfp_id, status, content_hash) VALUES (%s, 'done', 'h')",
                (ids[key],),
            )
        evidence = json.dumps([{"label": "DIRECT", "rule": "legacy"}])
        c.execute(cls, (ids["feed"], "h-feed", "rules", evidence, True, "rules"))
        c.execute(cls, (ids["feed"], "h-feed", "human", evidence, False, "ray"))
        c.execute(cls, (ids["clean"], "h-clean", "rules", evidence, True, "rules"))

        c.execute(
            "INSERT INTO kb_facts (kind, key, title, statement, data, verified, verified_by, verified_at, "
            "source, created_by) VALUES ('corporate', 'legal_name', 'Legal name', %s, %s, true, 'ray', now(), "
            "'incorporation papers', 'ray')",
            (f"The company's legal name is {LEGAL}.", json.dumps({"value": LEGAL})),
        )
        c.execute(
            "INSERT INTO rate_card (role, unit, rate, verified, verified_by, verified_at, source, created_by) "
            "VALUES ('Senior analyst', 'day', 1234.5, true, 'ray', now(), 'rate sheet', 'ray')"
        )
        c.execute(
            "INSERT INTO users (email, password_hash, role) VALUES ('ray@legacy.example', 'argon2:x', 'admin')"
        )
        c.execute(
            "INSERT INTO sessions (user_id, token_hash, expires_at) "
            "SELECT id, repeat('a', 64), now() + interval '1 day' FROM users"
        )
        c.execute(
            "UPDATE system_controls SET daily_token_budget = 777000, per_bid_token_budget = 55000, "
            "unattended_value_cap = 5000, autonomous_channels = ARRAY['email'], dry_run = true, "
            "updated_by = 'ray'"
        )
        for n in range(3):
            c.execute(
                "INSERT INTO audit_log (event_type, actor, subject, detail) VALUES ('system', 'ray', %s, %s)",
                (f"legacy event {n}", json.dumps({"n": n})),
            )
        c.execute(
            "INSERT INTO notifications (dedupe_key, kind, severity, title, body) "
            "VALUES ('k1', 'test', 'info', 'Legacy note', 'a body')"
        )
        c.execute(
            "INSERT INTO escalations (rfp_id, kind, reason, raised_by) "
            "VALUES (%s, 'needs_input', 'a question', 'system')",
            (ids["feed"],),
        )
    return ids


@pytest_asyncio.fixture
async def legacy(
    admin_dsn: str, template_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[dict]:
    """A scratch database at migration 018 (the last single-operator schema), populated."""
    name = f"legacy_{uuid.uuid4().hex[:10]}"
    _admin_exec(admin_dsn, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    owner = dsn_for(admin_dsn, name)
    try:
        applied = await migrate_up(owner, stop_after=LAST_SINGLE_OPERATOR)
        assert applied[-1] == LAST_SINGLE_OPERATOR and "019_multitenancy" not in applied
        ids = populate(owner)
        yield {"owner": owner, "app": app_dsn_for(admin_dsn, name), "ids": ids}
    finally:
        set_ambient_scope_for_tests(None)
        _admin_exec(
            admin_dsn,
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)),
        )


async def test_the_operators_data_becomes_tenant_one_and_nothing_private_becomes_shared(
    legacy: dict, monkeypatch: pytest.MonkeyPatch
):
    owner, ids = legacy["owner"], legacy["ids"]
    with psycopg.connect(owner, autocommit=True) as c:
        before_tables = {
            t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608
            for t in ("bid_state", "kb_facts", "rate_card", "users", "audit_log", "notifications")
        }
    assert before_tables["audit_log"] >= 3 and before_tables["users"] == 1

    assert "019_multitenancy" in await migrate_up(
        owner
    )  # the forward migration, on a populated database
    states = dict(await status(owner))
    assert states["019_multitenancy"] == "applied" and set(states.values()) == {"applied"}
    assert await migrate_up(owner) == []  # and a second run changes nothing

    with psycopg.connect(owner, autocommit=True) as c:
        # tenant one exists, named for the verified legal name, and owns every row the operator had
        [(tid, name, state)] = c.execute("SELECT id, name, status FROM tenants").fetchall()
        assert (tid, name, state) == (ONE, LEGAL, "active")
        for table in sorted(registry.TENANT):
            if table in ("tenants",):
                continue
            stray = c.execute(
                f"SELECT count(*) FROM {table} WHERE tenant_id IS DISTINCT FROM %s",  # noqa: S608
                (ONE,),
            ).fetchone()[0]
            assert stray == 0, f"{table} has rows that are not tenant one's"
        for table, was in before_tables.items():
            now = c.execute(
                f"SELECT count(*) FROM {table} WHERE tenant_id = %s", (ONE,)
            ).fetchone()[0]  # noqa: S608
            assert now >= was, table  # (audit_log gained the migration's own event)
        # the operator's roles, controls and scope decisions came across
        assert c.execute("SELECT role FROM users").fetchone()[0] == "owner"
        ctl = c.execute(
            "SELECT daily_token_budget, per_bid_token_budget, unattended_value_cap, autonomous_channels, "
            "dry_run, kill_switch FROM system_controls WHERE tenant_id = %s",
            (ONE,),
        ).fetchone()
        assert ctl == (777000, 55000, 5000, ["email"], True, False)
        assert c.execute(
            "SELECT scope_decision, scope_decided_by FROM bid_state WHERE rfp_id = %s",
            (ids["feed"],),
        ).fetchone() == ("in_scope", "migration:019")
        assert c.execute(
            "SELECT matched FROM tenant_matches WHERE tenant_id = %s AND rfp_id = %s",
            (ONE, ids["feed"]),
        ).fetchone() == (True,)

        # what was private stays private; what came from the public feed stays shared
        owners = dict(c.execute("SELECT title, tenant_id FROM rfps").fetchall())
        assert owners == {
            "Feed tender": None,
            "Clean feed tender": None,
            "A PDF the operator forwarded": ONE,
        }
        docs = dict(c.execute("SELECT name, tenant_id FROM tender_documents").fetchall())
        assert docs == {
            "notice.txt": None,
            "clean-notice.txt": None,
            "my-quote.txt": ONE,
            "inner.txt": ONE,  # unpacked from the operator's upload, so it is theirs too
            "forwarded.pdf": ONE,
        }
        # what was worked out over a tender that has a private document quotes that document: it is private too,
        # and the shared pipeline makes the shared copy again; a tender with no private document keeps its own
        reqs = dict(c.execute("SELECT description, tenant_id FROM requirements").fetchall())
        assert reqs == {"rule from my upload": ONE, "my own requirement": ONE, "clean rule": None}
        # a tender's preparation is keyed by the tender alone: a shared tender that carries a private document
        # loses its old shared row (the platform makes it again from the public documents), so it cannot be left
        # holding tenant one's; a clean shared tender keeps its own; tenant one's own tender keeps theirs
        preps = dict(
            c.execute(
                "SELECT r.title, p.tenant_id FROM tender_preparations p JOIN rfps r ON r.id = p.rfp_id"
            ).fetchall()
        )
        assert preps == {"Clean feed tender": None, "A PDF the operator forwarded": ONE}
        cls_rows = c.execute(
            "SELECT r.title, k.method, k.tenant_id FROM classifications k JOIN rfps r ON r.id = k.rfp_id"
        ).fetchall()
        assert sorted(cls_rows, key=str) == sorted(
            [
                ("Feed tender", "rules", ONE),
                ("Feed tender", "human", ONE),
                ("Clean feed tender", "rules", None),
            ],
            key=str,
        )

    # --- as the application sees it ------------------------------------------------------------
    monkeypatch.setenv("DATABASE_URL", legacy["app"])
    monkeypatch.setenv("DATABASE_MIGRATION_URL", owner)
    from govbid.config import get_settings

    get_settings.cache_clear()
    db = await Database.connect(legacy["app"], min_size=1, max_size=3)
    try:
        import govbid.db as govbid_db

        govbid_db.set_db(db)
        with tenant_scope(ONE):
            assert await db.fetch_val("SELECT count(*) FROM bid_state") == 2
            assert (
                await db.fetch_val("SELECT count(*) FROM rfps") == 3
            )  # the two shared notices and its own
            assert await db.fetch_val("SELECT count(*) FROM kb_facts") == 1
            assert (await controls.get_controls(db=db)).daily_token_budget == 777000
            # the hash chain the operator built still verifies, and a new event extends it
            assert await audit.verify_chain(db=db) == []
            await audit.record("system", actor="test", subject="after migration", db=db)
            assert await audit.verify_chain(db=db) == []

        # a business created afterwards starts empty and sees none of it
        newcomer = await tenants.create_tenant(
            "newcomer", "Newcomer Ltd.", created_by="test", db=db
        )
        with tenant_scope(newcomer["id"]):
            for table in (
                "bid_state",
                "kb_facts",
                "rate_card",
                "users",
                "audit_log",
                "notifications",
            ):
                if table == "audit_log":
                    continue  # (its own creation event)
                assert await db.fetch_val(f"SELECT count(*) FROM {table}") == 0, table  # noqa: S608
            titles = {r["title"] for r in await db.fetch_all("SELECT title FROM rfps")}
            assert titles == {
                "Feed tender",
                "Clean feed tender",
            }  # the public notices, not the operator's PDF
            # nothing of the operator's upload, nor of what was worked out over it, reaches the newcomer
            assert {r["name"] for r in await db.fetch_all("SELECT name FROM tender_documents")} == {
                "notice.txt",
                "clean-notice.txt",
            }
            assert {
                r["description"] for r in await db.fetch_all("SELECT description FROM requirements")
            } == {"clean rule"}
            assert [
                r["method"] for r in await db.fetch_all("SELECT method FROM classifications")
            ] == ["rules"]
            fresh = await controls.get_controls(db=db)
            assert fresh.dry_run is True and fresh.daily_token_budget == 0
            assert await audit.verify_chain(db=db) == []
    finally:
        set_ambient_scope_for_tests(Scope(tenant_id=None))
        import govbid.db as govbid_db

        govbid_db.set_db(None)
        await db.close()
