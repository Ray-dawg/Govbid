"""
Document assembly service for GovBid AI.

Generates complete proposal documents (Word .docx), compliance matrix
spreadsheets (Excel .xlsx), and pricing table spreadsheets from drafted
sections and requirements stored in Supabase.  Called directly as Python
imports by tool executor functions (no HTTP).

Dependencies:
    - python-docx: Word document generation
    - openpyxl: Excel spreadsheet generation
    - supabase: Database access
    - pydantic: Data validation and serialization
"""

from __future__ import annotations

import io
import logging
import os
from datetime import datetime, timezone
from typing import Any

import openpyxl
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field
from supabase import Client, create_client

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class ProposalResult(BaseModel):
    """Result of proposal document assembly."""

    document_bytes: bytes
    filename: str
    sections_included: int
    total_words: int
    format: str = "docx"


class ComplianceMatrixResult(BaseModel):
    """Result of compliance matrix generation."""

    document_bytes: bytes
    filename: str
    total_requirements: int
    compliant: int
    non_compliant: int
    compliance_pct: float
    format: str = "xlsx"


class PricingTableResult(BaseModel):
    """Result of pricing table generation."""

    document_bytes: bytes
    filename: str
    total_value: float
    line_items: int
    format: str = "xlsx"


# ---------------------------------------------------------------------------
# Lazy Supabase client singleton
# ---------------------------------------------------------------------------

_supabase_client: Client | None = None


def _get_client() -> Client:
    """Return a lazily-initialised Supabase client using env vars.

    Returns:
        A configured Supabase client instance.

    Raises:
        EnvironmentError: If required environment variables are missing.
    """
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client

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
# Word document helpers
# ---------------------------------------------------------------------------


def _set_cell_shading(cell, color: str) -> None:
    """Apply background shading to a Word table cell.

    Args:
        cell: A python-docx table cell.
        color: Hex colour string without '#' (e.g. '1B2A4A').
    """
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), color)
    shading.set(qn("w:val"), "clear")
    cell._tc.get_or_add_tcPr().append(shading)


def _add_page_number(section) -> None:
    """Add page numbers centred in the footer of a document section.

    Args:
        section: A python-docx Section object.
    """
    footer = section.footer
    footer.is_linked_to_previous = False
    paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # PAGE field
    run = paragraph.add_run()
    fld_char_begin = OxmlElement("w:fldChar")
    fld_char_begin.set(qn("w:fldCharType"), "begin")
    run._r.append(fld_char_begin)

    run2 = paragraph.add_run()
    instr_text = OxmlElement("w:instrText")
    instr_text.set(qn("xml:space"), "preserve")
    instr_text.text = " PAGE "
    run2._r.append(instr_text)

    run3 = paragraph.add_run()
    fld_char_end = OxmlElement("w:fldChar")
    fld_char_end.set(qn("w:fldCharType"), "end")
    run3._r.append(fld_char_end)


def _add_company_header(section, company_name: str) -> None:
    """Add company name to the header of a document section.

    Args:
        section: A python-docx Section object.
        company_name: The company name to display.
    """
    header = section.header
    header.is_linked_to_previous = False
    paragraph = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = paragraph.add_run(company_name)
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
    run.font.name = "Calibri"


def _add_toc_placeholder(doc: Document) -> None:
    """Insert a Table of Contents field code into the document.

    The TOC field will be populated when the document is opened in Word and
    the user updates fields (Ctrl+A, F9).

    Args:
        doc: The python-docx Document.
    """
    paragraph = doc.add_paragraph()
    run = paragraph.add_run()

    fld_char_begin = OxmlElement("w:fldChar")
    fld_char_begin.set(qn("w:fldCharType"), "begin")
    run._r.append(fld_char_begin)

    run_instr = paragraph.add_run()
    instr_text = OxmlElement("w:instrText")
    instr_text.set(qn("xml:space"), "preserve")
    instr_text.text = ' TOC \\o "1-3" \\h \\z \\u '
    run_instr._r.append(instr_text)

    run_separate = paragraph.add_run()
    fld_char_separate = OxmlElement("w:fldChar")
    fld_char_separate.set(qn("w:fldCharType"), "separate")
    run_separate._r.append(fld_char_separate)

    run_placeholder = paragraph.add_run("[Update this field to generate Table of Contents]")
    run_placeholder.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
    run_placeholder.font.italic = True

    run_end = paragraph.add_run()
    fld_char_end = OxmlElement("w:fldChar")
    fld_char_end.set(qn("w:fldCharType"), "end")
    run_end._r.append(fld_char_end)

    doc.add_page_break()


