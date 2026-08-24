"""
Shared pytest fixtures for GovBid AI Phase 1 service and tool tests.

Provides:
- In-memory test PDFs built with pymupdf (fitz)
- Base64-encoded PDF variants
- Sample text with page markers for chunk testing
- Mock Supabase client
- Mock OpenAI / embedding responses
- Mock Anthropic client and Claude response factory (D21)
- Sample bid and approval data dicts (D21)
- TestClient fixture with all heavy-module mocks applied (D21)
"""

from __future__ import annotations

# Pre-import real packages BEFORE any test module can mock them in sys.modules.
# This ensures govbid.services and govbid.tools remain real packages throughout.
import govbid.services  # noqa: F401
import govbid.tools  # noqa: F401

import pytest
from unittest.mock import MagicMock


@pytest.fixture(autouse=True)
def _reset_supabase_singletons():
    """Reset lazy Supabase client singletons and restore mocked modules."""
    _clear_singletons()
    _restore_mocked_modules()
    yield
    _clear_singletons()


def _restore_mocked_modules():
    """If test_agents.py replaced tool modules with mocks, reimport the real ones."""
    import importlib
    import sys
    for mod_name in [
        "govbid.tools.supabase_tools",
        "govbid.tools.pdf_tools",
        "govbid.tools.embed_tools",
        "govbid.tools.pricing_tools",
        "govbid.tools.assembly_tools",
        "govbid.tools",
    ]:
        mod = sys.modules.get(mod_name)
        if mod is not None and isinstance(mod, MagicMock):
            # It's a mock — force reimport
            del sys.modules[mod_name]
            try:
                importlib.import_module(mod_name)
            except Exception:
                pass


def _clear_singletons():
    import govbid.tools.supabase_tools as st
    st._supabase_client = None
    import govbid.services.embed_service as es
    es._supabase_client = None
    try:
        import govbid.services.pricing_service as ps
        ps._supabase_client = None  # type: ignore[attr-defined]
    except (ImportError, AttributeError):
        pass
    try:
        import govbid.services.scraper_service as ss
        ss._supabase_client = None  # type: ignore[attr-defined]
    except (ImportError, AttributeError):
        pass
    try:
        import govbid.services.assembly_service as asm
        asm._supabase_client = None  # type: ignore[attr-defined]
    except (ImportError, AttributeError):
        pass

import base64
import io
import sys
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import fitz  # pymupdf
import pytest


# ---------------------------------------------------------------------------
# PDF fixtures
# ---------------------------------------------------------------------------


