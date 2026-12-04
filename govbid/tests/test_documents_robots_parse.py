"""robots.txt matching (on the two real files), the document store, and parsing every file type.

The real robots.txt files of canadabuys.canada.ca and sscp2pspc.ssc-spc.gc.ca were recorded in
``fixtures/robots``. The real documents in ``fixtures/documents`` (PDF, DOCX, XLSX, ZIP) are public
attachments of notices in the recorded feed. Scanned pages and hostile archives are built in the test
because no real example of those is worth shipping.
"""

from __future__ import annotations

import io
import json
import struct
import zipfile
from pathlib import Path

import pymupdf
import pytest

from govbid.config import get_settings
from govbid.documents import language, ocr, parse, storage
from govbid.documents.robots import Robots, product_token

FIXTURES = Path(__file__).parent / "fixtures"
DOCS = FIXTURES / "documents"
MANIFEST = json.loads((DOCS / "MANIFEST.json").read_text(encoding="utf-8"))
AGENT = product_token("GovBid-ingest/1.0 (public open-data client)")


def real(name_part: str) -> bytes:
    entry = next(d for d in MANIFEST["documents"] if name_part in d["url"])
    return (DOCS / entry["file"]).read_bytes()


# ================================================================================ robots.txt


def test_the_product_token_is_the_name_robots_groups_match():
    assert AGENT == "govbid-ingest"
    assert product_token("") == ""


def test_both_real_hosts_disallow_a_generic_client_everything():
    for host in ("canadabuys", "sscp2pspc"):
        rules = Robots.parse((FIXTURES / "robots" / f"{host}.txt").read_text(encoding="utf-8"))
        for path in ("/", "/documents/pub/att/2025/x.pdf", "/opendata/pub/open.csv"):
            decision = rules.decide(f"https://{host}.example{path}", AGENT)
            assert not decision.allowed and decision.agent_group == "*", (host, path)
            assert decision.rule == "Disallow: /"


def test_the_real_canadabuys_file_blocks_tender_notice_pages_even_for_named_crawlers():
    rules = Robots.parse((FIXTURES / "robots" / "canadabuys.txt").read_text(encoding="utf-8"))
    notice = "https://canadabuys.canada.ca/en/tender-opportunities/tender-notice/cb-208-67681971"
    assert not rules.decide(notice, "googlebot").allowed
    assert rules.decide("https://canadabuys.canada.ca/core/misc/x.css", "googlebot").allowed
    assert rules.crawl_delay("googlebot") == 5.0


def test_longest_rule_wins_and_allow_beats_disallow_on_a_tie():
    r = Robots.parse(
        "User-agent: *\nDisallow: /a/\nAllow: /a/public/\nDisallow: /a/public/secret\n"
    )
    assert not r.decide("https://h/a/x", "bot").allowed
    assert r.decide("https://h/a/public/x", "bot").allowed
    assert not r.decide("https://h/a/public/secret/z", "bot").allowed
    tie = Robots.parse("User-agent: *\nDisallow: /p\nAllow: /p\n")
    assert tie.decide("https://h/p", "bot").allowed


def test_wildcards_anchors_and_empty_disallow():
    r = Robots.parse("User-agent: *\nDisallow: /*.pdf$\nDisallow: /tmp*/x\n")
    assert not r.decide("https://h/files/a.pdf", "bot").allowed
    assert r.decide("https://h/files/a.pdf.txt", "bot").allowed  # `$` anchors the end
    assert not r.decide("https://h/tmp123/x", "bot").allowed
    assert Robots.parse("User-agent: *\nDisallow:\n").decide("https://h/anything", "bot").allowed


def test_a_group_naming_this_client_beats_the_wildcard_group():
    r = Robots.parse("User-agent: govbid-ingest\nAllow: /\n\nUser-agent: *\nDisallow: /\n")
    assert r.decide("https://h/x", AGENT).allowed
    assert not r.decide("https://h/x", "otherbot").allowed
    assert Robots.parse("").decide("https://h/x", AGENT).allowed  # no file, no restriction


def test_comments_blank_lines_and_junk_do_not_confuse_the_parser():
    r = Robots.parse(
        "# hi\n\nUser-agent: *   # everyone\nDisallow: /x  # no\nnonsense line\nCrawl-delay: abc\n"
    )
    assert not r.decide("https://h/x/y", "bot").allowed
    assert r.crawl_delay("bot") is None


# ================================================================================ the store


def test_the_store_is_content_addressed_atomic_and_checks_what_it_returns():
    key = storage.put(b"hello tender")
    assert key == storage.sha256_of(b"hello tender") and storage.exists(key)
    assert storage.put(b"hello tender") == key  # the same bytes are kept once
    assert storage.get(key) == b"hello tender"
    path = storage._path_for(key)
    path.write_bytes(b"tampered")
    with pytest.raises(storage.StorageError, match="damaged"):
        storage.get(key)


def test_a_key_is_never_a_path():
    for bad in ("../../etc/passwd", "a" * 63, "A" * 64, "x" * 64, ""):
        with pytest.raises(storage.StorageError):
            storage.get(bad)
    assert not any(p.name.startswith(".part-") for p in storage._root().rglob("*"))