def _set_default_font(doc: Document, font_name: str = "Calibri", size_pt: int = 11) -> None:
    """Set the default font for the entire document.

    Args:
        doc: The python-docx Document.
        font_name: Font family name.
        size_pt: Font size in points.
    """
    style = doc.styles["Normal"]
    font = style.font
    font.name = font_name
    font.size = Pt(size_pt)


# ---------------------------------------------------------------------------
# Core functions
# ---------------------------------------------------------------------------


async def assemble_proposal(rfp_id: str, output_format: str = "docx") -> dict[str, Any]:
    """Generate a complete proposal document (Word .docx) from drafted sections.

    Queries the database for RFP metadata, company profile, and proposal
    sections, then builds a professionally formatted Word document with cover
    page, table of contents, executive summary, and all proposal sections.

    Args:
        rfp_id: The UUID of the RFP to assemble a proposal for.
        output_format: Output format (currently only 'docx' is supported).

    Returns:
        A dict containing:
            - ``document_bytes``: Raw bytes of the generated document.
            - ``filename``: Suggested filename.
            - ``sections_included``: Number of sections in the document.
            - ``total_words``: Approximate word count.
            - ``format``: The output format string.

    Raises:
        ValueError: If the RFP is not found or no sections are available.
    """
    logger.info("Assembling proposal for rfp_id=%s (format=%s)", rfp_id, output_format)
    client = _get_client()

    # 1. Query RFP metadata
    rfp_resp = client.table("rfps").select("*").eq("id", rfp_id).execute()
    if not rfp_resp.data:
        raise ValueError(f"RFP not found: {rfp_id}")
    rfp = rfp_resp.data[0]
    rfp_title = rfp.get("title", "Untitled RFP")
    solicitation_number = rfp.get("solicitation_number", "N/A")
    department = rfp.get("department", "N/A")

    # 2. Query company profile
    profile_resp = client.table("company_profile").select("*").limit(1).execute()
    company = profile_resp.data[0] if profile_resp.data else {}
    company_name = company.get("company_name", "Company Name")
    legal_name = company.get("legal_name", company_name)

    # 3. Query proposal sections (review or final, ordered by section_number)
    sections_resp = (
        client.table("proposal_sections")
        .select("*")
        .eq("rfp_id", rfp_id)
        .in_("status", ["review", "final"])
        .order("section_number")
        .execute()
    )
    sections = sections_resp.data or []

    if not sections:
        raise ValueError(
            f"No proposal sections with status 'review' or 'final' found for RFP {rfp_id}."
        )

    logger.info("Found %d sections for proposal assembly", len(sections))

    # 4. Build the Word document
    doc = Document()
    _set_default_font(doc)

    # -- Cover page --
    for _ in range(6):
        doc.add_paragraph("")

    # Company name
    p_company = doc.add_paragraph()
    p_company.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_company = p_company.add_run(company_name)
    run_company.font.size = Pt(28)
    run_company.font.bold = True
    run_company.font.color.rgb = RGBColor(0x1B, 0x2A, 0x4A)
    run_company.font.name = "Calibri"

    doc.add_paragraph("")

    # RFP title
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_title = p_title.add_run(rfp_title)
    run_title.font.size = Pt(20)
    run_title.font.bold = True
    run_title.font.name = "Calibri"

    doc.add_paragraph("")

    # Solicitation number and department
    p_sol = doc.add_paragraph()
    p_sol.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_sol = p_sol.add_run(f"Solicitation Number: {solicitation_number}")
    run_sol.font.size = Pt(14)
    run_sol.font.name = "Calibri"

    p_dept = doc.add_paragraph()
    p_dept.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_dept = p_dept.add_run(f"Department: {department}")
    run_dept.font.size = Pt(14)
    run_dept.font.name = "Calibri"

    doc.add_paragraph("")

    # Date
    p_date = doc.add_paragraph()
    p_date.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_date = p_date.add_run(datetime.now(timezone.utc).strftime("%B %d, %Y"))
    run_date.font.size = Pt(12)
    run_date.font.name = "Calibri"

    # Legal name
    if legal_name and legal_name != company_name:
        p_legal = doc.add_paragraph()
        p_legal.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run_legal = p_legal.add_run(f"Submitted by: {legal_name}")
        run_legal.font.size = Pt(11)
        run_legal.font.italic = True
        run_legal.font.name = "Calibri"

    doc.add_page_break()

    # -- Set up headers and footers on the first section --
    section = doc.sections[0]
    _add_company_header(section, company_name)
    _add_page_number(section)

    # -- Table of Contents --
    doc.add_heading("Table of Contents", level=1)
    _add_toc_placeholder(doc)

    # -- Executive Summary --
    doc.add_heading("Executive Summary", level=1)

    # Look for a section explicitly titled "Executive Summary"
    exec_summary_section = next(
        (s for s in sections if "executive summary" in (s.get("title") or "").lower()),
        None,
    )
    if exec_summary_section:
        doc.add_paragraph(exec_summary_section.get("content", ""))
    else:
        doc.add_paragraph(
            f"This proposal is submitted by {company_name} in response to "
            f"solicitation {solicitation_number} issued by {department}. "
            f"The following sections detail our technical approach, team "
            f"qualifications, and management plan."
        )

    doc.add_page_break()

    # -- Proposal sections --
    total_words = 0
    for sec in sections:
        section_number = sec.get("section_number", "")
        title = sec.get("title", "Untitled Section")
        content = sec.get("content", "")

        # Heading with section number
        heading_text = f"{section_number} {title}".strip() if section_number else title
        doc.add_heading(heading_text, level=1)

        # Body content — split into paragraphs
        if content:
            for paragraph_text in content.split("\n"):
                stripped = paragraph_text.strip()
                if stripped:
                    doc.add_paragraph(stripped)
            total_words += len(content.split())

    # 5. Save to bytes
    buffer = io.BytesIO()
    doc.save(buffer)
    document_bytes = buffer.getvalue()

    safe_title = rfp_title.replace(" ", "_")[:50]
    filename = f"Proposal_{safe_title}_{solicitation_number}.docx"

    logger.info(
        "Proposal assembled: %d sections, ~%d words, %d bytes",
        len(sections),
        total_words,
        len(document_bytes),
    )

    return {
        "document_bytes": document_bytes,
        "filename": filename,
        "sections_included": len(sections),
        "total_words": total_words,
        "format": output_format,
    }