def _build_test_pdf() -> bytes:
    """Create a 3-page PDF with section headers, a table, and body text.

    Page 1: Title + numbered section header "1.0 INTRODUCTION" + paragraph
    Page 2: ALL-CAPS header "EVALUATION CRITERIA" + a simple table
    Page 3: Numbered section "2.1 Scope of Work" + paragraph text
    """
    doc = fitz.open()  # new empty PDF

    # ---- Page 1 ----
    page1 = doc.new_page(width=612, height=792)
    page1.insert_text(
        (72, 72),
        "Government of Canada Procurement Document",
        fontsize=16,
        fontname="helv",
    )
    page1.insert_text(
        (72, 110),
        "1.0 INTRODUCTION",
        fontsize=14,
        fontname="helv",
    )
    page1.insert_text(
        (72, 140),
        (
            "This document outlines the requirements for the procurement of "
            "professional services. The Government of Canada is seeking qualified "
            "vendors to provide IT consulting and software development services. "
            "All proposals must be submitted by the closing date specified herein."
        ),
        fontsize=10,
        fontname="helv",
    )

    # ---- Page 2 ----
    page2 = doc.new_page(width=612, height=792)
    page2.insert_text(
        (72, 72),
        "EVALUATION CRITERIA",
        fontsize=14,
        fontname="helv",
    )
    page2.insert_text(
        (72, 110),
        "The following criteria will be used to evaluate proposals:",
        fontsize=10,
        fontname="helv",
    )

    # Draw a simple table (3 cols x 3 rows) using lines
    table_x, table_y = 72, 140
    col_widths = [200, 100, 100]
    row_height = 20
    rows_data = [
        ["Criterion", "Weight", "Max Score"],
        ["Technical Capability", "40%", "100"],
        ["Past Experience", "30%", "75"],
        ["Price", "30%", "75"],
    ]
    total_width = sum(col_widths)

    for row_idx, row in enumerate(rows_data):
        y = table_y + row_idx * row_height
        # Horizontal line above row
        page2.draw_line(
            fitz.Point(table_x, y),
            fitz.Point(table_x + total_width, y),
        )
        # Cell text
        x_offset = table_x
        for col_idx, cell_text in enumerate(row):
            page2.insert_text(
                (x_offset + 4, y + 14),
                cell_text,
                fontsize=9,
                fontname="helv",
            )
            # Vertical line
            page2.draw_line(
                fitz.Point(x_offset, y),
                fitz.Point(x_offset, y + row_height),
            )
            x_offset += col_widths[col_idx]
        # Right-side vertical line
        page2.draw_line(
            fitz.Point(x_offset, y),
            fitz.Point(x_offset, y + row_height),
        )
    # Bottom horizontal line
    bottom_y = table_y + len(rows_data) * row_height
    page2.draw_line(
        fitz.Point(table_x, bottom_y),
        fitz.Point(table_x + total_width, bottom_y),
    )

    # ---- Page 3 ----
    page3 = doc.new_page(width=612, height=792)
    page3.insert_text(
        (72, 72),
        "2.1 Scope of Work",
        fontsize=14,
        fontname="helv",
    )
    page3.insert_text(
        (72, 110),
        (
            "The contractor shall provide software development services including "
            "but not limited to requirements analysis, system design, coding, "
            "testing, and deployment. All deliverables must meet Government of "
            "Canada accessibility standards (WCAG 2.1 AA). The work is expected "
            "to be completed within twelve months of contract award."
        ),
        fontsize=10,
        fontname="helv",
    )

    # Serialize to bytes
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


@pytest.fixture
def test_pdf_bytes() -> bytes:
    """A 3-page in-memory PDF with section headers and a table."""
    return _build_test_pdf()


@pytest.fixture
def test_pdf_base64(test_pdf_bytes: bytes) -> str:
    """Base64-encoded version of the test PDF."""
    return base64.b64encode(test_pdf_bytes).decode("ascii")


# ---------------------------------------------------------------------------
# Text / chunk fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_text_with_page_markers() -> str:
    """Multi-page document text with PAGE markers and section headers."""
    return (
        "\n--- PAGE 1 ---\n"
        "1.0 INTRODUCTION\n"
        "This is the introduction section with background information. "
        "The Government of Canada is seeking proposals for IT services. "
        "All vendors must comply with federal procurement regulations.\n"
        "\n--- PAGE 2 ---\n"
        "EVALUATION CRITERIA\n"
        "Proposals will be evaluated based on the following criteria. "
        "Technical capability accounts for 40 percent of the total score. "
        "Past experience accounts for 30 percent. "
        "Price accounts for 30 percent.\n"
        "\n--- PAGE 3 ---\n"
        "2.1 Scope of Work\n"
        "The contractor shall provide software development services. "
        "Deliverables include requirements documents, design documents, "
        "source code, test plans, and deployment guides. "
        "All work must be completed within twelve months."
    )


