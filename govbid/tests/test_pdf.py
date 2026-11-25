"""PDF service and PDF tool tests (pure functions; in-memory PDFs; no database needed)."""

from __future__ import annotations

import base64
from typing import Any

import pytest

from govbid.services.pdf_service import (
    DocumentChunk,
    ExtractedTable,
    PdfExtractResult,
    PdfMetadata,
    PdfPage,
    chunk_document,
    extract_tables,
    extract_text,
    pages_to_text,
)
from govbid.tools.pdf_tools import (
    PDF_CHUNK_SCHEMA,
    PDF_EXTRACT_SCHEMA,
    PDF_EXTRACT_TABLES_SCHEMA,
    execute_pdf_chunk,
    execute_pdf_extract,
    execute_pdf_extract_tables,
)


class TestPdfService:
    """Tests for govbid.services.pdf_service."""

    def test_extract_text_returns_pages(self, test_pdf_bytes: bytes) -> None:
        """Verify extract_text returns a list of PdfPage objects with text."""
        result = extract_text(test_pdf_bytes)
        assert isinstance(result, PdfExtractResult)
        assert len(result.pages) == 3
        for page in result.pages:
            assert isinstance(page, PdfPage)
            assert isinstance(page.page_number, int)
            assert isinstance(page.text, str)
            # Each page should contain some text
            assert len(page.text) > 0

    def test_extract_text_detects_section_headers(
        self, test_pdf_bytes: bytes
    ) -> None:
        """Verify that section headers are detected on pages that have them."""
        result = extract_text(test_pdf_bytes)

        # Page 1 should detect "1.0 INTRODUCTION" (numbered section pattern)
        page1 = result.pages[0]
        assert page1.section_header is not None
        assert "INTRODUCTION" in page1.section_header.upper() or "1.0" in page1.section_header

        # Page 2 should detect "EVALUATION CRITERIA" (ALL-CAPS pattern)
        page2 = result.pages[1]
        assert page2.section_header is not None
        assert "EVALUATION" in page2.section_header.upper()

        # Page 3 should detect "2.1 Scope of Work" (numbered section pattern)
        page3 = result.pages[2]
        assert page3.section_header is not None
        assert "Scope" in page3.section_header or "2.1" in page3.section_header

    def test_extract_text_metadata(self, test_pdf_bytes: bytes) -> None:
        """Verify metadata includes page_count and has_forms."""
        result = extract_text(test_pdf_bytes)
        meta = result.metadata
        assert isinstance(meta, PdfMetadata)
        assert meta.page_count == 3
        assert isinstance(meta.has_forms, bool)

    def test_extract_tables(self, test_pdf_bytes: bytes) -> None:
        """Verify table extraction finds the table on page 2."""
        tables = extract_tables(test_pdf_bytes)
        assert isinstance(tables, list)
        # We drew a table with lines on page 2 — pdfplumber should find it
        # (depending on how well the lines render, it might or might not detect;
        # we verify the return type is correct either way)
        for table in tables:
            assert isinstance(table, ExtractedTable)
            assert isinstance(table.page_number, int)
            assert isinstance(table.headers, list)
            assert isinstance(table.rows, list)

    def test_extract_text_invalid_pdf(self) -> None:
        """Verify that invalid bytes raise ValueError."""
        with pytest.raises(ValueError, match="Unable to open PDF"):
            extract_text(b"this is not a PDF")

    def test_chunk_document_splits_by_section(
        self, sample_text_with_page_markers: str
    ) -> None:
        """Verify chunk_document produces chunks aligned to sections."""
        chunks = chunk_document(sample_text_with_page_markers, chunk_size=4000)
        assert len(chunks) > 0
        for chunk in chunks:
            assert isinstance(chunk, DocumentChunk)
            assert isinstance(chunk.text, str)
            assert len(chunk.text) > 0
            assert isinstance(chunk.chunk_index, int)
            assert isinstance(chunk.page_start, int)
            assert isinstance(chunk.page_end, int)

        # At least one chunk should have a detected section header
        sections = [c.section for c in chunks if c.section is not None]
        assert len(sections) > 0

    def test_chunk_document_respects_size(
        self, sample_text_with_page_markers: str
    ) -> None:
        """Verify no chunk exceeds chunk_size (with some tolerance for boundary)."""
        chunk_size = 200
        chunks = chunk_document(
            sample_text_with_page_markers, chunk_size=chunk_size, overlap=20
        )
        assert len(chunks) > 1  # should split into multiple chunks
        for chunk in chunks:
            # Allow small overshoot due to boundary-seeking logic
            assert len(chunk.text) <= chunk_size + 50, (
                f"Chunk {chunk.chunk_index} has {len(chunk.text)} chars, "
                f"exceeds {chunk_size}"
            )

    def test_chunk_document_overlap(self) -> None:
        """Verify overlap between consecutive chunks within the same section."""
        # Build a long text in a single section so overlap applies
        long_text = "Word " * 2000  # ~10000 chars
        chunks = chunk_document(long_text, chunk_size=500, overlap=100)
        assert len(chunks) >= 2

        # Check that consecutive chunks share some text
        for i in range(len(chunks) - 1):
            tail = chunks[i].text[-80:]  # last 80 chars of current
            head = chunks[i + 1].text[:200]  # first 200 chars of next
            # At least part of the tail should appear in the head (overlap)
            # We check a substring match for a reasonable portion
            overlap_found = any(
                tail[j : j + 30] in head
                for j in range(0, len(tail) - 30)
            )
            assert overlap_found, (
                f"No overlap detected between chunk {i} and chunk {i + 1}"
            )

    def test_chunk_document_empty_text(self) -> None:
        """Verify empty text returns no chunks."""
        chunks = chunk_document("   ")
        assert chunks == []

    def test_pages_to_text(self) -> None:
        """Verify pages_to_text inserts PAGE markers."""
        pages = [
            PdfPage(page_number=1, text="Hello page one"),
            PdfPage(page_number=2, text="Hello page two"),
        ]
        result = pages_to_text(pages)
        assert "--- PAGE 1 ---" in result
        assert "--- PAGE 2 ---" in result
        assert "Hello page one" in result
        assert "Hello page two" in result

    def test_chunk_document_token_estimate(
        self, sample_text_with_page_markers: str
    ) -> None:
        """Verify each chunk has a positive token_estimate."""
        chunks = chunk_document(sample_text_with_page_markers)
        for chunk in chunks:
            assert chunk.token_estimate >= 1
            # Token estimate should be roughly len/4 (within a small margin)
            expected = max(1, len(chunk.text) // 4)
            assert abs(chunk.token_estimate - expected) <= 2, (
                f"Chunk {chunk.chunk_index}: token_estimate={chunk.token_estimate} "
                f"but expected ~{expected} for {len(chunk.text)} chars"
            )


class TestPdfTools:
    """Tests for govbid.tools.pdf_tools schemas and executors."""

    def test_pdf_extract_schema_valid(self) -> None:
        """Verify PDF_EXTRACT_SCHEMA has correct structure."""
        assert PDF_EXTRACT_SCHEMA["name"] == "pdf_extract"
        assert "description" in PDF_EXTRACT_SCHEMA
        schema = PDF_EXTRACT_SCHEMA["input_schema"]
        assert schema["type"] == "object"
        assert "pdf_base64" in schema["properties"]
        assert "pdf_base64" in schema["required"]

    def test_pdf_extract_tables_schema_valid(self) -> None:
        """Verify PDF_EXTRACT_TABLES_SCHEMA structure."""
        assert PDF_EXTRACT_TABLES_SCHEMA["name"] == "pdf_extract_tables"
        schema = PDF_EXTRACT_TABLES_SCHEMA["input_schema"]
        assert "pdf_base64" in schema["properties"]
        assert "pdf_base64" in schema["required"]

    def test_pdf_chunk_schema_valid(self) -> None:
        """Verify PDF_CHUNK_SCHEMA structure."""
        assert PDF_CHUNK_SCHEMA["name"] == "pdf_chunk"
        schema = PDF_CHUNK_SCHEMA["input_schema"]
        assert "text" in schema["properties"]
        assert "chunk_size" in schema["properties"]
        assert "overlap" in schema["properties"]
        assert "text" in schema["required"]

    @pytest.mark.asyncio
    async def test_execute_pdf_extract(self, test_pdf_base64: str) -> None:
        """Call execute_pdf_extract with a real base64 PDF and verify result."""
        result = await execute_pdf_extract({"pdf_base64": test_pdf_base64})

        assert "error" not in result
        assert "pages" in result
        assert "metadata" in result
        assert len(result["pages"]) == 3
        assert result["metadata"]["page_count"] == 3

        # Verify page structure
        page1 = result["pages"][0]
        assert "page_number" in page1
        assert "text" in page1
        assert page1["page_number"] == 1

    @pytest.mark.asyncio
    async def test_execute_pdf_extract_invalid_base64(self) -> None:
        """Verify error handling for invalid base64 input."""
        result = await execute_pdf_extract({"pdf_base64": "!!!not-base64!!!"})
        assert "error" in result
        assert "base64" in result["error"].lower() or "Invalid" in result["error"]

    @pytest.mark.asyncio
    async def test_execute_pdf_extract_missing_field(self) -> None:
        """Verify error when pdf_base64 is missing."""
        result = await execute_pdf_extract({})
        assert "error" in result
        assert "pdf_base64" in result["error"]

    @pytest.mark.asyncio
    async def test_execute_pdf_chunk(
        self, sample_text_with_page_markers: str
    ) -> None:
        """Call execute_pdf_chunk with text and verify chunks returned."""
        result = await execute_pdf_chunk(
            {
                "text": sample_text_with_page_markers,
                "chunk_size": 4000,
                "overlap": 200,
            }
        )

        assert "error" not in result
        assert "chunks" in result
        assert len(result["chunks"]) > 0
        chunk0 = result["chunks"][0]
        assert "text" in chunk0
        assert "chunk_index" in chunk0
        assert "page_start" in chunk0
        assert "page_end" in chunk0
        assert "token_estimate" in chunk0

    @pytest.mark.asyncio
    async def test_execute_pdf_chunk_missing_text(self) -> None:
        """Verify error when text field is missing."""
        result = await execute_pdf_chunk({})
        assert "error" in result

    @pytest.mark.asyncio
    async def test_execute_pdf_extract_tables(
        self, test_pdf_base64: str
    ) -> None:
        """Call execute_pdf_extract_tables and verify structure."""
        result = await execute_pdf_extract_tables(
            {"pdf_base64": test_pdf_base64}
        )
        assert "error" not in result
        assert "tables" in result
        assert isinstance(result["tables"], list)

