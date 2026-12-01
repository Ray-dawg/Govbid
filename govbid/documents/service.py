"""Get a tender's documents into the database: fetch, store the original, parse, record why not.

Every listed attachment gets a ``tender_documents`` row and ends in exactly one honest state:
``parsed`` (we hold the original and its text), ``blocked`` (robots.txt or policy said no),
``external`` (hosted by a third party), ``unsupported`` (a file type we cannot read) or ``failed``
(with the reason). A tender's documents are *complete* only when every listed attachment, and every
member of every archive, is parsed (or has been replaced by a document a person uploaded).
"Mostly complete" does not exist: a missing document may hold the one instruction that matters.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from govbid.config import Settings, get_settings
from govbid.db import Database, Jsonb
from govbid.documents import language, parse, storage
from govbid.documents.fetch import (
    BLOCKED,
    EXTERNAL,
    FETCHED,
    DocumentFetcher,
    file_name_for,
)
from govbid.repo.bids import as_uuid
from govbid.safety import audit

logger = logging.getLogger(__name__)

ACTOR = "system:documents"


@dataclass
class Completeness:
    complete: bool
    note: str
    total: int
    parsed: int
    problems: list[dict[str, str]] = field(default_factory=list)


# ------------------------------------------------------------------------------ recording


@dataclass
class _TreeBudget:
    """What is left for a whole tree of archives: how many members and how many unpacked bytes."""

    members: int
    bytes: int

    def take(self, size: int) -> bool:
        if self.members < 1 or size > self.bytes:
            return False
        self.members -= 1
        self.bytes -= size
        return True


async def _set(db: Database, doc_id: Any, **values: Any) -> None:
    cols = ", ".join(f"{k} = %s" for k in values)
    await db.execute(
        f"UPDATE tender_documents SET {cols}, updated_at = now() WHERE id = %s",  # noqa: S608
        (*values.values(), doc_id),
    )


def _language_of(text: str | None) -> str | None:
    return language.detect(text) if text else None


async def _store_and_parse(
    db: Database,
    rfp_id: Any,
    doc_id: Any,
    data: bytes,
    name: str,
    settings: Settings,
    *,
    depth: int,
    budget: _TreeBudget | None = None,
) -> None:
    """Keep the original, parse it, and record the outcome (recursing into archives).

    ``budget`` is shared by every level of one archive tree, so nesting cannot multiply the member
    and unpacked-size limits (each archive is also limited on its own in ``parse``).
    """
    budget = budget or _TreeBudget(
        settings.DOCUMENT_MAX_ARCHIVE_MEMBERS, settings.DOCUMENT_MAX_UNPACKED_BYTES
    )
    key = await asyncio.to_thread(storage.put, data)
    base: dict[str, Any] = {
        "sha256": key,
        "storage_key": key,
        "size_bytes": len(data),
        "detected_type": parse.detect_type(data, name),
    }
    try:
        parsed = await asyncio.to_thread(parse.parse, data, name, settings=settings)
    except parse.ParseError as exc:
        partial = exc.partial
        await _set(
            db,
            doc_id,
            status="unsupported" if exc.kind == "unsupported" else "failed",
            reason=exc.reason[:1000],
            text=partial.text if partial else None,
            text_chars=len(partial.text) if partial else None,
            page_count=partial.page_count if partial else None,
            parse_method=partial.method if partial else None,
            ocr_pages=partial.ocr_pages if partial else 0,
            language=_language_of(partial.text if partial else None),
            parsed_at=None,
            **base,
        )
        return
    except Exception as exc:  # a parser bug must not take the whole tender down
        logger.exception("[documents] unexpected parse failure for %s", name)
        await _set(
            db, doc_id, status="failed", reason=f"unexpected error ({type(exc).__name__})", **base
        )
        return

    await _set(
        db,
        doc_id,
        status="parsed",
        reason=None,
        text=parsed.text or None,
        text_chars=len(parsed.text),
        page_count=parsed.page_count,
        parse_method=parsed.method,
        ocr_pages=parsed.ocr_pages,
        language=_language_of(parsed.text),
        parsed_at=db_now(),
        **{**base, "detected_type": parsed.detected_type},
    )
    if parsed.detected_type != "zip":
        return

    parent = await db.fetch_one(
        "SELECT source_url, host FROM tender_documents WHERE id = %s", (doc_id,)
    )
    assert parent is not None
    while parsed.members:
        member = parsed.members.pop(0)  # released as soon as it has been handled
        member_id = await db.fetch_val(
            """
            INSERT INTO tender_documents (rfp_id, parent_id, origin, source_url, name, host)
            VALUES (%s, %s, 'archive', %s, %s, %s)
            ON CONFLICT (parent_id, name) WHERE parent_id IS NOT NULL
            DO UPDATE SET updated_at = now()
            RETURNING id
            """,
            (as_uuid(rfp_id), doc_id, parent["source_url"], member.name, parent["host"]),
        )
        if not budget.take(len(member.data)):
            await _set(
                db,
                member_id,
                status="failed",
                reason="the archive tree is over the member or unpacked-size limit",
                sha256=storage.sha256_of(member.data),
                size_bytes=len(member.data),
            )
            continue
        if depth >= settings.DOCUMENT_MAX_ARCHIVE_DEPTH and parse.detect_type(
            member.data, member.name
        ) in ("zip",):
            await _set(
                db,
                member_id,
                status="failed",
                reason="an archive nested deeper than the limit",
                sha256=storage.sha256_of(member.data),
                size_bytes=len(member.data),
                detected_type="zip",
            )
            continue
        await _store_and_parse(
            db,
            rfp_id,
            member_id,
            member.data,
            member.name,
            settings,
            depth=depth + 1,
            budget=budget,
        )
    for name_skipped, why in parsed.skipped_members:
        member_id = await db.fetch_val(
            """
            INSERT INTO tender_documents (rfp_id, parent_id, origin, source_url, name, host)
            VALUES (%s, %s, 'archive', %s, %s, %s)
            ON CONFLICT (parent_id, name) WHERE parent_id IS NOT NULL
            DO UPDATE SET updated_at = now()
            RETURNING id
            """,
            (as_uuid(rfp_id), doc_id, parent["source_url"], name_skipped, parent["host"]),
        )
        await _set(db, member_id, status="failed", reason=f"left out of the archive: {why}")


def db_now() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)


# ------------------------------------------------------------------------------ fetch loop


async def fetch_documents(
    db: Database,
    rfp: dict[str, Any],
    fetcher: DocumentFetcher,
    *,
    settings: Settings | None = None,
    force: bool = False,
) -> None:
    """Make sure every listed attachment has been attempted. Idempotent and resumable."""
    settings = settings or get_settings()
    rfp_id = rfp["id"]
    for url in rfp["attachment_urls"] or []:
        host = (urlsplit(url).hostname or "").lower()
        doc_id = await db.fetch_val(
            """
            INSERT INTO tender_documents (rfp_id, origin, source_url, name, host)
            VALUES (%s, 'feed', %s, %s, %s)
            ON CONFLICT (rfp_id, source_url, tenant_key(tenant_id)) WHERE parent_id IS NULL
            DO UPDATE SET updated_at = now()
            RETURNING id
            """,
            (as_uuid(rfp_id), url, file_name_for(url, None), host),
        )
        row = await db.fetch_one("SELECT * FROM tender_documents WHERE id = %s", (doc_id,))
        assert row is not None
        shared = row["tenant_id"] is None
        stored = bool(row["storage_key"]) and storage.exists(row["storage_key"], shared=shared)
        if row["status"] in ("parsed", "external") and not force:
            continue
        if not force and await db.fetch_val(
            "SELECT EXISTS (SELECT 1 FROM tender_documents WHERE replaces = %s)", (doc_id,)
        ):
            continue  # a person supplied this one: do not ask the host for it again
        if row["status"] in ("failed", "unsupported") and stored and not force:
            continue  # we hold the bytes and they will not parse any better; a human decides

        if stored and force:
            data = await asyncio.to_thread(storage.get, row["storage_key"], shared=shared)
            await _store_and_parse(db, rfp_id, doc_id, data, row["name"], settings, depth=0)
            continue

        result = await fetcher.fetch(url)
        await _set(db, doc_id, attempts=row["attempts"] + 1)
        if result.status == EXTERNAL or result.status == BLOCKED:
            await _set(db, doc_id, status=result.status, reason=result.reason[:1000])
            continue
        if result.status != FETCHED or result.data is None:
            await _set(db, doc_id, status="failed", reason=result.reason[:1000])
            continue

        if result.robots_overridden:
            await audit.record(
                "document",
                ACTOR,
                rfp_id=rfp_id,
                subject=url,
                detail={
                    "event": "fetched_despite_robots_txt",
                    "rule": result.robots_rule,
                    "setting": "DOCUMENT_FETCH_IGNORE_ROBOTS",
                },
            )
        await audit.record(
            "document",
            ACTOR,
            rfp_id=rfp_id,
            subject=url,
            detail={"event": "fetched", "bytes": len(result.data), "type": result.content_type},
        )
        await _set(
            db,
            doc_id,
            name=result.name or row["name"],
            http_status=result.http.get("status_code"),
            content_type=(result.content_type or "")[:200] or None,
            fetched_at=db_now(),
        )
        await _store_and_parse(
            db, rfp_id, doc_id, result.data, result.name or row["name"], settings, depth=0
        )


# ------------------------------------------------------------------------------ manual upload


async def add_upload(
    db: Database,
    rfp_id: Any,
    data: bytes,
    name: str,
    *,
    replaces: Any = None,
    uploaded_by: str,
    settings: Settings | None = None,
) -> str:
    """A person supplies a document the system could not fetch. Returns the new document id."""
    settings = settings or get_settings()
    digest = hashlib.sha256(data).hexdigest()
    clean_name = (name or "upload").replace("\\", "/").rsplit("/", 1)[-1][:255] or "upload"
    doc_id = await db.fetch_val(
        """
        INSERT INTO tender_documents (rfp_id, origin, source_url, name, host, replaces)
        VALUES (%s, 'upload', %s, %s, 'upload', %s)
        ON CONFLICT (rfp_id, source_url, tenant_key(tenant_id)) WHERE parent_id IS NULL
        DO UPDATE SET updated_at = now(),
                      replaces = COALESCE(EXCLUDED.replaces, tender_documents.replaces)
        RETURNING id
        """,
        (
            as_uuid(rfp_id),
            f"upload:{digest}",
            clean_name,
            as_uuid(replaces) if replaces is not None else None,
        ),
    )
    await _store_and_parse(db, rfp_id, doc_id, data, clean_name, settings, depth=0)
    await audit.record(
        "document",
        uploaded_by,
        rfp_id=rfp_id,
        subject=str(doc_id),
        detail={
            "event": "uploaded",
            "name": clean_name,
            "sha256": digest,
            "replaces": str(replaces) if replaces else None,
        },
    )
    return str(doc_id)


# ------------------------------------------------------------------------------ completeness


async def completeness(db: Database, rfp: dict[str, Any]) -> Completeness:
    """Is every document of this tender's CURRENT version read?"""
    listed = list(rfp["attachment_urls"] or [])
    rows = await db.fetch_all(
        "SELECT d.*, u.status AS resolver_status FROM tender_documents d "
        "LEFT JOIN LATERAL (SELECT x.status FROM tender_documents x WHERE x.replaces = d.id "
        "ORDER BY (x.status = 'parsed') DESC, x.created_at LIMIT 1) u ON true "
        "WHERE d.rfp_id = %s",
        (as_uuid(rfp["id"]),),
    )
    by_parent: dict[Any, list[dict[str, Any]]] = {}
    for r in rows:
        if r["parent_id"] is not None:
            by_parent.setdefault(r["parent_id"], []).append(r)

    problems: list[dict[str, str]] = []
    total = parsed = 0

    def check(r: dict[str, Any]) -> None:
        nonlocal total, parsed
        ok = r["status"] == "parsed" or (r["resolver_status"] == "parsed")
        if r["parse_method"] == "zip" and r["status"] == "parsed":
            for child in by_parent.get(r["id"], []):
                check(child)
            return
        total += 1
        if ok:
            parsed += 1
        else:
            problems.append({"name": r["name"], "status": r["status"], "reason": r["reason"] or ""})

    feed_rows = {
        r["source_url"]: r for r in rows if r["origin"] == "feed" and r["parent_id"] is None
    }
    for url in listed:
        r = feed_rows.get(url)
        if r is None:
            total += 1
            problems.append(
                {
                    "name": file_name_for(url, None),
                    "status": "pending",
                    "reason": "not attempted yet",
                }
            )
        else:
            check(r)
    for r in rows:
        if r["origin"] == "upload" and r["parent_id"] is None:
            check(r)

    dropped = int((rfp.get("feed") or {}).get("dropped_attachment_entries") or 0)
    if dropped:
        total += dropped
        problems.append(
            {
                "name": f"{dropped} attachment entr{'y' if dropped == 1 else 'ies'}",
                "status": "dropped",
                "reason": "the feed listed attachments that are not usable web addresses",
            }
        )

    if total == 0:
        return Completeness(False, "the notice lists no documents to read", 0, 0)
    if problems:
        names = "; ".join(
            f"{p['name']} ({p['status']}{': ' + p['reason'] if p['reason'] else ''})"
            for p in problems[:5]
        )
        more = "" if len(problems) <= 5 else f" and {len(problems) - 5} more"
        return Completeness(
            False,
            f"{len(problems)} of {total} documents are not read: {names}{more}",
            total,
            parsed,
            problems,
        )
    return Completeness(True, f"all {total} documents were read", total, parsed)


def digest_of(rows: list[dict[str, Any]]) -> str:
    """A fingerprint of the documents a decision was based on."""
    parts = sorted(f"{r['source_url']}|{r['name']}|{r['status']}|{r['sha256'] or ''}" for r in rows)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


__all__ = ["Completeness", "add_upload", "completeness", "digest_of", "fetch_documents", "Jsonb"]