# ---------------------------------------------------------------------------
# Mock Supabase client
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_supabase_client() -> MagicMock:
    """A fully mocked Supabase Client with chainable table/rpc methods."""
    client = MagicMock()

    # --- table().select()... chain ---
    mock_response = MagicMock()
    mock_response.data = [
        {"id": "row-1", "title": "Test Record", "status": "active"},
        {"id": "row-2", "title": "Another Record", "status": "draft"},
    ]

    # Build chainable query builder
    query_builder = MagicMock()
    query_builder.select.return_value = query_builder
    query_builder.insert.return_value = query_builder
    query_builder.update.return_value = query_builder
    query_builder.upsert.return_value = query_builder
    query_builder.eq.return_value = query_builder
    query_builder.neq.return_value = query_builder
    query_builder.gt.return_value = query_builder
    query_builder.gte.return_value = query_builder
    query_builder.lt.return_value = query_builder
    query_builder.lte.return_value = query_builder
    query_builder.like.return_value = query_builder
    query_builder.ilike.return_value = query_builder
    query_builder.is_.return_value = query_builder
    query_builder.in_.return_value = query_builder
    query_builder.contains.return_value = query_builder
    query_builder.contained_by.return_value = query_builder
    query_builder.overlaps.return_value = query_builder
    query_builder.order.return_value = query_builder
    query_builder.limit.return_value = query_builder
    query_builder.offset.return_value = query_builder
    query_builder.execute.return_value = mock_response

    client.table.return_value = query_builder

    # --- rpc() chain ---
    rpc_response = MagicMock()
    rpc_response.data = [
        {"id": "match-1", "content": "matched content", "similarity": 0.95},
    ]
    rpc_builder = MagicMock()
    rpc_builder.execute.return_value = rpc_response
    client.rpc.return_value = rpc_builder

    return client


# ---------------------------------------------------------------------------
# Mock OpenAI / embedding fixtures
# ---------------------------------------------------------------------------


def _make_fake_embedding(dimensions: int = 1536) -> list[float]:
    """Return a deterministic fake embedding vector."""
    return [float(i) / dimensions for i in range(dimensions)]


@pytest.fixture
def fake_embedding_vector() -> list[float]:
    """A 1536-dim fake embedding vector."""
    return _make_fake_embedding(1536)


@pytest.fixture
def mock_openai_response(fake_embedding_vector: list[float]) -> MagicMock:
    """Mock OpenAI embeddings.create() response object."""
    embedding_item = MagicMock()
    embedding_item.embedding = fake_embedding_vector
    embedding_item.index = 0

    usage = MagicMock()
    usage.total_tokens = 10

    response = MagicMock()
    response.data = [embedding_item]
    response.usage = usage
    return response


@pytest.fixture
def mock_openai_batch_response(fake_embedding_vector: list[float]) -> MagicMock:
    """Mock OpenAI batch response with 3 embeddings."""
    items = []
    for i in range(3):
        item = MagicMock()
        item.embedding = [v + i * 0.001 for v in fake_embedding_vector]
        item.index = i
        items.append(item)

    usage = MagicMock()
    usage.total_tokens = 30

    response = MagicMock()
    response.data = items
    response.usage = usage
    return response


# ---------------------------------------------------------------------------
# Pricing / benchmark fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_benchmark_rows() -> list[dict[str, Any]]:
    """Sample rows from the price_benchmarks materialized view."""
    return [
        {
            "labour_category": "Senior Developer",
            "naics_code": "541512",
            "p25": 120.0,
            "median": 150.0,
            "p75": 180.0,
            "mean": 155.0,
            "sample_count": 42,
        },
        {
            "labour_category": "Project Manager",
            "naics_code": "541512",
            "p25": 130.0,
            "median": 160.0,
            "p75": 200.0,
            "mean": 165.0,
            "sample_count": 38,
        },
    ]


# ---------------------------------------------------------------------------
# Assembly / proposal fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_rfp_row() -> dict[str, Any]:
    """A single RFP row as returned by Supabase."""
    return {
        "id": "rfp-001",
        "title": "IT Professional Services",
        "solicitation_number": "SOL-2025-001",
        "department": "Public Works",
    }


@pytest.fixture
def mock_company_profile() -> dict[str, Any]:
    """A single company_profile row."""
    return {
        "company_name": "Acme Consulting",
        "legal_name": "Acme Consulting Inc.",
    }


