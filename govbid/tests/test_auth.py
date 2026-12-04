"""Authentication, sessions, default-closed routing, rate limits, CORS (STATUS_REPORT section 6 #4, #11, #12, #32)."""

from __future__ import annotations

import hashlib
import io
import sys
import uuid

import httpx
import psycopg
import pytest
from pydantic import ValidationError

from govbid.auth import service
from govbid.auth.passwords import (
    WeakPassword,
    hash_password,
    verify_password,
)
from govbid.config import Settings, get_settings
from govbid.db import Database

from .conftest import ADMIN_EMAIL, ADMIN_PASSWORD, make_app, make_bid

# The ONLY routes allowed to answer without a session. Everything else must be 401.
PUBLIC = {
    ("GET", "/api/health"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/platform/auth/login"),  # platform staff sign in (a separate kind of account)
    # The second step of a sign-in. None has a session to check (the person is not signed in yet); each needs the sealed,
    # five-minute CHALLENGE that a correct password produced, and does nothing without a valid one (test_mfa.py:
    # an old, a made-up, a wrong-purpose and a wrong-door challenge are all refused).
    ("POST", "/api/auth/mfa/verify"),
    ("POST", "/api/auth/mfa/challenge/enrol/begin"),
    ("POST", "/api/auth/mfa/challenge/enrol/confirm"),
    ("POST", "/api/platform/auth/mfa/verify"),
    ("POST", "/api/platform/auth/mfa/challenge/enrol/begin"),
    ("POST", "/api/platform/auth/mfa/challenge/enrol/confirm"),
    ("GET", "/api/whatsapp/webhook"),  # Meta handshake: verify token
    ("POST", "/api/whatsapp/webhook"),  # HMAC signature + sender allowlist
    # Prometheus scrape: no session (a scraper has none) but a bearer METRICS_TOKEN, compared in constant time, and
    # not served at all (404) while no token is configured. Reviewed in Phase 10; its own checks are in
    # test_observability.py (no token configured, wrong token, right token; counts only, never content).
    ("GET", "/api/metrics"),
}


def _concrete(path: str) -> str:
    out = path
    for part in path.split("/"):
        if part.startswith("{") and part.endswith("}"):
            out = out.replace(part, str(uuid.uuid4()))
    return out


# ----------------------------------------------------------------------------- default-closed


def _operations() -> list[tuple[str, str, dict]]:
    """Every (METHOD, path, operation) the app exposes, from its OpenAPI document."""
    out = []
    for path, item in make_app().openapi()["paths"].items():
        for method, op in item.items():
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                out.append((method.upper(), path, op))
    return out


async def test_every_route_is_closed_unless_explicitly_public(
    anon_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    """STATUS_REPORT #11: the API used to be fully open whenever API_KEY was unset."""
    # This test asks every route one question (does it answer without a session?) in a loop. There are now more
    # routes than the default per-minute limit, which would answer 429 instead of the 401 being checked: the limit
    # is tested on its own (test_rate_limits), so it is out of the way here.
    monkeypatch.setenv("RATE_LIMIT_DEFAULT", "100000/minute")
    # (the routes that take a code share the sign-in limit, which is checked before the session is: out of the way too)
    monkeypatch.setenv("RATE_LIMIT_LOGIN", "100000/minute")
    get_settings.cache_clear()
    checked: list[tuple[str, str]] = []
    for method, path, _ in _operations():
        if (method, path) in PUBLIC:
            continue
        r = await anon_client.request(method, _concrete(path), json={})
        assert r.status_code == 401, f"{method} {path} answered {r.status_code} without a session"
        assert r.headers["www-authenticate"] == "Bearer"
        checked.append((method, path))
    assert len(checked) >= 15  # the test must not be vacuous
    assert ("POST", "/api/approvals/{approval_id}/approve") in checked
    assert ("PUT", "/api/controls") in checked
    assert ("POST", "/api/copilot/chat") in checked
    assert ("GET", "/api/audit") in checked


def test_the_public_list_is_exactly_what_was_reviewed():
    """Routes that declare no session requirement in the API schema must be exactly PUBLIC."""
    unsecured = {(m, p) for m, p, op in _operations() if not op.get("security")}
    assert unsecured == PUBLIC


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer not-a-real-token"},
        {"Authorization": "Basic Zm9vOmJhcg=="},
        {"Authorization": "Bearer"},
        {"Authorization": ""},
        {"X-API-Key": "anything-at-all"},
        {"Authorization": "Bearer " + "A" * 600},
    ],
)
async def test_invalid_credentials_are_rejected(anon_client: httpx.AsyncClient, headers):
    assert (await anon_client.get("/api/bids", headers=headers)).status_code == 401


