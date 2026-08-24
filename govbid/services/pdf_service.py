"""
PDF processing service for GovBid AI.

Handles text extraction, table extraction, and intelligent document chunking
for Canadian government procurement documents. Called directly as Python imports
by tool executor functions (no HTTP).

Dependencies:
    - pymupdf (fitz): PDF text extraction and metadata
    - pdfplumber: Table extraction from PDFs
    - pydantic: Data validation and serialization
"""

from __future__ import annotations

import io
import logging
import re
from typing import Optional

import fitz  # pymupdf
import pdfplumber
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pydantic Models
# ---------------------------------------------------------------------------


class PdfPage(BaseModel):
    """A single extracted page with optional detected section header."""

    page_number: int
    text: str
    section_header: str | None = None


class ExtractedTable(BaseModel):
    """A table extracted from a PDF page."""

    page_number: int
    headers: list[str]
    rows: list[list[str]]


class PdfMetadata(BaseModel):
    """High-level metadata about the PDF document."""

    page_count: int
    has_forms: bool
    title: str | None = None
    author: str | None = None


class PdfExtractResult(BaseModel):
    """Full result of text extraction including pages and metadata."""

    pages: list[PdfPage]
    metadata: PdfMetadata


class DocumentChunk(BaseModel):
    """A chunk of document text sized for LLM context windows."""

    text: str
    chunk_index: int
    page_start: int
    page_end: int
    section: str | None = None
    token_estimate: int


# ---------------------------------------------------------------------------
# Section header detection
# ---------------------------------------------------------------------------

# Patterns common in Canadian government procurement PDFs:
#   - Numbered sections like "1.0 INTRODUCTION", "2.1 Scope of Work"
#   - ALL-CAPS headers like "EVALUATION CRITERIA"
#   - French/English bilingual headers
_SECTION_HEADER_PATTERNS: list[re.Pattern[str]] = [
    # Numbered section: "1.0 Title" or "1.1.2 Title"
    re.compile(
        r"^\s*(\d+(?:\.\d+)*)\s+([A-Z][A-Za-zÀ-ÿ\s\-/&:,]{3,80})\s*$",
        re.MULTILINE,
    ),
    # ALL-CAPS header (at least 4 chars, standalone line)
    re.compile(
        r"^\s*([A-ZÀ-Ý][A-ZÀ-Ý\s\-/&:,]{3,80})\s*$",
        re.MULTILINE,
    ),
    # "PART X —" or "SECTION X —" or "ARTICLE X"
    re.compile(
        r"^\s*((?:PART|SECTION|ARTICLE|ANNEX|APPENDIX|ANNEXE)\s+[\dA-Z]+[\s\-—:].{0,80})\s*$",
        re.MULTILINE | re.IGNORECASE,
    ),
]


def _detect_section_header(text: str) -> str | None:
    """Detect the first section header in a block of text.

    Scans the first ~500 characters of the text for patterns that look like
    section headings in government procurement documents.

    Args:
        text: The text block to scan.

    Returns:
        The detected section header string, or None if no header is found.
    """
    # Only look at the beginning of the text for a header
    head = text[:500]
    for pattern in _SECTION_HEADER_PATTERNS:
        match = pattern.search(head)
        if match:
            header = match.group(0).strip()
            # Filter out very short matches or lines that are just numbers
            if len(header) > 4 and not header.replace(".", "").replace(" ", "").isdigit():
                return header
    return None


def _clean_text(raw: str) -> str:
    """Normalize extracted text.

    - Collapses excessive whitespace
    - Strips control characters except newlines/tabs
    - Normalizes line endings
    """
    # Remove null bytes and other control chars (keep \n, \r, \t)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw)
    # Normalize line endings
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse runs of 3+ newlines into 2
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    # Collapse runs of spaces/tabs on a single line
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------


