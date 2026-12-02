"""The stack the browser end-to-end tests run against. Nothing here can reach anything real.

    python scripts/e2e_stack.py --port 8765

It is the development stack (``scripts/dev_stack.py``: embedded PostgreSQL, migrations, two demo businesses, the
synthetic "[DEMO]" tenders, the API as the unprivileged ``govbid_app`` role) with three differences:

* its own database under ``.e2edata/``, thrown away every time it starts, so every run begins from the same state;
* more people in the demo business, so the roles can be exercised: an approver, an approver the owner has given
  the release permission to, and a viewer;
* a bid in the OTHER business whose title is a marker the first business must never be able to see.

Dry-run stays ON and every budget stays 0 (the shipped defaults), and nothing is ever sent.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import dev_stack  # noqa: E402

dev_stack.DATA = ROOT / ".e2edata"

PASSWORD = dev_stack.DEV_PASSWORD
OWNER = dev_stack.DEV_EMAIL
OTHER_OWNER = dev_stack.OTHER_EMAIL
STAFF = dev_stack.STAFF_EMAIL
APPROVER = "approver@example.test"
RELEASER = "releaser@example.test"
VIEWER = "viewer@example.test"
OTHER_MARKER = "OTHER-BUSINESS CONFIDENTIAL BID"


async def extras(owner_url: str) -> None:
    from govbid.auth import service as auth
    from govbid.db import close_db, get_db, open_db
    from govbid.db.scope import tenant_scope
    from govbid.tests.conftest import make_bid

    await open_db(dev_stack.app_url(owner_url), min_size=1, max_size=4)
    try:
        db = get_db()
        mine = await db.fetch_one("SELECT tenant_id FROM auth_find_user(%s)", (OWNER,))
        other = await db.fetch_one("SELECT tenant_id FROM auth_find_user(%s)", (OTHER_OWNER,))
        with tenant_scope(mine["tenant_id"]):
            await auth.create_user(APPROVER, PASSWORD, role="approver", db=db)
            await auth.create_user(RELEASER, PASSWORD, role="approver", db=db)
            await auth.create_user(VIEWER, PASSWORD, role="viewer", db=db)
            await db.execute(
                "UPDATE users SET can_release = true WHERE lower(email) = %s", (RELEASER,)
            )
        with tenant_scope(other["tenant_id"]):
            await make_bid(db, title=OTHER_MARKER, solicitation_number="OTHER-SECRET-1")
    finally:
        await close_db()


def stop_stale_database() -> None:
    """A previous run that was stopped hard (the test runner kills this process) leaves its database running and the
    data directory locked, which makes the next start fail. Stop it before throwing the directory away."""
    import subprocess

    import pgserver

    data = dev_stack.DATA / "pg"
    if (data / "postmaster.pid").exists():
        ctl = (
            Path(pgserver.__file__).parent
            / "pginstall"
            / "bin"
            / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
        )
        subprocess.run(
            [str(ctl), "stop", "-D", str(data), "-m", "immediate"], capture_output=True, check=False
        )  # noqa: S603


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if os.environ.get("DATABASE_URL"):
        print(
            "refusing to run: DATABASE_URL is set. This script only ever uses its own local database."
        )
        return 2
    stop_stale_database()
    url = dev_stack.start_postgres(True)  # always from scratch
    os.environ["DATABASE_URL"] = dev_stack.app_url(url)
    os.environ["DATABASE_MIGRATION_URL"] = url
    os.environ["SESSION_COOKIE_SECURE"] = "false"  # plain http on localhost
    os.environ["CREDENTIAL_ENCRYPTION_KEY"] = dev_stack.credential_key()
    os.environ["APP_ENV"] = "development"
    os.environ["DOCUMENT_STORE_DIR"] = str(dev_stack.DATA / "documents")
    os.environ["CORS_ORIGINS"] = "http://localhost:3100"
    os.environ["WORKER_ENABLED"] = (
        "false"  # nothing runs in the background: the tests drive everything
    )
    os.environ["RATE_LIMIT_LOGIN"] = (
        "600/minute"  # the suite signs in many times a minute (production keeps 5)
    )
    os.environ["RATE_LIMIT_DEFAULT"] = (
        "20000/minute"  # and a browser polls: the limits are tested in the backend suite
    )
    import govbid.db  # noqa: F401  (sets the event-loop policy psycopg needs on Windows)
    from govbid.config import get_settings

    get_settings.cache_clear()
    asyncio.run(dev_stack.prepare(url, True))
    asyncio.run(extras(url))
    print(f"e2e stack ready on http://127.0.0.1:{args.port}", flush=True)
    import uvicorn

    config = uvicorn.Config(
        "govbid.main:app", host="127.0.0.1", port=args.port, log_level="warning", loop="none"
    )
    asyncio.run(uvicorn.Server(config).serve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
