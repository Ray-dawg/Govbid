"""Backup, and restoring ONE business from a backup without touching any other.

    python -m govbid.ops.backup backup  --out /backups/2026-03-01        # the whole database and the document store
    python -m govbid.ops.backup verify  --backup /backups/2026-03-01     # does the backup restore at all?
    python -m govbid.ops.backup restore-tenant --backup /backups/2026-03-01 --slug acme

These run as the TABLE OWNER (``DATABASE_MIGRATION_URL``): they read and write across businesses, which the
application role is built never to do. They are operator tools, never reachable from the web application.

What a backup is: ``pg_dump`` of the database (custom format), a copy of the document store, and a manifest of
every business: for each table that carries the business's id, its row count and a checksum of its rows, for
each stored file its checksum, and the tip of the business's audit chain.

What restoring one business does (a business lost or damaged its data; the others are fine and have kept
working since the backup):

  1. restore the dump into a scratch database next to the live one (nothing live is touched);
  2. check the business's manifest in the scratch copy against the manifest taken with the backup;
  3. refuse if the business still has any data in the live database (nothing is ever overwritten);
  4. in ONE transaction on the live database, copy only that business's rows across (children after parents,
     history guards set aside for the length of the transaction only), and check the live manifest equals the
     backup's, or roll everything back;
  5. put the business's files back, each checked against its checksum.

Rows that belong to other businesses, or to nobody (the shared tender data), are not read or written at step 4.

A restore never brings back ACCESS. A backup is a picture of an earlier moment: since then a person may have been
deactivated, a grant revoked, a session ended, a password changed. So the business's sessions and support
grants are not restored at all, and every restored user comes back DEACTIVATED, except the one owner the operator
names (``--reactivate-owner``, after confirming who they are some other way). That owner signs in and decides who
else comes back. The restore says so, in words, in the business's own audit trail and the platform's.
"""

from __future__ import annotations

import argparse
import hashlib
import json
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
# Access, not data: never restored (a session or a grant from the past must not come back to life).
ACCESS_TABLES = ("sessions", "support_grants")
# Columns that describe who may sign in right now: left out of the fingerprint, because a restore sets them anew.
VOLATILE_COLUMNS = {"users": ["is_active", "failed_attempts", "locked_until", "last_login_at"]}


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
    """The connection as environment variables, so a password is never on a command line."""
    parts = conninfo_to_dict(dsn)
    from govbid.config import process_environment

    env = process_environment()
    for key, var in (
        ("host", "PGHOST"),
        ("port", "PGPORT"),
        ("user", "PGUSER"),
        ("password", "PGPASSWORD"),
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
    """Dump the database, copy the document store, write the manifest. ``out`` must not exist yet."""
    if out.exists():
        raise BackupError(f"{out} already exists: a backup is never written over another")
    out.mkdir(parents=True)
    _run(
        [_bin("pg_dump"), "--format=custom", "--no-owner", f"--file={out / 'database.dump'}"],
        _pg_env(owner_dsn),
    )
    if store.is_dir():
        shutil.copytree(store, out / "documents")
    else:
        (out / "documents").mkdir()
    manifests: dict[str, Any] = {}
    with psycopg.connect(owner_dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for tid, slug, status in conn.execute(
            "SELECT id, slug, status FROM tenants WHERE status <> 'deleted' ORDER BY slug"
        ):
            manifests[slug] = {"status": status, **tenant_manifest(conn, tid, out / "documents")}
    body = {
        "tool": "govbid.ops.backup",
        "format": 2,
        "taken_at": datetime.now(UTC).isoformat(),
        "businesses": manifests,
    }
    (out / "manifest.json").write_text(json.dumps(body, indent=1, sort_keys=True), encoding="utf-8")
    digest = hashlib.sha256((out / "database.dump").read_bytes()).hexdigest()
    (out / "database.dump.sha256").write_text(digest + "\n", encoding="utf-8")
    return body


def _check_backup(path: Path) -> dict[str, Any]:
    for name in ("database.dump", "database.dump.sha256", "manifest.json", "documents"):
        if not (path / name).exists():
            raise BackupError(f"{path} is not a backup: {name} is missing")
    want = (path / "database.dump.sha256").read_text(encoding="utf-8").strip()
    if hashlib.sha256((path / "database.dump").read_bytes()).hexdigest() != want:
        raise BackupError("the dump does not match its checksum: the backup is damaged")
    return json.loads((path / "manifest.json").read_text(encoding="utf-8"))


def _scratch(owner_dsn: str, dump: Path) -> tuple[str, str]:
    """Restore the dump into a new, empty database next to the live one. Returns (scratch dsn, name)."""
    name = f"restore_check_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(owner_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    _run(
        [_bin("pg_restore"), "--no-owner", "--exit-on-error", f"--dbname={name}", str(dump)],
        _pg_env(owner_dsn, name),
    )
    return make_conninfo(owner_dsn, dbname=name), name


def _drop(owner_dsn: str, name: str) -> None:
    with psycopg.connect(owner_dsn, autocommit=True) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )


