"""
Anthropic tool-use schemas and executor functions for pricing operations.

Defines JSON schemas for Claude tool-use and async executor functions that
call the pricing_service directly as Python imports. Each executor converts
service results to plain dicts suitable for tool-use responses.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine
from typing import Any

from govbid.services.pricing_service import (
    adjust_inflation,
    build_pricing_model,
    compare_pricing,
    compute_benchmarks,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool schemas (Anthropic tool-use format)
# ---------------------------------------------------------------------------

PRICING_BENCHMARKS_SCHEMA: dict[str, Any] = {
    "name": "pricing_benchmarks",
    "description": (
        "Look up historical pricing benchmarks (percentiles) for a given NAICS "
        "code and optional labour category. Returns p25, median, p75, mean, "
        "and sample count from the price_benchmarks materialized view."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "naics_code": {
                "type": "string",
                "description": "Six-digit NAICS code (e.g. '541512').",
            },
            "labour_category": {
                "type": "string",
                "description": (
                    "Optional labour category to filter by (e.g. 'Senior Developer'). "
                    "Omit to get all categories for the NAICS code."
                ),
            },
        },
        "required": ["naics_code"],
    },
}

PRICING_MODEL_SCHEMA: dict[str, Any] = {
    "name": "build_pricing_model",
    "description": (
        "Build a complete pricing model for an RFP. For each labour category, "
        "looks up benchmarks, recommends a competitive unit price (55th-65th "
        "percentile), calculates totals, and stores the model in the database."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "rfp_id": {
                "type": "string",
                "description": "UUID of the RFP to build pricing for.",
            },
            "labour_categories": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "category": {"type": "string", "description": "Labour category name."},
                        "naics_code": {
                            "type": "string",
                            "description": "NAICS code for benchmarking.",
                        },
                        "quantity": {"type": "integer", "description": "Number of resources."},
                        "hours": {"type": "integer", "description": "Hours per resource."},
                    },
                    "required": ["category", "naics_code", "quantity", "hours"],
                },
                "description": "List of labour categories with quantities and hours.",
            },
        },
        "required": ["rfp_id", "labour_categories"],
    },
}

PRICING_INFLATION_SCHEMA: dict[str, Any] = {
    "name": "adjust_inflation",
    "description": (
        "Adjust a base price for CPI inflation from a base year to a target year. "
        "Uses compound inflation with Bank of Canada target rate (default 2.7%)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "base_price": {
                "type": "number",
                "description": "The original price to adjust.",
            },
            "base_year": {
                "type": "integer",
                "description": "Year the base price is from.",
            },
            "target_year": {
                "type": "integer",
                "description": "Year to adjust the price to.",
            },
            "cpi_rate": {
                "type": "number",
                "description": "Annual CPI rate as decimal (default 0.027 = 2.7%).",
            },
        },
        "required": ["base_price", "base_year", "target_year"],
    },
}

PRICING_COMPARE_SCHEMA: dict[str, Any] = {
    "name": "compare_pricing",
    "description": (
        "Compare proposed prices against market benchmarks. For each labour "
        "category, calculates percentile position, competitive score (0-100), "
        "risk level, and recommendation. Returns aggregate analysis."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "rfp_id": {
                "type": "string",
                "description": "UUID of the RFP.",
            },
            "proposed_prices": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "labour_category": {"type": "string"},
                        "naics_code": {"type": "string"},
                        "unit_price": {"type": "number"},
                    },
                    "required": ["labour_category", "naics_code", "unit_price"],
                },
                "description": "List of proposed unit prices by labour category.",
            },
        },
        "required": ["rfp_id", "proposed_prices"],
    },
}

# ---------------------------------------------------------------------------
# Executor functions
# ---------------------------------------------------------------------------


async def execute_pricing_benchmarks(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the pricing_benchmarks tool.

    Args:
        input_data: Tool input containing ``naics_code`` and optional ``labour_category``.

    Returns:
        Dict with benchmarks data, or ``error`` key on failure.
    """
    try:
        naics_code: str = input_data["naics_code"]
        labour_category: str | None = input_data.get("labour_category")
        logger.info(
            "execute_pricing_benchmarks: naics=%s, category=%s",
            naics_code,
            labour_category,
        )
        return await compute_benchmarks(naics_code, labour_category)
    except Exception as exc:
        logger.error("execute_pricing_benchmarks failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


async def execute_build_pricing_model(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the build_pricing_model tool.

    Args:
        input_data: Tool input containing ``rfp_id`` and ``labour_categories``.

    Returns:
        Dict with the complete pricing model, or ``error`` key on failure.
    """
    try:
        rfp_id: str = input_data["rfp_id"]
        labour_categories: list[dict] = input_data["labour_categories"]
        logger.info(
            "execute_build_pricing_model: rfp_id=%s, categories=%d",
            rfp_id,
            len(labour_categories),
        )
        return await build_pricing_model(rfp_id, labour_categories)
    except Exception as exc:
        logger.error("execute_build_pricing_model failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


async def execute_adjust_inflation(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the adjust_inflation tool.

    Args:
        input_data: Tool input with ``base_price``, ``base_year``, ``target_year``,
            and optional ``cpi_rate``.

    Returns:
        Dict with adjusted price details, or ``error`` key on failure.
    """
    try:
        base_price: float = input_data["base_price"]
        base_year: int = input_data["base_year"]
        target_year: int = input_data["target_year"]
        cpi_rate: float = input_data.get("cpi_rate", 0.027)
        logger.info(
            "execute_adjust_inflation: $%.2f from %d to %d (CPI=%.3f)",
            base_price,
            base_year,
            target_year,
            cpi_rate,
        )
        return await adjust_inflation(base_price, base_year, target_year, cpi_rate)
    except Exception as exc:
        logger.error("execute_adjust_inflation failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


async def execute_compare_pricing(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the compare_pricing tool.

    Args:
        input_data: Tool input with ``rfp_id`` and ``proposed_prices``.

    Returns:
        Dict with comparison analysis, or ``error`` key on failure.
    """
    try:
        rfp_id: str = input_data["rfp_id"]
        proposed_prices: list[dict] = input_data["proposed_prices"]
        logger.info(
            "execute_compare_pricing: rfp_id=%s, items=%d",
            rfp_id,
            len(proposed_prices),
        )
        return await compare_pricing(rfp_id, proposed_prices)
    except Exception as exc:
        logger.error("execute_compare_pricing failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

ExecutorFn = Callable[[dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]

PRICING_TOOLS: list[dict[str, Any]] = [
    PRICING_BENCHMARKS_SCHEMA,
    PRICING_MODEL_SCHEMA,
    PRICING_INFLATION_SCHEMA,
    PRICING_COMPARE_SCHEMA,
]
"""All pricing tool schemas in Anthropic tool-use format."""

PRICING_EXECUTORS: dict[str, ExecutorFn] = {
    "pricing_benchmarks": execute_pricing_benchmarks,
    "build_pricing_model": execute_build_pricing_model,
    "adjust_inflation": execute_adjust_inflation,
    "compare_pricing": execute_compare_pricing,
}
"""Mapping of tool name -> async executor function for dispatch."""
