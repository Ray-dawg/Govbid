"""Phase 10: the backup restore drill. One business's data comes back intact, and nobody else's is touched.

A real ``pg_dump`` and ``pg_restore`` (the ones PostgreSQL ships), a real populated business, and a real loss.
The proof is a fingerprint of the business (row count and a checksum of the rows' text, per table; each stored
file's checksum; the tip and integrity of its audit chain) taken with the backup and compared after the restore.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest
from psycopg import sql

from govbid.config import get_settings
from govbid.db import Database
from govbid.ops import backup as ops
from govbid.ops.backup import BackupError

from .conftest import make_app
from .tenancy_helpers import signed_in
from .test_tenancy_lifecycle import make_business, owner


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch: pytest.MonkeyPatch):
    import pgserver

    monkeypatch.setenv("DOCUMENT_STORE_DIR", str(tmp_path / "docs"))
    monkeypatch.setenv("PG_BIN_DIR", str(Path(pgserver.__file__).parent / "pginstall" / "bin"))
    get_settings.cache_clear()
    (tmp_path / "docs").mkdir()
    yield tmp_path / "docs"
    get_settings.cache_clear()


def wipe(db: Database, tenant: uuid.UUID, store: Path) -> None:
    """The disaster: every row and file of one business is gone (done as the owner, which the application cannot)."""
    with owner(db) as conn:
        tables = ops.tenant_tables(conn)
        guarded = [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT c.relname FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid "
                "WHERE NOT g.tgisinternal AND c.relnamespace = 'public'::regnamespace AND c.relname = ANY(%s)",
                (tables,),
            )
        ]
        with conn.transaction():
            for t in guarded:
                conn.execute(
                    sql.SQL("ALTER TABLE {} DISABLE TRIGGER USER").format(sql.Identifier(t))
                )
            for t in reversed(tables):
                conn.execute(
                    sql.SQL("DELETE FROM {} WHERE tenant_id = %s").format(sql.Identifier(t)),
                    (tenant,),
                )
            for t in guarded:
                conn.execute(
                    sql.SQL("ALTER TABLE {} ENABLE TRIGGER USER").format(sql.Identifier(t))
                )
    shutil.rmtree(store / "tenants" / str(tenant), ignore_errors=True)


def manifest(db: Database, tenant: uuid.UUID, store: Path) -> dict:
    with owner(db) as conn:
        return ops.tenant_manifest(conn, tenant, store)


@pytest.fixture
async def drill(db: Database, store: Path, tmp_path: Path):
    a = await make_business(db, "drill-a", "Drill Alpha Ltd.")
    b = await make_business(db, "drill-b", "Drill Bravo Inc.")
    # access that exists at the moment of the backup: a signed-in session and a support grant the owner gave
    async with signed_in(a.email) as c:
        made = await c.post("/api/tenant/support-grants", json={"reason": "help me", "hours": 48})
        assert made.status_code == 201
    out = tmp_path / "backup-1"
    body = ops.backup(db.owner_dsn, store, out)  # type: ignore[attr-defined]
    return a, b, out, body


async def test_the_backup_records_a_fingerprint_of_every_business(drill, db: Database, store: Path):
    a, b, out, body = drill
    for name in ("database.dump", "database.dump.sha256", "manifest.json", "documents"):
        assert (out / name).exists()
    mine = body["businesses"]["drill-a"]
    assert (
        len(mine["tables"]) >= 15
        and mine["audit"]["chain_intact"] is True
        and mine["files"]["count"] >= 1
    )
    assert mine["tables"]["audit_log"]["rows"] >= 1 and mine["audit"]["tip_hash"]
    assert body["businesses"]["drill-a"] != body["businesses"]["drill-b"]
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8")) == json.loads(
        json.dumps(body)
    )
    # a backup is never written over another
    with pytest.raises(BackupError, match="already exists"):
        ops.backup(db.owner_dsn, store, out)  # type: ignore[attr-defined]


async def test_a_backup_restores_and_every_business_matches_its_fingerprint(drill, db: Database):
    _, _, out, body = drill
    # (the two drill businesses and the test's own ambient one)
    assert ops.verify(db.owner_dsn, out) == {
        "businesses": len(body["businesses"]),
        "restores": True,
    }  # type: ignore[attr-defined]
    assert len(body["businesses"]) == 3
    with owner(db) as conn:  # the scratch database is gone again
        leftovers = conn.execute(
            "SELECT datname FROM pg_database WHERE datname LIKE 'restore_check_%'"
        ).fetchall()
    assert leftovers == []


async def test_one_business_comes_back_exactly_and_the_other_is_untouched(
    drill, db: Database, store: Path
):
    a, b, out, body = drill
    want_a = body["businesses"]["drill-a"]
    # the loss
    wipe(db, a.id, store)
    assert (
        manifest(db, a.id, store)["tables"] == {} and not (store / "tenants" / str(a.id)).exists()
    )
    # meanwhile business B kept working: new work since the backup that a restore must never roll back
    from govbid.db.scope import tenant_scope

    from .conftest import make_bid

    with tenant_scope(b.id):
        later = await make_bid(db, title="B's work after the backup")
    b_before = manifest(db, b.id, store)
    assert b_before["tables"] != body["businesses"]["drill-b"]["tables"]  # B really has moved on

    result = ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]
    assert result["tenant_id"] == str(a.id) and result["files"] >= 1

    now = manifest(db, a.id, store)
    # every table is as it was, except the audit trail, which gained exactly one entry: the restore itself
    assert {k: v for k, v in now["tables"].items() if k != "audit_log"} == {
        k: v for k, v in want_a["tables"].items() if k != "audit_log"
    }, "a table of the restored business differs from the backup"
    assert now["tables"]["audit_log"]["rows"] == want_a["tables"]["audit_log"]["rows"] + 1
    assert now["audit"]["tip_seq"] == want_a["audit"]["tip_seq"] + 1
    assert now["audit"]["chain_intact"] is True
    assert now["files"] == want_a["files"]
    assert manifest(db, b.id, store) == b_before, "restoring A changed B"
    with tenant_scope(b.id):
        assert (
            await db.fetch_val("SELECT title FROM rfps WHERE id = %s", (later["id"],))
            == "B's work after the backup"
        )
    with owner(db) as conn:  # no guard was left switched off
        assert (
            conn.execute(
                "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgenabled = 'D'"
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM pg_database WHERE datname LIKE 'restore_check_%'"
            ).fetchone()[0]
            == 0
        )


async def test_a_restore_never_brings_back_access_and_says_so_in_both_audit_trails(
    drill, db: Database, store: Path
):
    a, b, out, _ = drill
    with owner(db) as conn:
        assert (
            conn.execute("SELECT count(*) FROM sessions WHERE tenant_id = %s", (a.id,)).fetchone()[
                0
            ]
            >= 1
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM support_grants WHERE tenant_id = %s", (a.id,)
            ).fetchone()[0]
            == 1
        )
    wipe(db, a.id, store)
    result = ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="ops@platform.test")  # type: ignore[attr-defined]
    with owner(db) as conn:
        assert (
            conn.execute("SELECT count(*) FROM sessions WHERE tenant_id = %s", (a.id,)).fetchone()[
                0
            ]
            == 0
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM support_grants WHERE tenant_id = %s", (a.id,)
            ).fetchone()[0]
            == 0
        )
        assert conn.execute(
            "SELECT count(*) FILTER (WHERE is_active), count(*) FROM users WHERE tenant_id = %s",
            (a.id,),
        ).fetchone() == (0, 1)
        # the other business's own people were not touched
        assert (
            conn.execute(
                "SELECT bool_and(is_active) FROM users WHERE tenant_id = %s", (b.id,)
            ).fetchone()[0]
            is True
        )
        mine = conn.execute(
            "SELECT actor, detail FROM audit_log WHERE tenant_id = %s AND subject = 'restored_from_backup'",
            (a.id,),
        ).fetchall()
        theirs = conn.execute(
            "SELECT actor, detail FROM platform_audit_log WHERE tenant_id = %s AND subject = 'tenant_restored'",
            (a.id,),
        ).fetchall()
    assert len(mine) == 1 and len(theirs) == 1 and mine[0][0] == "operator:ops@platform.test"
    note = mine[0][1]
    assert (
        note["sessions_restored"] == 0
        and note["support_grants_restored"] == 0
        and note["users_deactivated"] is True
    )
    assert note["backup"] == "backup-1" and note["backup_taken_at"] and note["rows_restored"] > 10
    assert result["users"] == [{"email": a.email, "role": "owner", "active": False}]
    assert "deactivated" in result["access"] and "change theirs" in result["access"]
    # nobody can sign in until the operator lets one named owner back
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        r = await c.post("/api/auth/login", json={"email": a.email, "password": a.password})
        assert r.status_code == 401


async def test_the_operator_can_let_one_named_owner_back_and_only_an_owner_of_that_business(
    drill, db: Database, store: Path
):
    a, _, out, _ = drill
    wipe(db, a.id, store)
    with pytest.raises(BackupError, match="is not an owner"):
        ops.restore_tenant(  # type: ignore[attr-defined]
            db.owner_dsn, out, "drill-a", store, by="op", reactivate_owner="someone@else.example"
        )
    assert manifest(db, a.id, store)["tables"] == {}  # refused, and rolled back
    with pytest.raises(BackupError, match="who is doing"):
        ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by=" ")  # type: ignore[attr-defined]
    ops.restore_tenant(
        db.owner_dsn, out, "drill-a", store, by="op", reactivate_owner=a.email.upper()
    )  # type: ignore[attr-defined]
    async with signed_in(a.email) as c:
        assert (await c.get("/api/bids")).json()["count"] >= 1


async def test_a_restored_business_signs_in_and_carries_on_with_the_chain_unbroken(
    drill, db: Database, store: Path
):
    a, _, out, _ = drill
    wipe(db, a.id, store)
    ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="op", reactivate_owner=a.email)  # type: ignore[attr-defined]
    async with signed_in(a.email) as c:
        bids = (await c.get("/api/bids")).json()
        assert bids["count"] >= 1  # its bid is back
        from govbid.db.scope import tenant_scope

        from .conftest import make_bid

        with tenant_scope(a.id):
            await make_bid(db, title="new work after the restore")
            from govbid.safety import audit

            await audit.record("system", "test", subject="after-restore", db=db)
            assert (
                await db.fetch_all("SELECT * FROM audit_log_verify()") == []
            )  # the chain carries on, unbroken


async def test_nothing_is_ever_restored_over_a_business_that_still_has_data(
    drill, db: Database, store: Path
):
    a, _, out, _ = drill
    before = manifest(db, a.id, store)
    with pytest.raises(BackupError, match="still has data"):
        ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]
    assert manifest(db, a.id, store) == before
    wipe(db, a.id, store)
    # rows are gone but a stray file is not: also refused
    (store / "tenants" / str(a.id)).mkdir(parents=True)
    (store / "tenants" / str(a.id) / "stray").write_bytes(b"x")
    with pytest.raises(BackupError, match="stored files"):
        ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]
    with pytest.raises(BackupError, match="no business"):
        ops.restore_tenant(db.owner_dsn, out, "nobody", store, by="test-operator")  # type: ignore[attr-defined]


async def test_a_restore_that_fails_part_way_changes_nothing(
    drill, db: Database, store: Path, monkeypatch
):
    a, b, out, _ = drill
    wipe(db, a.id, store)
    b_before = manifest(db, b.id, store)
    real, calls = ops._copy, []

    def fail_on_the_fifth_table(src, dst, table, key, tenant):
        calls.append(table)
        if len(calls) == 5:
            raise psycopg.errors.CheckViolation("simulated: the database refused a row")
        return real(src, dst, table, key, tenant)

    monkeypatch.setattr(ops, "_copy", fail_on_the_fifth_table)
    with pytest.raises(BackupError, match="nothing was changed"):
        ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]
    assert len(calls) == 5
    assert manifest(db, a.id, store)["tables"] == {}  # still nothing: not half of it
    assert not (store / "tenants" / str(a.id)).exists()
    assert manifest(db, b.id, store) == b_before
    with owner(db) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgenabled = 'D'"
            ).fetchone()[0]
            == 0
        )
    monkeypatch.setattr(ops, "_copy", real)  # the fault is gone: the same restore now succeeds
    ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]
    assert manifest(db, a.id, store)["audit"]["chain_intact"] is True


async def test_a_damaged_or_doctored_backup_is_refused(
    drill, db: Database, store: Path, tmp_path: Path
):
    a, _, out, _ = drill
    # a flipped byte in the dump
    bad = tmp_path / "damaged"
    shutil.copytree(out, bad)
    data = bytearray((bad / "database.dump").read_bytes())
    data[len(data) // 2] ^= 0xFF
    (bad / "database.dump").write_bytes(bytes(data))
    with pytest.raises(BackupError, match="damaged"):
        ops.verify(db.owner_dsn, bad)  # type: ignore[attr-defined]
    # a manifest that says something the dump does not hold
    lie = tmp_path / "lie"
    shutil.copytree(out, lie)
    m = json.loads((lie / "manifest.json").read_text(encoding="utf-8"))
    m["businesses"]["drill-a"]["tables"]["audit_log"]["md5"] = "0" * 32
    (lie / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(BackupError, match="does not match its own manifest"):
        ops.verify(db.owner_dsn, lie)  # type: ignore[attr-defined]
    wipe(db, a.id, store)
    with pytest.raises(BackupError, match="not intact"):
        ops.restore_tenant(db.owner_dsn, lie, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]
    assert manifest(db, a.id, store)["tables"] == {}  # refused before anything was written
    # a file in the backup that no longer matches its checksum
    tampered = tmp_path / "tampered"
    shutil.copytree(out, tampered)
    victim = next(
        p for p in (tampered / "documents" / "tenants" / str(a.id)).rglob("*") if p.is_file()
    )
    victim.write_bytes(b"not what was backed up")
    with pytest.raises(BackupError, match="not intact"):
        ops.restore_tenant(db.owner_dsn, tampered, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]


async def test_a_business_deleted_for_good_cannot_be_restored(drill, db: Database, store: Path):
    a, _, out, _ = drill
    from govbid.tenancy import lifecycle

    await lifecycle.terminate_tenant(a.id, by="staff:x", reason="left", export_confirmed_by="o")
    from .test_tenancy_lifecycle import backdate

    backdate(db, a.id)
    await lifecycle.delete_due()
    with pytest.raises(BackupError, match="deleted for good"):
        ops.restore_tenant(db.owner_dsn, out, "drill-a", store, by="test-operator")  # type: ignore[attr-defined]
    assert manifest(db, a.id, store)["tables"] == {}
    assert os.path.exists(out / "manifest.json")
