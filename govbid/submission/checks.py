"""Is this package fit to send? Pure checks over the files, with no database and no I/O.

A package is blocked, never "mostly fine": every problem found is listed with a code, and a package with
any problem cannot be approved. The checks cover what a mail system or a bid receiver rejects on sight
(a bad file name, a file that is not what its extension says, a file that will not open, an attachment
that is too large, a page limit) plus the limits a tender states in its own words.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from typing import Any

# What a bid may contain, and what each type must really be. Anything else is refused: executables,
# scripts, archives (a mail system may reject them, and a reviewer cannot read inside one at a glance),
# and macro-enabled Office files.
ALLOWED = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".png": "image/png",
    ".jpg": "image/jpeg",
}
MAX_NAME = 96
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.[a-z0-9]{2,4}$")
ENCODING_OVERHEAD = 1.37  # base64 (x 4/3) plus a line break every 76 characters (x 78/76)
ENVELOPE_BYTES = 8 * 1024  # headers, the body, MIME boundaries


def issue(code: str, detail: str, file: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "detail": detail}
    if file:
        out["file"] = file
    return out


def safe_filename(name: str, *, fallback: str = "file") -> str:
    """ASCII letters, digits, dot, dash and underscore only; no path, no leading dot, bounded length.

    The extension is kept (lower-cased); everything else in the name is made safe, never trusted.
    """
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii")
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    ext = re.sub(r"[^a-z0-9]", "", ext.lower())[:4]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or fallback
    stem = re.sub(r"[._-]{2,}", "_", stem)[: MAX_NAME - 5]
    return f"{stem}.{ext}" if ext else stem


def sniff(data: bytes) -> str | None:
    """The real type of a file by its bytes, as an extension from ``ALLOWED``, or None."""
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist())
        except zipfile.BadZipFile:
            return None
        if "word/document.xml" in names:
            return ".docx"
        if "xl/workbook.xml" in names:
            return ".xlsx"
    return None


@dataclass
class OutFile:
    """One file of the package as it will be attached."""

    name: str
    role: str  # proposal | pricing | compliance_matrix | form | supporting
    data: bytes
    origin: str = "generated"  # generated | person
    send: bool = True
    media_type: str = ""
    pages: int | None = None

    def describe(self) -> dict[str, Any]:
        import hashlib

        return {
            "name": self.name,
            "role": self.role,
            "origin": self.origin,
            "media_type": self.media_type,
            "bytes": len(self.data),
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "pages": self.pages,
            "send": self.send,
        }


@dataclass(frozen=True)
class Limits:
    max_file_bytes: int
    max_message_bytes: int
    page_limit: int | None = None
    required_formats: frozenset[str] = frozenset()
    stated: dict[str, Any] = field(default_factory=dict)  # where each limit came from (a quotation)


_UNIT = {"kb": 1024, "mb": 1024**2, "gb": 1024**3, "megabyte": 1024**2, "megabytes": 1024**2}
_SIZE = re.compile(
    r"(?:not\s+(?:to\s+)?exceed|exceed(?:ing)?|no\s+(?:larger|bigger|more)\s+than|up\s+to|"
    r"maximum\b[^.\d]{0,60}?\b(?:of|is|be|at)|"
    r"limit(?:ed)?\s+(?:of|to)|size\s+limit\s+(?:of|is))\s*[:\-]?\s*"
    r"(\d+(?:[.,]\d+)?)\s*(kb|mb|gb|megabytes?)\b",
    re.I,
)
_ABOUT_SIZE = re.compile(r"e-?mail|attachment|file|message|submission|bid|proposal|upload", re.I)
_FORMAT = re.compile(
    r"(?:in|as|must\s+be|only|format\s*:?)\s+(?:an?\s+)?(?:adobe\s+|microsoft\s+)?"
    r"(pdf|word|excel|docx|xlsx)\b(?:\s+(?:format|file|document|only))?",
    re.I,
)
_FORMAT_EXT = {"pdf": ".pdf", "word": ".docx", "docx": ".docx", "excel": ".xlsx", "xlsx": ".xlsx"}


def parse_limits(text: str) -> tuple[int | None, frozenset[str], dict[str, Any]]:
    """The size limit and file formats a tender states in its own words, with the quotation.

    Returns ``(max_bytes, formats, stated)``. Heuristic on purpose, and conservative: a stated size limit
    is applied to the message AND to every file, and a stated format the package does not contain blocks
    it for a person to settle. What this cannot read, a person still sees in the approval.
    """
    best: tuple[int, str] | None = None
    formats: set[str] = set()
    stated: dict[str, Any] = {}
    for sentence in re.split(r"(?<=[.;:!?])\s+|\n{2,}", text or ""):
        flat = " ".join(sentence.split())
        if not flat or len(flat) > 600:
            continue
        for m in _SIZE.finditer(flat):
            if not _ABOUT_SIZE.search(flat):
                continue
            n = float(m.group(1).replace(",", "."))
            size = int(n * _UNIT[m.group(2).lower()])
            if size > 0 and (best is None or size < best[0]):
                best = (size, flat[:300])
        for m in _FORMAT.finditer(flat):
            if re.search(
                r"\b(must|shall|only|required|format)\b", flat, re.I
            ) and _ABOUT_SIZE.search(flat):
                formats.add(_FORMAT_EXT[m.group(1).lower()])
                stated.setdefault("formats", []).append(flat[:300])
    if best is not None:
        stated["max_bytes"] = {"value": best[0], "quote": best[1]}
    return (best[0] if best else None), frozenset(formats), stated


def message_bytes(files: list[OutFile], body: str = "") -> int:
    """Size of the email these files make, with attachments encoded."""
    sent = sum(len(f.data) for f in files if f.send)
    return int(sent * ENCODING_OVERHEAD) + ENVELOPE_BYTES + len(body.encode("utf-8"))


def pdf_facts(data: bytes) -> tuple[int | None, str | None]:
    """``(pages, problem)`` for a PDF: problem is None when it opens, is not encrypted and has pages."""
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return None, "does not open as a PDF"
    try:
        if doc.needs_pass or doc.is_encrypted:
            return None, "is encrypted"
        if doc.page_count < 1:
            return 0, "has no pages"
        return doc.page_count, None
    finally:
        doc.close()


def check_files(files: list[OutFile], limits: Limits, *, body: str = "") -> list[dict[str, Any]]:
    """Every problem with these files. An empty list means they may be sent."""
    problems: list[dict[str, Any]] = []
    sent = [f for f in files if f.send]
    if not sent:
        problems.append(issue("no_files", "the package has nothing to send"))
    seen: dict[str, str] = {}
    for f in files:
        ext = "." + f.name.rsplit(".", 1)[-1] if "." in f.name else ""
        if not _NAME.fullmatch(f.name) or len(f.name) > MAX_NAME:
            problems.append(
                issue(
                    "bad_file_name",
                    "a file name may use only letters, digits, dot, dash and underscore",
                    f.name,
                )
            )
        if f.name.lower() in seen:
            problems.append(issue("duplicate_file_name", "two files have the same name", f.name))
        seen[f.name.lower()] = f.name
        if ext not in ALLOWED:
            problems.append(
                issue(
                    "file_type_not_allowed", f"{ext or 'no extension'} files are not sent", f.name
                )
            )
            continue
        real = sniff(f.data)
        if real != ext:
            problems.append(
                issue(
                    "file_is_not_its_type",
                    f"the file says {ext} but its contents are {real or 'unrecognised'}",
                    f.name,
                )
            )
            continue
        if not f.data:
            problems.append(issue("empty_file", "the file is empty", f.name))
        if len(f.data) > limits.max_file_bytes:
            problems.append(
                issue(
                    "file_too_large",
                    f"{len(f.data) / 1024**2:.1f} MB is over the {limits.max_file_bytes / 1024**2:.1f} MB "
                    "limit for one file",
                    f.name,
                )
            )
        if ext == ".pdf":
            pages, problem = pdf_facts(f.data)
            f.pages = pages
            if problem:
                problems.append(issue("pdf_unusable", f"the PDF {problem}", f.name))
            elif f.role == "proposal" and limits.page_limit and (pages or 0) > limits.page_limit:
                problems.append(
                    issue(
                        "over_page_limit",
                        f"the proposal is {pages} pages; the tender's limit is {limits.page_limit}",
                        f.name,
                    )
                )
        elif ext in (".docx", ".xlsx"):
            try:
                with zipfile.ZipFile(io.BytesIO(f.data)) as z:
                    if any(n.lower().endswith("vbaproject.bin") for n in z.namelist()):
                        problems.append(
                            issue("macros_not_allowed", "the file contains macros", f.name)
                        )
            except zipfile.BadZipFile:
                problems.append(issue("file_is_not_its_type", "the file does not open", f.name))
    size = message_bytes(files, body)
    if size > limits.max_message_bytes:
        problems.append(
            issue(
                "message_too_large",
                f"the email would be {size / 1024**2:.1f} MB; the limit is "
                f"{limits.max_message_bytes / 1024**2:.1f} MB",
            )
        )
    if limits.required_formats:
        have = {"." + f.name.rsplit(".", 1)[-1].lower() for f in sent if "." in f.name}
        missing = sorted(limits.required_formats - have)
        if missing:
            problems.append(
                issue(
                    "format_not_produced",
                    "the tender asks for " + ", ".join(missing) + " and the package has none; "
                    "a person must supply it or confirm it is not needed",
                )
            )
    return problems