# ================================================================================ real documents


def test_a_real_docx_is_read_with_its_tables():
    r = parse.parse(real("to_be_completed_by_suppliers.docx"), "x.docx")
    assert r.detected_type == "docx" and len(r.text) > 5000
    assert language.detect(r.text) == "en"


def test_real_pdfs_are_read_page_by_page():
    short = parse.parse(real("npp-w0114-26-0047-en_0.pdf"), "n.pdf")
    assert short.page_count == 1 and short.method == "pdf_text" and short.ocr_pages == 0
    rfp = parse.parse(real("t2062-260013---rfp---english---final.pdf"), "rfp.pdf")
    assert rfp.page_count == 43 and "\f" in rfp.text and len(rfp.text) > 100_000
    assert rfp.text.count("\f") == 42  # one break between pages: page numbers are recoverable
    bilingual = parse.parse(real("itq-stage-1---5p468-26-0331.pdf"), "i.pdf")
    assert language.detect(bilingual.text) in ("bilingual", "en")


def test_a_real_xlsx_is_read_sheet_by_sheet():
    r = parse.parse(real("annex-b---pricing-table"), "p.xlsx")
    assert r.detected_type == "xlsx" and r.text.startswith("## Sheet:")
    assert language.detect(r.text) == "bilingual"


def test_a_real_zip_lists_its_members_without_touching_disk():
    r = parse.parse(real("annex_a_-_freight_forwarding"), "a.zip")
    assert r.detected_type == "zip" and [m.name for m in r.members] == [
        "annex_a_-_freight_forwarding_simple_services_application.docx"
    ]
    assert parse.parse(r.members[0].data, r.members[0].name).detected_type == "docx"


# ================================================================================ hostile and odd files


def test_the_bytes_decide_the_type_not_the_name():
    pdf = real("npp-w0114-26-0047-en_0.pdf")
    assert parse.detect_type(pdf, "disguised.docx") == "pdf"
    assert parse.detect_type(b"hello world, plain text " * 5, "x.pdf") == "txt"
    assert parse.detect_type(bytes(range(256)) * 4, "x.pdf") == "unknown"


def test_a_zip_that_merely_contains_a_pdf_is_a_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.pdf", real("npp-w0114-26-0047-en_0.pdf"))
    assert parse.detect_type(buf.getvalue(), "x.pdf") == "zip"


def test_member_names_are_labels_never_paths():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../../evil.txt", "owned")
        z.writestr("C:\\Windows\\win.ini", "x")
        z.writestr("dir/", "")
        z.writestr("ok.txt", "fine")
    members = {m.name for m in parse.parse(buf.getvalue(), "z.zip").members}
    assert "evil.txt" in members or "evil" in " ".join(members)
    assert all(".." not in m and not m.startswith("/") for m in members)


