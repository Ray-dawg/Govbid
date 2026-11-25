"""
Anthropic tool-use schemas and executor functions for document assembly operations.

Defines three tools (assemble_proposal, generate_compliance_matrix,
generate_pricing_table) that agents can invoke via Claude's tool-use protocol.
Executors delegate to ``govbid.services.assembly_service`` and base64-encode
any document bytes in the response for safe JSON transport.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable
from typing import Any

from govbid.services.assembly_service import (
    assemble_proposal,
    generate_compliance_matrix,
    generate_pricing_table,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool schemas (Anthropic tool-use format)
# ---------------------------------------------------------------------------

ASSEMBLE_PROPOSAL_SCHEMA: dict[str, Any] = {
    "name": "assemble_proposal",
    "description": (
        "Generates a complete proposal document (Word .docx) from drafted "
        "sections stored in the database for a given RFP. Includes a cover "
        "page, table of contents, executive summary, and all proposal "
        "sections with professional formatting. Returns the document as a "
        "base64-encoded string."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "rfp_id": {
                "type": "string",
                "description": "The UUID of the RFP to assemble a proposal for.",
            },
            "output_format": {
                "type": "string",
                "description": (
                    "Output document format. Currently only 'docx' is supported. "
                    "Defaults to 'docx'."
                ),
                "default": "docx",
            },
        },
        "required": ["rfp_id"],
    },
}

GENERATE_COMPLIANCE_MATRIX_SCHEMA: dict[str, Any] = {
    "name": "generate_compliance_matrix",
    "description": (
        "Generates a compliance matrix Excel spreadsheet (.xlsx) for a given "
        "RFP. Cross-references requirements with compliance checklists and "
        "produces a colour-coded matrix with summary statistics and risk "
        "assessment. Returns the spreadsheet as a base64-encoded string."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "rfp_id": {
                "type": "string",
                "description": "The UUID of the RFP to generate the compliance matrix for.",
            },
        },
        "required": ["rfp_id"],
    },
}

GENERATE_PRICING_TABLE_SCHEMA: dict[str, Any] = {
    "name": "generate_pricing_table",
    "description": (
        "Generates a pricing table Excel spreadsheet (.xlsx) for a given RFP. "
        "Includes labour categories, unit prices, quantities, totals, "
        "benchmark percentiles, and margin analysis with conditional "
        "formatting. Returns the spreadsheet as a base64-encoded string."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "rfp_id": {
                "type": "string",
                "description": "The UUID of the RFP to generate the pricing table for.",
            },
        },
        "required": ["rfp_id"],
    },
}

# ---------------------------------------------------------------------------
# Executor functions
# ---------------------------------------------------------------------------


async def execute_assemble_proposal(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the ``assemble_proposal`` tool.

    Calls ``assemble_proposal`` from assembly_service, base64-encodes the
    resulting document bytes, and returns the result as a plain dict.

    Args:
        input_data: Tool input containing ``rfp_id`` and optionally
            ``output_format``.

    Returns:
        Dict with ``document_base64``, ``filename``, ``sections_included``,
        ``total_words``, and ``format`` keys, or ``error`` on failure.
    """
    try:
        rfp_id: str = input_data["rfp_id"]
        output_format: str = input_data.get("output_format", "docx")

        logger.info(
            "execute_assemble_proposal: rfp_id=%s, format=%s",
            rfp_id,
            output_format,
        )

        result = await assemble_proposal(rfp_id, output_format=output_format)

        # Base64-encode document bytes for safe JSON transport
        doc_bytes: bytes = result["document_bytes"]
        return {
            "document_base64": base64.b64encode(doc_bytes).decode("utf-8"),
            "filename": result["filename"],
            "sections_included": result["sections_included"],
            "total_words": result["total_words"],
            "format": result["format"],
        }
    except KeyError:
        logger.error("execute_assemble_proposal: missing required field 'rfp_id'")
        return {"error": "Missing required field 'rfp_id'."}
    except ValueError as exc:
        logger.error("execute_assemble_proposal: value error — %s", exc)
        return {"error": str(exc)}
    except Exception as exc:
        logger.exception("execute_assemble_proposal: unexpected error")
        return {"error": f"Proposal assembly failed: {exc}"}