def extract_text(pdf_content: bytes) -> PdfExtractResult:
    """Extract text from a PDF document using pymupdf (fitz).

    Processes each page, detects section headers, handles multi-column layouts
    by using pymupdf's text-block sorting, and extracts document metadata.

    Args:
        pdf_content: Raw PDF file bytes.

    Returns:
        PdfExtractResult with pages and metadata.

    Raises:
        ValueError: If the PDF is encrypted and cannot be opened, or if the
            content is not a valid PDF.
    """
    logger.info("Starting PDF text extraction (%d bytes)", len(pdf_content))

    try:
        doc = fitz.open(stream=pdf_content, filetype="pdf")
    except Exception as exc:
        logger.error("Failed to open PDF: %s", exc)
        raise ValueError(f"Unable to open PDF document: {exc}") from exc

    # Handle encrypted PDFs
    if doc.is_encrypted:
        # Try opening with empty password (some PDFs are "encrypted" but not locked)
        if not doc.authenticate(""):
            doc.close()
            logger.error("PDF is encrypted and requires a password")
            raise ValueError(
                "PDF is encrypted and requires a password. "
                "Please provide an unencrypted document."
            )
        logger.info("PDF was encrypted but opened with empty password")

    # Extract metadata
    meta = doc.metadata or {}
    has_forms = False
    try:
        # Check for form fields (AcroForm widgets) across pages
        for page in doc:
            widgets = page.widgets()
            if widgets:
                has_forms = True
                break
    except Exception:
        # Some PDFs throw errors when checking widgets; treat as no forms
        logger.debug("Could not check for form widgets; assuming no forms")

    pdf_metadata = PdfMetadata(
        page_count=doc.page_count,
        has_forms=has_forms,
        title=meta.get("title") or None,
        author=meta.get("author") or None,
    )

    pages: list[PdfPage] = []
    for page_num in range(doc.page_count):
        page = doc.load_page(page_num)

        # Use "blocks" sort mode which handles multi-column layouts better.
        # sort=True orders blocks top-to-bottom, left-to-right.
        try:
            raw_text = page.get_text("text", sort=True)
        except Exception as exc:
            logger.warning(
                "Failed to extract text from page %d: %s", page_num + 1, exc
            )
            raw_text = ""

        cleaned = _clean_text(raw_text)

        if not cleaned:
            logger.debug("Page %d is empty after cleaning", page_num + 1)

        section_header = _detect_section_header(cleaned) if cleaned else None

        pages.append(
            PdfPage(
                page_number=page_num + 1,
                text=cleaned,
                section_header=section_header,
            )
        )

    doc.close()

    logger.info(
        "Extracted text from %d pages (title=%s)",
        len(pages),
        pdf_metadata.title,
    )

    return PdfExtractResult(pages=pages, metadata=pdf_metadata)


