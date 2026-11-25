"""In-memory PDF + text fixtures (pure; no database, no network)."""

from __future__ import annotations

import base64
import io

import pymupdf as fitz
import pytest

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

