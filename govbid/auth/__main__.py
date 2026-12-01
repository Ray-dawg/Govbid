"""Operator CLI.  ``python -m govbid.auth create-user --tenant my-business --email you@example.com``

Creates a user in one business (tenant), by its slug. The password is read from an interactive prompt (or
``--password-stdin`` for scripts) and is never accepted on the command line, so it cannot end up in shell
history or process lists. ``create-admin`` is the same with the role ``owner``.

Platform staff and businesses are created with ``python -m govbid.tenancy``.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from govbid.auth import service
from govbid.auth.passwords import WeakPassword
from govbid.config import get_settings
from govbid.db import close_db, get_db, open_db
from govbid.db.scope import platform_scope, tenant_scope


async def _create_user(slug: str, email: str, password: str, role: str) -> int:
    await open_db(get_settings().require_database_url(), min_size=1, max_size=2)
    try:
        with platform_scope(actor="system:cli"):
            tenant = await get_db().fetch_one("SELECT id FROM tenants WHERE slug = %s", (slug,))
        if tenant is None:
            print(f"error: there is no business with the slug {slug!r}", file=sys.stderr)
            return 1
        with tenant_scope(tenant["id"], actor="system:cli"):
            user = await service.create_user(email, password, role=role)
    except (WeakPassword, ValueError, service.UserExists) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        await close_db()
    print(f"created {user['role']} {user['email']} ({user['id']}) in {slug}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="govbid.auth")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_ in (
        ("create-user", "create a user in a business"),
        ("create-admin", "create an owner in a business"),
    ):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--tenant", required=True, help="the business's slug")
        p.add_argument("--email", required=True)
        p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
        if name == "create-user":
            p.add_argument("--role", choices=service.ROLES, default="viewer")
    args = parser.parse_args(argv)
    role = getattr(args, "role", "owner")

    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            print("error: passwords do not match", file=sys.stderr)
            return 1
    return asyncio.run(_create_user(args.tenant, args.email, password, role))


if __name__ == "__main__":
    raise SystemExit(main())