@pytest.fixture
def mock_proposal_sections() -> list[dict[str, Any]]:
    """Sample proposal sections for assembly tests."""
    return [
        {
            "section_number": "1.0",
            "title": "Technical Approach",
            "content": "Our technical approach leverages modern agile methodology.",
            "status": "review",
            "rfp_id": "rfp-001",
        },
        {
            "section_number": "2.0",
            "title": "Team Qualifications",
            "content": "Our team has delivered over 50 government projects.",
            "status": "final",
            "rfp_id": "rfp-001",
        },
    ]


@pytest.fixture
def mock_requirements() -> list[dict[str, Any]]:
    """Sample requirements rows for compliance matrix tests."""
    return [
        {
            "id": "req-1",
            "rfp_id": "rfp-001",
            "section_number": "M1",
            "title": "Security Clearance",
            "description": "Vendor must hold valid Reliability clearance.",
            "requirement_type": "mandatory",
            "weight": 0,
            "compliance_status": "compliant",
        },
        {
            "id": "req-2",
            "rfp_id": "rfp-001",
            "section_number": "R1",
            "title": "Agile Experience",
            "description": "Demonstrate 3+ years agile delivery.",
            "requirement_type": "rated",
            "weight": 20,
            "compliance_status": "pending",
        },
    ]


@pytest.fixture
def mock_compliance_checklists() -> list[dict[str, Any]]:
    """Sample compliance_checklists rows."""
    return [
        {
            "requirement_id": "req-1",
            "status": "compliant",
            "evidence_text": "Clearance certificate attached.",
            "risk_level": "low",
            "reviewer_notes": "",
        },
    ]


@pytest.fixture
def mock_pricing_model_rows() -> list[dict[str, Any]]:
    """Sample pricing_models rows for pricing table tests."""
    return [
        {
            "labour_category": "Senior Developer",
            "unit_price": 155.0,
            "quantity": 2000,
            "total_price": 310000.0,
            "benchmark_percentile": 60.0,
            "margin_pct": 35.0,
            "notes": "Auto-generated at p60.",
        },
        {
            "labour_category": "Project Manager",
            "unit_price": 165.0,
            "quantity": 500,
            "total_price": 82500.0,
            "benchmark_percentile": 55.0,
            "margin_pct": 35.0,
            "notes": "Auto-generated at p60.",
        },
    ]


# ---------------------------------------------------------------------------
# D21 — Anthropic / Claude mock fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_anthropic_client() -> MagicMock:
    """Patch anthropic.AsyncAnthropic and return a mock client.

    The mock provides ``messages.create`` as an AsyncMock so callers
    can set custom return values per-test.
    """
    mock_client = MagicMock()
    mock_client.messages = MagicMock()
    mock_client.messages.create = AsyncMock()
    return mock_client


@pytest.fixture
def mock_claude_response():
    """Factory fixture that builds a mock Anthropic Message object.

    Usage::

        def test_something(mock_claude_response):
            resp = mock_claude_response("Hello from Claude", tokens=50)
    """

    def _factory(text: str = "Mock Claude response.", tokens: int = 100) -> MagicMock:
        content_block = MagicMock()
        content_block.type = "text"
        content_block.text = text

        usage = MagicMock()
        usage.input_tokens = tokens // 2
        usage.output_tokens = tokens // 2

        message = MagicMock()
        message.id = "msg-mock-001"
        message.type = "message"
        message.role = "assistant"
        message.content = [content_block]
        message.model = "claude-sonnet-4-20250514"
        message.stop_reason = "end_turn"
        message.usage = usage
        return message

    return _factory


# ---------------------------------------------------------------------------
# D21 — Sample domain data fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_bid_data() -> dict[str, Any]:
    """A dict representing a sample bid record from Supabase."""
    return {
        "id": "rfp-test-001",
        "title": "Cloud Infrastructure Modernization",
        "solicitation_number": "SOL-2026-042",
        "department": "Shared Services Canada",
        "closing_date": "2026-05-15T23:59:00Z",
        "estimated_value": 2_500_000.0,
        "naics_code": "541512",
        "description": (
            "The Government of Canada is seeking proposals for cloud "
            "infrastructure modernization services."
        ),
        "stage": "discovered",
        "priority": "HIGH",
        "created_at": "2026-03-01T10:00:00Z",
    }