def extract_tables(pdf_content: bytes) -> list[ExtractedTable]:
    """Extract tabular data from a PDF using pdfplumber.

    Handles evaluation grids, pricing tables, and other structured data common
    in Canadian government procurement documents. Deals with merged cells by
    filling forward with the previous non-empty value.

    Args:
        pdf_content: Raw PDF file bytes.

    Returns:
        List of ExtractedTable objects, one per detected table.

    Raises:
        ValueError: If the PDF cannot be opened.
    """
    logger.info("Starting PDF table extraction (%d bytes)", len(pdf_content))

    tables: list[ExtractedTable] = []

    try:
        pdf = pdfplumber.open(io.BytesIO(pdf_content))
    except Exception as exc:
        logger.error("Failed to open PDF for table extraction: %s", exc)
        raise ValueError(f"Unable to open PDF for table extraction: {exc}") from exc

    try:
        for page_idx, page in enumerate(pdf.pages):
            page_number = page_idx + 1

            try:
                page_tables = page.extract_tables(
                    table_settings={
                        "vertical_strategy": "lines",
                        "horizontal_strategy": "lines",
                        "snap_tolerance": 5,
                        "join_tolerance": 5,
                    }
                )
            except Exception as exc:
                logger.warning(
                    "Failed to extract tables from page %d: %s", page_number, exc
                )
                # Retry with a more permissive text-based strategy
                try:
                    page_tables = page.extract_tables(
                        table_settings={
                            "vertical_strategy": "text",
                            "horizontal_strategy": "text",
                        }
                    )
                except Exception as retry_exc:
                    logger.warning(
                        "Retry also failed for page %d: %s", page_number, retry_exc
                    )
                    continue

            if not page_tables:
                continue

            for raw_table in page_tables:
                if not raw_table or len(raw_table) < 2:
                    # Need at least a header row and one data row
                    continue

                # Process merged cells: replace None with empty string,
                # then fill forward within columns
                processed = _process_merged_cells(raw_table)

                # First row is assumed to be headers
                raw_headers = processed[0]
                data_rows = processed[1:]

                # Clean header values
                headers = [_clean_cell(h) for h in raw_headers]

                # Skip tables where all headers are empty
                if all(h == "" for h in headers):
                    logger.debug(
                        "Skipping table on page %d with all-empty headers",
                        page_number,
                    )
                    continue

                rows = [
                    [_clean_cell(cell) for cell in row]
                    for row in data_rows
                    # Skip rows that are entirely empty
                    if any(_clean_cell(cell) != "" for cell in row)
                ]

                if not rows:
                    continue

                tables.append(
                    ExtractedTable(
                        page_number=page_number,
                        headers=headers,
                        rows=rows,
                    )
                )
                logger.debug(
                    "Extracted table on page %d: %d cols x %d rows",
                    page_number,
                    len(headers),
                    len(rows),
                )
    finally:
        pdf.close()

    logger.info("Extracted %d tables total", len(tables))
    return tables


def _process_merged_cells(table: list[list[str | None]]) -> list[list[str]]:
    """Handle merged cells by forward-filling None values within columns.

    When pdfplumber encounters merged cells, the value appears in the first
    sub-cell and subsequent sub-cells are None. This function fills those
    None values with the last non-None value in the same column.

    Args:
        table: Raw table data from pdfplumber (may contain None cells).

    Returns:
        Cleaned table with no None values.
    """
    if not table:
        return []

    # Determine max column count (rows may have unequal lengths)
    max_cols = max(len(row) for row in table)

    # Normalize row lengths
    normalized: list[list[str]] = []
    for row in table:
        new_row = []
        for col_idx in range(max_cols):
            if col_idx < len(row):
                val = row[col_idx]
                new_row.append(str(val) if val is not None else "")
            else:
                new_row.append("")
        normalized.append(new_row)

    # Forward-fill empty cells column-wise (skip header row)
    for col_idx in range(max_cols):
        last_value = ""
        for row_idx in range(1, len(normalized)):  # start at 1 to skip headers
            cell = normalized[row_idx][col_idx]
            if cell == "":
                normalized[row_idx][col_idx] = last_value
            else:
                last_value = cell

    return normalized


def _clean_cell(value: str | None) -> str:
    """Clean a single table cell value.

    Args:
        value: Raw cell value, possibly None.

    Returns:
        Cleaned string with normalized whitespace.
    """
    if value is None:
        return ""
    text = str(value).strip()
    # Collapse internal whitespace
    text = re.sub(r"\s+", " ", text)
    return text