async def execute_generate_compliance_matrix(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the ``generate_compliance_matrix`` tool.

    Calls ``generate_compliance_matrix`` from assembly_service, base64-encodes
    the resulting spreadsheet bytes, and returns the result as a plain dict.

    Args:
        input_data: Tool input containing ``rfp_id``.

    Returns:
        Dict with ``document_base64``, ``filename``, ``total_requirements``,
        ``compliant``, ``non_compliant``, ``compliance_pct``, and ``format``
        keys, or ``error`` on failure.
    """
    try:
        rfp_id: str = input_data["rfp_id"]

        logger.info("execute_generate_compliance_matrix: rfp_id=%s", rfp_id)

        result = await generate_compliance_matrix(rfp_id)

        doc_bytes: bytes = result["document_bytes"]
        return {
            "document_base64": base64.b64encode(doc_bytes).decode("utf-8"),
            "filename": result["filename"],
            "total_requirements": result["total_requirements"],
            "compliant": result["compliant"],
            "non_compliant": result["non_compliant"],
            "compliance_pct": result["compliance_pct"],
            "format": result["format"],
        }
    except KeyError:
        logger.error("execute_generate_compliance_matrix: missing required field 'rfp_id'")
        return {"error": "Missing required field 'rfp_id'."}
    except ValueError as exc:
        logger.error("execute_generate_compliance_matrix: value error — %s", exc)
        return {"error": str(exc)}
    except Exception as exc:
        logger.exception("execute_generate_compliance_matrix: unexpected error")
        return {"error": f"Compliance matrix generation failed: {exc}"}


async def execute_generate_pricing_table(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the ``generate_pricing_table`` tool.

    Calls ``generate_pricing_table`` from assembly_service, base64-encodes
    the resulting spreadsheet bytes, and returns the result as a plain dict.

    Args:
        input_data: Tool input containing ``rfp_id``.

    Returns:
        Dict with ``document_base64``, ``filename``, ``total_value``,
        ``line_items``, and ``format`` keys, or ``error`` on failure.
    """
    try:
        rfp_id: str = input_data["rfp_id"]

        logger.info("execute_generate_pricing_table: rfp_id=%s", rfp_id)

        result = await generate_pricing_table(rfp_id)

        doc_bytes: bytes = result["document_bytes"]
        return {
            "document_base64": base64.b64encode(doc_bytes).decode("utf-8"),
            "filename": result["filename"],
            "total_value": result["total_value"],
            "line_items": result["line_items"],
            "format": result["format"],
        }
    except KeyError:
        logger.error("execute_generate_pricing_table: missing required field 'rfp_id'")
        return {"error": "Missing required field 'rfp_id'."}
    except ValueError as exc:
        logger.error("execute_generate_pricing_table: value error — %s", exc)
        return {"error": str(exc)}
    except Exception as exc:
        logger.exception("execute_generate_pricing_table: unexpected error")
        return {"error": f"Pricing table generation failed: {exc}"}


# ---------------------------------------------------------------------------
# Registry: tool schemas and executor lookup
# ---------------------------------------------------------------------------

ASSEMBLY_TOOLS: list[dict[str, Any]] = [
    ASSEMBLE_PROPOSAL_SCHEMA,
    GENERATE_COMPLIANCE_MATRIX_SCHEMA,
    GENERATE_PRICING_TABLE_SCHEMA,
]

ASSEMBLY_EXECUTORS: dict[str, Callable] = {
    "assemble_proposal": execute_assemble_proposal,
    "generate_compliance_matrix": execute_generate_compliance_matrix,
    "generate_pricing_table": execute_generate_pricing_table,
}
