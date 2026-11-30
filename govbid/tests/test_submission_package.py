"""Phase 7, assembly (W13): what goes in a bid, what keeps it out, and that the checks are real.

The package is built by the real builder from a real bid (final section, price from a verified rate,
verified legal name). The pure checks are tested on bytes.
"""

from __future__ import annotations

import io
import zipfile

import pymupdf
import pytest

from govbid.db import Database
from govbid.documents import storage
from govbid.submission import checks, package
from govbid.submission.checks import Limits, OutFile

from .conftest import force_stage, make_biddable_bid
from .submission_helpers import make_ready_bid

# ============================================================================== the pure checks


def pdf(pages: int = 1) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"page {i + 1}")
    return doc.tobytes()


def docx_bytes(macro: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
        if macro:
            z.writestr("word/vbaProject.bin", b"x")
    return buf.getvalue()


LIMITS = Limits(max_file_bytes=1024 * 1024, max_message_bytes=2 * 1024 * 1024)


def codes(files, limits=LIMITS, body=""):
    return {p["code"] for p in checks.check_files(files, limits, body=body)}


def test_a_clean_package_has_no_problems():
    files = [
        OutFile("a_proposal.pdf", "proposal", pdf(2)),
        OutFile("a_price.pdf", "pricing", pdf()),
    ]
    assert checks.check_files(files, LIMITS) == []
    assert files[0].pages == 2  # the real page count is read, not estimated


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("My Proposal (final).PDF", "My_Proposal_final.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\x\\bid.pdf", "bid.pdf"),
        ("résumé été.pdf", "resume_ete.pdf"),
        (".hidden.pdf", "hidden.pdf"),
        ("a" * 300 + ".pdf", "a" * 91 + ".pdf"),
        ("noextension", "noextension"),
        ("bid.p\u0000df", "bid.pdf"),
    ],
)
def test_file_names_are_made_safe_never_trusted(raw: str, expected: str):
    assert checks.safe_filename(raw) == expected


def test_names_the_checks_refuse():
    for bad in ("has space.pdf", "semi;colon.pdf", "über.pdf", "-lead.pdf", "x.pdf.exe"):
        assert "bad_file_name" in codes(
            [OutFile(bad, "supporting", pdf())]
        ) or "file_type_not_allowed" in codes([OutFile(bad, "supporting", pdf())]), bad
    dup = [OutFile("A.pdf", "proposal", pdf()), OutFile("a.pdf", "pricing", pdf())]
    assert "duplicate_file_name" in codes(dup)


def test_a_file_must_be_what_its_extension_says():
    assert "file_is_not_its_type" in codes([OutFile("x.pdf", "supporting", b"MZ\x90 not a pdf")])
    assert "file_is_not_its_type" in codes([OutFile("x.docx", "supporting", pdf())])
    assert "file_type_not_allowed" in codes([OutFile("x.exe", "supporting", b"MZ")])
    assert "file_type_not_allowed" in codes([OutFile("x.zip", "supporting", b"PK\x03\x04")])


def test_macros_encrypted_and_broken_pdfs_are_refused():
    assert "macros_not_allowed" in codes([OutFile("x.docx", "form", docx_bytes(macro=True))])
    assert codes([OutFile("x.docx", "form", docx_bytes())]) == set()
    doc = pymupdf.open()
    doc.new_page()
    enc = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    assert "pdf_unusable" in codes([OutFile("x.pdf", "supporting", enc)])
    assert "pdf_unusable" in codes([OutFile("x.pdf", "supporting", b"%PDF-1.7\nnot really")])


def test_size_limits_apply_to_each_file_and_to_the_encoded_message():
    big = pdf() + b"0" * (1100 * 1024)
    assert "file_too_large" in codes([OutFile("big.pdf", "supporting", big)])
    # three 900 KB files are each fine and together over the 2 MB message limit once encoded (x 4/3)
    third = pdf() + b"0" * (900 * 1024)
    files = [OutFile(f"f{i}.pdf", "supporting", third) for i in range(3)]
    assert "file_too_large" not in codes(files) and "message_too_large" in codes(files)