def chunk_document(
    text: str,
    chunk_size: int = 4000,
    overlap: int = 200,
) -> list[DocumentChunk]:
    """Split document text into chunks sized for Claude's context window.

    Uses intelligent section-aware splitting:
    1. First splits by detected section headers.
    2. Then splits oversized sections by chunk_size with overlap.
    3. Preserves section context in each chunk.
    4. Estimates token count (~4 chars per token for English/French text).

    The page_start and page_end fields are populated by scanning for page
    markers in the text. If no page markers are present, defaults to page 1.

    To enable page tracking, include page markers in the input text using the
    format ``\\n--- PAGE <n> ---\\n`` between pages. The ``extract_text``
    function's output can be joined with these markers.

    Args:
        text: Full document text (optionally with page markers).
        chunk_size: Maximum characters per chunk (default 4000, ~1000 tokens).
        overlap: Number of characters to overlap between consecutive chunks
            within the same section (default 200).

    Returns:
        List of DocumentChunk objects in reading order.
    """
    logger.info(
        "Chunking document: %d chars, chunk_size=%d, overlap=%d",
        len(text),
        chunk_size,
        overlap,
    )

    if not text.strip():
        logger.warning("Empty text provided for chunking")
        return []

    # Build a page index: character offset -> page number
    page_map = _build_page_map(text)

    # Split into sections
    sections = _split_into_sections(text)

    chunks: list[DocumentChunk] = []
    chunk_index = 0

    for section_header, section_text in sections:
        if not section_text.strip():
            continue

        # If section fits within chunk_size, emit as a single chunk
        if len(section_text) <= chunk_size:
            page_start, page_end = _get_page_range(
                section_text, text, page_map
            )
            chunks.append(
                DocumentChunk(
                    text=section_text.strip(),
                    chunk_index=chunk_index,
                    page_start=page_start,
                    page_end=page_end,
                    section=section_header,
                    token_estimate=_estimate_tokens(section_text),
                )
            )
            chunk_index += 1
        else:
            # Split oversized section into sub-chunks
            sub_chunks = _split_text_with_overlap(
                section_text, chunk_size, overlap
            )
            for sub_text in sub_chunks:
                page_start, page_end = _get_page_range(
                    sub_text, text, page_map
                )
                chunks.append(
                    DocumentChunk(
                        text=sub_text.strip(),
                        chunk_index=chunk_index,
                        page_start=page_start,
                        page_end=page_end,
                        section=section_header,
                        token_estimate=_estimate_tokens(sub_text),
                    )
                )
                chunk_index += 1

    logger.info("Created %d chunks from document", len(chunks))
    return chunks


