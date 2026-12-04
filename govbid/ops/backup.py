"""Backup, and restoring ONE business from a backup without touching any other.

    python -m govbid.ops.backup backup  --out /backups/2026-03-01        # the whole database and the document store
    python -m govbid.ops.backup verify  --backup /backups/2026-03-01     # does the backup restore at all?
    python -m govbid.ops.backup restore-tenant --backup /backups/2026-03-01 --slug acme --by you@example.com \\
                                               [--reactivate-owner owner@acme.example --owner-password-stdin]

These run as the TABLE OWNER (``DATABASE_MIGRATION_URL``): they read and write across businesses, which the
application role is built never to do. They are operator tools, never reachable from the web application.

What a backup is: ``pg_dump`` of the database (custom format) taken from ONE snapshot, a copy of the document
store, a manifest of every business (for each table that carries the business's id, its row count and a checksum of
its rows; for each stored file its checksum; the tip of its audit chain), and a signature over the dump and the
manifest made with ``BACKUP_SIGNING_KEY`` (keep that key OFF the backup store: anyone who can write the store but
does not hold the key cannot make a backup that restores).

What restoring one business does (it lost or damaged its data; the others are fine and have kept working since):

  1. check the signature, restore the dump into a scratch database next to the live one (nothing live is touched)
     and check the business's manifest in it;
  2. refuse if the business still has any data or files in the live database (nothing is ever overwritten);
  3. copy its files into a staging directory and check every one against its checksum;
  4. in ONE transaction on the live database, copy only that business's rows across (children after parents, history
     guards set aside for the length of the transaction only), put its access and in-flight work in the safe state
     below, check the result equals the backup's manifest (and that no other business's row count moved), or roll
     everything back and remove the staged files;
  5. move the staged files into place.

A restore never brings back ACCESS or IN-FLIGHT WORK. A backup is a picture of an earlier moment: since then a person
may have been deactivated, a grant revoked, a password rotated, a bid sent. So:

  * sessions, support grants and second factors (with their recovery codes) are not restored at all: everyone sets up
    a fresh factor at their next sign-in;
  * every restored user comes back DEACTIVATED with an unusable password, and the release permission is taken away from
    everyone; only the ONE owner the operator names comes back, with a NEW password the operator supplies;
  * the business comes back with its kill switch ON and dry-run ON, with every channel disabled, its jobs cancelled,
    its WhatsApp numbers un-verified, and an item for a person on every bid whose final approval was given but whose
    send is not in the restored data (it may already have gone: look in the sending mailbox before releasing it again);
  * all of it is written, in words, to the business's own audit trail and the platform's.

The owner then turns the business back on deliberately, after looking.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb

SKIP_TABLES = (
    "tenants",
    "platform_audit_log",
)  # the business's own row, and the platform's trail about it
# Access, not data: never restored (a session or a grant from the past must not come back to life; and neither may a
# second factor: a recovery code spent after the backup would be good again, the replay counter would roll back, and
# the person may have replaced the device since). Everyone sets up a fresh factor at their next sign-in.
ACCESS_TABLES = ("sessions", "support_grants", "user_mfa", "user_recovery_codes")
# Columns a restore sets afresh (who may sign in, what may run), so they are left out of the fingerprint comparison.
VOLATILE_COLUMNS: dict[str, list[str]] = {
    "users": [
        "is_active", "failed_attempts", "locked_until", "last_login_at", "can_release", "password_hash",
    ],
    "system_controls": ["kill_switch", "dry_run", "updated_at", "updated_by"],
    "tenant_channels": ["enabled", "updated_at", "updated_by"],
    "whatsapp_numbers": ["verified_at", "verified_by"],
    "jobs": [
        "status", "locked_by", "lease_expires_at", "finished_at", "outcome", "last_error", "result",
        "updated_at",
    ],
}  # fmt: skip
UNUSABLE_PASSWORD = "!restored-no-password"  # noqa: S105 - a marker that is not a valid hash: nothing verifies against it
SSL_OPTIONS = {
    "sslmode": "PGSSLMODE", "sslrootcert": "PGSSLROOTCERT", "sslcert": "PGSSLCERT", "sslkey": "PGSSLKEY",
    "sslcrl": "PGSSLCRL", "connect_timeout": "PGCONNECT_TIMEOUT",
}  # fmt: skip


class BackupError(RuntimeError):
    """The backup or the restore cannot be trusted. The message says why."""


# ------------------------------------------------------------------------------ the tools


def _bin(name: str) -> str:
    """``pg_dump`` / ``pg_restore``: from PG_BIN_DIR when set, otherwise from the PATH."""
    from govbid.config import get_settings

    folder = get_settings().PG_BIN_DIR
    for candidate in [Path(folder) / name, Path(folder) / f"{name}.exe"] if folder else []:
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if not found:
        raise BackupError(
            f"{name} was not found: install the PostgreSQL client tools or set PG_BIN_DIR"
        )
    return found


def _pg_env(dsn: str, database: str | None = None) -> dict[str, str]:
    """The connection as environment variables, so a password is never on a command line. The TLS options of the
    connection string are passed on too, so the tools verify the server exactly as the application does."""
    parts = conninfo_to_dict(dsn)
    from govbid.config import process_environment

    env = process_environment()
    for key, var in (
        ("host", "PGHOST"),
        ("port", "PGPORT"),
        ("user", "PGUSER"),
        ("password", "PGPASSWORD"),
        *SSL_OPTIONS.items(),
    ):
        if parts.get(key):
            env[var] = str(parts[key])
    env["PGDATABASE"] = database or str(parts.get("dbname") or "postgres")
    return env


def _run(args: list[str], env: dict[str, str]) -> None:
    # a list of arguments, no shell; the program is pg_dump / pg_restore found by _bin(), the arguments are ours
    done = subprocess.run(args, env=env, capture_output=True, text=True, check=False)  # noqa: S603
    if done.returncode != 0:
        raise BackupError(
            f"{Path(args[0]).name} failed: {(done.stderr or done.stdout).strip()[:600]}"
        )


def _signing_key() -> bytes:
    from govbid.config import get_settings

    return get_settings().BACKUP_SIGNING_KEY.encode("utf-8")


def _signature(key: bytes, dump_sha256: str, manifest_bytes: bytes) -> str:
    return hmac.new(
        key, dump_sha256.encode("ascii") + b"\n" + manifest_bytes, hashlib.sha256
    ).hexdigest()


# ------------------------------------------------------------------------------ what is in a business


def tenant_tables(conn: psycopg.Connection) -> list[str]:
    """Every table that carries a tenant_id (found from the catalogue, so a new table is covered), in an order
    where a table comes AFTER every table it points at (parents first)."""
    names = [
        r[0]
        for r in conn.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public' "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped "
            "WHERE c.relkind = 'r' AND c.relname <> ALL(%s) ORDER BY c.relname",
            (list(SKIP_TABLES),),
        )
    ]
    edges = {
        (r[0], r[1])
        for r in conn.execute(
            "SELECT child.relname, parent.relname FROM pg_constraint k "
            "JOIN pg_class child ON child.oid = k.conrelid JOIN pg_class parent ON parent.oid = k.confrelid "
            "WHERE k.contype = 'f' AND k.conrelid <> k.confrelid"
        )
    }
    ordered: list[str] = []
    remaining = set(names)
    while remaining:
        ready = sorted(t for t in remaining if not any(c == t and p in remaining for c, p in edges))
        if not ready:
            raise BackupError(f"cannot order the tables {sorted(remaining)}: a foreign-key cycle")
        ordered += ready
        remaining -= set(ready)
    return ordered


def restorable_tables(conn: psycopg.Connection) -> list[str]:
    """The tables a restore puts back: the business's data, not its access."""
    return [t for t in tenant_tables(conn) if t not in ACCESS_TABLES]


