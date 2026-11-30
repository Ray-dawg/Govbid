"""Per-agent tool sets: the single place that decides what each agent can do.

An agent receives EXACTLY the tools listed for it here, nothing inherited, nothing generic.
Read this table to know every capability the system grants to a model:

  * only ``ingestion``, ``decomposer``, ``architecture``, ``writer`` and ``compliance`` have any
    write tool, and each write tool is bound to the run's bid and touches one agent-output table;
  * ``copilot`` and ``award_intel`` and ``qualification`` and ``pricing`` are read-only;
  * no agent has a tool for approvals, stage state, budgets/controls, users, or audit tables.

``test_tool_policy.py`` pins this table and checks the prompts against it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from govbid.tools.catalog import CATALOG
from govbid.tools.framework import Tool

AGENT_TOOLS: dict[str, tuple[str, ...]] = {
    "ingestion": (
        "get_rfp",
        "find_rfp_by_solicitation",
        "pdf_extract",
        "pdf_extract_tables",
        "pdf_chunk",
        "embed_text",
        "embed_batch",
        "update_rfp_fields",
        "save_rfp_chunks",
    ),
    "award_intel": (
        "search_awards",
        "get_buyer_profile",
        "get_vendor_profile",
        "embed_search",
        "pricing_benchmarks",
    ),
    "qualification": (
        "get_rfp",
        "get_rfp_chunks",
        "list_requirements",
        "get_company_profile",
        "search_awards",
        "get_buyer_profile",
        "embed_search",
    ),
    "decomposer": (
        "get_rfp",
        "get_rfp_chunks",
        "pdf_chunk",
        "embed_search",
        "save_requirements",
        "save_compliance_items",
    ),
    "pricing": (
        "get_rfp",
        "list_requirements",
        "get_company_profile",
        "search_awards",
        "pricing_benchmarks",
        "adjust_inflation",
        "compare_pricing",
    ),
    "architecture": (
        "get_rfp",
        "get_rfp_chunks",
        "list_requirements",
        "list_templates",
        "embed_search",
        "save_proposal_sections",
    ),
    "writer": (
        "get_rfp",
        "get_rfp_chunks",
        "list_requirements",
        "list_proposal_sections",
        "get_company_profile",
        "list_templates",
        "embed_search",
        "save_proposal_sections",
    ),
    "compliance": (
        "get_rfp",
        "list_requirements",
        "list_proposal_sections",
        "list_compliance_items",
        "embed_search",
        "save_compliance_items",
    ),
    "extractor": (),  # NO tools: it reads a passage it is handed and answers through submit_result
    "classifier": (),  # NO tools: it reads passages it is handed and answers through submit_result
    "copilot": (  # READ-ONLY. Enforced in code: every tool below has access == "read".
        "list_bids",
        "get_bid",
        "get_bid_status",
        "get_rfp",
        "list_requirements",
        "list_proposal_sections",
        "list_compliance_items",
        "search_awards",
        "get_buyer_profile",
        "get_vendor_profile",
        "embed_search",
    ),
}

ExecutorFn = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def tools_for(agent_key: str) -> list[Tool]:
    try:
        names = AGENT_TOOLS[agent_key]
    except KeyError:
        raise KeyError(f"no tool policy is defined for agent {agent_key!r}") from None
    missing = [n for n in names if n not in CATALOG]
    if missing:
        raise KeyError(f"tool policy for {agent_key!r} names unknown tools: {missing}")
    return [CATALOG[n] for n in names]


def build_toolset(
    agent_key: str,
) -> tuple[list[dict[str, Any]], dict[str, ExecutorFn], dict[str, str]]:
    """Return ``(schemas, executors, access)`` for an agent, from the policy table only."""
    tools = tools_for(agent_key)

    def _executor(tool: Tool) -> ExecutorFn:
        async def run(raw: dict[str, Any]) -> dict[str, Any]:
            return await tool.execute(raw)

        return run

    return (
        [t.schema() for t in tools],
        {t.name: _executor(t) for t in tools},
        {t.name: t.access for t in tools},
    )
