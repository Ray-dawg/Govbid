"""Tender documents to plain text: PDF, DOCX, XLSX, ZIP, HTML, text, scanned pages by OCR.

Rules this module holds to:

  * **The bytes decide the type, not the name.** A ``.pdf`` that is really a zip is a zip.
  * **Nothing is executed, rendered for display, or followed.** Macros, links, embedded files and
    scripts are ignored; the output is text only.
  * **Fail closed.** A password-protected file, a corrupt one, a legacy binary Office file, a scanned
    page with no OCR engine, a zip bomb: each raises :class:`ParseError` with a reason a human can
    read. A document is never "parsed" with part of it silently missing. Where part of the text was
    read before the failure it is returned on the error (``partial``) for a human, and is never
    treated as the whole document.
  * **Archives are listed, not extracted to disk.** Members are read through a size-capped stream
    and returned as bytes; their names are metadata and never become paths.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from govbid.config import Settings, get_settings
from govbid.documents import ocr as ocr_module

PAGE_BREAK = "\f"

# Types we can read, and types we recognise but cannot.
READABLE = {"pdf", "docx", "xlsx", "html", "txt", "image"}
UNREADABLE = {
    "doc": "an old binary Word (.doc) file; open it and save as .docx or PDF",
    "xls": "an old binary Excel (.xls) file; open it and save as .xlsx or PDF",
    "ppt": "an old binary PowerPoint (.ppt) file; save it as PDF",
    "pptx": "a PowerPoint file; save it as PDF",
    "rtf": "an RTF file; save it as .docx or PDF",
    "unknown": "a file type the system does not read",
}


class ParseError(Exception):
    """The document could not be read completely. ``partial`` holds whatever text was read."""

    def __init__(self, reason: str, *, partial: Parsed | None = None, kind: str = "failed") -> None:
        super().__init__(reason)
        self.reason = reason
        self.partial = partial
        self.kind = kind  # "failed" or "unsupported"


@dataclass
class Member:
    name: str
    data: bytes


@dataclass
class Parsed:
    detected_type: str
    text: str = ""
    page_count: int | None = None
    method: str = ""
    ocr_pages: int = 0
    members: list[Member] = field(default_factory=list)  # archives only
    skipped_members: list[tuple[str, str]] = field(default_factory=list)  # (name, why)
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------------------ type detection


def detect_type(data: bytes, name: str = "") -> str:
    """Decide what the bytes are. Returns one of READABLE, UNREADABLE keys, or ``zip``."""
    head = data[:2048]
    lower = name.lower()
    zip_magic = head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06")
    if b"%PDF-" in head[:1024] and not zip_magic:  # a zip that merely contains a PDF is a zip
        return "pdf"
    if zip_magic:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = set(zf.namelist())
        except zipfile.BadZipFile:
            return "zip"  # it says it is a zip and is not a good one: the zip reader will say so
        if "[Content_Types].xml" in names:
            if any(n.startswith("word/") for n in names):
                return "docx"
            if any(n.startswith("xl/") for n in names):
                return "xlsx"
            if any(n.startswith("ppt/") for n in names):
                return "pptx"
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):  # OLE2: legacy Office
        for ext, kind in ((".doc", "doc"), (".xls", "xls"), (".ppt", "ppt")):
            if lower.endswith(ext):
                return kind
        return "doc" if b"WordDocument" in data[:200_000] else "unknown"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    if head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"GIF8")):
        return "image"
    stripped = head.lstrip().lower()
    if stripped.startswith((b"<!doctype html", b"<html")) or b"<body" in head.lower():
        return "html"
    if _looks_like_text(data[:65536]):
        return "txt"
    return "unknown"


def _looks_like_text(sample: bytes) -> bool:
    if not sample:
        return False
    if b"\x00" in sample:
        return False
    bad = sum(1 for b in sample if b < 9 or (13 < b < 32 and b != 27))
    return bad / len(sample) < 0.02


# ------------------------------------------------------------------------------ text hygiene

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_BLANKS = re.compile(r"\n{3,}")
_SPACES = re.compile(r"[ \t ]+")


def clean(text: str) -> str:
    """NFC, no control characters, collapsed runs of blanks. Page breaks survive."""
    text = unicodedata.normalize("NFC", text)
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = "\n".join(_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return _BLANKS.sub("\n\n", text).strip()


# ------------------------------------------------------------------------------ entry point


def parse(data: bytes, name: str = "", *, settings: Settings | None = None) -> Parsed:
    """Read one document. Raises :class:`ParseError`; never returns a half-read document."""
    settings = settings or get_settings()
    if len(data) > settings.DOCUMENT_MAX_BYTES:
        raise ParseError(
            f"the file is {len(data)} bytes, over the {settings.DOCUMENT_MAX_BYTES} limit"
        )
    kind = detect_type(data, name)
    if kind in UNREADABLE:
        raise ParseError(f"{UNREADABLE[kind]}", kind="unsupported")
    if kind == "pdf":
        return _parse_pdf(data, settings)
    if kind == "docx":
        return _parse_docx(data, settings)
    if kind == "xlsx":
        return _parse_xlsx(data, settings)
    if kind == "zip":
        return _parse_zip(data, settings)
    if kind == "html":
        return _parse_html(data)
    if kind == "image":
        return _parse_image(data, settings)
    return _parse_text(data)


# ------------------------------------------------------------------------------ PDF


def _png_of(page: object) -> bytes:
    pixmap = page.get_pixmap(dpi=200)  # type: ignore[attr-defined]
    return pixmap.tobytes("png")


def _image_cover(page: object) -> float:
    """Share of the page area covered by images (a scanned page is almost all image)."""
    try:
        rect = page.rect  # type: ignore[attr-defined]
        area = max(rect.width * rect.height, 1.0)
        covered = 0.0
        for info in page.get_image_info():  # type: ignore[attr-defined]
            x0, y0, x1, y1 = info["bbox"]
            covered += max(0.0, min(x1, rect.x1) - max(x0, rect.x0)) * max(
                0.0, min(y1, rect.y1) - max(y0, rect.y0)
            )
        return min(covered / area, 1.0)
    except Exception:  # an odd page must not hide the others; it counts as "not an image page"
        return 0.0


def _parse_pdf(data: bytes, settings: Settings) -> Parsed:
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ParseError(f"the PDF is damaged or unreadable ({type(exc).__name__})") from exc
    try:
        if doc.needs_pass or doc.is_encrypted:
            raise ParseError("the PDF is password-protected")
        pages_total = doc.page_count
        if pages_total == 0:
            raise ParseError("the PDF has no pages")
        if pages_total > settings.DOCUMENT_MAX_PAGES:
            raise ParseError(
                f"the PDF has {pages_total} pages, over the {settings.DOCUMENT_MAX_PAGES}-page limit"
            )

        engine = ocr_module.get_engine()
        texts: list[str] = []
        ocr_pages = 0
        unreadable_pages: list[int] = []
        for index in range(pages_total):
            page = doc[index]
            try:
                text = page.get_text("text", sort=True) or ""
            except Exception as exc:
                raise ParseError(
                    f"page {index + 1} of the PDF could not be read ({type(exc).__name__})"
                ) from exc
            if len(text.strip()) < 20 and _image_cover(page) >= 0.5:
                # A scanned page: it has no text layer, so only OCR can read it.
                if engine is not None and ocr_pages < settings.DOCUMENT_OCR_MAX_PAGES:
                    try:
                        text = engine.recognize(_png_of(page))
                        ocr_pages += 1
                    except Exception:
                        unreadable_pages.append(index + 1)
                else:
                    unreadable_pages.append(index + 1)
            texts.append(text)

        body = PAGE_BREAK.join(clean(t) for t in texts)
        method = (
            "pdf_text"
            if not ocr_pages
            else ("pdf_ocr" if ocr_pages == pages_total else "pdf_mixed")
        )
        result = Parsed("pdf", body, pages_total, method, ocr_pages)
        if unreadable_pages:
            why = (
                "OCR is switched off or no OCR engine is installed"
                if engine is None
                else "the OCR page limit was reached or OCR failed"
            )
            shown = ", ".join(str(p) for p in unreadable_pages[:10])
            more = "" if len(unreadable_pages) <= 10 else f" and {len(unreadable_pages) - 10} more"
            raise ParseError(
                f"{len(unreadable_pages)} of {pages_total} pages are scans with no text layer "
                f"(page {shown}{more}) and {why}",
                partial=result,
            )
        if not body.replace(PAGE_BREAK, "").strip():
            raise ParseError("the PDF has no readable text", partial=result)
        return result
    finally:
        doc.close()


# ------------------------------------------------------------------------------ OOXML helpers


def _check_container(data: bytes, settings: Settings, what: str) -> None:
    """Refuse an Office file whose zip container expands absurdly (a zip bomb in disguise)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
    except zipfile.BadZipFile as exc:
        raise ParseError(f"the {what} file is damaged") from exc
    total = sum(i.file_size for i in infos)
    if total > settings.DOCUMENT_MAX_UNPACKED_BYTES:
        raise ParseError(f"the {what} file expands to {total} bytes, over the unpacked limit")
    if any(i.flag_bits & 0x1 for i in infos):
        raise ParseError(f"the {what} file is encrypted")


