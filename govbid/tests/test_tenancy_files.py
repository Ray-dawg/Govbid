"""Phase 9M: files. A business's documents sit under its own prefix, are reachable only through a server-side
check, and have no path anyone could guess or share.

Shared tender documents (one copy for everyone, written by platform work) sit under the shared prefix.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import no_scope, platform_scope, tenant_scope
from govbid.documents import storage
from govbid.documents.service import add_upload

from .conftest import make_bid
from .tenancy_helpers import body, new_tenant, signed_in

A_BYTES = b"A's private quote: the number is 4172."
SAME_BYTES = b"words that two businesses might each upload"


def store() -> Path:
    return Path(get_settings().DOCUMENT_STORE_DIR).resolve()


def files_under(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []


async def upload(db: Database, tenant, data: bytes, name: str = "quote.txt") -> tuple[dict, dict]:
    """A business uploads a document to a bid of its own; returns the bid and the stored document row."""
    with tenant_scope(tenant.id):
        bid = await make_bid(db)
        doc_id = await add_upload(db, bid["id"], data, name, uploaded_by=tenant.email)
        doc = await db.fetch_one("SELECT * FROM tender_documents WHERE id = %s", (doc_id,))
    return bid, doc


async def test_a_businesss_file_is_stored_under_its_own_prefix_and_nowhere_else(db: Database):
    a, b = await new_tenant("alpha"), await new_tenant("bravo")
    _, doc = await upload(db, a, A_BYTES)
    key = doc["storage_key"]
    mine = store() / "tenants" / str(a.id) / key[:2] / key[2:4] / key
    assert mine.read_bytes() == A_BYTES
    assert files_under(store() / "shared") == []
    assert files_under(store() / "tenants" / str(b.id)) == []
    assert [
        p for p in files_under(store()) if "quote" in p.name
    ] == []  # the path says nothing about the file


async def test_the_same_bytes_from_two_businesses_are_two_files_so_neither_can_probe_the_other(
    db: Database,
):
    a, b = await new_tenant("alpha"), await new_tenant("bravo")
    _, da = await upload(db, a, SAME_BYTES)
    _, dbb = await upload(db, b, SAME_BYTES)
    assert da["storage_key"] == dbb["storage_key"]  # the same checksum...
    paths = files_under(store())
    assert (
        len(paths) == 2 and len({p.parent for p in paths}) == 2
    )  # ...kept separately, one under each prefix
    assert {str(a.id) in str(p) for p in paths} == {True, False}
    # a business cannot even ask whether a checksum exists for someone else
    with tenant_scope(b.id):
        assert storage.exists(da["storage_key"]) is True  # it has its own copy of those very bytes
    c = await new_tenant("gamma")
    with tenant_scope(c.id):
        assert storage.exists(da["storage_key"]) is False
        with pytest.raises(storage.StorageError):
            storage.get(da["storage_key"])


async def test_another_business_cannot_download_a_file_by_its_document_id_or_its_checksum(
    db: Database,
):
    a, b = await new_tenant("alpha"), await new_tenant("bravo")
    _, doc = await upload(db, a, A_BYTES)
    async with signed_in(a.email) as ca, signed_in(b.email) as cb:
        mine = await ca.get(f"/api/documents/{doc['id']}/download")
        assert mine.status_code == 200 and mine.content == A_BYTES
        theirs = await cb.get(f"/api/documents/{doc['id']}/download")
        assert theirs.status_code == 404 and b"4172" not in theirs.content
        # no route takes a path or a checksum, so there is nothing else to guess
        for url in (
            f"/api/documents/{doc['storage_key']}/download",
            f"/api/documents/..%2F..%2Ftenants%2F{a.id}%2F{doc['storage_key']}/download",
        ):
            r = await cb.get(url)
            assert r.status_code in (404, 422) and b"4172" not in r.content
    # the same answer a document that does not exist gets: no tell
    async with signed_in(b.email) as cb:
        missing = await cb.get("/api/documents/00000000-0000-4000-8000-0000000000aa/download")
        assert (missing.status_code, missing.json()) == (theirs.status_code, theirs.json())


async def test_a_session_for_no_business_and_the_platform_cannot_read_a_businesss_files(
    db: Database,
):
    a = await new_tenant("alpha")
    _, doc = await upload(db, a, A_BYTES)
    key = doc["storage_key"]
    with no_scope():
        with pytest.raises(storage.StorageError):
            storage.get(key)  # "no business set" is a refusal, never a guess
    with platform_scope():
        with pytest.raises(storage.StorageError):
            storage.get(key)  # platform work reads the SHARED store, which does not have it
        assert storage.exists(key) is False


@pytest.mark.parametrize(
    "key", ["../../../etc/passwd", "..", "a" * 63, "A" * 64, "g" * 64, "0" * 64 + "/..", ""]
)
async def test_a_storage_key_is_only_ever_a_checksum_never_a_path(db: Database, key: str):
    a = await new_tenant("alpha")
    with tenant_scope(a.id):
        with pytest.raises(storage.StorageError):
            storage.get(key)
        with pytest.raises(storage.StorageError):
            storage.exists(key)


async def test_a_shared_tender_document_is_one_copy_both_businesses_may_read_and_neither_may_change(
    db: Database,
):
    a, b = await new_tenant("alpha"), await new_tenant("bravo")
    data = b"The tender itself: public to every bidder."
    with platform_scope():
        key = storage.put(data)
        rfp = await db.fetch_one(
            "INSERT INTO rfps (title, source, reference_number, status, content_hash, scope_status) "
            "VALUES ('shared', 'canadabuys', 'REF-F-1', 'active', 'h', 'in_scope') RETURNING id"
        )
        doc = await db.fetch_one(
            "INSERT INTO tender_documents (rfp_id, origin, source_url, name, status, sha256, storage_key, "
            "detected_type, text, text_chars, parse_method, language) "
            "VALUES (%s, 'feed', 'feed:f', 'notice.txt', 'parsed', %s, %s, 'txt', 'x', 1, 'text', 'en') "
            "RETURNING id",
            (rfp["id"], key, key),
        )
    assert (store() / "shared" / key[:2] / key[2:4] / key).read_bytes() == data
    for t in (a, b):
        async with signed_in(t.email) as c:
            r = await c.get(f"/api/documents/{doc['id']}/download")
            assert r.status_code == 200 and r.content == data
    with tenant_scope(
        a.id
    ):  # a business's own store is not the shared store, and cannot write into it
        assert storage.exists(key) is False
        assert storage.put(b"mine") != key
    assert [p for p in files_under(store() / "shared")] == [
        store() / "shared" / key[:2] / key[2:4] / key
    ]


async def test_the_download_names_nothing_the_server_did_not_choose(db: Database):
    a = await new_tenant("alpha")
    _, doc = await upload(db, a, A_BYTES, name='..\\..\\evil";x=.txt')
    async with signed_in(a.email) as c:
        r = await c.get(f"/api/documents/{doc['id']}/download")
        assert r.status_code == 200
        disposition = r.headers["content-disposition"]
        assert disposition.startswith('attachment; filename="') and ".." not in disposition
        assert disposition.count('"') == 2
        assert r.headers["content-type"] == "application/octet-stream"
        assert body(await c.get(f"/api/documents/{doc['id']}"))["id"] == str(doc["id"])


def test_the_store_root_is_configuration_and_no_business_supplies_any_part_of_a_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """The root is configuration; a business never supplies any part of the path."""
    monkeypatch.setenv("DOCUMENT_STORE_DIR", str(tmp_path / "elsewhere"))
    get_settings.cache_clear()
    assert storage._root() == (tmp_path / "elsewhere").resolve()
