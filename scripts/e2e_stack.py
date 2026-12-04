"""The stack the browser end-to-end tests run against. Nothing here can reach anything real.

    python scripts/e2e_stack.py --port 8765

It is the development stack (``scripts/dev_stack.py``: embedded PostgreSQL, migrations, two demo businesses, the
synthetic "[DEMO]" tenders, the API as the unprivileged ``govbid_app`` role) with three differences:

* its own database under ``.e2edata/``, thrown away every time it starts, so every run begins from the same state;
* more people in the demo business, so the roles can be exercised: an approver, an approver the owner has given
  the release permission to, and a viewer;
* a bid in the OTHER business whose title is a marker the first business must never be able to see;
* second factors, set up through the product's own calls: every owner, the releaser and the platform staff member
  have an authenticator whose secret (and recovery codes) are written to ``.e2edata/factors.json`` so the browser
  specs can show real codes. A few accounts are left WITHOUT one on purpose (``fresh-*``), to be forced through
  setting one up. Nothing here waives the requirement: the stack runs as production does.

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
# Accounts the second-factor specs use. Each is its own person so that no spec spends another's one-time codes.
SESSION_OWNER = "session-owner@example.test"  # signs in and out in 01-session
RECOVERY_OWNER = "recovery-owner@example.test"  # signs in with a recovery code
LOCKOUT_OWNER = "lockout-owner@example.test"  # is locked out by wrong codes
RESET_TARGET = "reset-target@example.test"  # an owner whose factor another owner resets
FRESH_OWNER = "fresh-owner@example.test"  # an owner with NO factor yet: must set one up to get in
FRESH_STAFF = "fresh-staff@example.test"  # the same, on the platform side
# Where the secrets go (a throwaway file in a throwaway directory; the specs read it).
FACTORS_FILE = ROOT / ".e2edata" / "factors.json"


async def enrol(db, who, factors: dict) -> None:
    """Set up a person's second factor with the product's own calls, and remember the secret for the specs."""
    from govbid.auth import mfa, totp

    enrolment = await mfa.begin(who, db=db)
    codes = await mfa.confirm(who, totp.code_at(enrolment.secret), db=db)
    with mfa.scope_for(who):  # the person's first real sign-in may use the code of the moment
        if who.kind == "user":
            await db.execute("UPDATE user_mfa SET last_used_step = 0 WHERE user_id = %s", (who.id,))
        else:
            await db.execute(
                "UPDATE platform_user_mfa SET last_used_step = 0 WHERE staff_id = %s", (who.id,)
            )
    factors[who.email] = {"secret": enrolment.secret, "recovery_codes": codes}


async def extras(owner_url: str) -> None:
    import json

    from govbid.auth import mfa
    from govbid.auth import service as auth
    from govbid.db import close_db, get_db, open_db
    from govbid.db.scope import platform_scope, tenant_scope
    from govbid.tenancy import platform_auth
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

        # --- second factors -------------------------------------------------------------------------
        with tenant_scope(mine["tenant_id"]):
            for extra in (SESSION_OWNER, RECOVERY_OWNER, LOCKOUT_OWNER, RESET_TARGET, FRESH_OWNER):
                await auth.create_user(extra, PASSWORD, role="owner", db=db)
        with platform_scope(actor="e2e-seed"):
            await platform_auth.create_staff(FRESH_STAFF, PASSWORD, db=db)
        factors: dict = {}
        for tenant_id, emails in (
            (
                mine["tenant_id"],
                (OWNER, RELEASER, SESSION_OWNER, RECOVERY_OWNER, LOCKOUT_OWNER, RESET_TARGET),
            ),
            (other["tenant_id"], (OTHER_OWNER,)),
        ):
            for email in emails:
                with tenant_scope(tenant_id):
                    uid = await db.fetch_val(
                        "SELECT id FROM users WHERE lower(email) = lower(%s)", (email,)
                    )
                await enrol(db, mfa.Who("user", str(uid), email, str(tenant_id)), factors)
        with platform_scope(actor="e2e-seed"):
            staff_id = await db.fetch_val(
                "SELECT id FROM platform_users WHERE lower(email) = lower(%s)", (STAFF,)
            )
        await enrol(db, mfa.Who("staff", str(staff_id), STAFF), factors)
        FACTORS_FILE.parent.mkdir(parents=True, exist_ok=True)
        FACTORS_FILE.write_text(json.dumps(factors, indent=2), encoding="utf-8")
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


LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def seed_container_database(owner_url: str, documents: str) -> int:
    """Seed a database that is ALREADY running (the one `docker compose` starts from the images) with exactly what
    the embedded stack has, so the same browser specs run against the images. It refuses any database that is not
    on this machine: the throwaway passwords and the demo people must never reach a real one."""
    from urllib.parse import urlparse

    host = urlparse(owner_url).hostname or ""
    if host not in LOOPBACK:
        print(f"refusing to seed {host!r}: only a database on this machine's loopback address")
        return 2
    if not os.environ.get("CREDENTIAL_ENCRYPTION_KEY"):
        print(
            "refusing to seed: CREDENTIAL_ENCRYPTION_KEY must be the one the containers were started with"
        )
        return 2
    os.environ["DATABASE_URL"] = (
        ""  # the seed connects with the URLs it is given, never one from the environment
    )
    os.environ["DOCUMENT_STORE_DIR"] = (
        documents  # the directory the containers mount: the package files go there
    )
    os.environ["APP_ENV"] = "development"
    import govbid.db  # noqa: F401  (sets the event-loop policy psycopg needs on Windows)
    from govbid.config import get_settings

    get_settings.cache_clear()
    asyncio.run(dev_stack.prepare(owner_url, True))
    asyncio.run(extras(owner_url))
    print("seeded the container database", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--seed-only",
        metavar="OWNER_URL",
        help="seed a database that is already running (loopback only) and exit",
    )
    parser.add_argument("--documents", default=str(ROOT / ".imagedata" / "documents"))
    args = parser.parse_args()
    if args.seed_only:
        return seed_container_database(args.seed_only, args.documents)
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