@pytest.fixture
def sample_approval_data() -> dict[str, Any]:
    """A dict representing a sample approval queue item."""
    return {
        "id": "appr-test-001",
        "bid_id": "rfp-test-001",
        "checkpoint_type": "qualification",
        "status": "pending",
        "agent_name": "QualificationAgent",
        "data": {
            "go_decision": True,
            "score": 78.5,
            "risk_flags": ["tight_timeline"],
            "rationale": "Strong technical fit but aggressive schedule.",
        },
        "created_at": "2026-03-02T14:30:00Z",
        "resolved_at": None,
        "resolved_by": None,
    }


# ---------------------------------------------------------------------------
# D21 — API TestClient fixture (with all mocks applied)
# ---------------------------------------------------------------------------


@pytest.fixture
def api_client() -> "TestClient":
    """Return a FastAPI TestClient with all heavy modules mocked.

    This fixture applies the same sys.modules patches used in
    test_api.py and test_e2e.py so that the app can be imported
    without triggering pymupdf, supabase, or scheduler imports.

    Routes expect ``execute_supabase_query`` to return dicts with
    ``records`` and ``count`` keys.
    """
    _mock_supa = MagicMock()
    _mock_supa.execute_supabase_query = AsyncMock(
        return_value={"records": [], "count": 0}
    )
    _mock_supa.execute_supabase_insert = AsyncMock(
        return_value={"records": [{"id": "new-1"}], "count": 1}
    )
    _mock_supa.execute_supabase_update = AsyncMock(
        return_value={"records": [{"id": "upd-1"}], "count": 1}
    )
    _mock_supa.execute_supabase_upsert = AsyncMock(
        return_value={"records": [], "count": 0}
    )
    _mock_supa.execute_supabase_rpc = AsyncMock(return_value={"data": []})
    _mock_supa.SUPABASE_TOOLS = []
    _mock_supa.SUPABASE_EXECUTORS = {}

    for mod in (
        "govbid.services",
        "govbid.services.pdf_service",
        "govbid.services.embed_service",
        "govbid.services.pricing_service",
    ):
        sys.modules.setdefault(mod, MagicMock())

    sys.modules.setdefault("govbid.tools.supabase_tools", _mock_supa)
    sys.modules.setdefault(
        "govbid.tools.pdf_tools", MagicMock(PDF_TOOLS=[], PDF_EXECUTORS={})
    )
    sys.modules.setdefault(
        "govbid.tools.embed_tools", MagicMock(EMBED_TOOLS=[], EMBED_EXECUTORS={})
    )
    sys.modules.setdefault(
        "govbid.tools",
        MagicMock(
            PDF_TOOLS=[],
            PDF_EXECUTORS={},
            EMBED_TOOLS=[],
            EMBED_EXECUTORS={},
            SUPABASE_TOOLS=[],
            SUPABASE_EXECUTORS={},
        ),
    )
    sys.modules.setdefault("govbid.orchestrator.scheduler", MagicMock())
    sys.modules.setdefault("govbid.agents.copilot", MagicMock())
    sys.modules.setdefault("govbid.agents.ingestion", MagicMock())

    class _FakeRateLimitExceeded(Exception):
        pass

    _sl = MagicMock(
        Limiter=MagicMock(return_value=MagicMock()),
        _rate_limit_exceeded_handler=MagicMock(),
    )
    _sl_errors = MagicMock(RateLimitExceeded=_FakeRateLimitExceeded)
    _sl_util = MagicMock(get_remote_address=lambda r: "testclient")
    sys.modules.setdefault("slowapi", _sl)
    sys.modules.setdefault("slowapi.errors", _sl_errors)
    sys.modules.setdefault("slowapi.util", _sl_util)

    from fastapi.testclient import TestClient
    from govbid.main import app

    return TestClient(app, raise_server_exceptions=False)
