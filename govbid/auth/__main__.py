"""Operator CLI.  ``python -m govbid.auth create-user --tenant my-business --email you@example.com``

Creates a user in one business (tenant), by its slug. The password is read from an interactive prompt (or
``--password-stdin`` for scripts) and is never accepted on the command line, so it cannot end up in shell
history or process lists. ``create-admin`` is the same with the role ``owner``.

Platform staff and businesses are created with ``python -m govbid.tenancy``.

``reset-mfa`` is the operator's last resort for a person who lost both their authenticator and their recovery codes
(see :mod:`govbid.auth.mfa`): it removes the second factor, signs the person out everywhere, leaves the password alone,
and writes who did it, why and how the identity was confirmed to the audit trails.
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


async def _reset_mfa(email: str, by: str, reason: str, identity: str, staff: bool) -> int:
    """The last way back for someone who lost their authenticator AND their recovery codes, and has no other owner
    to reset it for them. Needs the deployment's own credentials (this runs where the service runs), a name, a
    reason and a statement of how the person's identity was confirmed. A support grant is not consulted and could
    not do this: it is read-only and is not a credential of the deployment."""
    from govbid.auth import mfa
    from govbid.safety import audit

    note = f"{reason.strip()} (identity confirmed by: {identity.strip()})"
    actor = f"operator:{by.strip()}"
    await open_db(get_settings().require_database_url(), min_size=1, max_size=2)
    try:
        db = get_db()
        if staff:
            with platform_scope(actor=actor):
                row = await db.fetch_one(
                    "SELECT id, email FROM platform_users WHERE lower(email) = lower(%s)", (email,)
                )
            if row is None:
                print(f"error: there is no staff account for {email!r}", file=sys.stderr)
                return 1
            who = mfa.Who("staff", str(row["id"]), row["email"])
            removed = await mfa.remove(who, by=actor, reason=note, via="operator", db=db)
        else:
            user = await db.fetch_one("SELECT * FROM auth_find_user(%s)", (email,))
            if user is None:
                print(f"error: there is no user {email!r} in any business", file=sys.stderr)
                return 1
            who = mfa.Who("user", str(user["id"]), user["email"], str(user["tenant_id"]))
            removed = await mfa.remove(who, by=actor, reason=note, via="operator", db=db)
            with platform_scope(actor=actor):  # and the platform's own trail
                await audit.record(
                    "auth", actor, subject="mfa_reset_operator",
                    detail={"tenant_id": who.tenant_id, "target": who.email, "reason": note[:500]}, db=db,
                )  # fmt: skip
    finally:
        await close_db()
    print(
        f"second factor of {email} removed ({'it had one' if removed else 'it had none'}); their sessions are "
        "ended and their password is unchanged. They set up a new factor at their next sign-in. Recorded in the "
        "audit trail" + ("." if staff else "s of the business and the platform.")
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="govbid.auth")
    sub = parser.add_subparsers(dest="command", required=True)
    reset = sub.add_parser(
        "reset-mfa",
        help="remove someone's second factor (they lost the device AND the recovery codes)",
    )
    reset.add_argument("--email", required=True, help="the person who lost their factor")
    reset.add_argument(
        "--staff", action="store_true", help="a member of the platform staff, not a business user"
    )
    reset.add_argument("--by", required=True, help="your name, for the audit trail")
    reset.add_argument("--reason", required=True, help="why")
    reset.add_argument(
        "--confirmed-identity", required=True,
        help="how you confirmed it is really them (a call back to a number you already had, a video call...)",
    )  # fmt: skip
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
    if args.command == "reset-mfa":
        for flag, value in (
            ("--by", args.by),
            ("--reason", args.reason),
            ("--confirmed-identity", args.confirmed_identity),
        ):
            if len(value.strip()) < 3:
                print(f"error: {flag} must say something", file=sys.stderr)
                return 2
        return asyncio.run(
            _reset_mfa(args.email, args.by, args.reason, args.confirmed_identity, args.staff)
        )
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
