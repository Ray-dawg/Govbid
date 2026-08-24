"""
Shared Supabase tool schemas and executor functions for GovBid AI agents.

Defines the universal DB access layer that ALL agents use for database
operations. Each tool has:
  1. A SCHEMA dict in Anthropic's tool-use JSON format
  2. An EXECUTOR async function that receives parsed input and performs the op

Tools: supabase_query, supabase_insert, supabase_update, supabase_upsert, supabase_rpc
"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable, Coroutine

from supabase import Client, create_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Lazy Supabase client singleton
# ---------------------------------------------------------------------------

_supabase_client: Client | None = None


def _get_client() -> Client:
    """Return a lazily-initialised Supabase client using env vars."""
    global _supabase_client
    if _supabase_client is None:
        url = os.environ.get("SUPABASE_URL")
        key = os.environ.get("SUPABASE_SERVICE_KEY") or os.environ.get("SUPABASE_ANON_KEY")
        if not url or not key:
            raise EnvironmentError(
                "SUPABASE_URL and SUPABASE_SERVICE_KEY (or SUPABASE_ANON_KEY) "
                "must be set in environment variables."
            )
        _supabase_client = create_client(url, key)
        logger.info("Supabase client initialised for %s", url)
    return _supabase_client


# ---------------------------------------------------------------------------
# Operator mapping for filters
# ---------------------------------------------------------------------------

_OPERATOR_MAP: dict[str, str] = {
    "eq": "eq",
    "neq": "neq",
    "gt": "gt",
    "gte": "gte",
    "lt": "lt",
    "lte": "lte",
    "like": "like",
    "ilike": "ilike",
    "is": "is_",
    "in": "in_",
    "contains": "contains",
    "contained_by": "contained_by",
    "overlaps": "overlaps",
}


def _apply_filters(query: Any, filters: list[dict[str, Any]]) -> Any:
    """Apply a list of {column, operator, value} filter dicts to a PostgREST query."""
    for f in filters:
        col = f["column"]
        op = f["operator"]
        val = f["value"]
        method_name = _OPERATOR_MAP.get(op)
        if method_name is None:
            raise ValueError(f"Unsupported filter operator: {op!r}")
        query = getattr(query, method_name)(col, val)
    return query


# ===================================================================
# 1. supabase_query
# ===================================================================

SUPABASE_QUERY_SCHEMA: dict[str, Any] = {
    "name": "supabase_query",
    "description": (
        "Query records from any Supabase table with optional filters, "
        "ordering, and pagination. Returns a list of matching records."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {
                "type": "string",
                "description": "Name of the table to query.",
            },
            "columns": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Columns to select. Omit for all columns (*).",
            },
            "filters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "column": {"type": "string"},
                        "operator": {
                            "type": "string",
                            "enum": list(_OPERATOR_MAP.keys()),
                        },
                        "value": {},
                    },
                    "required": ["column", "operator", "value"],
                },
                "description": "Optional list of filter conditions.",
            },
            "order_by": {
                "type": "string",
                "description": (
                    "Column to order results by. Prefix with '-' for descending "
                    "(e.g. '-created_at')."
                ),
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of records to return (default 50).",
                "default": 50,
            },
            "offset": {
                "type": "integer",
                "description": "Number of records to skip for pagination.",
            },
        },
        "required": ["table"],
    },
}


async def execute_supabase_query(params: dict[str, Any]) -> dict[str, Any]:
    """Execute a query against a Supabase table.

    Args:
        params: Parsed tool input matching ``SUPABASE_QUERY_SCHEMA``.

    Returns:
        Dict with ``records`` list on success, or ``error`` string on failure.
    """
    try:
        client = _get_client()
        table = params["table"]
        columns = params.get("columns")
        select_expr = ",".join(columns) if columns else "*"

        query = client.table(table).select(select_expr)

        # Filters
        filters = params.get("filters")
        if filters:
            query = _apply_filters(query, filters)

        # Ordering
        order_by = params.get("order_by")
        if order_by:
            descending = order_by.startswith("-")
            col = order_by.lstrip("-")
            query = query.order(col, desc=descending)

        # Pagination
        limit = params.get("limit", 50)
        offset = params.get("offset")
        query = query.limit(limit)
        if offset is not None:
            query = query.offset(offset)

        response = query.execute()
        logger.info(
            "supabase_query: table=%s returned %d records",
            table,
            len(response.data),
        )
        return {"records": response.data, "count": len(response.data)}

    except Exception as exc:
        logger.exception("supabase_query failed")
        return {"error": str(exc)}


# ===================================================================
# 2. supabase_insert
# ===================================================================

SUPABASE_INSERT_SCHEMA: dict[str, Any] = {
    "name": "supabase_insert",
    "description": (
        "Insert one or more records into a Supabase table. "
        "Returns the inserted records with their generated IDs."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {
                "type": "string",
                "description": "Name of the table to insert into.",
            },
            "records": {
                "type": "array",
                "items": {"type": "object"},
                "description": "List of record dicts to insert.",
            },
        },
        "required": ["table", "records"],
    },
}


async def execute_supabase_insert(params: dict[str, Any]) -> dict[str, Any]:
    """Insert records into a Supabase table.

    Args:
        params: Parsed tool input matching ``SUPABASE_INSERT_SCHEMA``.

    Returns:
        Dict with ``records`` list on success, or ``error`` string on failure.
    """
    try:
        client = _get_client()
        table = params["table"]
        records = params["records"]

        response = client.table(table).insert(records).execute()
        logger.info(
            "supabase_insert: table=%s inserted %d records",
            table,
            len(response.data),
        )
        return {"records": response.data, "count": len(response.data)}

    except Exception as exc:
        logger.exception("supabase_insert failed")
        return {"error": str(exc)}


# ===================================================================
# 3. supabase_update
# ===================================================================

SUPABASE_UPDATE_SCHEMA: dict[str, Any] = {
    "name": "supabase_update",
    "description": (
        "Update records in a Supabase table that match the given filters. "
        "Returns the updated records."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {
                "type": "string",
                "description": "Name of the table to update.",
            },
            "updates": {
                "type": "object",
                "description": "Dict of column names to new values.",
            },
            "filters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "column": {"type": "string"},
                        "operator": {
                            "type": "string",
                            "enum": list(_OPERATOR_MAP.keys()),
                        },
                        "value": {},
                    },
                    "required": ["column", "operator", "value"],
                },
                "description": "Filter conditions to identify records to update.",
            },
        },
        "required": ["table", "updates", "filters"],
    },
}


async def execute_supabase_update(params: dict[str, Any]) -> dict[str, Any]:
    """Update matching records in a Supabase table.

    Args:
        params: Parsed tool input matching ``SUPABASE_UPDATE_SCHEMA``.

    Returns:
        Dict with ``records`` list on success, or ``error`` string on failure.
    """
    try:
        client = _get_client()
        table = params["table"]
        updates = params["updates"]
        filters = params["filters"]

        query = client.table(table).update(updates)
        query = _apply_filters(query, filters)
        response = query.execute()

        logger.info(
            "supabase_update: table=%s updated %d records",
            table,
            len(response.data),
        )
        return {"records": response.data, "count": len(response.data)}

    except Exception as exc:
        logger.exception("supabase_update failed")
        return {"error": str(exc)}


# ===================================================================
# 4. supabase_upsert
# ===================================================================

SUPABASE_UPSERT_SCHEMA: dict[str, Any] = {
    "name": "supabase_upsert",
    "description": (
        "Upsert (insert or update on conflict) records in a Supabase table. "
        "Records that match the conflict column are updated; others are inserted."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "table": {
                "type": "string",
                "description": "Name of the table to upsert into.",
            },
            "records": {
                "type": "array",
                "items": {"type": "object"},
                "description": "List of record dicts to upsert.",
            },
            "on_conflict": {
                "type": "string",
                "description": "Column name used for conflict resolution (e.g. 'id').",
            },
        },
        "required": ["table", "records", "on_conflict"],
    },
}


async def execute_supabase_upsert(params: dict[str, Any]) -> dict[str, Any]:
    """Upsert records into a Supabase table.

    Args:
        params: Parsed tool input matching ``SUPABASE_UPSERT_SCHEMA``.

    Returns:
        Dict with ``records`` list on success, or ``error`` string on failure.
    """
    try:
        client = _get_client()
        table = params["table"]
        records = params["records"]
        on_conflict = params["on_conflict"]

        response = (
            client.table(table)
            .upsert(records, on_conflict=on_conflict)
            .execute()
        )
        logger.info(
            "supabase_upsert: table=%s upserted %d records",
            table,
            len(response.data),
        )
        return {"records": response.data, "count": len(response.data)}

    except Exception as exc:
        logger.exception("supabase_upsert failed")
        return {"error": str(exc)}


# ===================================================================
# 5. supabase_rpc
# ===================================================================

SUPABASE_RPC_SCHEMA: dict[str, Any] = {
    "name": "supabase_rpc",
    "description": (
        "Call a Postgres function (RPC) in Supabase, such as "
        "search_similar, advance_stage, or custom stored procedures. "
        "Returns the function result."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "function_name": {
                "type": "string",
                "description": "Name of the Postgres function to call.",
            },
            "params": {
                "type": "object",
                "description": "Dict of parameters to pass to the function.",
                "default": {},
            },
        },
        "required": ["function_name"],
    },
}


async def execute_supabase_rpc(params: dict[str, Any]) -> dict[str, Any]:
    """Call a Postgres RPC function via Supabase.

    Args:
        params: Parsed tool input matching ``SUPABASE_RPC_SCHEMA``.

    Returns:
        Dict with ``result`` on success, or ``error`` string on failure.
    """
    try:
        client = _get_client()
        function_name = params["function_name"]
        rpc_params = params.get("params", {})

        response = client.rpc(function_name, rpc_params).execute()
        logger.info("supabase_rpc: called %s", function_name)
        return {"result": response.data}

    except Exception as exc:
        logger.exception("supabase_rpc failed")
        return {"error": str(exc)}


# ===================================================================
# Aggregated registries
# ===================================================================

# Type alias for executor functions
ExecutorFn = Callable[[dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]

SUPABASE_TOOLS: list[dict[str, Any]] = [
    SUPABASE_QUERY_SCHEMA,
    SUPABASE_INSERT_SCHEMA,
    SUPABASE_UPDATE_SCHEMA,
    SUPABASE_UPSERT_SCHEMA,
    SUPABASE_RPC_SCHEMA,
]
"""All Supabase tool schemas in Anthropic tool-use format, ready to pass to the API."""

SUPABASE_EXECUTORS: dict[str, ExecutorFn] = {
    "supabase_query": execute_supabase_query,
    "supabase_insert": execute_supabase_insert,
    "supabase_update": execute_supabase_update,
    "supabase_upsert": execute_supabase_upsert,
    "supabase_rpc": execute_supabase_rpc,
}
"""Mapping of tool name -> async executor function for dispatch."""
