"""Phase 10: the backup restore drill. One business's data comes back intact, and nobody else's is touched.

A real ``pg_dump`` and ``pg_restore`` (the ones PostgreSQL ships), a real populated business, and a real loss.
The proof is a fingerprint of the business (row count and a checksum of the rows' text, per table; each stored
file's checksum; the tip and integrity of its audit chain) taken with the backup and compared after the restore.

A restore must also never bring back ACCESS or IN-FLIGHT WORK from the past: no sessions or support grants, every
user deactivated with no usable password (but the one named owner, with a new one), the release permission gone,
the kill switch and dry-run ON, channels off, jobs cancelled, WhatsApp numbers un-verified, and a bid whose send was
approved but is not in the restored data put in front of a person (it may already have gone out).
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import threading
import time
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet
from psycopg import sql

from govbid.auth import mfa, totp
from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import tenant_scope
from govbid.ops import backup as ops
from govbid.ops.backup import BackupError

from .conftest import make_app, make_bid
from .submission_helpers import approve, ask_for_release
from .tenancy_helpers import PASSWORD, signed_in
from .test_tenancy_lifecycle import make_business, owner

KEY = "a-signing-key-for-these-tests-only"
NEW_PASSWORD = "a brand new password 777"


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch: pytest.MonkeyPatch):
    import pgserver

    monkeypatch.setenv("DOCUMENT_STORE_DIR", str(tmp_path / "docs"))
    monkeypatch.setenv("PG_BIN_DIR", str(Path(pgserver.__file__).parent / "pginstall" / "bin"))
    monkeypatch.setenv("BACKUP_SIGNING_KEY", KEY)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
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


def restore(db: Database, out: Path, store: Path, **over):
    args = {"by": "test-operator", **over}
    return ops.restore_tenant(db.owner_dsn, out, "drill-a", store, **args)  # type: ignore[attr-defined]


def scratch_databases(db: Database) -> list:
    with owner(db) as conn:
        return conn.execute(
            "SELECT datname FROM pg_database WHERE datname LIKE 'restore_check_%'"
        ).fetchall()


def disabled_triggers(db: Database) -> int:
    with owner(db) as conn:
        return conn.execute(
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgenabled = 'D'"
        ).fetchone()[0]


@pytest.fixture
async def drill(db: Database, store: Path, tmp_path: Path):
    a = await make_business(db, "drill-a", "Drill Alpha Ltd.")
    b = await make_business(db, "drill-b", "Drill Bravo Inc.")
    # access that exists at the moment of the backup: a signed-in session and a support grant the owner gave
    async with signed_in(a.email) as c:
        made = await c.post("/api/tenant/support-grants", json={"reason": "help me", "hours": 48})
        assert made.status_code == 201
    # in-flight work at the moment of the backup: the owner went live and gave the release permission, a job was
    # waiting, a number was verified, and the final send was APPROVED but not yet sent
    with tenant_scope(a.id):
        pending = await ask_for_release(db, a.bid["id"])
        await approve(db, pending)
        await db.execute(
            "INSERT INTO jobs (kind, rfp_id, status, requested_by, run_after) "
            "VALUES ('advance', %s, 'queued', 'test', now())",
            (a.bid["id"],),
        )
        await db.execute(
            "UPDATE system_controls SET dry_run = false, kill_switch = false, updated_by = 'live'"
        )
        await db.execute("UPDATE users SET can_release = true WHERE role = 'owner'")
        await db.execute(
            "INSERT INTO tenant_channels (kind, config, enabled, updated_by) VALUES ('notify', '{}', true, 'live')"
        )
    with owner(db) as conn:
        conn.execute(
            "INSERT INTO whatsapp_numbers (number, tenant_id, requested_by, verified_at, verified_by) "
            "VALUES ('15145550199', %s, 'a', now(), 'staff')",
            (a.id,),
        )
    # the owner has a second factor, and recovery codes, at the moment of the backup (a restore must not bring
    # either back: a code spent since would be good again and the replay counter would roll back)
    with tenant_scope(a.id):
        owner_id = await db.fetch_val("SELECT id FROM users WHERE role = 'owner'")
    who = mfa.Who("user", str(owner_id), a.email, str(a.id))
    enrolment = await mfa.begin(who, db=db)
    await mfa.confirm(who, totp.code_at(enrolment.secret), db=db)
    out = tmp_path / "backup-1"
    body = ops.backup(db.owner_dsn, store, out)  # type: ignore[attr-defined]
    return a, b, out, body


# ------------------------------------------------------------------------------ the backup itself


async def test_the_backup_records_a_signed_fingerprint_of_every_business(
    drill, db: Database, store: Path
):
    a, b, out, body = drill
    for name in (
        "database.dump",
        "database.dump.sha256",
        "manifest.json",
        "signature.hmac",
        "documents",
    ):
        assert (out / name).exists()
    assert body["signed"] is True
    mine = body["businesses"]["drill-a"]
    assert (
        len(mine["tables"]) >= 15
        and mine["audit"]["chain_intact"] is True
        and mine["files"]["count"] >= 1
    )
    assert mine["tables"]["audit_log"]["rows"] >= 1 and mine["audit"]["tip_hash"]
    assert mine["tables"] != body["businesses"]["drill-b"]["tables"]
    on_disk = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk["businesses"] == json.loads(json.dumps(body["businesses"]))
    with pytest.raises(
        BackupError, match="already exists"
    ):  # a backup is never written over another
        ops.backup(db.owner_dsn, store, out)  # type: ignore[attr-defined]


async def test_a_backup_restores_and_every_business_matches_its_fingerprint(drill, db: Database):
    _, _, out, body = drill
    # (the two drill businesses and the test's own ambient one)
    result = ops.verify(db.owner_dsn, out)  # type: ignore[attr-defined]
    assert result == {"businesses": len(body["businesses"]), "restores": True, "signed": True}
    assert len(body["businesses"]) == 3
    assert scratch_databases(db) == []  # the scratch database is gone again


async def test_a_backup_taken_while_a_business_is_busy_still_matches_itself(
    drill, db: Database, store: Path, tmp_path: Path
):
    """The dump and the fingerprint come from ONE snapshot: writes that land while the backup runs cannot make
    the backup disagree with itself (a verify of such a backup used to fail)."""
    a, _, _, _ = drill
    stop = threading.Event()
    written = []

    def write_forever() -> None:
        with owner(db) as conn:
            while not stop.is_set():
                conn.execute(
                    "INSERT INTO llm_usage (tenant_id, agent_name, model, input_tokens, output_tokens) "
                    "VALUES (%s, 'busy', 'm', 1, 1)",
                    (a.id,),
                )
                written.append(1)
                time.sleep(0.01)

    t = threading.Thread(target=write_forever)
    t.start()
    try:
        time.sleep(0.2)
        out = tmp_path / "backup-busy"
        ops.backup(db.owner_dsn, store, out)  # type: ignore[attr-defined]
    finally:
        stop.set()
        t.join()
    assert len(written) > 20  # it really was busy
    assert ops.verify(db.owner_dsn, out)["restores"] is True  # type: ignore[attr-defined]


# ------------------------------------------------------------------------------ restoring one business


async def test_one_business_comes_back_exactly_and_the_other_is_untouched(
    drill, db: Database, store: Path
):
    a, b, out, body = drill
    want_a = body["businesses"]["drill-a"]
    wipe(db, a.id, store)  # the loss
    assert (
        manifest(db, a.id, store)["tables"] == {} and not (store / "tenants" / str(a.id)).exists()
    )
    # meanwhile business B kept working: new work since the backup that a restore must never roll back
    with tenant_scope(b.id):
        later = await make_bid(db, title="B's work after the backup")
    b_before = manifest(db, b.id, store)
    assert b_before["tables"] != body["businesses"]["drill-b"]["tables"]  # B really has moved on

    result = restore(db, out, store)
    assert result["tenant_id"] == str(a.id) and result["files"] >= 1

    now = manifest(db, a.id, store)
    # every table is as it was, except the audit trail (one entry gained: the restore itself) and the items waiting
    # for a person (one gained: the bid whose approved send is not in the data)
    added = {"audit_log", "escalations"}
    assert {k: v for k, v in now["tables"].items() if k not in added} == {
        k: v for k, v in want_a["tables"].items() if k not in added
    }, "a table of the restored business differs from the backup"
    assert (
        now["tables"]["escalations"]["rows"]
        == want_a["tables"].get("escalations", {"rows": 0})["rows"] + 1
    )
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
    assert disabled_triggers(db) == 0  # no guard was left switched off
    assert scratch_databases(db) == []
    assert [p.name for p in (store / "tenants").iterdir() if p.name.startswith(".restore")] == []


async def test_a_restore_never_brings_back_access_or_in_flight_work(
    drill, db: Database, store: Path
):
    a, b, out, _ = drill
    with owner(db) as conn:  # before: all of it is there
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
        assert conn.execute(
            "SELECT (SELECT count(*) FROM user_mfa WHERE tenant_id = %s), "
            "(SELECT count(*) FROM user_recovery_codes WHERE tenant_id = %s)",
            (a.id, a.id),
        ).fetchone() == (1, 10)
        assert (
            conn.execute("SELECT can_release FROM users WHERE tenant_id = %s", (a.id,)).fetchone()[
                0
            ]
            is True
        )
        assert conn.execute(
            "SELECT kill_switch, dry_run FROM system_controls WHERE tenant_id = %s", (a.id,)
        ).fetchone() == (False, False)
        b_users = conn.execute(
            "SELECT is_active, can_release, password_hash FROM users WHERE tenant_id = %s", (b.id,)
        ).fetchall()
    wipe(db, a.id, store)
    result = restore(db, out, store, by="ops@platform.test")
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
        # no second factor and no recovery code came back: everyone sets up a fresh one
        assert conn.execute(
            "SELECT (SELECT count(*) FROM user_mfa WHERE tenant_id = %s), "
            "(SELECT count(*) FROM user_recovery_codes WHERE tenant_id = %s)",
            (a.id, a.id),
        ).fetchone() == (0, 0)
        # nobody is let in, nobody may release, and no password from the backup works
        assert conn.execute(
            "SELECT count(*) FILTER (WHERE is_active), count(*) FILTER (WHERE can_release), "
            "count(*) FILTER (WHERE password_hash <> %s), count(*) FROM users WHERE tenant_id = %s",
            (ops.UNUSABLE_PASSWORD, a.id),
        ).fetchone() == (0, 0, 0, 1)
        # nothing runs, nothing is sent, nothing is routed
        assert conn.execute(
            "SELECT kill_switch, dry_run FROM system_controls WHERE tenant_id = %s", (a.id,)
        ).fetchone() == (True, True)
        assert conn.execute(
            "SELECT count(*) FILTER (WHERE enabled), count(*) FROM tenant_channels WHERE tenant_id = %s",
            (a.id,),
        ).fetchone() == (0, 1)
        assert conn.execute("SELECT status FROM jobs WHERE tenant_id = %s", (a.id,)).fetchall() == [
            ("cancelled",)
        ]
        assert conn.execute(
            "SELECT verified_at FROM whatsapp_numbers WHERE tenant_id = %s", (a.id,)
        ).fetchone() == (None,)
        # the approved-but-unsent bid is in front of a person
        flagged = conn.execute(
            "SELECT rfp_id, raised_by, reason FROM escalations WHERE tenant_id = %s AND kind = 'submission_uncertain' AND resolved_at IS NULL",
            (a.id,),
        ).fetchall()
        assert (
            [str(f[0]) for f in flagged] == [str(a.bid["id"])] == result["bids_to_check_for_a_send"]
        )
        assert (
            flagged[0][1] == "restore:ops@platform.test"
            and "MAY already have been delivered" in flagged[0][2]
        )
        # the other business's people, controls and channels were not touched
        assert (
            conn.execute(
                "SELECT is_active, can_release, password_hash FROM users WHERE tenant_id = %s",
                (b.id,),
            ).fetchall()
            == b_users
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
    assert note["sessions_restored"] == 0 and note["support_grants_restored"] == 0
    assert note["second_factors_restored"] == 0
    assert (
        note["kill_switch_set"]
        and note["dry_run_set"]
        and note["channels_disabled"]
        and note["jobs_cancelled"]
    )
    assert note["backup"] == "backup-1" and note["backup_taken_at"] and note["rows_restored"] > 10
    assert note["bids_to_check_for_a_send"] == [str(a.bid["id"])]
    assert result["users"] == [{"email": a.email, "role": "owner", "active": False}]
    assert "kill switch is ON" in result["access"] and "no usable password" in result["access"]
    # and nobody can sign in, with the old password or any other
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        r = await c.post("/api/auth/login", json={"email": a.email, "password": PASSWORD})
        assert r.status_code == 401


async def test_the_operator_lets_one_named_owner_back_with_a_new_password_and_nobody_else(
    drill, db: Database, store: Path
):
    a, _, out, _ = drill
    wipe(db, a.id, store)
    with pytest.raises(BackupError, match="give the owner a new password"):
        restore(db, out, store, reactivate_owner=a.email)
    with pytest.raises(BackupError, match="no owner to give it to"):
        restore(db, out, store, owner_password=NEW_PASSWORD)
    with pytest.raises(BackupError, match="not acceptable"):
        restore(db, out, store, reactivate_owner=a.email, owner_password="short")
    with pytest.raises(BackupError, match="is not an owner"):
        restore(
            db, out, store, reactivate_owner="someone@else.example", owner_password=NEW_PASSWORD
        )
    with pytest.raises(BackupError, match="who is doing"):
        restore(db, out, store, by=" ")
    assert manifest(db, a.id, store)["tables"] == {}  # every refusal left nothing behind
    assert not (store / "tenants" / str(a.id)).exists()
    assert [p for p in (store / "tenants").glob(".restore*")] == []
    assert disabled_triggers(db) == 0

    restore(db, out, store, reactivate_owner=a.email.upper(), owner_password=NEW_PASSWORD)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        old = await c.post("/api/auth/login", json={"email": a.email, "password": PASSWORD})
        assert old.status_code == 401  # the password from the backup is dead
    async with signed_in(a.email, NEW_PASSWORD) as c:
        assert (await c.get("/api/bids")).json()["count"] >= 1
        controls = (await c.get("/api/controls")).json()["controls"]
        assert (
            controls["kill_switch"] is True and controls["dry_run"] is True
        )  # it comes back halted


async def test_the_returning_owner_must_set_up_a_new_second_factor_not_use_the_one_in_the_backup(
    drill, db: Database, store: Path, monkeypatch: pytest.MonkeyPatch
):
    a, _, out, _ = drill
    wipe(db, a.id, store)
    restore(db, out, store, reactivate_owner=a.email, owner_password=NEW_PASSWORD)
    monkeypatch.setenv("MFA_ALLOW_UNENROLLED", "false")  # as shipped
    get_settings.cache_clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as c:
        r = await c.post(
            "/api/auth/login",
            json={"email": a.email, "password": NEW_PASSWORD, "transport": "bearer"},
        )
    assert r.status_code == 200
    assert r.json()["mfa"]["kind"] == "enrol", (
        "a restored owner starts again; the old factor is not theirs"
    )
    assert "access_token" not in r.json()


async def test_a_restored_business_carries_on_with_the_chain_unbroken(
    drill, db: Database, store: Path
):
    a, _, out, _ = drill
    wipe(db, a.id, store)
    restore(db, out, store, reactivate_owner=a.email, owner_password=NEW_PASSWORD)
    async with signed_in(a.email, NEW_PASSWORD) as c:
        assert (await c.get("/api/bids")).json()["count"] >= 1
        with tenant_scope(a.id):
            await make_bid(db, title="new work after the restore")
            from govbid.safety import audit

            await audit.record("system", "test", subject="after-restore", db=db)
            assert (
                await db.fetch_all("SELECT * FROM audit_log_verify()") == []
            )  # the chain carries on, unbroken


async def test_the_command_line_takes_the_owner_password_from_standard_input_never_the_arguments(
    drill, db: Database, store: Path, monkeypatch, capsys
):
    a, _, out, _ = drill
    wipe(db, a.id, store)
    monkeypatch.setenv("DATABASE_MIGRATION_URL", db.owner_dsn)  # type: ignore[attr-defined]
    get_settings.cache_clear()
    monkeypatch.setattr("sys.stdin", io.StringIO(NEW_PASSWORD + "\n"))
    argv = ["restore-tenant", "--backup", str(out), "--slug", "drill-a", "--by", "cli-test",
            "--reactivate-owner", a.email, "--owner-password-stdin"]  # fmt: skip
    assert NEW_PASSWORD not in " ".join(argv)
    assert ops.main(argv) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["tenant_id"] == str(a.id) and NEW_PASSWORD not in json.dumps(shown)
    async with signed_in(a.email, NEW_PASSWORD) as c:
        assert (await c.get("/api/auth/me")).status_code == 200


async def test_nothing_is_ever_restored_over_a_business_that_still_has_data(
    drill, db: Database, store: Path
):
    a, _, out, _ = drill
    before = manifest(db, a.id, store)
    with pytest.raises(BackupError, match="still has data"):
        restore(db, out, store)
    assert manifest(db, a.id, store) == before
    wipe(db, a.id, store)
    # rows are gone but a stray file is not: also refused
    (store / "tenants" / str(a.id)).mkdir(parents=True)
    (store / "tenants" / str(a.id) / "stray").write_bytes(b"x")
    with pytest.raises(BackupError, match="stored files"):
        restore(db, out, store)
    with pytest.raises(BackupError, match="no business"):
        ops.restore_tenant(db.owner_dsn, out, "nobody", store, by="op")  # type: ignore[attr-defined]


async def test_a_restore_that_fails_part_way_changes_nothing_and_leaves_no_staged_files(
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
        restore(db, out, store)
    assert len(calls) == 5
    assert manifest(db, a.id, store)["tables"] == {}  # still nothing: not half of it
    assert not (store / "tenants" / str(a.id)).exists()
    assert [
        p for p in (store / "tenants").glob(".restore*")
    ] == []  # the checked copies were removed
    assert manifest(db, b.id, store) == b_before
    assert disabled_triggers(db) == 0 and scratch_databases(db) == []
    monkeypatch.setattr(ops, "_copy", real)  # the fault is gone: the same restore now succeeds
    restore(db, out, store)
    assert manifest(db, a.id, store)["audit"]["chain_intact"] is True


async def test_a_bad_file_in_the_backup_stops_the_restore_before_the_database_is_touched(
    drill, db: Database, store: Path, tmp_path: Path
):
    a, _, out, _ = drill
    wipe(db, a.id, store)
    bad = tmp_path / "bad-file"
    shutil.copytree(out, bad)
    victim = next(p for p in (bad / "documents" / "tenants" / str(a.id)).rglob("*") if p.is_file())
    victim.write_bytes(b"not what was backed up")
    # (signed: the manifest and dump are untouched; only a stored file changed, which the fingerprint catches)
    with pytest.raises(BackupError, match="not intact"):
        restore(db, bad, store)
    assert (
        manifest(db, a.id, store)["tables"] == {} and not (store / "tenants" / str(a.id)).exists()
    )


# ------------------------------------------------------------------------------ trust in the backup


def sign(out: Path, key: str = KEY) -> None:
    dump = hashlib.sha256((out / "database.dump").read_bytes()).hexdigest()
    (out / "database.dump.sha256").write_text(dump + "\n", encoding="utf-8")
    (out / "signature.hmac").write_text(
        ops._signature(key.encode(), dump, (out / "manifest.json").read_bytes()) + "\n",
        encoding="utf-8",
    )


async def test_a_damaged_or_changed_backup_is_refused(
    drill, db: Database, store: Path, tmp_path: Path
):
    a, _, out, _ = drill
    # a flipped byte in the dump: it no longer matches its checksum
    damaged = tmp_path / "damaged"
    shutil.copytree(out, damaged)
    data = bytearray((damaged / "database.dump").read_bytes())
    data[len(data) // 2] ^= 0xFF
    (damaged / "database.dump").write_bytes(bytes(data))
    with pytest.raises(BackupError, match="damaged"):
        ops.verify(db.owner_dsn, damaged)  # type: ignore[attr-defined]
    # a manifest changed after the backup was made: the signature no longer matches
    lie = tmp_path / "lie"
    shutil.copytree(out, lie)
    m = json.loads((lie / "manifest.json").read_text(encoding="utf-8"))
    m["businesses"]["drill-a"]["tables"]["audit_log"]["md5"] = "0" * 32
    (lie / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(BackupError, match="signature does not match"):
        ops.verify(db.owner_dsn, lie)  # type: ignore[attr-defined]
    wipe(db, a.id, store)
    with pytest.raises(BackupError, match="signature does not match"):
        restore(db, lie, store)
    # someone with the store but not the key re-signs it with a key of their own: still refused
    forged = tmp_path / "forged"
    shutil.copytree(lie, forged)
    sign(forged, key="the attacker's own key")
    with pytest.raises(BackupError, match="signature does not match"):
        restore(db, forged, store)
    assert manifest(db, a.id, store)["tables"] == {}  # refused before anything was written


async def test_a_manifest_that_lies_is_caught_even_when_the_operator_trusts_the_store(
    drill, db: Database, store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """An installation that has NO signing key may be told to trust an unsigned backup (it may be one made before
    signing was set up); even then the manifest has to agree with the dump."""
    a, _, out, _ = drill
    lie = tmp_path / "lie-unsigned"
    shutil.copytree(out, lie)
    (lie / "signature.hmac").unlink()
    monkeypatch.setenv("BACKUP_SIGNING_KEY", "")
    get_settings.cache_clear()
    m = json.loads((lie / "manifest.json").read_text(encoding="utf-8"))
    m["businesses"]["drill-a"]["tables"]["audit_log"]["md5"] = "0" * 32
    (lie / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(BackupError, match="does not match its own manifest"):
        ops.verify(db.owner_dsn, lie, allow_unsigned=True)  # type: ignore[attr-defined]
    wipe(db, a.id, store)
    with pytest.raises(BackupError, match="not intact"):
        restore(db, lie, store, allow_unsigned=True)
    assert manifest(db, a.id, store)["tables"] == {}


async def test_removing_the_signature_does_not_downgrade_a_backup_while_this_installation_signs(
    drill, db: Database, store: Path, tmp_path: Path
):
    a, _, out, _ = drill
    stripped = tmp_path / "stripped"
    shutil.copytree(out, stripped)
    (stripped / "signature.hmac").unlink()
    for allow in (
        False,
        True,
    ):  # even "I trust where it was kept" cannot excuse a missing signature here
        with pytest.raises(BackupError, match="no signature but this installation signs"):
            ops.verify(db.owner_dsn, stripped, allow_unsigned=allow)  # type: ignore[attr-defined]
    wipe(db, a.id, store)
    with pytest.raises(BackupError, match="no signature but this installation signs"):
        restore(db, stripped, store, allow_unsigned=True)
    assert manifest(db, a.id, store)["tables"] == {}


def test_a_file_name_that_leaves_the_business_directory_is_never_staged(tmp_path: Path):
    tenant = uuid.uuid4()
    src = tmp_path / "backup" / "tenants" / str(tenant)
    src.mkdir(parents=True)
    store = tmp_path / "store"
    (store / "tenants").mkdir(parents=True)
    (tmp_path / "backup" / "evil").write_bytes(b"x")
    digest = hashlib.sha256(b"x").hexdigest()
    for rel in ("../../evil", "../evil", "/etc/passwd", "a/../../b", ""):
        with pytest.raises(BackupError, match="leaves the business|could not be staged"):
            ops._stage_files(tmp_path / "backup", store, tenant, {"files": {rel: digest}})
        assert [p for p in (store / "tenants").glob(".restore*")] == []  # nothing is left behind
    assert not (store / "evil").exists() and not (tmp_path / "evil").exists()


async def test_an_unsigned_backup_is_refused_unless_the_operator_says_to_trust_where_it_was_kept(
    db: Database, store: Path, tmp_path: Path, monkeypatch
):
    a = await make_business(db, "drill-a", "Drill Alpha Ltd.")
    monkeypatch.setenv("BACKUP_SIGNING_KEY", "")
    get_settings.cache_clear()
    out = tmp_path / "unsigned"
    assert ops.backup(db.owner_dsn, store, out)["signed"] is False  # type: ignore[attr-defined]
    assert not (out / "signature.hmac").exists()
    with pytest.raises(BackupError, match="not signed"):
        ops.verify(db.owner_dsn, out)  # type: ignore[attr-defined]
    wipe(db, a.id, store)
    with pytest.raises(BackupError, match="not signed"):
        restore(db, out, store)
    assert ops.verify(db.owner_dsn, out, allow_unsigned=True)["signed"] is False  # type: ignore[attr-defined]
    restore(db, out, store, allow_unsigned=True)
    assert manifest(db, a.id, store)["audit"]["chain_intact"] is True
    # a signed backup needs its key to be checked at all
    signed = tmp_path / "signed"
    monkeypatch.setenv("BACKUP_SIGNING_KEY", KEY)
    get_settings.cache_clear()
    ops.backup(db.owner_dsn, store, signed)  # type: ignore[attr-defined]
    monkeypatch.setenv("BACKUP_SIGNING_KEY", "")
    get_settings.cache_clear()
    with pytest.raises(BackupError, match="set BACKUP_SIGNING_KEY"):
        ops.verify(db.owner_dsn, signed)  # type: ignore[attr-defined]


async def test_a_dump_that_cannot_be_restored_leaves_no_scratch_database_behind(
    drill, db: Database, tmp_path: Path
):
    _, _, out, _ = drill
    junk = tmp_path / "junk"
    shutil.copytree(out, junk)
    (junk / "database.dump").write_bytes(b"this is not a PostgreSQL dump at all")
    sign(
        junk
    )  # (checksum and signature agree with the junk: the only thing wrong is that it cannot restore)
    with pytest.raises(BackupError, match=r"pg_restore(.exe)? failed"):
        ops.verify(db.owner_dsn, junk)  # type: ignore[attr-defined]
    assert scratch_databases(db) == []  # the database holding every business's data was dropped


async def test_a_business_deleted_for_good_cannot_be_restored(drill, db: Database, store: Path):
    a, _, out, _ = drill
    from govbid.tenancy import lifecycle

    from .test_tenancy_lifecycle import backdate

    await lifecycle.terminate_tenant(a.id, by="staff:x", reason="left", export_confirmed_by="o")
    backdate(db, a.id)
    await lifecycle.delete_due()
    with pytest.raises(BackupError, match="deleted for good"):
        restore(db, out, store)
    assert manifest(db, a.id, store)["tables"] == {}
    assert not (store / "tenants" / str(a.id)).exists()
    assert [p for p in (store / "tenants").glob(".restore*")] == []
