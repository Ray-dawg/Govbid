"""
Migration runner: the one and only way schema and reference data reach a database.

    python -m govbid.db.migrate up        # apply pending migrations, then reference seeds
    python -m govbid.db.migrate status    # show applied / pending / drifted migrations

Properties:
  * Forward-only. There is no ``down``; recover from a bad migration by restoring a backup
    and shipping a new forward migration. (Decision recorded in PROGRESS.md.)
  * Each migration runs in its own transaction and is recorded with a SHA-256 checksum.
    If an already-applied file has changed on disk the runner refuses to continue.
  * A Postgres advisory lock serialises concurrent runners.
  * Reference seeds (``seeds/*.sql``) run after migrations on every ``up``. They MUST be
    idempotent; ``tests/test_migrations.py`` proves it by running them twice.
  * No company facts, past performance, or boilerplate content is ever seeded here. Those
    belong to the (Phase 6) knowledge base and must be entered as unverified/verified
    records by a human.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg

logger = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
MIGRATIONS_DIR = HERE / "migrations"
SEEDS_DIR = HERE / "seeds"

_LOCK_KEY = 7_283_001  # arbitrary app-specific advisory lock id

_TRACKING_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text PRIMARY KEY,
    checksum   text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
)
"""


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class MigrationFile:
    version: str
    path: Path
    checksum: str
    sql: str


def _checksum(text: str) -> str:
    # Normalise line endings so Windows/Linux checkouts hash identically.
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def discover(directory: Path = MIGRATIONS_DIR) -> list[MigrationFile]:
    files = sorted(p for p in directory.glob("*.sql") if p.is_file())
    out: list[MigrationFile] = []
    seen: set[str] = set()
    for p in files:
        version = p.stem
        if version in seen:
            raise MigrationError(f"duplicate migration version {version}")
        seen.add(version)
        sql = p.read_text(encoding="utf-8")
        out.append(MigrationFile(version, p, _checksum(sql), sql))
    return out


async def status(dsn: str) -> list[tuple[str, str]]:
    """Return ``[(version, 'applied'|'pending'|'DRIFT')]`` for every migration file."""
    result: list[tuple[str, str]] = []
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        await conn.execute(_TRACKING_DDL)
        cur = await conn.execute("SELECT version, checksum FROM schema_migrations")
        applied = {r[0]: r[1] for r in await cur.fetchall()}
    for m in discover():
        if m.version not in applied:
            result.append((m.version, "pending"))
        elif applied[m.version] != m.checksum:
            result.append((m.version, "DRIFT"))
        else:
            result.append((m.version, "applied"))
    return result


async def migrate_up(dsn: str, *, seeds: bool = True, stop_after: str | None = None) -> list[str]:
    """Apply pending migrations (and reference seeds). Returns the versions applied.

    ``stop_after`` (a version such as ``'018_tracking_notifications'``) applies migrations up to and
    including it and stops, without seeds: used to build the older schema a migration test starts from.
    """
    applied_now: list[str] = []
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK_KEY,))
        try:
            await conn.execute(_TRACKING_DDL)
            cur = await conn.execute("SELECT version, checksum FROM schema_migrations")
            applied = {r[0]: r[1] for r in await cur.fetchall()}

            for m in discover():
                if stop_after is not None and m.version > stop_after:
                    break
                if m.version in applied:
                    if applied[m.version] != m.checksum:
                        raise MigrationError(
                            f"migration {m.version} was modified after being applied "
                            f"(recorded {applied[m.version][:12]}…, now {m.checksum[:12]}…). "
                            "Add a new migration instead of editing an applied one."
                        )
                    continue
                logger.info("applying migration %s", m.version)
                async with conn.transaction():
                    await conn.execute(m.sql)
                    await conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (m.version, m.checksum),
                    )
                applied_now.append(m.version)

            if seeds and stop_after is None:
                for seed in sorted(SEEDS_DIR.glob("*.sql")):
                    logger.info("applying reference seed %s", seed.name)
                    async with conn.transaction():
                        await conn.execute(seed.read_text(encoding="utf-8"))
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))
    return applied_now


def _main(argv: list[str] | None = None) -> int:
    from govbid.config import ConfigError, get_settings

    parser = argparse.ArgumentParser(prog="govbid.db.migrate")
    parser.add_argument("command", choices=["up", "status"])
    parser.add_argument("--no-seeds", action="store_true", help="skip reference seeds")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        dsn = get_settings().migration_database_url()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        if args.command == "up":
            done = asyncio.run(migrate_up(dsn, seeds=not args.no_seeds))
            print(f"applied {len(done)} migration(s): {', '.join(done) or '-'}")
        else:
            rows = asyncio.run(status(dsn))
            for version, state in rows:
                print(f"{state:8} {version}")
            if any(s == "DRIFT" for _, s in rows):
                return 1
    except MigrationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