def test_a_zip_with_too_many_files_or_too_much_unpacked_is_refused(monkeypatch: pytest.MonkeyPatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i in range(6):
            z.writestr(f"f{i}.txt", "x" * 300)
    monkeypatch.setenv("DOCUMENT_MAX_ARCHIVE_MEMBERS", "5")
    get_settings.cache_clear()
    with pytest.raises(parse.ParseError, match="over the 5-file limit"):
        parse.parse(buf.getvalue(), "z.zip")
    monkeypatch.setenv("DOCUMENT_MAX_ARCHIVE_MEMBERS", "200")
    monkeypatch.setenv("DOCUMENT_MAX_UNPACKED_BYTES", "1024")
    get_settings.cache_clear()
    with pytest.raises(parse.ParseError, match="expands to"):
        parse.parse(buf.getvalue(), "z.zip")


def test_a_zip_header_that_lies_about_size_is_read_through_a_cap(monkeypatch: pytest.MonkeyPatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.txt", "y" * 5000)
    data = bytearray(buf.getvalue())
    # shrink the declared uncompressed size in the central directory (offset 24 of the entry)
    central = data.rfind(b"PK\x01\x02")
    struct.pack_into("<I", data, central + 24, 10)
    monkeypatch.setenv("DOCUMENT_MAX_BYTES", "2048")
    get_settings.cache_clear()
    result = parse.parse(bytes(data), "z.zip")
    assert result.members == [] and result.skipped_members[0][0] == "big.txt"


def test_a_damaged_encrypted_or_legacy_file_fails_with_a_reason_a_person_can_act_on():
    with pytest.raises(parse.ParseError, match="damaged"):
        parse.parse(b"PK\x03\x04 not really a zip", "x.zip")
    with pytest.raises(parse.ParseError, match="damaged or unreadable"):
        parse.parse(b"%PDF-1.7\nnot a pdf at all\n" * 3, "x.pdf")
    legacy = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600
    with pytest.raises(parse.ParseError, match=r"\.doc") as exc:
        parse.parse(legacy, "old.doc")
    assert exc.value.kind == "unsupported"
    with pytest.raises(parse.ParseError, match="password"):
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "secret " * 20)
        parse.parse(
            doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y"), "e.pdf"
        )


def test_a_file_over_the_size_limit_is_refused_not_truncated(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOCUMENT_MAX_BYTES", "1024")
    get_settings.cache_clear()
    with pytest.raises(parse.ParseError, match="over the"):
        parse.parse(b"a" * 2000, "big.txt")


# ================================================================================ scanned pages (OCR)


def scanned_pdf(text_lines: list[str]) -> bytes:
    """A PDF whose only content is a picture of text: no text layer at all."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1200, 100 + 90 * len(text_lines)), "white")
    draw = ImageDraw.Draw(image)
    font = None
    for name in ("arial.ttf", "DejaVuSans.ttf"):  # whichever this system has (Windows, Linux)
        try:
            font = ImageFont.truetype(name, 44)
            break
        except OSError:
            continue
    if font is None:  # none installed (a bare CI runner): the scalable font Pillow ships with
        font = ImageFont.load_default(size=44)
    for i, line in enumerate(text_lines):
        draw.text((30, 40 + 90 * i), line, fill="black", font=font)
    png = io.BytesIO()
    image.save(png, "PNG")
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=50 + 45 * len(text_lines))
    page.insert_image(page.rect, stream=png.getvalue())
    return doc.tobytes()


class FakeOcr:
    def __init__(self, text: str) -> None:
        self.text, self.calls = text, 0

    def recognize(self, png: bytes) -> str:
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        self.calls += 1
        return self.text


def test_a_scanned_pdf_is_read_by_ocr_and_marked_as_ocr():
    engine = FakeOcr("Bids must be submitted via epost Connect")
    with ocr.use_engine(engine):
        r = parse.parse(scanned_pdf(["a scanned page"]), "scan.pdf")
    assert r.method == "pdf_ocr" and r.ocr_pages == 1 and "epost Connect" in r.text
    assert engine.calls == 1


def test_a_scanned_pdf_with_no_ocr_engine_fails_and_keeps_nothing_it_did_not_read():
    with (
        ocr.use_engine(None),
        pytest.raises(parse.ParseError, match="scans with no text layer") as exc,
    ):
        parse.parse(scanned_pdf(["a scanned page"]), "scan.pdf")
    assert "no OCR engine" in exc.value.reason


def test_ocr_that_raises_fails_the_document_it_does_not_invent_text():
    class Broken:
        def recognize(self, png: bytes) -> str:
            raise RuntimeError("model crashed")

    with ocr.use_engine(Broken()), pytest.raises(parse.ParseError, match="scans"):
        parse.parse(scanned_pdf(["a scanned page"]), "scan.pdf")


def test_the_real_ocr_engine_reads_an_english_scan_if_it_is_installed():
    engine = ocr.get_engine()
    if engine is None:
        pytest.skip("no OCR engine installed here")
    text = parse.parse(
        scanned_pdf(["Bids must be submitted", "by email to bids@example.gc.ca"]), "s.pdf"
    ).text
    assert "submitted" in text.lower() and "bids@example.gc.ca" in text.lower().replace(" ", "")


def test_ocr_can_be_switched_off(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOCUMENT_OCR_ENABLED", "false")
    get_settings.cache_clear()
    assert ocr.get_engine() is None


# ================================================================================ language


def test_language_detection_tells_english_french_and_both():
    en = (
        "The bidder shall submit the proposal to the contracting authority and the contract will be awarded."
        * 2
    )
    fr = (
        "Le soumissionnaire doit présenter la proposition à l'autorité contractante et le contrat sera attribué."
        * 2
    )
    assert language.detect(en) == "en" and language.detect(fr) == "fr"
    assert language.detect(en + " " + fr) == "bilingual"
    assert language.detect("too short") == "unknown"
    assert language.detect("12345 67890 " * 40) == "unknown"
    assert (
        language.combine(["en", "fr"]) == "bilingual"
        and language.combine(["unknown", "fr"]) == "fr"
    )
    assert language.combine(["unknown"]) == "unknown"
    assert language.detect(fr.encode("ascii", "ignore").decode()) == "fr"  # ocr-style lost accents


def test_the_ingestion_agent_will_not_put_a_real_tender_pdf_in_a_prompt(llm_env: None):
    import base64

    from govbid.agents.ingestion import IngestionAgent

    agent = IngestionAgent()
    big = base64.b64encode(real("t2062-260013---rfp---english---final.pdf")).decode()
    assert len(big) > 1_000_000
    with pytest.raises(ValueError, match="too large to put in a prompt"):
        agent._build_input("r", {"pdf_base64": big})
    # a small snippet for the PDF tools is still allowed; the whole document goes through the reader
    assert "pdf_base64: QUJD" in agent._build_input("r", {"pdf_base64": "QUJD"})


def test_a_file_whose_name_cleans_to_nothing_is_recorded_not_dropped():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("..", "no usable name")
        z.writestr("ok.txt", "fine")
    result = parse.parse(buf.getvalue(), "z.zip")
    assert [m.name for m in result.members] == ["ok.txt"]
    assert result.skipped_members == [("member-0", "the file has no usable name")]