def _parse_docx(data: bytes, settings: Settings) -> Parsed:
    _check_container(data, settings, "Word")
    from docx import Document
    from docx.oxml.ns import qn

    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise ParseError(f"the Word file is damaged or unreadable ({type(exc).__name__})") from exc

    def paragraph_text(p: object) -> str:
        parts: list[str] = []
        for node in p.iter():  # type: ignore[attr-defined]
            if node.tag == qn("w:t") and node.text:
                parts.append(node.text)
            elif node.tag == qn("w:tab"):
                parts.append("\t")
            elif node.tag in (qn("w:br"), qn("w:cr")):
                parts.append("\n")
        return "".join(parts)

    def walk(container: object) -> list[str]:
        lines: list[str] = []
        for child in container.iterchildren():  # type: ignore[attr-defined]
            if child.tag == qn("w:p"):
                lines.append(paragraph_text(child))
            elif child.tag == qn("w:tbl"):
                for row in child.iterchildren(qn("w:tr")):
                    cells = []
                    for cell in row.iterchildren(qn("w:tc")):
                        cells.append(" ".join(x for x in walk(cell) if x.strip()))
                    lines.append(" | ".join(cells))
            elif child.tag in (qn("w:sdt"), qn("w:sdtContent")):
                lines.extend(walk(child))
        return lines

    lines = walk(doc.element.body)
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header):
            try:
                if not part.is_linked_to_previous:
                    lines.extend(walk(part._element))
            except Exception:  # noqa: S112 - a missing header part is not a reason to fail the document
                continue
    text = clean("\n".join(lines))
    if not text:
        raise ParseError("the Word file has no readable text")
    return Parsed("docx", text, None, "docx")


