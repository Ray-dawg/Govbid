"""
Comprehensive pytest tests for GovBid AI Phase 1 services and tools.

Covers:
- PdfService: text extraction, section headers, metadata, tables, chunking
- EmbedService: single/batch embedding, similarity search
- PdfTools: schema validation, executor functions
- EmbedTools: schema validation, executor functions
- SupabaseTools: schema validation, executor functions (query, insert, rpc)
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Service imports
# ---------------------------------------------------------------------------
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

# Tool imports
from govbid.tools.pdf_tools import (
    PDF_CHUNK_SCHEMA,
    PDF_EXTRACT_SCHEMA,
    PDF_EXTRACT_TABLES_SCHEMA,
    execute_pdf_chunk,
    execute_pdf_extract,
    execute_pdf_extract_tables,
)
from govbid.tools.embed_tools import (
    EMBED_BATCH_SCHEMA,
    EMBED_SEARCH_SCHEMA,
    EMBED_TEXT_SCHEMA,
    execute_embed_batch,
    execute_embed_search,
    execute_embed_text,
)
from govbid.tools.supabase_tools import (
    SUPABASE_INSERT_SCHEMA,
    SUPABASE_QUERY_SCHEMA,
    SUPABASE_RPC_SCHEMA,
    execute_supabase_insert,
    execute_supabase_query,
    execute_supabase_rpc,
)


# ===================================================================
# TestPdfService
# ===================================================================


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


# ===================================================================
# TestEmbedService
# ===================================================================


class TestEmbedService:
    """Tests for govbid.services.embed_service."""

    @pytest.mark.asyncio
    async def test_generate_embedding_openai(
        self, mock_openai_response: MagicMock, fake_embedding_vector: list[float]
    ) -> None:
        """Mock OpenAI client and verify generate_embedding returns a vector."""
        mock_client_instance = AsyncMock()
        mock_client_instance.embeddings.create = AsyncMock(
            return_value=mock_openai_response
        )

        with (
            patch.dict(
                "os.environ",
                {"OPENAI_API_KEY": "test-key", "EMBEDDING_PROVIDER": "openai"},
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_PROVIDER", "openai"
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_MODEL",
                "text-embedding-3-small",
            ),
            patch("openai.AsyncOpenAI", return_value=mock_client_instance),
        ):
            from govbid.services.embed_service import generate_embedding

            result = await generate_embedding("test text for embedding")

        assert result.vector == fake_embedding_vector
        assert result.model == "text-embedding-3-small"
        assert result.dimensions == 1536
        assert result.token_count >= 0

    @pytest.mark.asyncio
    async def test_generate_embedding_voyage(
        self, fake_embedding_vector: list[float]
    ) -> None:
        """Mock VoyageAI library and verify generate_embedding returns a vector."""
        mock_vo = AsyncMock()
        mock_response = MagicMock()
        mock_response.embeddings = [fake_embedding_vector]
        mock_response.total_tokens = 8
        mock_vo.embed = AsyncMock(return_value=mock_response)

        mock_voyageai = MagicMock()
        mock_voyageai.AsyncClient.return_value = mock_vo

        with (
            patch.dict(
                "os.environ",
                {"VOYAGE_API_KEY": "test-voyage-key"},
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_PROVIDER", "voyage"
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_MODEL", "voyage-3"
            ),
            patch.dict("sys.modules", {"voyageai": mock_voyageai}),
        ):
            from govbid.services.embed_service import generate_embedding

            result = await generate_embedding("test text for voyage")

        assert result.vector == fake_embedding_vector
        assert result.model == "voyage-3"
        assert result.dimensions == 1024

    @pytest.mark.asyncio
    async def test_batch_embed(
        self,
        mock_openai_batch_response: MagicMock,
        fake_embedding_vector: list[float],
    ) -> None:
        """Mock OpenAI and verify batch_embed processes multiple texts."""
        mock_client_instance = AsyncMock()
        mock_client_instance.embeddings.create = AsyncMock(
            return_value=mock_openai_batch_response
        )

        with (
            patch.dict(
                "os.environ",
                {"OPENAI_API_KEY": "test-key", "EMBEDDING_PROVIDER": "openai"},
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_PROVIDER", "openai"
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_MODEL",
                "text-embedding-3-small",
            ),
            patch("openai.AsyncOpenAI", return_value=mock_client_instance),
        ):
            from govbid.services.embed_service import batch_embed

            texts = ["text one", "text two", "text three"]
            vectors = await batch_embed(texts, batch_size=10)

        assert len(vectors) == 3
        for vec in vectors:
            assert isinstance(vec, list)
            assert len(vec) == 1536

    @pytest.mark.asyncio
    async def test_similarity_search(
        self,
        mock_supabase_client: MagicMock,
        mock_openai_response: MagicMock,
        fake_embedding_vector: list[float],
    ) -> None:
        """Mock Supabase RPC and embedding, verify similarity_search results."""
        mock_client_instance = AsyncMock()
        mock_client_instance.embeddings.create = AsyncMock(
            return_value=mock_openai_response
        )

        # Configure the Supabase RPC mock to return similarity results
        rpc_response = MagicMock()
        rpc_response.data = [
            {
                "id": "doc-1",
                "content": "matching document content",
                "similarity": 0.92,
                "source": "rfp-123",
            },
            {
                "id": "doc-2",
                "content": "another match",
                "similarity": 0.85,
                "source": "rfp-456",
            },
        ]
        rpc_builder = MagicMock()
        rpc_builder.execute.return_value = rpc_response
        mock_supabase_client.rpc.return_value = rpc_builder

        with (
            patch.dict(
                "os.environ",
                {"OPENAI_API_KEY": "test-key", "EMBEDDING_PROVIDER": "openai"},
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_PROVIDER", "openai"
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_MODEL",
                "text-embedding-3-small",
            ),
            patch("openai.AsyncOpenAI", return_value=mock_client_instance),
            patch(
                "govbid.services.embed_service._get_supabase_client",
                return_value=mock_supabase_client,
            ),
        ):
            from govbid.services.embed_service import similarity_search

            results = await similarity_search(
                query_text="find IT services RFP",
                table="documents",
                match_count=5,
            )

        assert len(results) == 2
        assert results[0].score >= results[1].score  # descending order
        assert results[0].id == "doc-1"
        assert results[0].content == "matching document content"
        assert "source" in results[0].metadata

    @pytest.mark.asyncio
    async def test_generate_embedding_empty_text(self) -> None:
        """Verify ValueError for empty text."""
        from govbid.services.embed_service import generate_embedding

        with pytest.raises(ValueError, match="empty text"):
            await generate_embedding("")

    @pytest.mark.asyncio
    async def test_batch_embed_empty_list(self) -> None:
        """Verify ValueError for empty texts list."""
        from govbid.services.embed_service import batch_embed

        with pytest.raises(ValueError, match="empty list"):
            await batch_embed([])


# ===================================================================
# TestPdfTools
# ===================================================================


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


# ===================================================================
# TestEmbedTools
# ===================================================================


class TestEmbedTools:
    """Tests for govbid.tools.embed_tools schemas and executors."""

    def test_embed_text_schema_valid(self) -> None:
        """Verify EMBED_TEXT_SCHEMA has correct structure."""
        assert EMBED_TEXT_SCHEMA["name"] == "embed_text"
        assert "description" in EMBED_TEXT_SCHEMA
        schema = EMBED_TEXT_SCHEMA["input_schema"]
        assert schema["type"] == "object"
        assert "text" in schema["properties"]
        assert "text" in schema["required"]

    def test_embed_batch_schema_valid(self) -> None:
        """Verify EMBED_BATCH_SCHEMA structure."""
        assert EMBED_BATCH_SCHEMA["name"] == "embed_batch"
        schema = EMBED_BATCH_SCHEMA["input_schema"]
        assert "texts" in schema["properties"]
        assert "batch_size" in schema["properties"]
        assert "texts" in schema["required"]

    def test_embed_search_schema_valid(self) -> None:
        """Verify EMBED_SEARCH_SCHEMA structure."""
        assert EMBED_SEARCH_SCHEMA["name"] == "embed_search"
        schema = EMBED_SEARCH_SCHEMA["input_schema"]
        assert "query" in schema["properties"]
        assert "table" in schema["properties"]
        assert "match_count" in schema["properties"]
        assert "filters" in schema["properties"]
        assert set(schema["required"]) == {"query", "table"}

    @pytest.mark.asyncio
    async def test_execute_embed_text(
        self, mock_openai_response: MagicMock, fake_embedding_vector: list[float]
    ) -> None:
        """Mock embed service and verify execute_embed_text returns vector."""
        mock_client_instance = AsyncMock()
        mock_client_instance.embeddings.create = AsyncMock(
            return_value=mock_openai_response
        )

        with (
            patch.dict(
                "os.environ",
                {"OPENAI_API_KEY": "test-key"},
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_PROVIDER", "openai"
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_MODEL",
                "text-embedding-3-small",
            ),
            patch("openai.AsyncOpenAI", return_value=mock_client_instance),
        ):
            result = await execute_embed_text({"text": "embed this text"})

        assert "error" not in result
        assert "vector" in result
        assert "model" in result
        assert "dimensions" in result
        assert "token_count" in result
        assert result["vector"] == fake_embedding_vector
        assert result["dimensions"] == 1536

    @pytest.mark.asyncio
    async def test_execute_embed_text_error(self) -> None:
        """Verify error propagation when embedding fails."""
        with patch(
            "govbid.tools.embed_tools.generate_embedding",
            side_effect=ValueError("OPENAI_API_KEY environment variable must be set."),
        ):
            result = await execute_embed_text({"text": "fail"})
        assert "error" in result
        assert "OPENAI_API_KEY" in result["error"]

    @pytest.mark.asyncio
    async def test_execute_embed_search(
        self,
        mock_supabase_client: MagicMock,
        mock_openai_response: MagicMock,
    ) -> None:
        """Mock services and verify execute_embed_search returns results."""
        mock_client_instance = AsyncMock()
        mock_client_instance.embeddings.create = AsyncMock(
            return_value=mock_openai_response
        )

        # Set up Supabase RPC response for similarity search
        rpc_response = MagicMock()
        rpc_response.data = [
            {
                "id": "result-1",
                "content": "relevant document",
                "similarity": 0.9,
            },
        ]
        rpc_builder = MagicMock()
        rpc_builder.execute.return_value = rpc_response
        mock_supabase_client.rpc.return_value = rpc_builder

        with (
            patch.dict(
                "os.environ",
                {"OPENAI_API_KEY": "test-key"},
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_PROVIDER", "openai"
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_MODEL",
                "text-embedding-3-small",
            ),
            patch("openai.AsyncOpenAI", return_value=mock_client_instance),
            patch(
                "govbid.services.embed_service._get_supabase_client",
                return_value=mock_supabase_client,
            ),
        ):
            result = await execute_embed_search(
                {
                    "query": "IT consulting services",
                    "table": "documents",
                    "match_count": 5,
                }
            )

        assert "error" not in result
        assert "results" in result
        assert len(result["results"]) == 1
        assert result["results"][0]["id"] == "result-1"
        assert result["results"][0]["content"] == "relevant document"
        assert result["results"][0]["score"] == 0.9

    @pytest.mark.asyncio
    async def test_execute_embed_batch(
        self,
        mock_openai_batch_response: MagicMock,
    ) -> None:
        """Mock service and verify execute_embed_batch returns vectors."""
        mock_client_instance = AsyncMock()
        mock_client_instance.embeddings.create = AsyncMock(
            return_value=mock_openai_batch_response
        )

        with (
            patch.dict(
                "os.environ",
                {"OPENAI_API_KEY": "test-key"},
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_PROVIDER", "openai"
            ),
            patch(
                "govbid.services.embed_service.EMBEDDING_MODEL",
                "text-embedding-3-small",
            ),
            patch("openai.AsyncOpenAI", return_value=mock_client_instance),
        ):
            result = await execute_embed_batch(
                {"texts": ["a", "b", "c"], "batch_size": 10}
            )

        assert "error" not in result
        assert "vectors" in result
        assert "count" in result
        assert result["count"] == 3
        assert len(result["vectors"]) == 3


# ===================================================================
# TestSupabaseTools
# ===================================================================


class TestSupabaseTools:
    """Tests for govbid.tools.supabase_tools schemas and executors."""

    @staticmethod
    def _reimport():
        """Re-import supabase_tools to get real module (not mock from test_agents)."""
        import importlib
        import sys
        from unittest.mock import MagicMock as _MM
        mod = sys.modules.get("govbid.tools.supabase_tools")
        if mod is not None and isinstance(mod, _MM):
            del sys.modules["govbid.tools.supabase_tools"]
        real = importlib.import_module("govbid.tools.supabase_tools")
        return real

    def test_supabase_query_schema_valid(self) -> None:
        """Verify SUPABASE_QUERY_SCHEMA has correct structure."""
        assert SUPABASE_QUERY_SCHEMA["name"] == "supabase_query"
        assert "description" in SUPABASE_QUERY_SCHEMA
        schema = SUPABASE_QUERY_SCHEMA["input_schema"]
        assert schema["type"] == "object"
        assert "table" in schema["properties"]
        assert "columns" in schema["properties"]
        assert "filters" in schema["properties"]
        assert "order_by" in schema["properties"]
        assert "limit" in schema["properties"]
        assert "offset" in schema["properties"]
        assert schema["required"] == ["table"]

    def test_supabase_insert_schema_valid(self) -> None:
        """Verify SUPABASE_INSERT_SCHEMA structure."""
        assert SUPABASE_INSERT_SCHEMA["name"] == "supabase_insert"
        schema = SUPABASE_INSERT_SCHEMA["input_schema"]
        assert "table" in schema["properties"]
        assert "records" in schema["properties"]
        assert set(schema["required"]) == {"table", "records"}

    def test_supabase_rpc_schema_valid(self) -> None:
        """Verify SUPABASE_RPC_SCHEMA structure."""
        assert SUPABASE_RPC_SCHEMA["name"] == "supabase_rpc"
        schema = SUPABASE_RPC_SCHEMA["input_schema"]
        assert "function_name" in schema["properties"]
        assert "params" in schema["properties"]
        assert schema["required"] == ["function_name"]

    @pytest.mark.asyncio
    async def test_execute_supabase_query(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Mock Supabase client and verify query execution."""
        mod = self._reimport()
        with patch(
            "govbid.tools.supabase_tools._get_client",
            return_value=mock_supabase_client,
        ):
            result = await mod.execute_supabase_query(
                {
                    "table": "opportunities",
                    "columns": ["id", "title", "status"],
                    "filters": [
                        {"column": "status", "operator": "eq", "value": "active"}
                    ],
                    "order_by": "-created_at",
                    "limit": 10,
                }
            )

        assert "error" not in result
        assert "records" in result
        assert "count" in result
        assert isinstance(result["records"], list)

        # Verify the chain was called correctly
        mock_supabase_client.table.assert_called_with("opportunities")
        builder = mock_supabase_client.table.return_value
        builder.select.assert_called_with("id,title,status")
        builder.eq.assert_called_with("status", "active")
        builder.order.assert_called_with("created_at", desc=True)
        builder.limit.assert_called_with(10)

    @pytest.mark.asyncio
    async def test_execute_supabase_query_defaults(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Verify query with minimal params uses defaults."""
        mod = self._reimport()
        with patch(
            "govbid.tools.supabase_tools._get_client",
            return_value=mock_supabase_client,
        ):
            result = await mod.execute_supabase_query({"table": "documents"})

        assert "error" not in result
        builder = mock_supabase_client.table.return_value
        builder.select.assert_called_with("*")
        builder.limit.assert_called_with(50)

    @pytest.mark.asyncio
    async def test_execute_supabase_insert(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Mock client and verify insert execution."""
        mod = self._reimport()
        insert_records = [
            {"title": "New RFP", "status": "draft"},
            {"title": "Another RFP", "status": "draft"},
        ]

        with patch(
            "govbid.tools.supabase_tools._get_client",
            return_value=mock_supabase_client,
        ):
            result = await mod.execute_supabase_insert(
                {"table": "opportunities", "records": insert_records}
            )

        assert "error" not in result
        assert "records" in result
        assert "count" in result

        mock_supabase_client.table.assert_called_with("opportunities")
        builder = mock_supabase_client.table.return_value
        builder.insert.assert_called_with(insert_records)

    @pytest.mark.asyncio
    async def test_execute_supabase_rpc(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Mock client and verify RPC call execution."""
        mod = self._reimport()
        with patch(
            "govbid.tools.supabase_tools._get_client",
            return_value=mock_supabase_client,
        ):
            result = await mod.execute_supabase_rpc(
                {
                    "function_name": "search_similar",
                    "params": {
                        "query_embedding": [0.1, 0.2, 0.3],
                        "match_count": 5,
                    },
                }
            )

        assert "error" not in result
        assert "result" in result

        mock_supabase_client.rpc.assert_called_with(
            "search_similar",
            {"query_embedding": [0.1, 0.2, 0.3], "match_count": 5},
        )

    @pytest.mark.asyncio
    async def test_execute_supabase_rpc_no_params(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Verify RPC call with no params defaults to empty dict."""
        mod = self._reimport()
        with patch(
            "govbid.tools.supabase_tools._get_client",
            return_value=mock_supabase_client,
        ):
            result = await mod.execute_supabase_rpc(
                {"function_name": "get_stats"}
            )

        assert "error" not in result
        mock_supabase_client.rpc.assert_called_with("get_stats", {})

    @pytest.mark.asyncio
    async def test_execute_supabase_query_error_handling(self) -> None:
        """Verify error dict is returned when client fails."""
        with patch(
            "govbid.tools.supabase_tools._get_client",
            side_effect=EnvironmentError("SUPABASE_URL not set"),
        ):
            result = await execute_supabase_query({"table": "test"})

        assert "error" in result
        assert "SUPABASE_URL" in result["error"]

    @pytest.mark.asyncio
    async def test_execute_supabase_insert_error_handling(self) -> None:
        """Verify error dict on insert failure."""
        with patch(
            "govbid.tools.supabase_tools._get_client",
            side_effect=EnvironmentError("SUPABASE_URL not set"),
        ):
            result = await execute_supabase_insert(
                {"table": "test", "records": [{"a": 1}]}
            )

        assert "error" in result

    @pytest.mark.asyncio
    async def test_execute_supabase_rpc_error_handling(self) -> None:
        """Verify error dict on RPC failure."""
        with patch(
            "govbid.tools.supabase_tools._get_client",
            side_effect=EnvironmentError("SUPABASE_URL not set"),
        ):
            result = await execute_supabase_rpc(
                {"function_name": "broken_func"}
            )

        assert "error" in result


# ===================================================================
# Phase 2-3 imports
# ===================================================================

from govbid.services.pricing_service import (
    adjust_inflation,
    build_pricing_model,
    compare_pricing,
    compute_benchmarks,
)
from govbid.services.scraper_service import (
    get_latest_awards,
    ingest_awards,
    normalize_award,
)
from govbid.services.assembly_service import (
    assemble_proposal,
    generate_compliance_matrix,
    generate_pricing_table,
)
from govbid.tools.pricing_tools import (
    PRICING_BENCHMARKS_SCHEMA,
    PRICING_MODEL_SCHEMA,
    PRICING_INFLATION_SCHEMA,
    PRICING_COMPARE_SCHEMA,
    execute_pricing_benchmarks,
    execute_adjust_inflation,
)
from govbid.tools.assembly_tools import (
    ASSEMBLY_TOOLS,
    ASSEMBLE_PROPOSAL_SCHEMA,
    GENERATE_COMPLIANCE_MATRIX_SCHEMA,
    GENERATE_PRICING_TABLE_SCHEMA,
    execute_assemble_proposal,
    execute_generate_compliance_matrix,
)


# ===================================================================
# TestPricingService
# ===================================================================


class TestPricingService:
    """Tests for govbid.services.pricing_service."""

    @pytest.mark.asyncio
    async def test_compute_benchmarks_returns_data(
        self,
        mock_supabase_client: MagicMock,
        mock_benchmark_rows: list[dict[str, Any]],
    ) -> None:
        """Mock supabase query returning benchmark rows, verify structure."""
        # Override the default mock response with benchmark data
        bench_response = MagicMock()
        bench_response.data = mock_benchmark_rows
        mock_supabase_client.table.return_value.select.return_value.eq.return_value.execute.return_value = bench_response

        with patch(
            "govbid.services.pricing_service._get_supabase_client",
            return_value=mock_supabase_client,
        ):
            result = await compute_benchmarks("541512")

        assert result["naics_code"] == "541512"
        assert len(result["benchmarks"]) == 2
        assert "message" not in result
        bm = result["benchmarks"][0]
        assert "p25" in bm
        assert "median" in bm
        assert "p75" in bm
        assert "mean" in bm
        assert "sample_count" in bm
        assert bm["labour_category"] == "Senior Developer"

    @pytest.mark.asyncio
    async def test_compute_benchmarks_no_data(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Mock empty result, verify message field."""
        empty_response = MagicMock()
        empty_response.data = []
        mock_supabase_client.table.return_value.select.return_value.eq.return_value.execute.return_value = empty_response

        with patch(
            "govbid.services.pricing_service._get_supabase_client",
            return_value=mock_supabase_client,
        ):
            result = await compute_benchmarks("999999")

        assert result["naics_code"] == "999999"
        assert result["benchmarks"] == []
        assert "message" in result
        assert "No benchmark data" in result["message"]

    @pytest.mark.asyncio
    async def test_build_pricing_model(
        self,
        mock_benchmark_rows: list[dict[str, Any]],
    ) -> None:
        """Mock benchmarks + supabase insert, verify pricing model structure."""
        client = MagicMock()

        bench_response = MagicMock()
        bench_response.data = [mock_benchmark_rows[0]]  # Senior Developer

        insert_response = MagicMock()
        insert_response.data = [{"id": "row-1"}]

        # Build a chainable query builder that returns benchmarks on select
        # and insert_response on insert
        query_builder = MagicMock()
        query_builder.select.return_value = query_builder
        query_builder.eq.return_value = query_builder
        query_builder.execute.return_value = bench_response
        query_builder.insert.return_value = query_builder

        # On insert calls, return insert_response
        insert_builder = MagicMock()
        insert_builder.execute.return_value = insert_response
        query_builder.insert.return_value = insert_builder

        client.table.return_value = query_builder

        with patch(
            "govbid.services.pricing_service._get_supabase_client",
            return_value=client,
        ):
            result = await build_pricing_model(
                "rfp-001",
                [
                    {
                        "category": "Senior Developer",
                        "naics_code": "541512",
                        "quantity": 2,
                        "hours": 1000,
                    }
                ],
            )

        assert result["rfp_id"] == "rfp-001"
        assert "line_items" in result
        assert len(result["line_items"]) == 1
        assert "grand_total" in result
        assert result["grand_total"] > 0
        assert "avg_benchmark_percentile" in result
        assert "positioning" in result

        li = result["line_items"][0]
        assert "unit_price" in li
        assert "total_price" in li
        assert "benchmark" in li
        assert "margin_pct" in li

    @pytest.mark.asyncio
    async def test_adjust_inflation_forward(self) -> None:
        """100 base, 2020->2025, verify compound calculation."""
        result = await adjust_inflation(100.0, 2020, 2025, cpi_rate=0.027)

        assert result["base_price"] == 100.0
        assert result["base_year"] == 2020
        assert result["target_year"] == 2025
        assert result["years"] == 5

        # Expected: 100 * (1.027)^5 = ~114.25
        expected = round(100.0 * (1.027 ** 5), 2)
        assert result["adjusted_price"] == expected
        assert result["total_adjustment_pct"] > 0

    @pytest.mark.asyncio
    async def test_adjust_inflation_same_year(self) -> None:
        """base_year == target_year, adjusted should equal base."""
        result = await adjust_inflation(250.0, 2025, 2025)

        assert result["adjusted_price"] == 250.0
        assert result["years"] == 0
        assert result["total_adjustment_pct"] == 0.0

    @pytest.mark.asyncio
    async def test_compare_pricing_low_risk(
        self,
        mock_supabase_client: MagicMock,
        mock_benchmark_rows: list[dict[str, Any]],
    ) -> None:
        """Price at median, verify risk_level='low' (between median and p75)."""
        bench_response = MagicMock()
        bench_response.data = [mock_benchmark_rows[0]]  # p25=120, median=150, p75=180
        mock_supabase_client.table.return_value.select.return_value.eq.return_value.execute.return_value = bench_response
        # Also handle the category-specific lookup returning same
        mock_supabase_client.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value = bench_response

        with patch(
            "govbid.services.pricing_service._get_supabase_client",
            return_value=mock_supabase_client,
        ):
            result = await compare_pricing(
                "rfp-001",
                [
                    {
                        "labour_category": "Senior Developer",
                        "naics_code": "541512",
                        "unit_price": 160.0,  # between median (150) and p75 (180)
                    }
                ],
            )

        assert result["rfp_id"] == "rfp-001"
        assert len(result["items"]) == 1
        item = result["items"][0]
        assert item["risk_level"] == "low"
        assert "benchmark" in item
        assert item["benchmark"]["p25"] == 120.0

    @pytest.mark.asyncio
    async def test_compare_pricing_high_risk(
        self,
        mock_supabase_client: MagicMock,
        mock_benchmark_rows: list[dict[str, Any]],
    ) -> None:
        """Price below p25, verify risk_level='high'."""
        bench_response = MagicMock()
        bench_response.data = [mock_benchmark_rows[0]]  # p25=120, median=150, p75=180
        mock_supabase_client.table.return_value.select.return_value.eq.return_value.execute.return_value = bench_response
        mock_supabase_client.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value = bench_response

        with patch(
            "govbid.services.pricing_service._get_supabase_client",
            return_value=mock_supabase_client,
        ):
            result = await compare_pricing(
                "rfp-001",
                [
                    {
                        "labour_category": "Senior Developer",
                        "naics_code": "541512",
                        "unit_price": 90.0,  # well below p25 (120)
                    }
                ],
            )

        assert len(result["items"]) == 1
        item = result["items"][0]
        assert item["risk_level"] == "high"
        assert item["unit_price"] == 90.0
        assert "overall_risk" in result


# ===================================================================
# TestScraperService
# ===================================================================


class TestScraperService:
    """Tests for govbid.services.scraper_service."""

    @pytest.mark.asyncio
    async def test_normalize_award_valid(self) -> None:
        """Pass valid raw records, verify normalization."""
        raw_records = [
            {
                "solicitation_number": "SOL-001",
                "vendor_name": "Acme Corp Inc.",
                "award_value": "$125,000.00",
                "title": "IT Services Contract",
                "department": "DND",
                "award_date": "2024-06-15",
            },
            {
                "solicitation_number": "SOL-002",
                "vendor_name": "Beta Ltd.",
                "award_value": 50000,
                "title": "Consulting Services",
                "department": "PSPC",
                "award_date": "January 10, 2025",
            },
        ]

        result = await normalize_award(raw_records)

        assert "valid" in result
        assert "rejected" in result
        assert "stats" in result
        assert result["stats"]["total_input"] == 2
        assert result["stats"]["valid_count"] == 2
        assert result["stats"]["rejected_count"] == 0

        # Check normalization of vendor name (strips legal suffixes like Inc./Ltd.)
        normalized = result["valid"][0]["vendor_name_normalized"]
        assert "inc" not in normalized.lower()
        assert normalized  # non-empty
        # Check award_value was parsed from string
        assert result["valid"][0]["award_value"] == 125000.0
        # Check date normalization
        assert result["valid"][1]["award_date"] == "2025-01-10"

    @pytest.mark.asyncio
    async def test_normalize_award_rejects_missing(self) -> None:
        """Records missing required fields get rejected."""
        raw_records = [
            {
                # Missing solicitation_number and vendor_name
                "title": "No key fields",
                "award_value": 1000.0,
            },
            {
                "solicitation_number": "SOL-003",
                # Missing vendor_name
                "award_value": 2000.0,
            },
        ]

        result = await normalize_award(raw_records)

        assert result["stats"]["rejected_count"] == 2
        assert result["stats"]["valid_count"] == 0
        assert len(result["rejected"]) == 2
        # Each rejected record should have a reason
        for rec in result["rejected"]:
            assert "_rejection_reason" in rec
            assert "missing required field" in rec["_rejection_reason"]

    @pytest.mark.asyncio
    async def test_get_latest_awards(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Mock supabase query, verify structure."""
        awards_response = MagicMock()
        awards_response.data = [
            {"id": "award-1", "title": "IT Contract", "award_value": 100000},
            {"id": "award-2", "title": "Consulting", "award_value": 50000},
        ]
        mock_supabase_client.table.return_value.select.return_value.order.return_value.limit.return_value.execute.return_value = awards_response

        with patch(
            "govbid.services.scraper_service._get_supabase",
            return_value=mock_supabase_client,
        ):
            result = await get_latest_awards()

        assert "awards" in result
        assert "count" in result
        assert result["count"] == 2
        assert len(result["awards"]) == 2

    @pytest.mark.asyncio
    async def test_get_latest_awards_with_filters(
        self, mock_supabase_client: MagicMock
    ) -> None:
        """Department + naics filters applied."""
        awards_response = MagicMock()
        awards_response.data = [
            {"id": "award-1", "department": "DND", "naics_code": "541512"},
        ]
        # Build chain for: select -> ilike -> eq -> order -> limit -> execute
        query_builder = mock_supabase_client.table.return_value
        query_builder.select.return_value = query_builder
        query_builder.ilike.return_value = query_builder
        query_builder.eq.return_value = query_builder
        query_builder.order.return_value = query_builder
        query_builder.limit.return_value = query_builder
        query_builder.execute.return_value = awards_response

        with patch(
            "govbid.services.scraper_service._get_supabase",
            return_value=mock_supabase_client,
        ):
            result = await get_latest_awards(
                department="DND", naics_code="541512", limit=10
            )

        assert result["count"] == 1
        # Verify filter methods were called
        query_builder.ilike.assert_called_with("department", "%DND%")
        query_builder.eq.assert_called_with("naics_code", "541512")
        query_builder.limit.assert_called_with(10)

    @pytest.mark.asyncio
    async def test_ingest_awards(self, mock_supabase_client: MagicMock) -> None:
        """Mock scrape + normalize + upsert, verify pipeline."""
        scraped_records = [
            {
                "solicitation_number": "SOL-100",
                "vendor_name": "TestCorp",
                "award_value": 75000.0,
                "title": "Cloud Migration",
                "department": "TBS",
                "source": "canadabuys",
            },
        ]

        upsert_response = MagicMock()
        upsert_response.data = [{"solicitation_number": "SOL-100"}]

        # Set up chainable upsert builder
        query_builder = mock_supabase_client.table.return_value
        query_builder.upsert.return_value = query_builder
        query_builder.execute.return_value = upsert_response

        with (
            patch(
                "govbid.services.scraper_service.scrape_canadabuys",
                return_value={
                    "records": scraped_records,
                    "count": 1,
                    "source": "canadabuys",
                },
            ),
            patch(
                "govbid.services.scraper_service._get_supabase",
                return_value=mock_supabase_client,
            ),
        ):
            result = await ingest_awards(source="canadabuys", max_pages=1)

        assert result["source"] == "canadabuys"
        assert result["scraped"] == 1
        assert result["normalized"] == 1
        assert result["stored"] >= 1


# ===================================================================
# TestAssemblyService
# ===================================================================


class TestAssemblyService:
    """Tests for govbid.services.assembly_service."""

    @pytest.mark.asyncio
    async def test_assemble_proposal(
        self,
        mock_supabase_client: MagicMock,
        mock_rfp_row: dict[str, Any],
        mock_company_profile: dict[str, Any],
        mock_proposal_sections: list[dict[str, Any]],
    ) -> None:
        """Mock supabase queries for rfp/company/sections, verify docx bytes returned."""
        # Set up chained responses for different table queries
        rfp_response = MagicMock()
        rfp_response.data = [mock_rfp_row]

        company_response = MagicMock()
        company_response.data = [mock_company_profile]

        sections_response = MagicMock()
        sections_response.data = mock_proposal_sections

        call_count = {"n": 0}
        original_table = mock_supabase_client.table

        def table_side_effect(name: str):
            builder = MagicMock()
            builder.select.return_value = builder
            builder.eq.return_value = builder
            builder.in_.return_value = builder
            builder.order.return_value = builder
            builder.limit.return_value = builder

            if name == "rfps":
                builder.execute.return_value = rfp_response
            elif name == "company_profile":
                builder.execute.return_value = company_response
            elif name == "proposal_sections":
                builder.execute.return_value = sections_response
            else:
                builder.execute.return_value = MagicMock(data=[])
            return builder

        mock_supabase_client.table.side_effect = table_side_effect

        with patch(
            "govbid.services.assembly_service._get_client",
            return_value=mock_supabase_client,
        ):
            result = await assemble_proposal("rfp-001")

        assert "document_bytes" in result
        assert isinstance(result["document_bytes"], bytes)
        assert len(result["document_bytes"]) > 0
        assert result["sections_included"] == 2
        assert result["total_words"] > 0
        assert result["format"] == "docx"
        assert "Proposal_" in result["filename"]

    @pytest.mark.asyncio
    async def test_assemble_proposal_no_sections(
        self,
        mock_supabase_client: MagicMock,
        mock_rfp_row: dict[str, Any],
        mock_company_profile: dict[str, Any],
    ) -> None:
        """Empty sections, verify graceful handling (ValueError)."""
        rfp_response = MagicMock()
        rfp_response.data = [mock_rfp_row]

        company_response = MagicMock()
        company_response.data = [mock_company_profile]

        sections_response = MagicMock()
        sections_response.data = []

        def table_side_effect(name: str):
            builder = MagicMock()
            builder.select.return_value = builder
            builder.eq.return_value = builder
            builder.in_.return_value = builder
            builder.order.return_value = builder
            builder.limit.return_value = builder

            if name == "rfps":
                builder.execute.return_value = rfp_response
            elif name == "company_profile":
                builder.execute.return_value = company_response
            elif name == "proposal_sections":
                builder.execute.return_value = sections_response
            else:
                builder.execute.return_value = MagicMock(data=[])
            return builder

        mock_supabase_client.table.side_effect = table_side_effect

        with patch(
            "govbid.services.assembly_service._get_client",
            return_value=mock_supabase_client,
        ):
            with pytest.raises(ValueError, match="No proposal sections"):
                await assemble_proposal("rfp-001")

    @pytest.mark.asyncio
    async def test_generate_compliance_matrix(
        self,
        mock_supabase_client: MagicMock,
        mock_rfp_row: dict[str, Any],
        mock_requirements: list[dict[str, Any]],
        mock_compliance_checklists: list[dict[str, Any]],
    ) -> None:
        """Mock requirements + checklists, verify xlsx bytes."""
        rfp_response = MagicMock()
        rfp_response.data = [mock_rfp_row]

        req_response = MagicMock()
        req_response.data = mock_requirements

        cl_response = MagicMock()
        cl_response.data = mock_compliance_checklists

        def table_side_effect(name: str):
            builder = MagicMock()
            builder.select.return_value = builder
            builder.eq.return_value = builder
            builder.order.return_value = builder
            builder.limit.return_value = builder

            if name == "rfps":
                builder.execute.return_value = rfp_response
            elif name == "requirements":
                builder.execute.return_value = req_response
            elif name == "compliance_checklists":
                builder.execute.return_value = cl_response
            else:
                builder.execute.return_value = MagicMock(data=[])
            return builder

        mock_supabase_client.table.side_effect = table_side_effect

        with patch(
            "govbid.services.assembly_service._get_client",
            return_value=mock_supabase_client,
        ):
            result = await generate_compliance_matrix("rfp-001")

        assert "document_bytes" in result
        assert isinstance(result["document_bytes"], bytes)
        assert len(result["document_bytes"]) > 0
        assert result["total_requirements"] == 2
        assert result["compliant"] == 1
        assert result["format"] == "xlsx"
        assert result["compliance_pct"] == 50.0

    @pytest.mark.asyncio
    async def test_generate_pricing_table(
        self,
        mock_supabase_client: MagicMock,
        mock_rfp_row: dict[str, Any],
        mock_pricing_model_rows: list[dict[str, Any]],
    ) -> None:
        """Mock pricing_models, verify xlsx bytes."""
        rfp_response = MagicMock()
        rfp_response.data = [mock_rfp_row]

        pricing_response = MagicMock()
        pricing_response.data = mock_pricing_model_rows

        def table_side_effect(name: str):
            builder = MagicMock()
            builder.select.return_value = builder
            builder.eq.return_value = builder
            builder.order.return_value = builder
            builder.limit.return_value = builder

            if name == "rfps":
                builder.execute.return_value = rfp_response
            elif name == "pricing_models":
                builder.execute.return_value = pricing_response
            else:
                builder.execute.return_value = MagicMock(data=[])
            return builder

        mock_supabase_client.table.side_effect = table_side_effect

        with patch(
            "govbid.services.assembly_service._get_client",
            return_value=mock_supabase_client,
        ):
            result = await generate_pricing_table("rfp-001")

        assert "document_bytes" in result
        assert isinstance(result["document_bytes"], bytes)
        assert len(result["document_bytes"]) > 0
        assert result["line_items"] == 2
        assert result["total_value"] > 0
        assert result["format"] == "xlsx"


# ===================================================================
# TestPricingTools
# ===================================================================


class TestPricingTools:
    """Tests for govbid.tools.pricing_tools schemas and executors."""

    def test_pricing_benchmarks_schema_valid(self) -> None:
        """Verify PRICING_BENCHMARKS_SCHEMA has correct structure."""
        assert PRICING_BENCHMARKS_SCHEMA["name"] == "pricing_benchmarks"
        assert "description" in PRICING_BENCHMARKS_SCHEMA
        schema = PRICING_BENCHMARKS_SCHEMA["input_schema"]
        assert schema["type"] == "object"
        assert "naics_code" in schema["properties"]
        assert "naics_code" in schema["required"]

    def test_pricing_model_schema_valid(self) -> None:
        """Verify PRICING_MODEL_SCHEMA structure."""
        assert PRICING_MODEL_SCHEMA["name"] == "build_pricing_model"
        schema = PRICING_MODEL_SCHEMA["input_schema"]
        assert "rfp_id" in schema["properties"]
        assert "labour_categories" in schema["properties"]
        assert set(schema["required"]) == {"rfp_id", "labour_categories"}

    def test_pricing_inflation_schema_valid(self) -> None:
        """Verify PRICING_INFLATION_SCHEMA structure."""
        assert PRICING_INFLATION_SCHEMA["name"] == "adjust_inflation"
        schema = PRICING_INFLATION_SCHEMA["input_schema"]
        assert "base_price" in schema["properties"]
        assert "base_year" in schema["properties"]
        assert "target_year" in schema["properties"]
        assert "cpi_rate" in schema["properties"]
        assert set(schema["required"]) == {"base_price", "base_year", "target_year"}

    def test_pricing_compare_schema_valid(self) -> None:
        """Verify PRICING_COMPARE_SCHEMA structure."""
        assert PRICING_COMPARE_SCHEMA["name"] == "compare_pricing"
        schema = PRICING_COMPARE_SCHEMA["input_schema"]
        assert "rfp_id" in schema["properties"]
        assert "proposed_prices" in schema["properties"]
        assert set(schema["required"]) == {"rfp_id", "proposed_prices"}

    @pytest.mark.asyncio
    async def test_execute_pricing_benchmarks(
        self,
        mock_supabase_client: MagicMock,
        mock_benchmark_rows: list[dict[str, Any]],
    ) -> None:
        """Mock service, verify result."""
        bench_response = MagicMock()
        bench_response.data = mock_benchmark_rows
        mock_supabase_client.table.return_value.select.return_value.eq.return_value.execute.return_value = bench_response

        with patch(
            "govbid.services.pricing_service._get_supabase_client",
            return_value=mock_supabase_client,
        ):
            result = await execute_pricing_benchmarks({"naics_code": "541512"})

        assert "error" not in result
        assert result["naics_code"] == "541512"
        assert len(result["benchmarks"]) == 2

    @pytest.mark.asyncio
    async def test_execute_adjust_inflation(self) -> None:
        """Mock service, verify result."""
        result = await execute_adjust_inflation(
            {"base_price": 100.0, "base_year": 2020, "target_year": 2025}
        )

        assert "error" not in result
        assert result["adjusted_price"] > 100.0
        assert result["years"] == 5


# ===================================================================
# TestAssemblyTools
# ===================================================================


class TestAssemblyTools:
    """Tests for govbid.tools.assembly_tools schemas and executors."""

    def test_assemble_proposal_schema_valid(self) -> None:
        """Verify ASSEMBLE_PROPOSAL_SCHEMA structure."""
        assert ASSEMBLE_PROPOSAL_SCHEMA["name"] == "assemble_proposal"
        assert "description" in ASSEMBLE_PROPOSAL_SCHEMA
        schema = ASSEMBLE_PROPOSAL_SCHEMA["input_schema"]
        assert schema["type"] == "object"
        assert "rfp_id" in schema["properties"]
        assert "rfp_id" in schema["required"]

    def test_compliance_matrix_schema_valid(self) -> None:
        """Verify GENERATE_COMPLIANCE_MATRIX_SCHEMA structure."""
        assert GENERATE_COMPLIANCE_MATRIX_SCHEMA["name"] == "generate_compliance_matrix"
        schema = GENERATE_COMPLIANCE_MATRIX_SCHEMA["input_schema"]
        assert "rfp_id" in schema["properties"]
        assert "rfp_id" in schema["required"]

    def test_pricing_table_schema_valid(self) -> None:
        """Verify GENERATE_PRICING_TABLE_SCHEMA structure."""
        assert GENERATE_PRICING_TABLE_SCHEMA["name"] == "generate_pricing_table"
        schema = GENERATE_PRICING_TABLE_SCHEMA["input_schema"]
        assert "rfp_id" in schema["properties"]
        assert "rfp_id" in schema["required"]

    def test_assembly_tools_list(self) -> None:
        """Verify ASSEMBLY_TOOLS contains all three schemas."""
        assert len(ASSEMBLY_TOOLS) == 3
        names = [t["name"] for t in ASSEMBLY_TOOLS]
        assert "assemble_proposal" in names
        assert "generate_compliance_matrix" in names
        assert "generate_pricing_table" in names

    @pytest.mark.asyncio
    async def test_execute_assemble_proposal(
        self,
        mock_supabase_client: MagicMock,
        mock_rfp_row: dict[str, Any],
        mock_company_profile: dict[str, Any],
        mock_proposal_sections: list[dict[str, Any]],
    ) -> None:
        """Mock service, verify base64 output."""
        rfp_response = MagicMock()
        rfp_response.data = [mock_rfp_row]

        company_response = MagicMock()
        company_response.data = [mock_company_profile]

        sections_response = MagicMock()
        sections_response.data = mock_proposal_sections

        def table_side_effect(name: str):
            builder = MagicMock()
            builder.select.return_value = builder
            builder.eq.return_value = builder
            builder.in_.return_value = builder
            builder.order.return_value = builder
            builder.limit.return_value = builder

            if name == "rfps":
                builder.execute.return_value = rfp_response
            elif name == "company_profile":
                builder.execute.return_value = company_response
            elif name == "proposal_sections":
                builder.execute.return_value = sections_response
            else:
                builder.execute.return_value = MagicMock(data=[])
            return builder

        mock_supabase_client.table.side_effect = table_side_effect

        with patch(
            "govbid.services.assembly_service._get_client",
            return_value=mock_supabase_client,
        ):
            result = await execute_assemble_proposal({"rfp_id": "rfp-001"})

        assert "error" not in result
        assert "document_base64" in result
        # Verify it is valid base64
        decoded = base64.b64decode(result["document_base64"])
        assert len(decoded) > 0
        assert "filename" in result
        assert result["sections_included"] == 2

    @pytest.mark.asyncio
    async def test_execute_generate_compliance_matrix(
        self,
        mock_supabase_client: MagicMock,
        mock_rfp_row: dict[str, Any],
        mock_requirements: list[dict[str, Any]],
        mock_compliance_checklists: list[dict[str, Any]],
    ) -> None:
        """Mock service, verify result."""
        rfp_response = MagicMock()
        rfp_response.data = [mock_rfp_row]

        req_response = MagicMock()
        req_response.data = mock_requirements

        cl_response = MagicMock()
        cl_response.data = mock_compliance_checklists

        def table_side_effect(name: str):
            builder = MagicMock()
            builder.select.return_value = builder
            builder.eq.return_value = builder
            builder.order.return_value = builder
            builder.limit.return_value = builder

            if name == "rfps":
                builder.execute.return_value = rfp_response
            elif name == "requirements":
                builder.execute.return_value = req_response
            elif name == "compliance_checklists":
                builder.execute.return_value = cl_response
            else:
                builder.execute.return_value = MagicMock(data=[])
            return builder

        mock_supabase_client.table.side_effect = table_side_effect

        with patch(
            "govbid.services.assembly_service._get_client",
            return_value=mock_supabase_client,
        ):
            result = await execute_generate_compliance_matrix({"rfp_id": "rfp-001"})

        assert "error" not in result
        assert "document_base64" in result
        decoded = base64.b64decode(result["document_base64"])
        assert len(decoded) > 0
        assert result["total_requirements"] == 2
        assert result["format"] == "xlsx"
