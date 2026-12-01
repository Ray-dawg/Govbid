"""Platform operator CLI.

    python -m govbid.tenancy create-staff  --email you@example.com
    python -m govbid.tenancy create-tenant --slug my-business --name "My Business Ltd." \\
                                           --owner-email owner@example.com

Passwords are read from a prompt (or ``--password-stdin``), never from the command line. Creating a business
gives it the safe starting point: dry-run on, every budget 0, no channel, an empty knowledge base.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from govbid.auth.passwords import WeakPassword
from govbid.config import get_settings
from govbid.db import close_db, open_db
from govbid.tenancy import platform_auth
from govbid.tenancy import service as tenants


def _password(args: argparse.Namespace, what: str) -> str:
    if args.password_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass(f"{what} password: ")
    if first != getpass.getpass("Repeat password: "):
        raise SystemExit("error: passwords do not match")
    return first


async def _run(args: argparse.Namespace, password: str | None) -> int:
    await open_db(get_settings().require_database_url(), min_size=1, max_size=2)
    try:
        if args.command == "create-staff":
            row = await platform_auth.create_staff(args.email, password or "")
            print(f"created platform staff {row['email']} ({row['id']})")
        else:
            row = await tenants.create_tenant(
                args.slug, args.name, created_by="cli",
                owner_email=args.owner_email, owner_password=password,
            )  # fmt: skip
            print(f"created business {row['slug']} ({row['id']})")
    except (WeakPassword, ValueError, platform_auth.StaffExists, tenants.TenantError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        await close_db()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="govbid.tenancy")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("create-staff", help="create a platform staff account")
    s.add_argument("--email", required=True)
    s.add_argument("--password-stdin", action="store_true")
    t = sub.add_parser("create-tenant", help="create a business")
    t.add_argument("--slug", required=True)
    t.add_argument("--name", required=True)
    t.add_argument("--owner-email", help="also create the business's first owner")
    t.add_argument("--password-stdin", action="store_true", help="the owner's password, from stdin")
    args = parser.parse_args(argv)
    password = None
    if args.command == "create-staff" or args.owner_email:
        password = _password(args, "Staff" if args.command == "create-staff" else "Owner")
    return asyncio.run(_run(args, password))


if __name__ == "__main__":
    raise SystemExit(main())