def _parse_xlsx(data: bytes, settings: Settings) -> Parsed:
    _check_container(data, settings, "Excel")
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError(f"the Excel file is damaged or unreadable ({type(exc).__name__})") from exc
    try:
        lines: list[str] = []
        cells = 0
        for ws in wb.worksheets:
            lines.append(f"## Sheet: {ws.title}")
            for row in ws.iter_rows(values_only=True):
                values = [("" if v is None else str(v)) for v in row]
                if any(v.strip() for v in values):
                    lines.append(" | ".join(v.strip() for v in values).rstrip(" |"))
                cells += len(values)
                if cells > 2_000_000:
                    raise ParseError("the Excel file has too many cells to read")
        text = clean("\n".join(lines))
        if not text.replace("## Sheet:", "").strip():
            raise ParseError("the Excel file has no readable values")
        return Parsed("xlsx", text, None, "xlsx")
    finally:
        wb.close()


# ------------------------------------------------------------------------------ ZIP


def _safe_member_name(raw: str) -> str | None:
    """A display name for an archive member, or ``None`` if it is a directory or unusable."""
    name = raw.replace("\\", "/")
    if name.endswith("/"):
        return None
    parts = [p for p in PurePosixPath(name).parts if p not in ("", ".", "/")]
    parts = [p for p in parts if p != ".."]  # a name is only a label, but do not show traversal
    return "/".join(parts)[:400] or None