def _estimate_tokens(text: str) -> int:
    """Estimate token count for a text string.

    Uses a simple heuristic of ~4 characters per token, which is a reasonable
    approximation for English and French text processed by Claude's tokenizer.

    Args:
        text: The text to estimate tokens for.

    Returns:
        Estimated token count.
    """
    return max(1, len(text) // 4)


_PAGE_MARKER_RE = re.compile(r"---\s*PAGE\s+(\d+)\s*---")


def _build_page_map(text: str) -> list[tuple[int, int]]:
    """Build a mapping of character offsets to page numbers.

    Looks for page markers of the format ``--- PAGE <n> ---`` in the text.

    Args:
        text: Full document text.

    Returns:
        Sorted list of (char_offset, page_number) tuples.
    """
    markers: list[tuple[int, int]] = []
    for match in _PAGE_MARKER_RE.finditer(text):
        page_num = int(match.group(1))
        markers.append((match.start(), page_num))
    return sorted(markers, key=lambda x: x[0])


def _get_page_range(
    sub_text: str,
    full_text: str,
    page_map: list[tuple[int, int]],
) -> tuple[int, int]:
    """Determine the page range for a chunk of text.

    Args:
        sub_text: The chunk text to locate.
        full_text: The full document text.
        page_map: Page marker mapping from ``_build_page_map``.

    Returns:
        (page_start, page_end) tuple. Defaults to (1, 1) if no page markers.
    """
    if not page_map:
        return (1, 1)

    # Find where sub_text appears in full_text
    start_offset = full_text.find(sub_text[:100])  # use prefix for speed
    if start_offset == -1:
        return (1, 1)
    end_offset = start_offset + len(sub_text)

    # Find page at start
    page_start = 1
    for offset, page_num in page_map:
        if offset <= start_offset:
            page_start = page_num
        else:
            break

    # Find page at end
    page_end = page_start
    for offset, page_num in page_map:
        if offset <= end_offset:
            page_end = page_num
        else:
            break

    return (page_start, page_end)


def _split_into_sections(text: str) -> list[tuple[str | None, str]]:
    """Split text into sections based on detected headers.

    Args:
        text: Full document text.

    Returns:
        List of (section_header, section_text) tuples. The first entry may
        have a None header if the document starts before the first heading.
    """
    # Find all section header positions
    header_positions: list[tuple[int, str]] = []
    for pattern in _SECTION_HEADER_PATTERNS:
        for match in pattern.finditer(text):
            header = match.group(0).strip()
            if len(header) > 4 and not header.replace(".", "").replace(" ", "").isdigit():
                header_positions.append((match.start(), header))

    # Deduplicate overlapping matches: keep the earliest match at each position
    header_positions.sort(key=lambda x: x[0])
    deduped: list[tuple[int, str]] = []
    for pos, header in header_positions:
        if not deduped or pos >= deduped[-1][0] + len(deduped[-1][1]):
            deduped.append((pos, header))

    if not deduped:
        # No sections detected — return entire text as one block
        return [(None, text)]

    sections: list[tuple[str | None, str]] = []

    # Text before first header
    if deduped[0][0] > 0:
        pre_text = text[: deduped[0][0]]
        if pre_text.strip():
            sections.append((None, pre_text))

    # Each section runs from its header to the next header (or end)
    for i, (start, header) in enumerate(deduped):
        if i + 1 < len(deduped):
            end = deduped[i + 1][0]
        else:
            end = len(text)
        section_text = text[start:end]
        sections.append((header, section_text))

    return sections


def _split_text_with_overlap(
    text: str,
    chunk_size: int,
    overlap: int,
) -> list[str]:
    """Split text into chunks of at most chunk_size with overlap.

    Tries to split at paragraph boundaries (double newline) or sentence
    boundaries (period followed by space/newline) to avoid breaking mid-sentence.

    Args:
        text: Text to split.
        chunk_size: Maximum chunk size in characters.
        overlap: Number of overlapping characters between consecutive chunks.

    Returns:
        List of text chunks.
    """
    if len(text) <= chunk_size:
        return [text]

    chunks: list[str] = []
    start = 0
    text_len = len(text)

    while start < text_len:
        end = min(start + chunk_size, text_len)

        if end < text_len:
            # Try to break at a paragraph boundary
            break_point = text.rfind("\n\n", start, end)
            if break_point > start + chunk_size // 2:
                end = break_point + 2  # include the double newline
            else:
                # Try to break at a sentence boundary
                # Look for ". " or ".\n" near the end
                sentence_break = -1
                for sep in [". ", ".\n", "? ", "?\n", "! ", "!\n"]:
                    pos = text.rfind(sep, start + chunk_size // 2, end)
                    if pos > sentence_break:
                        sentence_break = pos

                if sentence_break > start + chunk_size // 2:
                    end = sentence_break + 2
                else:
                    # Try word boundary
                    space_break = text.rfind(" ", start + chunk_size // 2, end)
                    if space_break > start:
                        end = space_break + 1

        chunk = text[start:end]
        chunks.append(chunk)

        # Advance with overlap
        start = end - overlap if end < text_len else text_len

    return chunks


# ---------------------------------------------------------------------------
# Convenience: join extracted pages into chunker-ready text
# ---------------------------------------------------------------------------


def pages_to_text(pages: list[PdfPage]) -> str:
    """Join extracted pages into a single text with page markers.

    Inserts ``--- PAGE <n> ---`` markers between pages so that
    ``chunk_document`` can track page ranges.

    Args:
        pages: List of PdfPage from extract_text().

    Returns:
        Concatenated text with page markers.
    """
    parts: list[str] = []
    for page in pages:
        parts.append(f"\n--- PAGE {page.page_number} ---\n")
        parts.append(page.text)
    return "\n".join(parts)
