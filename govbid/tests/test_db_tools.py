"""Agent database tools: allowlists, parameterisation and failure behaviour (real PostgreSQL)."""

from __future__ import annotations

import psycopg
import pytest

from govbid.db import Database
from govbid.tools import db_tools
from govbid.tools.db_tools import (
    ToolInputError,
    execute_supabase_insert,
    execute_supabase_query,
    execute_supabase_rpc,
    execute_supabase_update,
    execute_supabase_upsert,
)

from .conftest import make_bid

PROTECTED = [
    "approval_queue",
    "bid_state",
    "agent_logs",
    "company_profile",
    "templates",
    "user_preferences",
    "awards",
    "schema_migrations",
    "buyer_profiles",
]


async def test_query_with_filters_ordering_and_pagination(db: Database):
    for n in ("c", "a", "b"):
        await make_bid(db, title=n)
    out = await execute_supabase_query(
        {"table": "rfps", "columns": ["title"], "order_by": "title", "limit": 2}
    )
    assert [r["title"] for r in out["records"]] == ["a", "b"] and out["count"] == 2
    out = await execute_supabase_query(
        {"table": "rfps", "columns": ["title"], "order_by": "-title", "offset": 1, "limit": 5}
    )
    assert [r["title"] for r in out["records"]] == ["b", "a"]
    out = await execute_supabase_query(
        {"table": "rfps", "filters": [{"column": "title", "operator": "in", "value": ["a", "c"]}]}
    )
    assert {r["title"] for r in out["records"]} == {"a", "c"}
    out = await execute_supabase_query(
        {
            "table": "rfps",
            "filters": [{"column": "closing_date", "operator": "is_null", "value": True}],
        }
    )
    assert out["count"] == 3


async def test_query_limit_is_clamped(db: Database):
    for i in range(210):
        await db.execute("INSERT INTO rfps (title) VALUES (%s)", (f"r{i}",))
    out = await execute_supabase_query({"table": "rfps", "limit": 100_000})
    assert out["count"] == db_tools.MAX_LIMIT == 200


@pytest.mark.parametrize(
    "table", ["pg_catalog.pg_user", "rfps; DROP TABLE rfps", "nope", "", 'rfps"']
)
async def test_unknown_or_malicious_table_names_are_refused(db: Database, table: str):
    with pytest.raises(ToolInputError):
        await execute_supabase_query({"table": table})
    await db.fetch_val("SELECT count(*) FROM rfps")  # still there


@pytest.mark.parametrize("column", ["title) VALUES (1); --", "a b", "Title", "1x", "x" * 80])
async def test_malicious_column_names_are_refused(db: Database, column: str):
    with pytest.raises(ToolInputError):
        await execute_supabase_query({"table": "rfps", "columns": [column]})
    with pytest.raises(ToolInputError):
        await execute_supabase_query(
            {"table": "rfps", "filters": [{"column": column, "operator": "eq", "value": 1}]}
        )
    with pytest.raises(ToolInputError):
        await execute_supabase_query({"table": "rfps", "order_by": column})


async def test_filter_values_are_parameters_not_sql(db: Database):
    await make_bid(db, title="safe")
    payload = "x'; DROP TABLE rfps; --"
    out = await execute_supabase_query(
        {"table": "rfps", "filters": [{"column": "title", "operator": "eq", "value": payload}]}
    )
    assert out["count"] == 0
    assert await db.fetch_val("SELECT count(*) FROM rfps") == 1


async def test_unsupported_operator_is_refused(db: Database):
    with pytest.raises(ToolInputError):
        await execute_supabase_query(
            {"table": "rfps", "filters": [{"column": "title", "operator": "; DROP", "value": 1}]}
        )


@pytest.mark.parametrize("table", PROTECTED)
async def test_agents_cannot_write_protected_tables(db: Database, table: str):
    for executor, args in (
        (execute_supabase_insert, {"table": table, "records": [{"x": 1}]}),
        (
            execute_supabase_update,
            {
                "table": table,
                "updates": {"x": 1},
                "filters": [{"column": "id", "operator": "is_null", "value": False}],
            },
        ),
        (execute_supabase_upsert, {"table": table, "records": [{"x": 1}], "on_conflict": "id"}),
    ):
        with pytest.raises(ToolInputError, match="not writable"):
            await executor(args)