def _parse_zip(data: bytes, settings: Settings) -> Parsed:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ParseError("the zip archive is damaged") from exc
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > settings.DOCUMENT_MAX_ARCHIVE_MEMBERS:
            raise ParseError(
                f"the archive has {len(infos)} files, over the "
                f"{settings.DOCUMENT_MAX_ARCHIVE_MEMBERS}-file limit"
            )
        declared = sum(i.file_size for i in infos)
        if declared > settings.DOCUMENT_MAX_UNPACKED_BYTES:
            raise ParseError(
                f"the archive expands to {declared} bytes, over the "
                f"{settings.DOCUMENT_MAX_UNPACKED_BYTES}-byte limit"
            )
        result = Parsed("zip", "", None, "zip")
        seen: set[str] = set()
        budget = settings.DOCUMENT_MAX_UNPACKED_BYTES
        for index, info in enumerate(infos):
            name = _safe_member_name(info.filename)
            if name is None:
                # A file with nothing usable for a name is still a file: record it as not read, so
                # the archive is incomplete instead of quietly shorter.
                result.skipped_members.append((f"member-{index}", "the file has no usable name"))
                continue
            if name in seen:
                result.skipped_members.append((name, "a second file with the same name"))
                continue
            seen.add(name)
            if info.flag_bits & 0x1:
                result.skipped_members.append((name, "encrypted"))
                continue
            # The header's size is a claim; read through a cap so a lying header cannot expand.
            limit = min(settings.DOCUMENT_MAX_BYTES, budget)
            try:
                with zf.open(info) as handle:
                    chunk = handle.read(limit + 1)
            except Exception as exc:  # bad CRC, a header that lies, a compression we do not support
                result.skipped_members.append(
                    (name, f"damaged or unreadable ({type(exc).__name__})")
                )
                continue
            if len(chunk) > limit:
                result.skipped_members.append((name, "larger than the size limit"))
                continue
            budget -= len(chunk)
            result.members.append(Member(name, chunk))
        if not result.members and not result.skipped_members:
            raise ParseError("the zip archive is empty")
        return result


# ------------------------------------------------------------------------------ HTML / text / image


def _parse_html(data: bytes) -> Parsed:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(_decode(data), "lxml")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    text = clean(soup.get_text("\n"))
    if not text:
        raise ParseError("the page has no readable text")
    return Parsed("html", text, None, "html")


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _parse_text(data: bytes) -> Parsed:
    text = clean(_decode(data))
    if not text:
        raise ParseError("the file is empty")
    return Parsed("txt", text, None, "text")


def _parse_image(data: bytes, settings: Settings) -> Parsed:
    engine = ocr_module.get_engine()
    if engine is None:
        raise ParseError("the file is an image and no OCR engine is available")
    try:
        text = clean(engine.recognize(data))
    except Exception as exc:
        raise ParseError(f"OCR failed on the image ({type(exc).__name__})") from exc
    result = Parsed("image", text, 1, "image_ocr", 1)
    if not text:
        raise ParseError("OCR found no text in the image", partial=result)
    return result