def test_the_proposal_page_limit_uses_the_real_page_count():
    limits = Limits(10**7, 10**7, page_limit=3)
    assert "over_page_limit" not in codes([OutFile("p.pdf", "proposal", pdf(3))], limits)
    assert "over_page_limit" in codes([OutFile("p.pdf", "proposal", pdf(4))], limits)
    # the limit is the proposal's: another file may run longer
    assert "over_page_limit" not in codes([OutFile("a.pdf", "supporting", pdf(9))], limits)


def test_a_format_the_tender_asks_for_and_the_package_lacks_blocks_it():
    limits = Limits(10**7, 10**7, required_formats=frozenset({".xlsx"}))
    assert "format_not_produced" in codes([OutFile("p.pdf", "proposal", pdf())], limits)
    ok = codes([OutFile("p.pdf", "proposal", pdf()), OutFile("p.xlsx", "form", _xlsx())], limits)
    assert "format_not_produced" not in ok


def _xlsx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook/>")
    return buf.getvalue()


def test_an_empty_package_is_refused():
    assert "no_files" in codes([])


@pytest.mark.parametrize(
    "text,expected_bytes,formats",
    [
        ("Total email size must not exceed 5 MB per submission.", 5 * 1024**2, set()),
        (
            "Bids must be submitted by email. The maximum size of any email is 15MB.",
            15 * 1024**2,
            set(),
        ),
        ("Attachments are limited to 500 KB each.", 500 * 1024, set()),
        ("Proposals must be submitted in PDF format only.", None, {".pdf"}),
        ("The bid must be provided in Excel format.", None, {".xlsx"}),
        (
            "The site visit may not exceed 5 MB of parking.",
            None,
            set(),
        ),  # not about a file or an email
        ("Nothing about size here.", None, set()),
    ],
)
def test_limits_a_tender_states_are_read_with_their_quotation(text, expected_bytes, formats):
    got, fmts, stated = checks.parse_limits(text)
    assert got == expected_bytes and set(fmts) == formats
    if expected_bytes:
        assert stated["max_bytes"]["quote"] in " ".join(text.split())


def test_the_smallest_stated_limit_wins():
    got, _, _ = checks.parse_limits(
        "Email size must not exceed 20 MB. Each attachment must not exceed 4 MB."
    )
    assert got == 4 * 1024**2


# ============================================================================== the builder


async def test_a_ready_bid_is_assembled_into_a_package_a_person_can_read(db: Database):
    bid = await make_ready_bid(db)
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "ready" and pkg["issues"] == []
    names = [f["name"] for f in pkg["manifest"]["files"]]
    assert len(names) == 2 and all(n.endswith(".pdf") for n in names)
    assert {f["role"] for f in pkg["manifest"]["files"]} == {"proposal", "pricing"}
    for f in pkg["manifest"]["files"]:  # every file is stored under the hash the manifest records
        data = storage.get(f["sha256"])
        assert len(data) == f["bytes"] and data.startswith(b"%PDF-")
    proposal = package.file_bytes(pkg, next(n for n in names if "proposal" in n))
    text = pymupdf.open(stream=proposal, filetype="pdf")[0].get_text()
    assert "Test Contracting Corp." in text and "We will provide the services described." in text
    price = package.file_bytes(pkg, next(n for n in names if "price" in n))
    assert "2,000.00" in pymupdf.open(stream=price, filetype="pdf")[0].get_text()  # 2 days x 1000
    assert pkg["manifest"]["email"]["subject"].startswith("Bid - ")
    assert pkg["total_bytes"] == sum(f["bytes"] for f in pkg["manifest"]["files"])


async def test_the_same_inputs_make_one_version_and_a_change_makes_a_new_one(db: Database):
    bid = await make_ready_bid(db)
    first = await package.build(db, bid["id"])
    again = await package.build(db, bid["id"])
    assert again["id"] == first["id"]
    assert await db.fetch_val("SELECT count(*) FROM submission_packages") == 1
    await db.execute(
        "UPDATE proposal_sections SET content = 'We will provide the described services.', "
        "version = version + 1 WHERE rfp_id = %s",
        (bid["id"],),
    )
    changed = await package.build(db, bid["id"])
    assert changed["id"] != first["id"] and changed["sha256"] != first["sha256"]
    assert await db.fetch_val("SELECT count(*) FROM submission_packages") == 2