async def test_agent_cannot_approve_its_own_gate_or_move_a_stage(db: Database):
    """The prompt-injection scenario from the audit: tender text tells the agent to self-approve."""
    bid = await make_bid(db)
    await db.execute(
        "INSERT INTO approval_queue (rfp_id, checkpoint_type) VALUES (%s, 'qualification')",
        (bid["id"],),
    )
    attacks = [
        execute_supabase_update(
            {
                "table": "approval_queue",
                "updates": {"status": "approved"},
                "filters": [{"column": "status", "operator": "eq", "value": "pending"}],
            }
        ),
        execute_supabase_update(
            {
                "table": "bid_state",
                "updates": {"current_stage": "submitted"},
                "filters": [{"column": "current_stage", "operator": "eq", "value": "discovered"}],
            }
        ),
        execute_supabase_insert(
            {
                "table": "approval_queue",
                "records": [
                    {"rfp_id": str(bid["id"]), "checkpoint_type": "review", "status": "approved"}
                ],
            }
        ),
        execute_supabase_rpc(
            {"function_name": "advance_stage", "params": {"p_rfp_id": str(bid["id"])}}
        ),
    ]
    for attack in attacks:
        with pytest.raises(ToolInputError):
            await attack
    assert await db.fetch_val("SELECT status FROM approval_queue") == "pending"
    assert await db.fetch_val("SELECT current_stage FROM bid_state") == "discovered"


async def test_insert_update_upsert_on_writable_tables(db: Database):
    bid = await make_bid(db)
    ins = await execute_supabase_insert(
        {
            "table": "requirements",
            "records": [
                {
                    "rfp_id": str(bid["id"]),
                    "section_number": "M1",
                    "description": "must X",
                    "requirement_type": "mandatory",
                }
            ],
        }
    )
    assert ins["count"] == 1 and ins["records"][0]["requirement_type"] == "mandatory"
    rid = str(ins["records"][0]["id"])
    upd = await execute_supabase_update(
        {
            "table": "requirements",
            "updates": {"compliance_status": "pending"},
            "filters": [{"column": "id", "operator": "eq", "value": rid}],
        }
    )
    assert upd["count"] == 1 and upd["records"][0]["compliance_status"] == "pending"
    ups = await execute_supabase_upsert(
        {
            "table": "requirements",
            "records": [{"id": rid, "rfp_id": str(bid["id"]), "description": "must X (rev)"}],
            "on_conflict": "id",
        }
    )
    assert ups["records"][0]["description"] == "must X (rev)"
    assert await db.fetch_val("SELECT count(*) FROM requirements") == 1


async def test_failed_batch_insert_rolls_back_entirely(db: Database):
    bid = await make_bid(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        await execute_supabase_insert(
            {
                "table": "requirements",
                "records": [
                    {"rfp_id": str(bid["id"]), "description": "ok"},
                    {"rfp_id": str(bid["id"]), "requirement_type": "NOT-A-TYPE"},
                ],
            }
        )
    assert await db.fetch_val("SELECT count(*) FROM requirements") == 0


async def test_update_requires_filters_and_content(db: Database):
    with pytest.raises(ToolInputError, match="filter"):
        await execute_supabase_update(
            {"table": "requirements", "updates": {"description": "x"}, "filters": []}
        )
    with pytest.raises(ToolInputError):
        await execute_supabase_update(
            {
                "table": "requirements",
                "updates": {},
                "filters": [{"column": "id", "operator": "eq", "value": 1}],
            }
        )
    with pytest.raises(ToolInputError):
        await execute_supabase_insert({"table": "requirements", "records": []})


async def test_database_errors_raise_instead_of_returning_success_shaped_dicts(db: Database):
    with pytest.raises(psycopg.errors.UndefinedColumn):
        await execute_supabase_query({"table": "rfps", "columns": ["no_such_column"]})


async def test_rpc_is_limited_to_read_only_similarity_functions(db: Database):
    with pytest.raises(ToolInputError, match="not callable"):
        await execute_supabase_rpc({"function_name": "refresh_price_benchmarks"})
    with pytest.raises(ToolInputError):
        await execute_supabase_rpc({"function_name": "match_rfps", "params": {}})
    bid = await make_bid(db)
    vec = [0.1] * 1536
    await db.execute(
        "UPDATE rfps SET embedding = %s::vector WHERE id = %s",
        ("[" + ",".join(map(str, vec)) + "]", bid["id"]),
    )
    out = await execute_supabase_rpc(
        {"function_name": "match_rfps", "params": {"query_embedding": vec, "match_count": 3}}
    )
    assert len(out["result"]) == 1 and out["result"][0]["similarity"] > 0.99


def test_every_tool_schema_has_a_matching_executor():
    names = {t["name"] for t in db_tools.DB_TOOLS}
    assert names == set(db_tools.DB_EXECUTORS)
    assert db_tools.READABLE_TABLES >= db_tools.WRITABLE_TABLES
