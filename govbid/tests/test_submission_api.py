"""Phase 7, the files a person supplies: forms, supporting documents, and "this form does not apply".

The system never fills in or signs a tender form: the attestations on them are the company's to make.
A person uploads the completed form (or says, on the record, that it does not apply), and the upload is
treated as untrusted: its real type is read from its bytes, its name is made safe, its size is capped.
"""

from __future__ import annotations

import io
import uuid
import zipfile

import psycopg
import pymupdf
import pytest

from govbid.config import get_settings
from govbid.db import Database
from govbid.documents import storage
from govbid.submission import package

from .submission_helpers import make_ready_bid


def a_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "signed form")
    return doc.tobytes()


def a_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
    return buf.getvalue()


async def a_form_requirement(db: Database, bid: dict) -> dict:
    return await db.fetch_one(
        "INSERT INTO requirements (rfp_id, title, description, requirement_type, category) "
        "VALUES (%s, 'Form 1', 'Integrity Declaration', 'mandatory', 'form') RETURNING id",
        (bid["id"],),
    )


async def upload(client, bid, data, filename="form.pdf", **fields):
    form = {"name": "Integrity Declaration", "kind": "form", **fields}
    return await client.post(
        f"/api/bids/{bid['id']}/attachments",
        files={"file": (filename, data, "application/octet-stream")},
        data=form,
    )


async def test_uploading_the_completed_form_unblocks_the_package(db: Database, client):
    bid = await make_ready_bid(db)
    req = await a_form_requirement(db, bid)
    assert (await package.build(db, bid["id"]))["status"] == "blocked"
    listing = (await client.get(f"/api/bids/{bid['id']}/attachments")).json()
    assert [f["id"] for f in listing["required_forms"]] == [str(req["id"])]

    data = a_pdf()
    r = await upload(
        client, bid, data, "Integrity Declaration (signed).PDF", requirement_id=str(req["id"])
    )
    assert r.status_code == 200, r.text
    assert r.json()["filename"] == "Integrity_Declaration_signed.pdf"  # made safe, never trusted
    assert storage.get(r.json()["sha256"]) == data
    row = await db.fetch_one("SELECT * FROM bid_attachments")
    assert row["uploaded_by"] == "operator@example.test" and row["kind"] == "form" and row["active"]
    pkg = await package.build(db, bid["id"])
    assert pkg["status"] == "ready"
    assert "Integrity_Declaration_signed.pdf" in [f["name"] for f in pkg["manifest"]["files"]]
    n = await db.fetch_val(
        "SELECT count(*) FROM audit_log WHERE detail->>'event' = 'attachment_added'"
    )
    assert n == 1


async def test_what_is_uploaded_is_judged_by_its_bytes_not_its_name(db: Database, client):
    bid = await make_ready_bid(db)
    for data, name in [
        (b"MZ\x90\x00 an executable", "form.pdf"),
        (b"#!/bin/sh\nrm -rf /", "form.pdf"),
        (b"PK\x03\x04 just a zip", "form.docx"),
    ]:
        r = await upload(client, bid, data, name)
        assert r.status_code == 422, (name, r.text)
    assert await db.fetch_val("SELECT count(*) FROM bid_attachments") == 0


async def test_the_real_type_decides_the_extension(db: Database, client):
    bid = await make_ready_bid(db)
    r = await upload(client, bid, a_pdf(), "form.docx", kind="supporting")
    assert r.status_code == 200 and r.json()["filename"].endswith(".pdf")
    r = await upload(client, bid, a_docx(), "terms", kind="supporting")
    assert r.status_code == 200 and r.json()["filename"].endswith(".docx")


