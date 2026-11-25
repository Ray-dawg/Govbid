"""
Interim, allowlisted database tools for agents.

STOPGAP. Phase 1 replaces these generic tools with narrow, typed, per-agent tools. Until
then this module enforces the minimum that the audit (STATUS_REPORT.md section 6, items 5/9/10)
showed was missing:

  * agents can READ a fixed set of tables and WRITE only to agent-output tables;
  * approvals, stage state, audit logs, company facts, templates, awards and user settings are
    never writable by an agent, whatever the model asks for;
  * only parameterised SQL; table/column names pass an allowlist / identifier regex;
  * failures RAISE. ``BaseAgent`` catches tool exceptions, logs them, and returns the error to
    the model; nothing here hides an error behind a "success"-shaped dict.

Tool names are unchanged so existing prompts keep working.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Coroutine
from typing import Any

from govbid.db import Jsonb, get_db, ident, vec_literal

logger = logging.getLogger(__name__)

READABLE_TABLES: frozenset[str] = frozenset(
    {
        "rfps",
        "rfp_chunks",
        "requirements",
        "proposal_sections",
        "pricing_models",
        "compliance_checklists",
        "awards",
        "award_line_items",
        "buyer_profiles",
        "vendor_intelligence",
        "templates",
        "company_profile",
        "naics_reference",
        "department_reference",
        "price_benchmarks",
        "bid_state",
        "approval_queue",
        "agent_logs",
    }
)

# Agent-output tables only. NEVER: approval_queue, bid_state, agent_logs, company_profile,
# templates, awards, user_preferences, schema_migrations.
WRITABLE_TABLES: frozenset[str] = frozenset(
    {
        "rfps",
        "rfp_chunks",
        "requirements",
        "proposal_sections",
        "pricing_models",
        "compliance_checklists",
    }
)

RPC_ALLOWLIST: frozenset[str] = frozenset(
    {"match_rfps", "match_awards", "match_templates", "search_similar"}
)

MAX_LIMIT = 200
_COLUMN_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

_OPERATORS = ("eq", "neq", "gt", "gte", "lt", "lte", "like", "ilike", "is_null", "in")
_SQL_OP = {
    "eq": "=",
    "neq": "<>",
    "gt": ">",
    "gte": ">=",
    "lt": "<",
    "lte": "<=",
    "like": "LIKE",
    "ilike": "ILIKE",
}


class ToolInputError(ValueError):
    """The model supplied an invalid or disallowed tool argument."""


def _col(name: str) -> str:
    if not isinstance(name, str) or not _COLUMN_RE.match(name):
        raise ToolInputError(f"invalid column name: {name!r}")
    return '"' + name + '"'


def _table(name: str, allowed: frozenset[str], verb: str) -> str:
    try:
        return ident(name, allowed)
    except ValueError:
        raise ToolInputError(f"table {name!r} is not {verb} by agents") from None


def _where(filters: list[dict[str, Any]] | None) -> tuple[str, list[Any]]:
    if not filters:
        return "", []
    parts: list[str] = []
    params: list[Any] = []
    for f in filters:
        op = f.get("operator")
        col = _col(f.get("column"))
        value = f.get("value")
        if op == "is_null":
            parts.append(f"{col} IS {'NULL' if value else 'NOT NULL'}")
        elif op == "in":
            if not isinstance(value, list) or not value:
                raise ToolInputError("'in' requires a non-empty list")
            parts.append(f"{col} = ANY(%s)")
            params.append(value)
        elif op in _SQL_OP:
            parts.append(f"{col} {_SQL_OP[op]} %s")
            params.append(value)
        else:
            raise ToolInputError(f"unsupported operator: {op!r}")
    return " WHERE " + " AND ".join(parts), params


def _adapt(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (Jsonb(v) if isinstance(v, (dict, list)) else v) for k, v in row.items()}


_FILTER_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "column": {"type": "string"},
            "operator": {"type": "string", "enum": list(_OPERATORS)},
            "value": {},
        },
        "required": ["column", "operator", "value"],
    },
}

SUPABASE_QUERY_SCHEMA: dict[str, Any] = {
    "name": "supabase_query",
    "description": (
        "Read records from an allowed table with optional filters, ordering and pagination. "
        "Read-only."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {"type": "string", "description": "Table to read."},
            "columns": {"type": "array", "items": {"type": "string"}},
            "filters": {**_FILTER_SCHEMA, "description": "AND-ed filter conditions."},
            "order_by": {"type": "string", "description": "Column; prefix '-' for descending."},
            "limit": {"type": "integer", "default": 50},
            "offset": {"type": "integer"},
        },
        "required": ["table"],
    },
}

SUPABASE_INSERT_SCHEMA: dict[str, Any] = {
    "name": "supabase_insert",
    "description": "Insert records into an agent-output table (requirements, proposal_sections, ...).",
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {"type": "string"},
            "records": {"type": "array", "items": {"type": "object"}},
        },
        "required": ["table", "records"],
    },
}

SUPABASE_UPDATE_SCHEMA: dict[str, Any] = {
    "name": "supabase_update",
    "description": "Update records in an agent-output table that match the filters (filters required).",
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {"type": "string"},
            "updates": {"type": "object"},
            "filters": _FILTER_SCHEMA,
        },
        "required": ["table", "updates", "filters"],
    },
}

SUPABASE_UPSERT_SCHEMA: dict[str, Any] = {
    "name": "supabase_upsert",
    "description": "Upsert records into an agent-output table on a unique conflict column.",
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {"type": "string"},
            "records": {"type": "array", "items": {"type": "object"}},
            "on_conflict": {"type": "string"},
        },
        "required": ["table", "records", "on_conflict"],
    },
}

SUPABASE_RPC_SCHEMA: dict[str, Any] = {
    "name": "supabase_rpc",
    "description": "Call an allowed read-only database function (similarity search).",
    "input_schema": {
        "type": "object",
        "properties": {
            "function_name": {"type": "string"},
            "params": {"type": "object", "default": {}},
        },
        "required": ["function_name"],
    },
}


async def execute_supabase_query(params: dict[str, Any]) -> dict[str, Any]:
    table = _table(params["table"], READABLE_TABLES, "readable")
    columns = params.get("columns")
    select_expr = ", ".join(_col(c) for c in columns) if columns else "*"
    where, args = _where(params.get("filters"))

    order = ""
    order_by = params.get("order_by")
    if order_by:
        desc = order_by.startswith("-")
        order = f" ORDER BY {_col(order_by.lstrip('-'))}{' DESC' if desc else ''}"

    limit = max(1, min(int(params.get("limit", 50)), MAX_LIMIT))
    offset = max(0, int(params.get("offset") or 0))
    rows = await get_db().fetch_all(
        f"SELECT {select_expr} FROM {table}{where}{order} LIMIT %s OFFSET %s",
        [*args, limit, offset],
    )
    return {"records": rows, "count": len(rows)}


async def execute_supabase_insert(params: dict[str, Any]) -> dict[str, Any]:
    table = _table(params["table"], WRITABLE_TABLES, "writable")
    records = params["records"]
    if not isinstance(records, list) or not records:
        raise ToolInputError("records must be a non-empty list")
    out: list[dict[str, Any]] = []
    async with get_db().transaction() as conn:
        for rec in records:
            if not isinstance(rec, dict) or not rec:
                raise ToolInputError("each record must be a non-empty object")
            cols = ", ".join(_col(c) for c in rec)
            ph = ", ".join(["%s"] * len(rec))
            cur = await conn.execute(
                f"INSERT INTO {table} ({cols}) VALUES ({ph}) RETURNING *",
                list(_adapt(rec).values()),
            )
            out.append(await cur.fetchone())
    return {"records": out, "count": len(out)}


async def execute_supabase_update(params: dict[str, Any]) -> dict[str, Any]:
    table = _table(params["table"], WRITABLE_TABLES, "writable")
    updates = params["updates"]
    if not isinstance(updates, dict) or not updates:
        raise ToolInputError("updates must be a non-empty object")
    where, wargs = _where(params.get("filters"))
    if not where:
        raise ToolInputError("update requires at least one filter")
    sets = ", ".join(f"{_col(c)} = %s" for c in updates)
    rows = await get_db().fetch_all(
        f"UPDATE {table} SET {sets}{where} RETURNING *", [*_adapt(updates).values(), *wargs]
    )
    return {"records": rows, "count": len(rows)}


async def execute_supabase_upsert(params: dict[str, Any]) -> dict[str, Any]:
    table = _table(params["table"], WRITABLE_TABLES, "writable")
    conflict = _col(params["on_conflict"])
    records = params["records"]
    if not isinstance(records, list) or not records:
        raise ToolInputError("records must be a non-empty list")
    out: list[dict[str, Any]] = []
    async with get_db().transaction() as conn:
        for rec in records:
            if not isinstance(rec, dict) or not rec:
                raise ToolInputError("each record must be a non-empty object")
            cols = ", ".join(_col(c) for c in rec)
            ph = ", ".join(["%s"] * len(rec))
            sets = ", ".join(f"{_col(c)} = EXCLUDED.{_col(c)}" for c in rec if _col(c) != conflict)
            tail = f"DO UPDATE SET {sets}" if sets else "DO NOTHING"
            cur = await conn.execute(
                f"INSERT INTO {table} ({cols}) VALUES ({ph}) "
                f"ON CONFLICT ({conflict}) {tail} RETURNING *",
                list(_adapt(rec).values()),
            )
            row = await cur.fetchone()
            if row:
                out.append(row)
    return {"records": out, "count": len(out)}


async def execute_supabase_rpc(params: dict[str, Any]) -> dict[str, Any]:
    name = params["function_name"]
    if name not in RPC_ALLOWLIST:
        raise ToolInputError(f"function {name!r} is not callable by agents")
    args = dict(params.get("params") or {})
    emb = args.get("query_embedding")
    if not isinstance(emb, list) or not emb:
        raise ToolInputError("query_embedding (list of floats) is required")
    count = max(1, min(int(args.get("match_count", 10)), MAX_LIMIT))
    if name == "search_similar":
        table_name = args.get("table_name", "rfps")
        rows = await get_db().fetch_all(
            "SELECT * FROM search_similar(%s::vector, %s, %s)",
            (vec_literal(emb), count, table_name),
        )
    elif name == "match_templates":
        rows = await get_db().fetch_all(
            "SELECT * FROM match_templates(%s::vector, %s, %s)",
            (vec_literal(emb), count, args.get("filter_category")),
        )
    else:
        rows = await get_db().fetch_all(
            f"SELECT * FROM {name}(%s::vector, %s)", (vec_literal(emb), count)
        )
    return {"result": rows}


ExecutorFn = Callable[[dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]

DB_TOOLS: list[dict[str, Any]] = [
    SUPABASE_QUERY_SCHEMA,
    SUPABASE_INSERT_SCHEMA,
    SUPABASE_UPDATE_SCHEMA,
    SUPABASE_UPSERT_SCHEMA,
    SUPABASE_RPC_SCHEMA,
]

DB_EXECUTORS: dict[str, ExecutorFn] = {
    "supabase_query": execute_supabase_query,
    "supabase_insert": execute_supabase_insert,
    "supabase_update": execute_supabase_update,
    "supabase_upsert": execute_supabase_upsert,
    "supabase_rpc": execute_supabase_rpc,
}