async def test_a_valid_session_works_and_me_reports_the_user(client: httpx.AsyncClient):
    assert (await client.get("/api/bids")).status_code == 200
    me = (await client.get("/api/auth/me")).json()
    assert me["email"] == ADMIN_EMAIL and me["role"] == "owner"


async def test_logout_revokes_the_session(client: httpx.AsyncClient):
    assert (await client.post("/api/auth/logout")).status_code == 200
    assert (await client.get("/api/bids")).status_code == 401


async def test_expired_and_disabled_sessions_stop_working(client: httpx.AsyncClient, db: Database):
    await db.execute("UPDATE sessions SET expires_at = now() - interval '1 minute'")
    assert (await client.get("/api/bids")).status_code == 401


async def test_deactivated_user_loses_access_immediately(client: httpx.AsyncClient, db: Database):
    assert (await client.get("/api/bids")).status_code == 200
    await db.execute("UPDATE users SET is_active = false")
    assert (await client.get("/api/bids")).status_code == 401


# ----------------------------------------------------------------------------- login


async def test_login_stores_only_a_hash_of_the_token(anon_client, db: Database):
    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="owner", db=db)
    r = await anon_client.post(
        "/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "transport": "bearer"},
    )
    token = r.json()["access_token"]
    stored = await db.fetch_val("SELECT token_hash FROM sessions")
    assert stored == hashlib.sha256(token.encode()).hexdigest() and token != stored
    assert len(token) >= 40


async def test_login_failures_are_indistinguishable(anon_client, db: Database):
    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="owner", db=db)
    wrong_pw = await anon_client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": "nope-nope-nope"}
    )
    no_user = await anon_client.post(
        "/api/auth/login", json={"email": "ghost@example.test", "password": "nope-nope-nope"}
    )
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


async def test_account_locks_after_repeated_failures_even_for_the_right_password(
    anon_client, db: Database, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LOGIN_MAX_FAILURES", "3")
    monkeypatch.setenv("RATE_LIMIT_LOGIN", "100/minute")
    get_settings.cache_clear()
    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="owner", db=db)
    app_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    )
    async with app_client as c:
        for _ in range(3):
            assert (
                await c.post(
                    "/api/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-wrong-1"}
                )
            ).status_code == 401
        good = await c.post(
            "/api/auth/login",
            json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "transport": "bearer"},
        )
        assert good.status_code == 401  # locked
        await db.execute("UPDATE users SET locked_until = now() - interval '1 second'")
        good = await c.post(
            "/api/auth/login",
            json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "transport": "bearer"},
        )
        assert good.status_code == 200
        assert await db.fetch_val("SELECT failed_attempts FROM users") == 0


async def test_logins_are_audited_and_the_password_never_is(anon_client, db: Database):
    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="owner", db=db)
    await anon_client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-wrong-1"}
    )
    await anon_client.post(
        "/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "transport": "bearer"},
    )
    rows = await db.fetch_all(
        "SELECT subject, detail::text AS d FROM audit_log WHERE event_type = 'auth'"
    )
    assert {"login_failed", "login", "user_created"} <= {r["subject"] for r in rows}
    assert not any(ADMIN_PASSWORD in r["d"] or "wrong-wrong-1" in r["d"] for r in rows)