async def test_an_empty_oversized_or_misdescribed_upload_is_refused(
    db: Database, client, monkeypatch
):
    bid = await make_ready_bid(db)
    assert (await upload(client, bid, b"")).status_code == 422
    assert (await upload(client, bid, a_pdf(), kind="signature")).status_code == 422
    assert (await upload(client, bid, a_pdf(), kind="not_applicable")).status_code == 422
    monkeypatch.setenv("SUBMISSION_MAX_FILE_MB", "0.001")
    get_settings.cache_clear()
    assert (await upload(client, bid, a_pdf() + b"0" * 5000)).status_code == 413
    assert await db.fetch_val("SELECT count(*) FROM bid_attachments") == 0


async def test_an_attachment_cannot_be_tied_to_another_bids_requirement(db: Database, client):
    bid = await make_ready_bid(db)
    other = await make_ready_bid(db)
    foreign = await a_form_requirement(db, other)
    r = await upload(client, bid, a_pdf(), requirement_id=str(foreign["id"]))
    assert r.status_code == 422
    assert (await upload(client, bid, a_pdf(), requirement_id="not-a-uuid")).status_code in (
        404,
        422,
    )
    assert (await upload(client, bid, a_pdf(), requirement_id=str(uuid.uuid4()))).status_code == 422


async def test_a_person_can_say_a_form_does_not_apply_with_a_reason(db: Database, client):
    bid = await make_ready_bid(db)
    req = await a_form_requirement(db, bid)
    body = {"requirement_id": str(req["id"]), "reason": "we are not bidding as a joint venture"}
    r = await client.post(f"/api/bids/{bid['id']}/attachments/waive", json={**body, "reason": ""})
    assert r.status_code == 422
    r = await client.post(f"/api/bids/{bid['id']}/attachments/waive", json=body)
    assert r.status_code == 200
    row = await db.fetch_one("SELECT * FROM bid_attachments")
    assert (
        row["kind"] == "not_applicable"
        and row["note"] == body["reason"]
        and row["filename"] is None
    )
    assert (await package.build(db, bid["id"]))["status"] == "ready"
    foreign = await a_form_requirement(db, await make_ready_bid(db))
    r = await client.post(
        f"/api/bids/{bid['id']}/attachments/waive",
        json={"requirement_id": str(foreign["id"]), "reason": "x"},
    )
    assert r.status_code == 422


async def test_a_deactivated_attachment_stops_counting_and_cannot_come_back(db: Database, client):
    bid = await make_ready_bid(db)
    req = await a_form_requirement(db, bid)
    r = await upload(client, bid, a_pdf(), requirement_id=str(req["id"]))
    assert r.status_code == 200
    aid = (await db.fetch_one("SELECT id FROM bid_attachments"))["id"]
    assert (await package.build(db, bid["id"]))["status"] == "ready"
    d = await client.post(f"/api/bids/{bid['id']}/attachments/{aid}/deactivate")
    assert d.status_code == 200 and d.json()["active"] is False
    assert (await package.build(db, bid["id"]))["status"] == "blocked"
    assert (
        await client.post(f"/api/bids/{bid['id']}/attachments/{aid}/deactivate")
    ).status_code == 404
    with pytest.raises(psycopg.errors.CheckViolation, match="cannot be reactivated"):
        await db.execute("UPDATE bid_attachments SET active = true WHERE id = %s", (aid,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # what was uploaded cannot be edited
        await db.execute("UPDATE bid_attachments SET sha256 = 'x' WHERE id = %s", (aid,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await db.execute("DELETE FROM bid_attachments WHERE id = %s", (aid,))


async def test_unknown_bids_are_404_everywhere(db: Database, client):
    nowhere = uuid.uuid4()
    for method, path in [
        ("GET", f"/api/bids/{nowhere}/package"),
        ("POST", f"/api/bids/{nowhere}/package"),
        ("GET", f"/api/bids/{nowhere}/attachments"),
        ("GET", f"/api/bids/{nowhere}/submission"),
        ("POST", f"/api/bids/{nowhere}/submission/cancel"),
    ]:
        r = await client.request(method, path, json={"reason": "x"} if method == "POST" else None)
        assert r.status_code in (404, 422), (path, r.status_code)
    assert (await client.get("/api/bids/not-a-uuid/package")).status_code == 404