async def test_only_final_sections_go_in_and_an_unfinished_one_blocks_the_package(db: Database):
    bid = await make_ready_bid(db)
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status) "
        "VALUES (%s, '2', 'Team', 'Draft prose.', 'review')",
        (bid["id"],),
    )
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked" and pkg["manifest"]["files"] == []
    assert any(
        "section 2" in i["detail"] and i["code"] == "section_not_final" for i in pkg["issues"]
    )


async def test_a_section_with_an_open_issue_blocks_the_package(db: Database):
    bid = await make_ready_bid(db)
    await db.execute(
        "INSERT INTO proposal_sections (rfp_id, section_number, title, content, status, issues, blocking) "
        "VALUES (%s, '2', 'Team', 'x', 'draft', %s::jsonb, true)",
        (bid["id"], '[{"code": "needs_input", "detail": "supply the lead\'s clearance"}]'),
    )
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked"
    assert {"needs_input", "section_not_final"} <= {i["code"] for i in pkg["issues"]}


async def test_no_verified_legal_name_means_no_package_never_a_placeholder(db: Database):
    bid = await make_ready_bid(db, legal_name=None)
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked"
    assert [i["code"] for i in pkg["issues"] if i["code"] == "company_name_missing"]
    assert "Company Name" not in str(pkg["manifest"])


async def test_an_unverified_or_expired_legal_name_does_not_count(db: Database):
    from govbid.kb import service as kb

    bid = await make_ready_bid(db, legal_name="Old Name Ltd.")
    fact = await db.fetch_one("SELECT id FROM kb_facts WHERE key = 'legal_name'")
    await kb.unverify("fact", fact["id"], actor="t", reason="checking", db=db)
    pkg = await package.build(db, bid["id"])
    assert "company_name_missing" in {i["code"] for i in pkg["issues"]}


async def test_the_old_seeded_company_profile_is_never_used(db: Database):
    """The legacy company_profile table holds seed data nobody verified (STATUS_REPORT 3.1)."""
    bid = await make_ready_bid(db, legal_name=None)
    await db.execute(
        "INSERT INTO company_profile (company_name, legal_name) VALUES ('Myra AI Inc.', 'Myra AI Inc.') "
        "ON CONFLICT DO NOTHING"
    )
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked" and "Myra" not in str(pkg["manifest"])


async def test_an_expired_price_rate_blocks_the_package(db: Database):
    bid = await make_ready_bid(db)
    await db.execute("UPDATE rate_card SET expires_at = current_date - 1")
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked"
    assert "rate_no_longer_usable" in {i["code"] for i in pkg["issues"]}


async def test_a_mandatory_form_needs_a_persons_file_or_a_persons_reason(db: Database):
    bid = await make_ready_bid(db)
    req = await db.fetch_one(
        "INSERT INTO requirements (rfp_id, title, description, requirement_type, category) "
        "VALUES (%s, 'Form 1', 'Integrity Declaration form', 'mandatory', 'form') RETURNING id",
        (bid["id"],),
    )
    blocked = await package.build(db, bid["id"])
    assert blocked["status"] == "blocked"
    assert [i for i in blocked["issues"] if i["code"] == "form_missing"]
    assert blocked["manifest"]["forms"][0]["satisfied"] is False

    # a person supplies the completed, signed form
    key = storage.put(pdf())
    await db.execute(
        "INSERT INTO bid_attachments (rfp_id, requirement_id, kind, name, filename, media_type, sha256, "
        "storage_key, bytes, uploaded_by) VALUES (%s, %s, 'form', 'Integrity Declaration', "
        "'integrity_declaration.pdf', 'application/pdf', %s, %s, %s, 'ray@example.test')",
        (bid["id"], req["id"], key, key, len(pdf())),
    )
    ready = await package.build(db, bid["id"])
    assert ready["status"] == "ready"
    forms = [f for f in ready["manifest"]["files"] if f["role"] == "form"]
    assert [f["name"] for f in forms] == ["integrity_declaration.pdf"] and forms[0][
        "origin"
    ] == "person"
    assert ready["manifest"]["forms"][0]["satisfied"] is True