# ----------------------------------------------------------------------------- passwords/users


def test_password_hashing_is_salted_and_verifies_in_constant_form():
    a, b = hash_password("a long enough password 1"), hash_password("a long enough password 1")
    assert a != b and a.startswith("scrypt$")
    assert verify_password("a long enough password 1", a)
    assert not verify_password("a long enough password 2", a)


@pytest.mark.parametrize(
    "bad", ["", "scrypt$x", "md5$1$2$3$aa$bb", "scrypt$16384$8$1$zz$zz", "$$$$$"]
)
def test_malformed_stored_hashes_never_verify_and_never_raise(bad):
    assert verify_password("anything at all 1", bad) is False


@pytest.mark.parametrize("weak", ["short", "aaaaaaaaaaaaaaaa", "1234567890123456"])
def test_weak_passwords_are_refused(weak):
    with pytest.raises(WeakPassword):
        hash_password(weak)


async def test_duplicate_and_invalid_users_are_refused(db: Database):
    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="owner", db=db)
    with pytest.raises(service.UserExists):
        await service.create_user(ADMIN_EMAIL.upper(), ADMIN_PASSWORD, db=db)
    with pytest.raises(ValueError):
        await service.create_user("not-an-email", ADMIN_PASSWORD, db=db)
    # a business has three roles (owner, approver, viewer); any other is refused
    with pytest.raises(ValueError):
        await service.create_user("b@example.test", ADMIN_PASSWORD, role="admin", db=db)
    created = await service.create_user("b@example.test", ADMIN_PASSWORD, role="viewer", db=db)
    assert created["role"] == "viewer"


def test_create_admin_cli_reads_the_password_from_stdin(
    db, db_dsn: str, owner_dsn: str, monkeypatch: pytest.MonkeyPatch, tenant_one
):
    from govbid.auth.__main__ import main

    monkeypatch.setattr(sys, "stdin", io.StringIO("a cli password that is long 1\n"))
    args = [
        "create-admin",
        "--tenant",
        tenant_one.slug,
        "--email",
        "cli@example.test",
        "--password-stdin",
    ]
    assert main(args) == 0
    with psycopg.connect(
        owner_dsn
    ) as conn:  # the owner reads it back (the app role needs a tenant)
        row = conn.execute("SELECT email, role, password_hash, tenant_id FROM users").fetchone()
    assert row[0] == "cli@example.test" and row[1] == "owner" and row[3] == tenant_one.id
    assert "cli password" not in row[2] and row[2].startswith("scrypt$")

    monkeypatch.setattr(sys, "stdin", io.StringIO("weak\n"))
    weak = [
        "create-admin",
        "--tenant",
        tenant_one.slug,
        "--email",
        "weak@example.test",
        "--password-stdin",
    ]
    assert main(weak) == 1
    monkeypatch.setattr(sys, "stdin", io.StringIO("a cli password that is long 1\n"))
    nobody = [
        "create-admin",
        "--tenant",
        "no-such-business",
        "--email",
        "x@example.test",
        "--password-stdin",
    ]
    assert main(nobody) == 1  # a user belongs to a business that exists


# ----------------------------------------------------------------------------- rate limits


async def _client(monkeypatch, **env) -> httpx.AsyncClient:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://t")


async def test_global_rate_limit_is_enforced(db: Database, monkeypatch: pytest.MonkeyPatch):
    """STATUS_REPORT #12: 90 requests used to all return 200."""
    async with await _client(monkeypatch, RATE_LIMIT_DEFAULT="5/minute") as c:
        codes = [(await c.get("/api/health")).status_code for _ in range(8)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429] * 3