def _columns(conn: psycopg.Connection, table: str) -> list[str]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = %s AND is_generated = 'NEVER' ORDER BY ordinal_position",
            (table,),
        )
    ]


def table_fingerprint(conn: psycopg.Connection, table: str, tenant: uuid.UUID) -> dict[str, Any]:
    """Row count and a checksum of the rows' exact text, whatever order they are read in."""
    drop = VOLATILE_COLUMNS.get(table, [])
    row = conn.execute(
        sql.SQL(
            "SELECT count(*), coalesce(md5(string_agg((to_jsonb(x) - %s::text[])::text, E'\\n' "
            "ORDER BY (to_jsonb(x) - %s::text[])::text)), '') FROM {} x WHERE tenant_id = %s"
        ).format(sql.Identifier(table)),
        (drop, drop, tenant),
    ).fetchone()
    return {"rows": row[0], "md5": row[1]}


def file_fingerprints(store: Path, tenant: uuid.UUID) -> dict[str, Any]:
    root = store / "tenants" / str(tenant)
    files: dict[str, str] = {}
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            if p.is_file():
                files[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return {"count": len(files), "files": files}


def tenant_manifest(conn: psycopg.Connection, tenant: uuid.UUID, store: Path) -> dict[str, Any]:
    """Everything that says what this business has, comparable between a backup and a live database."""
    tables = {}
    for t in restorable_tables(conn):
        fp = table_fingerprint(conn, t, tenant)
        if fp["rows"]:
            tables[t] = fp
    tip = conn.execute(
        "SELECT seq, row_hash FROM audit_log WHERE tenant_id = %s ORDER BY seq DESC LIMIT 1",
        (tenant,),
    ).fetchone()
    broken = conn.execute("SELECT count(*) FROM audit_log_verify_chain(%s)", (tenant,)).fetchone()[
        0
    ]
    return {
        "tenant_id": str(tenant),
        "tables": tables,
        "audit": {"tip_seq": tip[0] if tip else 0, "tip_hash": tip[1] if tip else None, "chain_intact": broken == 0},
        "files": file_fingerprints(store, tenant),
    }  # fmt: skip


def _differences(want: dict[str, Any], got: dict[str, Any]) -> list[str]:
    out = []
    for t in sorted(set(want["tables"]) | set(got["tables"])):
        if want["tables"].get(t) != got["tables"].get(t):
            out.append(f"table {t}: backup {want['tables'].get(t)} / now {got['tables'].get(t)}")
    if want["audit"] != got["audit"]:
        out.append(f"audit chain: backup {want['audit']} / now {got['audit']}")
    if want["files"] != got["files"]:
        a, b = want["files"]["files"], got["files"]["files"]
        out.append(
            f"files: {len(set(a) ^ set(b))} missing or extra, {sum(1 for k in a if k in b and a[k] != b[k])} changed"
        )
    return out


# ------------------------------------------------------------------------------ backup


def backup(owner_dsn: str, store: Path, out: Path) -> dict[str, Any]:
    """Dump the database, copy the document store, write the manifest and sign it. ``out`` must not exist yet.

    The dump and the manifest come from ONE database snapshot (``pg_dump --snapshot``), so a business that is busy
    while the backup runs is still described exactly by what the dump holds."""
    if out.exists():
        raise BackupError(f"{out} already exists: a backup is never written over another")
    out.mkdir(parents=True)
    manifests: dict[str, Any] = {}
    with psycopg.connect(owner_dsn) as snap:
        snap.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        snap.read_only = True
        snapshot = snap.execute("SELECT pg_export_snapshot()").fetchone()[0]
        _run(
            [
                _bin("pg_dump"), "--format=custom", "--no-owner", f"--snapshot={snapshot}",
                f"--file={out / 'database.dump'}",
            ],
            _pg_env(owner_dsn),
        )  # fmt: skip
        # the files are copied AFTER the snapshot, so every file a row in the dump points at is there (immutable,
        # content-addressed files may be added meanwhile, which is harmless)
        if store.is_dir():
            shutil.copytree(store, out / "documents")
        else:
            (out / "documents").mkdir()
        for tid, slug, status in snap.execute(
            "SELECT id, slug, status FROM tenants WHERE status <> 'deleted' ORDER BY slug"
        ).fetchall():
            manifests[slug] = {"status": status, **tenant_manifest(snap, tid, out / "documents")}
    body = {
        "tool": "govbid.ops.backup",
        "format": 3,
        "taken_at": datetime.now(UTC).isoformat(),
        "businesses": manifests,
    }
    manifest_bytes = json.dumps(body, indent=1, sort_keys=True).encode("utf-8")
    (out / "manifest.json").write_bytes(manifest_bytes)
    digest = hashlib.sha256((out / "database.dump").read_bytes()).hexdigest()
    (out / "database.dump.sha256").write_text(digest + "\n", encoding="utf-8")
    key = _signing_key()
    if key:
        (out / "signature.hmac").write_text(
            _signature(key, digest, manifest_bytes) + "\n", encoding="utf-8"
        )
    return {**body, "signed": bool(key)}


def _check_backup(path: Path, *, allow_unsigned: bool = False) -> dict[str, Any]:
    for name in ("database.dump", "database.dump.sha256", "manifest.json", "documents"):
        if not (path / name).exists():
            raise BackupError(f"{path} is not a backup: {name} is missing")
    want = (path / "database.dump.sha256").read_text(encoding="utf-8").strip()
    actual = hashlib.sha256((path / "database.dump").read_bytes()).hexdigest()
    if actual != want:
        raise BackupError("the dump does not match its checksum: the backup is damaged")
    manifest_bytes = (path / "manifest.json").read_bytes()
    signature = path / "signature.hmac"
    if signature.exists():
        key = _signing_key()
        if not key:
            raise BackupError("this backup is signed: set BACKUP_SIGNING_KEY to check it")
        expected = _signature(key, actual, manifest_bytes)
        if not hmac.compare_digest(expected, signature.read_text(encoding="utf-8").strip()):
            raise BackupError(
                "the signature does not match: the backup was changed since it was made, or it was made with another key"
            )
    elif _signing_key():
        # This installation signs its backups, so a backup with no signature is not one of ours: someone took the
        # signature away. --allow-unsigned is for backups made before signing was set up, never for this.
        raise BackupError(
            "this backup has no signature but this installation signs its backups: it is not one of ours, or the "
            "signature was removed. --allow-unsigned does not apply while BACKUP_SIGNING_KEY is set"
        )
    elif not allow_unsigned:
        raise BackupError(
            "this backup is not signed, so nothing proves it is the one that was made: anyone who can write to the "
            "backup store could have changed it. Set BACKUP_SIGNING_KEY for new backups, or pass --allow-unsigned "
            "if you trust where it has been kept"
        )
    return json.loads(manifest_bytes)


def _scratch(owner_dsn: str, dump: Path) -> tuple[str, str]:
    """Restore the dump into a new, empty database next to the live one. Returns (scratch dsn, name).
    If the restore fails the scratch database is dropped (it holds every business's data)."""
    name = f"restore_check_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(owner_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        _run(
            [_bin("pg_restore"), "--no-owner", "--exit-on-error", f"--dbname={name}", str(dump)],
            _pg_env(owner_dsn, name),
        )
    except BaseException:
        _drop(owner_dsn, name)
        raise
    return make_conninfo(owner_dsn, dbname=name), name