def verify(owner_dsn: str, path: Path) -> dict[str, Any]:
    """Prove a backup restores: restore it into a scratch database and check every business against its manifest."""
    manifest = _check_backup(path)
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
        return {"businesses": len(manifest["businesses"]), "restores": True}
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
) -> dict[str, Any]:
    """Put ONE business's data back from a backup. See the module's description for the steps.

    ``by`` is the operator doing it (it is written to both audit trails). ``reactivate_owner`` is the email of
    the one owner who may sign in afterwards; everyone else comes back deactivated."""
    if not (by or "").strip():
        raise BackupError("say who is doing the restore (--by): it is written to the audit trails")
    manifest = _check_backup(path)
    if slug not in manifest["businesses"]:
        raise BackupError(f"the backup has no business {slug!r}")
    want = manifest["businesses"][slug]
    tenant = uuid.UUID(want["tenant_id"])
    scratch_dsn, name = _scratch(owner_dsn, path / "database.dump")
    try:
        with psycopg.connect(scratch_dsn) as src, psycopg.connect(owner_dsn) as live:
            # 2. the copy of the business inside the backup is what the backup said it was
            problems = _differences(want, tenant_manifest(src, tenant, path / "documents"))
            if problems:
                raise BackupError(f"the backup of {slug} is not intact: {problems}")
            # 3. never write over anything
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
            others_before = _others(live, everything, tenant)
            # 4. the rows, in one transaction
            try:
                with live.transaction():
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
                            "WHERE NOT g.tgisinternal AND c.relnamespace = 'public'::regnamespace AND c.relname = ANY(%s)",
                            (tables,),
                        )
                    ]
                    for t in guarded:
                        live.execute(
                            sql.SQL("ALTER TABLE {} DISABLE TRIGGER USER").format(sql.Identifier(t))
                        )
                    for t in tables:
                        _copy(src, live, t, "tenant_id", tenant)
                    # access does not come back: everyone is deactivated; only the named owner may be let in
                    live.execute(
                        "UPDATE users SET is_active = false, failed_attempts = 0, locked_until = NULL "
                        "WHERE tenant_id = %s",
                        (tenant,),
                    )
                    if reactivate_owner:
                        n = live.execute(
                            "UPDATE users SET is_active = true WHERE tenant_id = %s AND role = 'owner' "
                            "AND lower(email) = lower(%s)",
                            (tenant, reactivate_owner.strip()),
                        ).rowcount
                        if n != 1:
                            raise BackupError(
                                f"{reactivate_owner!r} is not an owner of {slug} in this backup"
                            )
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
                    # say what was done, in both audit trails (the business's chain simply continues)
                    note = {
                        "backup": path.name,
                        "backup_taken_at": manifest.get("taken_at"),
                        "restored_by": by.strip(),
                        "rows_restored": sum(v["rows"] for v in want["tables"].values()),
                        "sessions_restored": 0,
                        "support_grants_restored": 0,
                        "users_deactivated": True,
                        "owner_reactivated": reactivate_owner,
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
        # 5. the files, each checked
        restored = _restore_files(path / "documents", store, tenant, want["files"])
        return {
            "tenant_id": str(tenant),
            "tables": {t: v["rows"] for t, v in want["tables"].items()},
            "files": restored,
            "users": people,
            "access": (
                "No session or support grant was restored, and every user came back deactivated"
                + (f" except the owner {reactivate_owner}" if reactivate_owner else "")
                + ". Passwords are those of the backup: ask the owner to change theirs."
            ),
        }
    finally:
        _drop(owner_dsn, name)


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


def _restore_files(source: Path, store: Path, tenant: uuid.UUID, files: dict[str, Any]) -> int:
    root_src, root_dst = source / "tenants" / str(tenant), store / "tenants" / str(tenant)
    n = 0
    for rel, digest in files["files"].items():
        data = (root_src / rel).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            shutil.rmtree(root_dst, ignore_errors=True)
            raise BackupError(f"stored file {rel} in the backup does not match its checksum")
        target = root_dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        n += 1
    return n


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
    args = p.parse_args(argv)
    s = get_settings()
    owner, store = s.migration_database_url(), Path(s.DOCUMENT_STORE_DIR)
    try:
        if args.command == "backup":
            result: Any = backup(owner, store, args.out)
        elif args.command == "verify":
            result = verify(owner, args.backup)
        else:
            result = restore_tenant(
                owner,
                args.backup,
                args.slug,
                store,
                by=args.by,
                reactivate_owner=args.reactivate_owner,
            )
    except BackupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