async def test_login_has_its_own_stricter_limit(db: Database, monkeypatch: pytest.MonkeyPatch):
    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="owner", db=db)
    async with await _client(monkeypatch, RATE_LIMIT_LOGIN="3/minute") as c:
        body = {"email": ADMIN_EMAIL, "password": "wrong-wrong-1"}
        codes = [(await c.post("/api/auth/login", json=body)).status_code for _ in range(5)]
        good = await c.post(
            "/api/auth/login",
            json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "transport": "bearer"},
        )
    assert codes == [401, 401, 401, 429, 429]
    assert good.status_code == 429  # even the right password is throttled


async def test_llm_starting_endpoints_have_a_strict_limit(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    await service.create_user(ADMIN_EMAIL, ADMIN_PASSWORD, role="owner", db=db)
    bid = await make_bid(db)
    async with await _client(monkeypatch, RATE_LIMIT_EXPENSIVE="2/minute") as c:
        tok = (
            await c.post(
                "/api/auth/login",
                json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD, "transport": "bearer"},
            )
        ).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        advance = [
            (await c.post(f"/api/bids/{bid['id']}/advance", headers=h)).status_code
            for _ in range(3)
        ]
        chat = [
            (await c.post("/api/copilot/chat", json={"message": "hi"}, headers=h)).status_code
            for _ in range(3)
        ]
    assert 429 not in advance[:2] and advance[2] == 429
    assert 429 not in chat[:2] and chat[2] == 429


async def test_spoofed_forwarded_for_does_not_buy_a_new_bucket(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    async with await _client(monkeypatch, RATE_LIMIT_DEFAULT="3/minute") as c:
        codes = [
            (await c.get("/api/health", headers={"X-Forwarded-For": f"10.0.0.{i}"})).status_code
            for i in range(5)
        ]
    assert codes == [200, 200, 200, 429, 429]


async def test_trusted_proxy_hops_use_the_proxy_supplied_address(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    async with await _client(
        monkeypatch, RATE_LIMIT_DEFAULT="2/minute", TRUSTED_PROXY_HOPS="1"
    ) as c:
        a = [
            (await c.get("/api/health", headers={"X-Forwarded-For": "1.1.1.1"})).status_code
            for _ in range(3)
        ]
        b = (await c.get("/api/health", headers={"X-Forwarded-For": "2.2.2.2"})).status_code
    assert a == [200, 200, 429] and b == 200


# ----------------------------------------------------------------------------- CORS / headers / docs


async def test_cors_allows_only_listed_origins_and_no_credentials(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    async with await _client(monkeypatch, CORS_ORIGINS="https://app.example.test") as c:
        ok = await c.options(
            "/api/bids",
            headers={
                "Origin": "https://app.example.test",
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        bad = await c.options(
            "/api/bids",
            headers={"Origin": "https://evil.example.test", "Access-Control-Request-Method": "GET"},
        )
    assert ok.headers["access-control-allow-origin"] == "https://app.example.test"
    assert "access-control-allow-credentials" not in ok.headers
    assert "PATCH" in ok.headers["access-control-allow-methods"]
    assert "access-control-allow-origin" not in bad.headers


@pytest.mark.parametrize("origins", ["*", "https://a.test,*", "https://*.example.test"])
def test_wildcard_cors_origins_are_refused(origins, monkeypatch: pytest.MonkeyPatch):
    with pytest.raises(ValidationError):
        Settings(CORS_ORIGINS=origins)


async def test_security_headers_and_docs_are_off_in_production(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    # the test harness lets the mailbox check reach loopback; production refuses that setting outright
    monkeypatch.delenv("SMTP_ALLOW_PRIVATE_HOSTS")
    # ... and so does the development waiver of the second-factor requirement
    monkeypatch.delenv("MFA_ALLOW_UNENROLLED")
    async with await _client(monkeypatch, APP_ENV="production") as c:
        r = await c.get("/api/health")
        assert (await c.get("/docs")).status_code == 404
        assert (await c.get("/openapi.json")).status_code == 404
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"


def test_unknown_budget_timezone_is_refused():
    with pytest.raises(ValidationError):
        Settings(BUDGET_TIMEZONE="Mars/Olympus")
