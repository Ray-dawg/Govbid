"""Operator CLI.  ``python -m govbid.auth create-admin --email you@example.com``

The password is read from an interactive prompt (or ``--password-stdin`` for scripts) and is
never accepted on the command line, so it cannot end up in shell history or process lists.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from govbid.auth import service
from govbid.auth.passwords import WeakPassword
from govbid.config import get_settings
from govbid.db import close_db, open_db


async def _create_admin(email: str, password: str) -> int:
    await open_db(get_settings().require_database_url(), min_size=1, max_size=2)
    try:
        user = await service.create_user(email, password, role="admin")
    except (WeakPassword, ValueError, service.UserExists) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        await close_db()
    print(f"created admin {user['email']} ({user['id']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="govbid.auth")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="create an administrator account")
    p.add_argument("--email", required=True)
    p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    args = parser.parse_args(argv)

    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            print("error: passwords do not match", file=sys.stderr)
            return 1
    return asyncio.run(_create_admin(args.email, password))


if __name__ == "__main__":
    raise SystemExit(main())
