"""Schema and migration-runner contract tests (real PostgreSQL)."""

from __future__ import annotations

import psycopg
import pytest

from govbid.db import Database
from govbid.db.migrate import MigrationError, discover, migrate_up, status

from .conftest import force_stage, make_bid


async def test_all_migrations_applied_on_fresh_database(db: Database):
    applied = {r["version"] for r in await db.fetch_all("SELECT version FROM schema_migrations")}
    assert applied == {m.version for m in discover()}
    assert len(applied) >= 11


async def test_second_run_is_a_noop(db_dsn: str, db: Database):
    assert await migrate_up(db_dsn) == []
    states = {state for _, state in await status(db_dsn)}
    assert states == {"applied"}


async def test_reference_seeds_are_idempotent(db_dsn: str, db: Database):
    tables = ("naics_reference", "department_reference", "company_profile")
    before = {t: await db.fetch_val(f"SELECT count(*) FROM {t}") for t in tables}
    await migrate_up(db_dsn)
    await migrate_up(db_dsn)
    after = {t: await db.fetch_val(f"SELECT count(*) FROM {t}") for t in tables}
    assert before == after
    assert before["naics_reference"] > 30 and before["department_reference"] > 30
    assert before["company_profile"] == 1


async def test_seed_company_row_is_unverified_and_carries_only_the_legal_name(db: Database):
    row = await db.fetch_one("SELECT * FROM company_profile")
    assert row["legal_name"] == "Ray's G-contracting Service Corp"
    assert row["verified"] is False
    for empty in (
        "business_number",
        "duns_number",
        "cage_code",
        "capabilities_statement",
        "certifications",
        "naics_codes",
        "address",
        "website",
    ):
        assert row[empty] is None, empty
    assert row["key_personnel"] == [] and row["past_contracts"] == []


async def test_no_unverified_fixture_content_is_seeded(db: Database):
    assert await db.fetch_val("SELECT count(*) FROM templates") == 0
    # the old fixtures named a different company; none of that may reach the database
    leaked = await db.fetch_val(
        "SELECT count(*) FROM company_profile WHERE company_name ILIKE '%myra%'"
    )
    assert leaked == 0


async def test_checksum_drift_is_refused(db_dsn: str, db: Database):
    await db.execute(
        "UPDATE schema_migrations SET checksum = 'deadbeef' WHERE version = '001_core_schema'"
    )
    states = dict(await status(db_dsn))
    assert states["001_core_schema"] == "DRIFT"
    with pytest.raises(MigrationError, match="modified after being applied"):
        await migrate_up(db_dsn)


async def test_every_expected_table_exists(db: Database):
    expected = {
        "rfps",
        "requirements",
        "proposal_sections",
        "pricing_models",
        "compliance_checklists",
        "bid_state",
        "awards",
        "award_line_items",
        "buyer_profiles",
        "vendor_intelligence",
        "agent_logs",
        "approval_queue",
        "templates",
        "company_profile",
        "rfp_chunks",
        "user_preferences",
        "naics_reference",
        "department_reference",
        "schema_migrations",
        "feed_runs",
        "feed_rejects",
        "tender_versions",
        "tender_events",
        "tender_documents",
        "tender_preparations",
        "classifications",
    }
    have = {
        r["tablename"]
        for r in await db.fetch_all("SELECT tablename FROM pg_tables WHERE schemaname='public'")
    }
    assert expected <= have
    assert (
        await db.fetch_val("SELECT count(*) FROM pg_matviews WHERE matviewname='price_benchmarks'")
        == 1
    )


async def test_embedding_columns_are_1536_wide(db: Database):
    for table in ("rfps", "awards", "templates", "rfp_chunks"):
        dims = await db.fetch_val(
            "SELECT atttypmod FROM pg_attribute WHERE attrelid = %s::regclass "
            "AND attname = 'embedding'",
            (table,),
        )
        assert dims == 1536, table


@pytest.mark.parametrize("gate", ["qualification", "compliance", "review", "submission"])
async def test_approval_queue_accepts_every_real_gate(db: Database, gate: str):
    bid = await make_bid(db)
    await db.execute(
        "INSERT INTO approval_queue (rfp_id, checkpoint_type) VALUES (%s, %s)", (bid["id"], gate)
    )


async def test_approval_queue_rejects_unknown_gate(db: Database):
    bid = await make_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await db.execute(
            "INSERT INTO approval_queue (rfp_id, checkpoint_type) "
            "VALUES (%s, 'qualification_go_nogo')",
            (bid["id"],),
        )


async def test_only_one_pending_approval_per_gate(db: Database):
    bid = await make_bid(db)
    ins = "INSERT INTO approval_queue (rfp_id, checkpoint_type) VALUES (%s, 'qualification')"
    await db.execute(ins, (bid["id"],))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db.execute(ins, (bid["id"],))
    # once decided, a new request for the same gate is allowed
    await db.execute("UPDATE approval_queue SET status = 'rejected'")
    await db.execute(ins, (bid["id"],))


async def test_awards_dedupe_key_is_unique(db: Database):
    ins = "INSERT INTO awards (title, dedupe_key) VALUES ('a', %s)"
    await db.execute(ins, ("k1",))
    with pytest.raises(psycopg.errors.UniqueViolation):
        await db.execute(ins, ("k1",))


async def test_stage_change_trigger_writes_audit_row(db: Database):
    bid = await make_bid(db)
    await force_stage(db, bid["id"], "qualified")  # setup: the real path needs an approval
    row = await db.fetch_one("SELECT * FROM agent_logs WHERE action = 'stage_change'")
    assert row["rfp_id"] == bid["id"]
    assert "discovered to qualified" in row["input_summary"]
    event = await db.fetch_one("SELECT * FROM audit_log WHERE event_type = 'stage_change'")
    assert event["rfp_id"] == bid["id"] and event["detail"] == {
        "from": "discovered",
        "to": "qualified",
    }


async def test_similarity_functions_work(db: Database):
    vec = "[" + ",".join(["0.1"] * 1536) + "]"
    bid = await make_bid(db)
    await db.execute("UPDATE rfps SET embedding = %s::vector WHERE id = %s", (vec, bid["id"]))
    rows = await db.fetch_all("SELECT * FROM match_rfps(%s::vector, 5)", (vec,))
    assert len(rows) == 1 and rows[0]["similarity"] > 0.999
    rows = await db.fetch_all("SELECT * FROM search_similar(%s::vector, 5, 'rfps')", (vec,))
    assert len(rows) == 1


async def test_the_unguarded_advance_stage_function_no_longer_exists(db: Database):
    """The 007 helper let any caller jump forward several stages (discovered -> drafting) with no
    approval. Stage movement now goes only through gates, enforced by trigger_guard_stage
    (tests in test_stage_guard.py); the function is dropped by migration 011."""
    assert await db.fetch_val("SELECT count(*) FROM pg_proc WHERE proname = 'advance_stage'") == 0