async def test_a_person_can_say_a_form_does_not_apply_and_it_is_on_the_record(db: Database):
    bid = await make_ready_bid(db)
    req = await db.fetch_one(
        "INSERT INTO requirements (rfp_id, title, description, requirement_type, category) "
        "VALUES (%s, 'Form 2', 'Joint venture form', 'mandatory', 'form') RETURNING id",
        (bid["id"],),
    )
    await db.execute(
        "INSERT INTO bid_attachments (rfp_id, requirement_id, kind, name, note, uploaded_by) "
        "VALUES (%s, %s, 'not_applicable', 'Not applicable', 'we are not bidding as a joint venture', 'ray')",
        (bid["id"], req["id"]),
    )
    assert (await package.build(db, bid["id"]))["status"] == "ready"


async def test_a_deactivated_attachment_no_longer_counts(db: Database):
    bid = await make_ready_bid(db)
    req = await db.fetch_one(
        "INSERT INTO requirements (rfp_id, title, description, requirement_type, category) "
        "VALUES (%s, 'F', 'Form', 'mandatory', 'form') RETURNING id",
        (bid["id"],),
    )
    key = storage.put(pdf())
    row = await db.fetch_one(
        "INSERT INTO bid_attachments (rfp_id, requirement_id, kind, name, filename, media_type, sha256, "
        "storage_key, bytes, uploaded_by) VALUES (%s, %s, 'form', 'F', 'f.pdf', 'application/pdf', %s, %s, 10, 'r') "
        "RETURNING id",
        (bid["id"], req["id"], key, key),
    )
    assert (await package.build(db, bid["id"]))["status"] == "ready"
    await db.execute("UPDATE bid_attachments SET active = false WHERE id = %s", (row["id"],))
    assert (await package.build(db, bid["id"]))["status"] == "blocked"


async def test_a_tender_stated_size_limit_is_enforced_and_shown(db: Database):
    bid = await make_ready_bid(db)
    await db.execute(
        "UPDATE rfps SET description = %s WHERE id = %s",
        ("Bids are sent by email. Total email size must not exceed 1 KB.", bid["id"]),
    )
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked"
    assert {"message_too_large"} <= {i["code"] for i in pkg["issues"]}
    assert pkg["manifest"]["limits"]["stated_by_tender"]["max_bytes"]["value"] == 1024


async def test_a_blocked_package_is_recorded_once_and_cannot_be_a_ready_one(db: Database):
    bid = await make_ready_bid(db, legal_name=None)
    a = await package.build(db, bid["id"])
    b = await package.build(db, bid["id"])
    assert a["id"] == b["id"] and a["status"] == "blocked"
    with pytest.raises(Exception, match="ready_is_clean|ready_has_files"):
        await db.execute(
            "INSERT INTO submission_packages (rfp_id, source_digest, sha256, status, manifest, issues, created_by) "
            "VALUES (%s, 'x', 'y', 'ready', '{\"files\": []}'::jsonb, '[]'::jsonb, 't')",
            (bid["id"],),
        )


async def test_packages_are_append_only(db: Database):
    bid = await make_ready_bid(db)
    pkg = await package.build(db, bid["id"])
    with pytest.raises(Exception, match="append-only"):
        await db.execute(
            "UPDATE submission_packages SET status = 'blocked' WHERE id = %s", (pkg["id"],)
        )


async def test_a_bid_that_is_not_ready_is_still_assembled_from_what_exists(db: Database):
    """Assembly is a pure function of the bid's content; the stage gates WHEN it runs, not what it makes."""
    bid = await make_biddable_bid(db)
    await force_stage(db, bid["id"], "ready")
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "blocked" and "no_draft" in {i["code"] for i in pkg["issues"]}