def _drop(owner_dsn: str, name: str) -> None:
    with psycopg.connect(owner_dsn, autocommit=True) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


def verify(owner_dsn: str, path: Path, *, allow_unsigned: bool = False) -> dict[str, Any]:
    """Prove a backup restores: restore it into a scratch database and check every business against its manifest."""
    manifest = _check_backup(path, allow_unsigned=allow_unsigned)
    scratch_dsn, name = _scratch(owner_dsn, path / "database.dump")
    try:
        problems: dict[str, list[str]] = {}
        with psycopg.connect(scratch_dsn) as conn:
            for slug, want in manifest["businesses"].items():
                got = tenant_manifest(conn, uuid.UUID(want["tenant_id"]), path / "documents")
                diff = _differences(want, got)
                if diff:
                    problems[slug] = diff
        if problems:
            raise BackupError(f"the backup does not match its own manifest: {problems}")
        return {
            "businesses": len(manifest["businesses"]),
            "restores": True,
            "signed": (path / "signature.hmac").exists(),
        }
    finally:
        _drop(owner_dsn, name)


# ------------------------------------------------------------------------------ restore one business


def restore_tenant(
    owner_dsn: str,
    path: Path,
    slug: str,
    store: Path,
    *,
    by: str,
    reactivate_owner: str | None = None,
    owner_password: str | None = None,
    allow_unsigned: bool = False,
) -> dict[str, Any]:
    """Put ONE business's data back from a backup. See the module's description for the steps.

    ``by`` is the operator doing it (written to both audit trails). ``reactivate_owner`` is the email of the one
    owner who may sign in afterwards, with ``owner_password`` as their NEW password (the backup's is not trusted);
    everyone else comes back deactivated with no usable password."""
    from govbid.auth.passwords import WeakPassword, hash_password

    if not (by or "").strip():
        raise BackupError("say who is doing the restore (--by): it is written to the audit trails")
    owner_hash = None
    if reactivate_owner:
        if not owner_password:
            raise BackupError("give the owner a new password: the backup's password is not trusted")
        try:
            owner_hash = hash_password(owner_password)
        except WeakPassword as exc:
            raise BackupError(f"the new password is not acceptable: {exc}") from None
    elif owner_password:
        raise BackupError("a password was given but no owner to give it to (--reactivate-owner)")
    manifest = _check_backup(path, allow_unsigned=allow_unsigned)
    if slug not in manifest["businesses"]:
        raise BackupError(f"the backup has no business {slug!r}")
    want = manifest["businesses"][slug]
    tenant = uuid.UUID(want["tenant_id"])
    scratch_dsn, name = _scratch(owner_dsn, path / "database.dump")
    staged: Path | None = None
    try:
        with psycopg.connect(scratch_dsn) as src, psycopg.connect(owner_dsn) as live:
            # the copy of the business inside the backup is what the backup said it was
            problems = _differences(want, tenant_manifest(src, tenant, path / "documents"))
            if problems:
                raise BackupError(f"the backup of {slug} is not intact: {problems}")
            # never write over anything
            everything = tenant_tables(live)
            tables = restorable_tables(live)
            there = [
                t
                for t in everything
                if live.execute(
                    sql.SQL("SELECT 1 FROM {} WHERE tenant_id = %s LIMIT 1").format(
                        sql.Identifier(t)
                    ),
                    (tenant,),
                ).fetchone()
            ]
            if there:
                raise BackupError(
                    f"{slug} still has data in {', '.join(there)}: nothing is restored over it"
                )
            if (store / "tenants" / str(tenant)).exists():
                raise BackupError(f"{slug} still has stored files: nothing is restored over them")
            live.commit()  # (the reads above are over; the restore below is one transaction of its own)
            # the files first, into a staging directory and checked, so a problem with them stops everything BEFORE
            # the database is touched
            staged = _stage_files(path / "documents", store, tenant, want["files"])
            try:
                with live.transaction():
                    # one picture of everyone else's rows for the whole transaction
                    live.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    others_before = _others(live, everything, tenant)
                    row = live.execute(
                        "SELECT status FROM tenants WHERE id = %s", (tenant,)
                    ).fetchone()
                    if row is None:
                        _copy(src, live, "tenants", "id", tenant)
                    elif row[0] == "deleted":
                        raise BackupError(f"{slug} was deleted for good: it cannot be restored")
                    guarded = [
                        r[0]
                        for r in live.execute(
                            "SELECT DISTINCT c.relname FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid "
                            "WHERE NOT g.tgisinternal AND c.relnamespace = 'public'::regnamespace "
                            "AND c.relname = ANY(%s) ORDER BY c.relname",
                            (tables,),
                        )
                    ]
                    for t in guarded:
                        live.execute(
                            sql.SQL("ALTER TABLE {} DISABLE TRIGGER USER").format(sql.Identifier(t))
                        )
                    for t in tables:
                        _copy(src, live, t, "tenant_id", tenant)
                    _make_safe(live, tenant, by.strip(), reactivate_owner, owner_hash)
                    for t in guarded:
                        live.execute(
                            sql.SQL("ALTER TABLE {} ENABLE TRIGGER USER").format(sql.Identifier(t))
                        )
                    _fix_sequences(live, tables)
                    got = tenant_manifest(
                        live, tenant, path / "documents"
                    )  # (files are checked after they are put back)
                    got["files"] = want["files"]
                    problems = _differences(want, got)
                    if problems:
                        raise BackupError(f"the restored rows do not match the backup: {problems}")
                    if _others(live, everything, tenant) != others_before:
                        raise BackupError("another business's rows changed during the restore")
                    held = _flag_unsent_approvals(live, tenant, by.strip())
                    note = {
                        "backup": path.name,
                        "backup_taken_at": manifest.get("taken_at"),
                        "restored_by": by.strip(),
                        "rows_restored": sum(v["rows"] for v in want["tables"].values()),
                        "sessions_restored": 0,
                        "support_grants_restored": 0,
                        "second_factors_restored": 0,
                        "users_deactivated": True,
                        "owner_reactivated": reactivate_owner,
                        "kill_switch_set": True,
                        "dry_run_set": True,
                        "channels_disabled": True,
                        "jobs_cancelled": True,
                        "whatsapp_numbers_unverified": True,
                        "bids_to_check_for_a_send": held,
                    }
                    live.execute(
                        "INSERT INTO audit_log (tenant_id, event_type, actor, subject, detail) "
                        "VALUES (%s, 'tenant', %s, 'restored_from_backup', %s)",
                        (tenant, f"operator:{by.strip()}", Jsonb(note)),
                    )
                    live.execute(
                        "INSERT INTO platform_audit_log (event_type, actor, tenant_id, subject, detail) "
                        "VALUES ('tenant', %s, %s, 'tenant_restored', %s)",
                        (f"operator:{by.strip()}", tenant, Jsonb(note)),
                    )
            except BackupError:
                raise
            except psycopg.Error as exc:
                raise BackupError(
                    f"the database refused the restore (nothing was changed): {exc}"
                ) from None
            people = [
                {"email": r[0], "role": r[1], "active": r[2]}
                for r in live.execute(
                    "SELECT email, role, is_active FROM users WHERE tenant_id = %s ORDER BY email",
                    (tenant,),
                )
            ]
        # the rows are committed: put the staged files where they belong (one rename)
        final = store / "tenants" / str(tenant)
        final.parent.mkdir(parents=True, exist_ok=True)
        waiting, staged = staged, None  # from here the staged files are kept, whatever happens
        try:
            os.replace(waiting, final)
        except OSError as exc:
            raise BackupError(
                f"the rows were restored but the files could not be moved into place: {exc}. They are checked and "
                f"waiting in {waiting}: move that directory to {final} by hand"
            ) from None
        return {
            "tenant_id": str(tenant),
            "tables": {t: v["rows"] for t, v in want["tables"].items()},
            "files": want["files"]["count"],
            "users": people,
            "bids_to_check_for_a_send": held,
            "access": (
                "No session or support grant was restored, every user came back deactivated with no usable "
                "password"
                + (f" except the owner {reactivate_owner}, who has the new password you gave" if reactivate_owner else "")
                + ". The business's kill switch is ON and dry-run is ON, its channels are disabled, its jobs are "
                "cancelled and its WhatsApp numbers are un-verified: its owner turns them back on deliberately, "
                f"after looking at the {len(held)} bid(s) that may already have been sent."
            ),
        }  # fmt: skip
    finally:
        if staged is not None:
            shutil.rmtree(staged, ignore_errors=True)
        _drop(owner_dsn, name)


