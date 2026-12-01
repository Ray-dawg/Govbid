"""Proposal/compliance/pricing document assembly from real database rows."""

from __future__ import annotations

import base64
import io
import uuid

import openpyxl
import pytest
from docx import Document

from govbid.db import Database
from govbid.services.assembly_service import (
    assemble_proposal,
    generate_compliance_matrix,
    generate_pricing_table,
)
from govbid.tools.assembly_tools import (
    ASSEMBLY_EXECUTORS,
    ASSEMBLY_TOOLS,
    execute_assemble_proposal,
    execute_generate_compliance_matrix,
)

from .conftest import make_bid


async def _section(db: Database, rfp_id, number: str, title: str, content: str, status: str):
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status) "
        "VALUES (%s, %s, %s, %s, %s)",
        (rfp_id, number, title, content, status),
    )


def _docx_text(raw: bytes) -> str:
    return "\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs)


async def test_proposal_contains_final_and_review_sections_but_never_drafts(db: Database):
    bid = await make_bid(db, title="Cloud Services", solicitation_number="EN578-1")
    await _section(db, bid["id"], "1.0", "Technical Approach", "We will do the work.", "final")
    await _section(db, bid["id"], "2.0", "Management", "Org chart.", "review")
    await _section(db, bid["id"], "3.0", "Unfinished", "HALF-WRITTEN DRAFT TEXT", "draft")

    await db.execute(
        "INSERT INTO company_profile (company_name, legal_name) VALUES (%s, %s)",
        ("Ray's G-contracting Service Corp", "Ray's G-contracting Service Corp"),
    )
    out = await assemble_proposal(str(bid["id"]))
    text = _docx_text(out["document_bytes"])
    assert out["sections_included"] == 2 and out["filename"].endswith("EN578-1.docx")
    assert "Technical Approach" in text and "We will do the work." in text and "Management" in text
    assert "HALF-WRITTEN DRAFT TEXT" not in text
    assert "Ray's G-contracting Service Corp" in text  # bidder identity from the company profile


async def test_proposal_requires_sections_and_an_existing_rfp(db: Database):
    bid = await make_bid(db)
    with pytest.raises(ValueError, match="No proposal sections"):
        await assemble_proposal(str(bid["id"]))
    for bad in (str(uuid.uuid4()), "garbage"):
        with pytest.raises(ValueError, match="not found"):
            await assemble_proposal(bad)


async def test_compliance_matrix_workbook(db: Database):
    bid = await make_bid(db)
    r1 = await db.fetch_val(
        "INSERT INTO requirements (rfp_id, section_number, title, description, requirement_type) "
        "VALUES (%s,'M1','Clearance','Hold clearance','mandatory') RETURNING id",
        (bid["id"],),
    )
    await db.execute(
        "INSERT INTO requirements (rfp_id, section_number, title, description, requirement_type) "
        "VALUES (%s,'R1','Agile','3 years agile','rated')",
        (bid["id"],),
    )
    await db.execute(
        "INSERT INTO compliance_checklists (rfp_id, requirement_id, status, evidence_text) "
        "VALUES (%s, %s, 'compliant', 'certificate on file')",
        (bid["id"], r1),
    )

    out = await generate_compliance_matrix(str(bid["id"]))
    assert out["total_requirements"] == 2 and out["compliant"] == 1
    wb = openpyxl.load_workbook(io.BytesIO(out["document_bytes"]))
    cells = {
        str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value is not None
    }
    assert "M1" in cells and "R1" in cells and "certificate on file" in cells


async def test_pricing_table_workbook(db: Database):
    bid = await make_bid(db)
    await db.execute(
        "INSERT INTO pricing_models (rfp_id, labour_category, unit_price, quantity, total_price, "
        "benchmark_percentile, margin_pct) VALUES (%s,'Senior Developer',155,2000,310000,60,35)",
        (bid["id"],),
    )
    out = await generate_pricing_table(str(bid["id"]))
    assert out["line_items"] == 1 and out["total_value"] == 310000.0
    wb = openpyxl.load_workbook(io.BytesIO(out["document_bytes"]))
    assert any(c.value == "Senior Developer" for ws in wb for row in ws.iter_rows() for c in row)


async def test_assembly_tools_return_base64_and_error_dicts(db: Database):
    bid = await make_bid(db)
    await _section(db, bid["id"], "1", "Intro", "Hello", "final")
    out = await execute_assemble_proposal({"rfp_id": str(bid["id"])})
    assert Document(io.BytesIO(base64.b64decode(out["document_base64"])))
    assert "error" in await execute_assemble_proposal({"rfp_id": str(uuid.uuid4())})
    assert "error" in await execute_generate_compliance_matrix({})
    assert {t["name"] for t in ASSEMBLY_TOOLS} == set(ASSEMBLY_EXECUTORS)
