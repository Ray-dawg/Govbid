"""
Anthropic tool-use schemas and executor functions for PDF operations.

Defines three tools (pdf_extract, pdf_extract_tables, pdf_chunk) that agents
can invoke via Claude's tool-use protocol.  Executors decode base64 input,
delegate to ``govbid.services.pdf_service``, and return plain dicts.
"""

from __future__ import annotations

import base64
import logging
from typing import Any

from govbid.services.pdf_service import (
    chunk_document,
    extract_tables,
    extract_text,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool schemas (Anthropic tool-use format)
# ---------------------------------------------------------------------------

PDF_EXTRACT_SCHEMA: dict[str, Any] = {
    "name": "pdf_extract",
    "description": (
        "Extracts all text from a PDF document with page numbers and section "
        "headers.  Returns structured pages and document metadata (page count, "
        "whether forms are present, title, author)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "pdf_base64": {
                "type": "string",
                "description": "The full PDF file content encoded as a base64 string.",
            },
        },
        "required": ["pdf_base64"],
    },
}

PDF_EXTRACT_TABLES_SCHEMA: dict[str, Any] = {
    "name": "pdf_extract_tables",
    "description": (
        "Extracts tabular data (evaluation grids, pricing tables, etc.) from a "
        "PDF document.  Returns a list of tables, each with page number, column "
        "headers, and row data."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "pdf_base64": {
                "type": "string",
                "description": "The full PDF file content encoded as a base64 string.",
            },
        },
        "required": ["pdf_base64"],
    },
}

PDF_CHUNK_SCHEMA: dict[str, Any] = {
    "name": "pdf_chunk",
    "description": (
        "Chunks a text string into section-aware pieces sized for Claude's "
        "context window.  Respects document section boundaries and includes "
        "page-range and token-estimate metadata for each chunk."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "description": "The document text to chunk (may include page markers).",
            },
            "chunk_size": {
                "type": "integer",
                "description": (
                    "Maximum characters per chunk.  Defaults to 4000 (~1000 tokens)."
                ),
            },
            "overlap": {
                "type": "integer",
                "description": (
                    "Number of overlapping characters between consecutive chunks.  "
                    "Defaults to 200."
                ),
            },
        },
        "required": ["text"],
    },
}

# ---------------------------------------------------------------------------
# Executor functions
# ---------------------------------------------------------------------------


def _decode_base64_pdf(pdf_base64: str) -> bytes:
    """Decode a base64 string into raw PDF bytes.

    Args:
        pdf_base64: Base64-encoded PDF content.

    Returns:
        Raw PDF bytes.

    Raises:
        ValueError: If the string is not valid base64.
    """
    try:
        return base64.b64decode(pdf_base64, validate=True)
    except Exception as exc:
        raise ValueError(f"Invalid base64 input: {exc}") from exc


async def execute_pdf_extract(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the ``pdf_extract`` tool.

    Decodes the base64 PDF, calls ``extract_text`` from pdf_service, and
    returns pages and metadata as plain dicts.

    Args:
        input_data: Tool input containing ``pdf_base64``.

    Returns:
        Dict with ``pages`` and ``metadata`` keys, or ``error`` on failure.
    """
    try:
        pdf_base64: str = input_data["pdf_base64"]
        pdf_content = _decode_base64_pdf(pdf_base64)

        logger.info("pdf_extract: processing %d bytes of PDF", len(pdf_content))
        result = extract_text(pdf_content)

        return result.model_dump()
    except KeyError:
        logger.error("pdf_extract: missing required field 'pdf_base64'")
        return {"error": "Missing required field 'pdf_base64'."}
    except ValueError as exc:
        logger.error("pdf_extract: value error — %s", exc)
        return {"error": str(exc)}
    except Exception as exc:
        logger.exception("pdf_extract: unexpected error")
        return {"error": f"PDF text extraction failed: {exc}"}


async def execute_pdf_extract_tables(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the ``pdf_extract_tables`` tool.

    Decodes the base64 PDF, calls ``extract_tables`` from pdf_service, and
    returns the list of tables as plain dicts.

    Args:
        input_data: Tool input containing ``pdf_base64``.

    Returns:
        Dict with ``tables`` key, or ``error`` on failure.
    """
    try:
        pdf_base64: str = input_data["pdf_base64"]
        pdf_content = _decode_base64_pdf(pdf_base64)

        logger.info("pdf_extract_tables: processing %d bytes of PDF", len(pdf_content))
        tables = extract_tables(pdf_content)

        return {"tables": [t.model_dump() for t in tables]}
    except KeyError:
        logger.error("pdf_extract_tables: missing required field 'pdf_base64'")
        return {"error": "Missing required field 'pdf_base64'."}
    except ValueError as exc:
        logger.error("pdf_extract_tables: value error — %s", exc)
        return {"error": str(exc)}
    except Exception as exc:
        logger.exception("pdf_extract_tables: unexpected error")
        return {"error": f"PDF table extraction failed: {exc}"}


async def execute_pdf_chunk(input_data: dict[str, Any]) -> dict[str, Any]:
    """Execute the ``pdf_chunk`` tool.

    Calls ``chunk_document`` from pdf_service with the provided text and
    optional sizing parameters.

    Args:
        input_data: Tool input containing ``text`` and optionally
            ``chunk_size`` and ``overlap``.

    Returns:
        Dict with ``chunks`` key, or ``error`` on failure.
    """
    try:
        text: str = input_data["text"]
        chunk_size: int = input_data.get("chunk_size", 4000)
        overlap: int = input_data.get("overlap", 200)

        logger.info(
            "pdf_chunk: chunking %d chars (chunk_size=%d, overlap=%d)",
            len(text),
            chunk_size,
            overlap,
        )
        chunks = chunk_document(text, chunk_size=chunk_size, overlap=overlap)

        return {"chunks": [c.model_dump() for c in chunks]}
    except KeyError:
        logger.error("pdf_chunk: missing required field 'text'")
        return {"error": "Missing required field 'text'."}
    except Exception as exc:
        logger.exception("pdf_chunk: unexpected error")
        return {"error": f"Document chunking failed: {exc}"}


# ---------------------------------------------------------------------------
# Registry: tool schemas and executor lookup
# ---------------------------------------------------------------------------

PDF_TOOLS: list[dict[str, Any]] = [
    PDF_EXTRACT_SCHEMA,
    PDF_EXTRACT_TABLES_SCHEMA,
    PDF_CHUNK_SCHEMA,
]

PDF_EXECUTORS: dict[str, Any] = {
    "pdf_extract": execute_pdf_extract,
    "pdf_extract_tables": execute_pdf_extract_tables,
    "pdf_chunk": execute_pdf_chunk,
}