def _stage_files(source: Path, store: Path, tenant: uuid.UUID, files: dict[str, Any]) -> Path:
    """Copy the business's files into a staging directory beside the store and check every one against its checksum.
    Nothing is written into the real store; a bad file removes the staging directory and stops the restore."""
    root_src = source / "tenants" / str(tenant)
    staging = store / "tenants" / f".restore-{tenant}-{uuid.uuid4().hex[:8]}"
    staging.mkdir(parents=True)
    try:
        for rel, digest in files["files"].items():
            parts = Path(rel).parts
            if Path(rel).is_absolute() or rel.startswith(("/", "\\")) or ".." in parts or not parts:
                raise BackupError(
                    f"the backup lists a file name that leaves the business's directory: {rel!r}"
                )
            data = (root_src / rel).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise BackupError(f"stored file {rel} in the backup does not match its checksum")
            target = staging / rel
            if staging.resolve() not in target.resolve().parents:
                raise BackupError(
                    f"the backup lists a file name that leaves the business's directory: {rel!r}"
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    except BaseException as exc:
        shutil.rmtree(staging, ignore_errors=True)
        if isinstance(exc, (OSError, KeyError)):
            raise BackupError(f"the business's files could not be staged: {exc}") from None
        raise
    return staging


def _copy(
    src: psycopg.Connection, dst: psycopg.Connection, table: str, key: str, tenant: uuid.UUID
) -> None:
    cols = sql.SQL(", ").join(sql.Identifier(c) for c in _columns(src, table))
    out = sql.SQL("COPY (SELECT {cols} FROM {t} WHERE {k} = {v}) TO STDOUT (FORMAT BINARY)").format(
        cols=cols, t=sql.Identifier(table), k=sql.Identifier(key), v=sql.Literal(str(tenant))
    )
    inn = sql.SQL("COPY {t} ({cols}) FROM STDIN (FORMAT BINARY)").format(
        t=sql.Identifier(table), cols=cols
    )
    with src.cursor().copy(out) as source, dst.cursor().copy(inn) as target:
        for block in source:
            target.write(block)


def _make_safe(
    live: psycopg.Connection,
    tenant: uuid.UUID,
    by: str,
    reactivate_owner: str | None,
    owner_hash: str | None,
) -> None:
    """Everything that decides who may sign in and what may run, put in its safest state (see the module's text)."""
    live.execute(
        "UPDATE users SET is_active = false, failed_attempts = 0, locked_until = NULL, can_release = false, "
        "password_hash = %s WHERE tenant_id = %s",
        (UNUSABLE_PASSWORD, tenant),
    )
    if reactivate_owner:
        n = live.execute(
            "UPDATE users SET is_active = true, password_hash = %s WHERE tenant_id = %s AND role = 'owner' "
            "AND lower(email) = lower(%s)",
            (owner_hash, tenant, reactivate_owner.strip()),
        ).rowcount
        if n != 1:
            raise BackupError(
                f"{reactivate_owner!r} is not an owner of this business in the backup"
            )
    live.execute(
        "UPDATE system_controls SET kill_switch = true, dry_run = true, updated_by = %s WHERE tenant_id = %s",
        (f"restore:{by}", tenant),
    )
    live.execute(
        "UPDATE tenant_channels SET enabled = false, updated_by = %s WHERE tenant_id = %s",
        (f"restore:{by}", tenant),
    )
    live.execute(
        "UPDATE whatsapp_numbers SET verified_at = NULL, verified_by = NULL WHERE tenant_id = %s",
        (tenant,),
    )
    live.execute(
        "UPDATE jobs SET status = 'cancelled', locked_by = NULL, lease_expires_at = NULL, finished_at = now(), "
        "outcome = 'cancelled by a restore from backup', updated_at = now() "
        "WHERE tenant_id = %s AND status IN ('queued', 'running')",
        (tenant,),
    )


def _flag_unsent_approvals(live: psycopg.Connection, tenant: uuid.UUID, by: str) -> list[str]:
    """A bid whose final approval was given but whose send is not in the restored data may already have gone out
    after the backup. Put an item in front of a person for each (and the business is halted anyway)."""
    rows = live.execute(
        "SELECT DISTINCT a.rfp_id FROM approval_queue a WHERE a.tenant_id = %s AND a.checkpoint_type = 'submission' "
        "AND a.status = 'approved' AND NOT EXISTS (SELECT 1 FROM submissions s WHERE s.tenant_id = a.tenant_id "
        "AND s.approval_id = a.id AND s.status IN ('sent', 'rehearsed', 'cancelled', 'failed'))",
        (tenant,),
    ).fetchall()
    reason = (
        "This bid was approved for sending before a restore from backup, and the restored data does not show it "
        "sent. It MAY already have been delivered after the backup was taken. Look in the sending mailbox before "
        "releasing it again."
    )
    for (rfp_id,) in rows:
        live.execute(
            "INSERT INTO escalations (tenant_id, rfp_id, kind, reason, raised_by, detail) "
            "VALUES (%s, %s, 'submission_uncertain', %s, %s, %s) ON CONFLICT DO NOTHING",
            (tenant, rfp_id, reason, f"restore:{by}", Jsonb({"cause": "restore from backup"})),
        )
    return [str(r[0]) for r in rows]


def _fix_sequences(live: psycopg.Connection, tables: list[str]) -> None:
    """A restored row carries its own number; make the next new row's number come after it."""
    for t in tables:
        for (col,) in live.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = %s "
            "AND (column_default LIKE 'nextval(%%' OR is_identity = 'YES')",
            (t,),
        ).fetchall():
            seq = live.execute(
                "SELECT pg_get_serial_sequence(%s, %s)", (f"public.{t}", col)
            ).fetchone()[0]
            if seq:
                live.execute(
                    sql.SQL("SELECT setval(%s, greatest((SELECT coalesce(max({c}), 1) FROM {t}), "
                            "(SELECT last_value FROM {s})))").format(c=sql.Identifier(col), t=sql.Identifier(t), s=sql.SQL(seq)),
                    (seq,),
                )  # fmt: skip