async def generate_compliance_matrix(rfp_id: str) -> dict[str, Any]:
    """Generate a compliance matrix Excel spreadsheet.

    Queries requirements and compliance checklists for the given RFP, then
    builds a colour-coded Excel workbook with a detailed matrix sheet and
    a summary sheet.

    Args:
        rfp_id: The UUID of the RFP.

    Returns:
        A dict containing:
            - ``document_bytes``: Raw bytes of the generated .xlsx file.
            - ``filename``: Suggested filename.
            - ``total_requirements``: Number of requirements.
            - ``compliant``: Count of compliant requirements.
            - ``non_compliant``: Count of non-compliant requirements.
            - ``compliance_pct``: Compliance percentage (0-100).
            - ``format``: ``"xlsx"``.

    Raises:
        ValueError: If the RFP is not found.
    """
    logger.info("Generating compliance matrix for rfp_id=%s", rfp_id)
    client = _get_client()

    # Verify RFP exists
    rfp_resp = client.table("rfps").select("id, title, solicitation_number").eq("id", rfp_id).execute()
    if not rfp_resp.data:
        raise ValueError(f"RFP not found: {rfp_id}")
    rfp = rfp_resp.data[0]

    # 1. Query requirements
    req_resp = (
        client.table("requirements")
        .select("*")
        .eq("rfp_id", rfp_id)
        .order("section_number")
        .execute()
    )
    requirements = req_resp.data or []

    # 2. Query compliance checklists
    cl_resp = (
        client.table("compliance_checklists")
        .select("*")
        .eq("rfp_id", rfp_id)
        .execute()
    )
    checklists = cl_resp.data or []

    # Index checklists by requirement_id for fast lookup
    checklist_map: dict[str, dict[str, Any]] = {}
    for cl in checklists:
        req_id = cl.get("requirement_id")
        if req_id:
            checklist_map[req_id] = cl

    # 3. Build openpyxl workbook
    wb = openpyxl.Workbook()

    # ---- Compliance Matrix sheet ----
    ws = wb.active
    ws.title = "Compliance Matrix"

    # Colour definitions
    green_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    red_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    yellow_fill = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
    gray_fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
    header_fill = PatternFill(start_color="1B2A4A", end_color="1B2A4A", fill_type="solid")
    header_font = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
    body_font = Font(name="Calibri", size=10)
    thin_border = Border(
        left=Side(style="thin"),
        right=Side(style="thin"),
        top=Side(style="thin"),
        bottom=Side(style="thin"),
    )

    # Tally counters
    compliant_count = 0
    non_compliant_count = 0
    partial_count = 0
    pending_count = 0

    # Count statuses
    for req in requirements:
        req_id = req.get("id", "")
        cl = checklist_map.get(req_id, {})
        status = cl.get("status", req.get("compliance_status", "pending"))
        status_lower = (status or "pending").lower()
        if status_lower in ("compliant", "met", "complete"):
            compliant_count += 1
        elif status_lower in ("non-compliant", "non_compliant", "not_met", "not met"):
            non_compliant_count += 1
        elif status_lower in ("partial", "partially_met", "partially met"):
            partial_count += 1
        else:
            pending_count += 1

    total_requirements = len(requirements)

    # Summary rows at top
    ws.append(["Compliance Matrix Summary"])
    ws.merge_cells("A1:I1")
    ws["A1"].font = Font(name="Calibri", bold=True, size=14)

    ws.append([
        "Total Requirements:", total_requirements, "",
        "Compliant:", compliant_count, "",
        "Non-Compliant:", non_compliant_count, "",
    ])
    ws.append([
        "Partial:", partial_count, "",
        "Pending:", pending_count, "",
        "Compliance %:",
        round((compliant_count / max(total_requirements, 1)) * 100, 1),
    ])
    ws.append([])  # Blank row

    # Column headers
    headers = [
        "Req #", "Section", "Requirement", "Type (M/R/I)",
        "Weight", "Status", "Evidence/Response", "Risk", "Notes",
    ]
    ws.append(headers)
    header_row = ws.max_row
    for col_idx, _ in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = thin_border

    # Data rows
    for req in requirements:
        req_id = req.get("id", "")
        cl = checklist_map.get(req_id, {})

        # Determine requirement type abbreviation
        req_type = req.get("requirement_type", "")
        type_abbr = {
            "mandatory": "M",
            "rated": "R",
            "informational": "I",
        }.get((req_type or "").lower(), req_type[:1].upper() if req_type else "")

        status = cl.get("status", req.get("compliance_status", "pending"))
        evidence = cl.get("evidence_text", "")
        risk = cl.get("risk_level", "")
        notes = cl.get("reviewer_notes", "")
        weight = req.get("weight", "")

        row_data = [
            req.get("section_number", ""),
            req.get("title", ""),
            req.get("description", ""),
            type_abbr,
            weight,
            status,
            evidence,
            risk,
            notes,
        ]
        ws.append(row_data)
        row_num = ws.max_row

        # Apply status colour coding
        status_lower = (status or "").lower()
        if status_lower in ("compliant", "met", "complete"):
            fill = green_fill
        elif status_lower in ("non-compliant", "non_compliant", "not_met", "not met"):
            fill = red_fill
        elif status_lower in ("partial", "partially_met", "partially met"):
            fill = yellow_fill
        else:
            fill = gray_fill

        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=row_num, column=col_idx)
            cell.font = body_font
            cell.border = thin_border
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        # Apply fill to the Status column (column 6)
        ws.cell(row=row_num, column=6).fill = fill

    # Auto-fit column widths (approximate)
    col_widths = [10, 20, 45, 12, 10, 15, 40, 12, 25]
    for i, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width

    # Freeze the header row
    ws.freeze_panes = f"A{header_row + 1}"

    # ---- Summary sheet ----
    ws_summary = wb.create_sheet("Summary")
    ws_summary.append(["Compliance Summary Report"])
    ws_summary.merge_cells("A1:C1")
    ws_summary["A1"].font = Font(name="Calibri", bold=True, size=16)

    ws_summary.append([])
    ws_summary.append(["RFP Title:", rfp.get("title", "N/A")])
    ws_summary.append(["Solicitation #:", rfp.get("solicitation_number", "N/A")])
    ws_summary.append(["Generated:", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")])
    ws_summary.append([])

    compliance_pct = round((compliant_count / max(total_requirements, 1)) * 100, 1)

    ws_summary.append(["Overall Compliance Score"])
    ws_summary[f"A{ws_summary.max_row}"].font = Font(name="Calibri", bold=True, size=14)
    ws_summary.append([f"{compliance_pct}%"])
    ws_summary[f"A{ws_summary.max_row}"].font = Font(
        name="Calibri",
        bold=True,
        size=24,
        color="006100" if compliance_pct >= 80 else ("9C5700" if compliance_pct >= 50 else "9C0006"),
    )

    ws_summary.append([])
    ws_summary.append(["Category", "Count", "Percentage"])
    for cell_ref in ["A" + str(ws_summary.max_row), "B" + str(ws_summary.max_row), "C" + str(ws_summary.max_row)]:
        ws_summary[cell_ref].font = Font(name="Calibri", bold=True)

    for label, count, fill in [
        ("Compliant", compliant_count, green_fill),
        ("Non-Compliant", non_compliant_count, red_fill),
        ("Partial", partial_count, yellow_fill),
        ("Pending", pending_count, gray_fill),
    ]:
        pct = round((count / max(total_requirements, 1)) * 100, 1)
        ws_summary.append([label, count, f"{pct}%"])
        ws_summary.cell(row=ws_summary.max_row, column=1).fill = fill

    ws_summary.append([])

    # Risk assessment
    ws_summary.append(["Risk Assessment"])
    ws_summary[f"A{ws_summary.max_row}"].font = Font(name="Calibri", bold=True, size=14)

    if compliance_pct >= 90:
        risk_level = "LOW"
        risk_note = "Strong compliance posture. Minor gaps can be addressed during review."
    elif compliance_pct >= 70:
        risk_level = "MEDIUM"
        risk_note = "Moderate compliance gaps exist. Focused effort required on non-compliant areas."
    elif compliance_pct >= 50:
        risk_level = "HIGH"
        risk_note = "Significant compliance gaps. Substantial work needed before submission."
    else:
        risk_level = "CRITICAL"
        risk_note = "Major compliance deficiencies. Proposal may not be competitive without significant revision."

    ws_summary.append([f"Overall Risk: {risk_level}"])
    ws_summary.append([risk_note])

    ws_summary.column_dimensions["A"].width = 25
    ws_summary.column_dimensions["B"].width = 15
    ws_summary.column_dimensions["C"].width = 15

    # 4. Save to bytes
    buffer = io.BytesIO()
    wb.save(buffer)
    document_bytes = buffer.getvalue()

    sol_num = rfp.get("solicitation_number", rfp_id[:8])
    filename = f"Compliance_Matrix_{sol_num}.xlsx"

    logger.info(
        "Compliance matrix generated: %d requirements, %.1f%% compliant, %d bytes",
        total_requirements,
        compliance_pct,
        len(document_bytes),
    )

    return {
        "document_bytes": document_bytes,
        "filename": filename,
        "total_requirements": total_requirements,
        "compliant": compliant_count,
        "non_compliant": non_compliant_count,
        "compliance_pct": compliance_pct,
        "format": "xlsx",
    }


async def generate_pricing_table(rfp_id: str) -> dict[str, Any]:
    """Generate a pricing table Excel spreadsheet.

    Queries the ``pricing_models`` table for the given RFP and builds a
    formatted Excel workbook with currency formatting, summary totals, and
    conditional formatting for low margins.

    Args:
        rfp_id: The UUID of the RFP.

    Returns:
        A dict containing:
            - ``document_bytes``: Raw bytes of the generated .xlsx file.
            - ``filename``: Suggested filename.
            - ``total_value``: Grand total price.
            - ``line_items``: Number of pricing line items.
            - ``format``: ``"xlsx"``.

    Raises:
        ValueError: If the RFP is not found.
    """
    logger.info("Generating pricing table for rfp_id=%s", rfp_id)
    client = _get_client()

    # Verify RFP exists
    rfp_resp = client.table("rfps").select("id, title, solicitation_number").eq("id", rfp_id).execute()
    if not rfp_resp.data:
        raise ValueError(f"RFP not found: {rfp_id}")
    rfp = rfp_resp.data[0]

    # 1. Query pricing models
    pricing_resp = (
        client.table("pricing_models")
        .select("*")
        .eq("rfp_id", rfp_id)
        .execute()
    )
    pricing_items = pricing_resp.data or []

    # 2. Build openpyxl workbook
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pricing Table"

    # Styles
    header_fill = PatternFill(start_color="1B2A4A", end_color="1B2A4A", fill_type="solid")
    header_font = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
    body_font = Font(name="Calibri", size=10)
    currency_format = '#,##0.00" CAD"'
    pct_format = "0.0%"
    red_font = Font(name="Calibri", size=10, color="9C0006")
    red_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    summary_font = Font(name="Calibri", bold=True, size=11)
    thin_border = Border(
        left=Side(style="thin"),
        right=Side(style="thin"),
        top=Side(style="thin"),
        bottom=Side(style="thin"),
    )

    # Title row
    ws.append([f"Pricing Table — {rfp.get('title', 'N/A')}"])
    ws.merge_cells("A1:G1")
    ws["A1"].font = Font(name="Calibri", bold=True, size=14)

    ws.append([f"Solicitation: {rfp.get('solicitation_number', 'N/A')}"])
    ws.merge_cells("A2:G2")
    ws.append([])

    # Column headers
    headers = [
        "Labour Category", "Unit Price", "Quantity",
        "Total Price", "Benchmark Percentile", "Margin %", "Notes",
    ]
    ws.append(headers)
    header_row = ws.max_row
    for col_idx, _ in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = thin_border

    # Data rows
    grand_total = 0.0
    for item in pricing_items:
        unit_price = float(item.get("unit_price", 0))
        quantity = float(item.get("quantity", 1))
        total_price = unit_price * quantity
        margin = float(item.get("margin_pct", 0)) / 100.0 if item.get("margin_pct") is not None else 0.0
        benchmark = item.get("benchmark_percentile", "")

        row_data = [
            item.get("labour_category", item.get("category", "")),
            unit_price,
            quantity,
            total_price,
            benchmark,
            margin,
            item.get("notes", ""),
        ]
        ws.append(row_data)
        row_num = ws.max_row
        grand_total += total_price

        # Format cells
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=row_num, column=col_idx)
            cell.font = body_font
            cell.border = thin_border

        # Currency formatting
        ws.cell(row=row_num, column=2).number_format = currency_format
        ws.cell(row=row_num, column=4).number_format = currency_format

        # Percentage formatting for margin
        ws.cell(row=row_num, column=6).number_format = pct_format

        # Conditional formatting: highlight margins below 20%
        if margin < 0.20:
            ws.cell(row=row_num, column=6).font = red_font
            ws.cell(row=row_num, column=6).fill = red_fill

    # Summary row
    ws.append([])
    summary_row_num = ws.max_row + 1
    ws.cell(row=summary_row_num, column=1, value="GRAND TOTAL").font = summary_font
    ws.cell(row=summary_row_num, column=1).border = thin_border
    ws.cell(row=summary_row_num, column=4, value=grand_total).font = summary_font
    ws.cell(row=summary_row_num, column=4).number_format = currency_format
    ws.cell(row=summary_row_num, column=4).border = thin_border

    # Fill summary row border
    for col_idx in range(1, len(headers) + 1):
        ws.cell(row=summary_row_num, column=col_idx).border = thin_border

    # Column widths
    col_widths = [30, 18, 12, 18, 22, 12, 30]
    for i, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width

    # Freeze header row
    ws.freeze_panes = f"A{header_row + 1}"

    # 3. Save to bytes
    buffer = io.BytesIO()
    wb.save(buffer)
    document_bytes = buffer.getvalue()

    sol_num = rfp.get("solicitation_number", rfp_id[:8])
    filename = f"Pricing_Table_{sol_num}.xlsx"

    logger.info(
        "Pricing table generated: %d items, total=$%.2f, %d bytes",
        len(pricing_items),
        grand_total,
        len(document_bytes),
    )

    return {
        "document_bytes": document_bytes,
        "filename": filename,
        "total_value": grand_total,
        "line_items": len(pricing_items),
        "format": "xlsx",
    }