def _others(conn: psycopg.Connection, tables: list[str], tenant: uuid.UUID) -> dict[str, int]:
    """Row counts of everyone else's data, to show the restore did not touch it."""
    return {
        t: conn.execute(sql.SQL("SELECT count(*) FROM {} WHERE tenant_id IS DISTINCT FROM %s").format(sql.Identifier(t)), (tenant,)).fetchone()[0]
        for t in tables
    }  # fmt: skip


# ------------------------------------------------------------------------------ command line


def main(argv: list[str] | None = None) -> int:
    from govbid.config import get_settings

    p = argparse.ArgumentParser(
        prog="python -m govbid.ops.backup", description=__doc__.split("\n\n")[0]
    )
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("backup", help="dump the database and copy the document store")
    b.add_argument("--out", required=True, type=Path)
    v = sub.add_parser(
        "verify", help="restore a backup into a scratch database and check every business"
    )
    v.add_argument("--backup", required=True, type=Path)
    v.add_argument("--allow-unsigned", action="store_true")
    r = sub.add_parser("restore-tenant", help="put one business's data back from a backup")
    r.add_argument("--backup", required=True, type=Path)
    r.add_argument("--slug", required=True)
    r.add_argument(
        "--by", required=True, help="who is doing the restore (written to the audit trails)"
    )
    r.add_argument(
        "--reactivate-owner", default=None, metavar="EMAIL",
        help="the one owner who may sign in afterwards (everyone else comes back deactivated)",
    )  # fmt: skip
    r.add_argument(
        "--owner-password-stdin", action="store_true",
        help="read that owner's NEW password from standard input (it is never taken from the command line)",
    )  # fmt: skip
    r.add_argument("--allow-unsigned", action="store_true")
    args = p.parse_args(argv)
    s = get_settings()
    owner, store = s.migration_database_url(), Path(s.DOCUMENT_STORE_DIR)
    try:
        if args.command == "backup":
            result: Any = backup(owner, store, args.out)
        elif args.command == "verify":
            result = verify(owner, args.backup, allow_unsigned=args.allow_unsigned)
        else:
            password = None
            if args.owner_password_stdin:
                password = (
                    sys.stdin.readline().rstrip("\n")
                    if not sys.stdin.isatty()
                    else getpass.getpass("New owner password: ")
                )
            result = restore_tenant(
                owner, args.backup, args.slug, store, by=args.by, reactivate_owner=args.reactivate_owner,
                owner_password=password, allow_unsigned=args.allow_unsigned,
            )  # fmt: skip
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
