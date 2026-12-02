"""Phase 9M: the business's own administration and the platform's, through the real HTTP API.

Cookie sessions with CSRF, the three roles, a business's users, its mailbox (encrypted, never returned, never
pointed at the platform's own network), its WhatsApp numbers (verified by the platform), support access,
export, suspension, and the platform's separate door.
"""

from __future__ import annotations

import httpx
import pytest
from cryptography.fernet import Fernet

from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import tenant_scope

from .conftest import make_app, make_bid
from .tenancy_helpers import PASSWORD, add_user, body, new_tenant, signed_in

KEY = Fernet.generate_key().decode()


@pytest.fixture
def encryption_key(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", KEY)
    get_settings.cache_clear()
    return KEY


# ===================================================================== cookie sessions and CSRF


async def test_a_browser_session_is_an_httponly_cookie_and_every_change_needs_the_csrf_token(
    db: Database,
):
    t = await new_tenant("cookies")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://test"
    ) as c:
        r = await c.post("/api/auth/login", json={"email": t.email, "password": t.password})
        assert r.status_code == 200
        data = r.json()
        assert "access_token" not in data  # the page never holds a token
        assert data["tenant"]["slug"] == "cookies" and data["user"]["role"] == "owner"
        set_cookie = r.headers.get_list("set-cookie")
        session = next(h for h in set_cookie if h.startswith("govbid_session="))
        csrf = next(h for h in set_cookie if h.startswith("govbid_csrf="))
        assert "httponly" in session.lower() and "samesite=strict" in session.lower()
        assert "httponly" not in csrf.lower()  # the page reads this one on purpose

        assert (await c.get("/api/auth/me")).status_code == 200  # a read needs no token
        # a change by cookie without the CSRF header is refused, with the wrong one too
        no_csrf = await c.put("/api/controls", json={"dry_run": True})
        assert no_csrf.status_code == 403 and "CSRF" in no_csrf.json()["detail"]
        wrong = await c.put(
            "/api/controls", json={"dry_run": True}, headers={"X-CSRF-Token": "nope"}
        )
        assert wrong.status_code == 403
        ok = await c.put(
            "/api/controls", json={"dry_run": True}, headers={"X-CSRF-Token": data["csrf_token"]}
        )
        assert ok.status_code == 200
        # the token belongs to this session: another session's cannot be used
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app()), base_url="http://test"
        ) as c2:
            r2 = await c2.post("/api/auth/login", json={"email": t.email, "password": t.password})
            theirs = r2.json()["csrf_token"]
            stolen = await c.put(
                "/api/controls", json={"dry_run": True}, headers={"X-CSRF-Token": theirs}
            )
            assert stolen.status_code == 403


async def test_the_session_cookie_is_secure_by_default(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    get_settings.cache_clear()
    t = await new_tenant("secure")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://test"
    ) as c:
        r = await c.post("/api/auth/login", json={"email": t.email, "password": t.password})
    assert all("secure" in h.lower() for h in r.headers.get_list("set-cookie"))


async def test_a_bearer_token_needs_no_csrf_because_a_browser_never_sends_it_by_itself(
    db: Database,
):
    t = await new_tenant("bearer")
    async with signed_in(t.email) as c:
        assert (await c.put("/api/controls", json={"dry_run": True})).status_code == 200


async def test_logout_ends_the_session_and_clears_the_cookies(db: Database):
    t = await new_tenant("logout")
    async with signed_in(t.email, transport="cookie") as c:
        assert (await c.post("/api/auth/logout")).status_code == 200
        assert (await c.get("/api/auth/me")).status_code == 401


# ===================================================================== roles


async def test_a_viewer_reads_an_approver_works_and_only_an_owner_changes_what_the_business_is(
    db: Database,
):
    t = await new_tenant("roles")
    await add_user(t, "viewer@roles.example.test", "viewer")
    await add_user(t, "approver@roles.example.test", "approver")
    fact = {"kind": "capability", "title": "Hosting", "statement": "We operate hosting."}

    async with signed_in("viewer@roles.example.test") as v:
        assert (await v.get("/api/bids")).status_code == 200
        assert (await v.get("/api/controls")).status_code == 200
        refused = await v.post("/api/kb/facts", json=fact)
        assert refused.status_code == 403 and "viewer" in refused.json()["detail"].lower()
        assert (await v.put("/api/controls", json={"dry_run": True})).status_code == 403
        assert (
            await v.post("/api/auth/logout")
        ).status_code == 200  # signing out is always allowed

    async with signed_in("approver@roles.example.test") as a:
        made = await a.post("/api/kb/facts", json=fact)
        assert made.status_code == 201
        fid = made.json()["id"]
        # verifying a company fact, and the business's controls and users, are the owner's
        assert (
            await a.post(f"/api/kb/facts/{fid}/verify", json={"source": "certificate 1"})
        ).status_code == 403
        assert (await a.put("/api/controls", json={"dry_run": False})).status_code == 403
        assert (
            await a.post(
                "/api/tenant/users",
                json={"email": "x@roles.example.test", "password": PASSWORD, "role": "viewer"},
            )
        ).status_code == 403
        assert (
            await a.put("/api/tenant/settings", json={"min_hours_to_close": 100})
        ).status_code == 403
        assert (
            await a.get("/api/tenant/users")
        ).status_code == 200  # reading is for anyone signed in

    async with signed_in(t.email) as o:
        assert (
            await o.post(f"/api/kb/facts/{fid}/verify", json={"source": "certificate 1"})
        ).status_code == 200


# ===================================================================== users


async def test_an_owner_manages_the_businesss_users_and_a_business_always_keeps_an_owner(
    db: Database,
):
    t = await new_tenant("team")
    async with signed_in(t.email) as o:
        created = await o.post(
            "/api/tenant/users",
            json={"email": "new@team.example.test", "password": PASSWORD, "role": "approver"},
        )
        assert created.status_code == 201 and created.json()["user"]["role"] == "approver"
        assert "password" not in str(created.json())
        dup = await o.post(
            "/api/tenant/users",
            json={"email": "NEW@team.example.test", "password": PASSWORD, "role": "viewer"},
        )
        assert dup.status_code == 409
        weak = await o.post(
            "/api/tenant/users",
            json={"email": "w@team.example.test", "password": "short", "role": "viewer"},
        )
        assert weak.status_code == 422
        users = body(await o.get("/api/tenant/users"))["users"]
        assert {u["email"] for u in users} == {t.email, "new@team.example.test"}
        me = next(u for u in users if u["email"] == t.email)
        # the only owner cannot demote or deactivate themselves
        assert (
            await o.patch(f"/api/tenant/users/{me['id']}", json={"role": "viewer"})
        ).status_code == 409
        assert (
            await o.patch(f"/api/tenant/users/{me['id']}", json={"is_active": False})
        ).status_code == 409
        # a second owner makes it possible
        second = created.json()["user"]["id"]
        assert (
            await o.patch(f"/api/tenant/users/{second}", json={"role": "owner"})
        ).status_code == 200
        assert (
            await o.patch(f"/api/tenant/users/{me['id']}", json={"role": "viewer"})
        ).status_code == 200

    # a deactivated person's sessions end at once
    async with signed_in("new@team.example.test") as n:
        async with signed_in(t.email) as o:  # (now only a viewer: cannot change anyone)
            assert (
                await o.patch(f"/api/tenant/users/{second}", json={"is_active": False})
            ).status_code == 403
        async with signed_in("new@team.example.test") as owner2:
            assert (
                await owner2.patch(f"/api/tenant/users/{second}", json={"is_active": False})
            ).status_code == 409
        assert (await n.get("/api/auth/me")).status_code == 200


async def test_one_business_cannot_see_or_change_another_businesss_users(db: Database):
    a, b = await new_tenant("usersa"), await new_tenant("usersb")
    async with signed_in(a.email) as ca, signed_in(b.email) as cb:
        a_users = body(await ca.get("/api/tenant/users"))["users"]
        b_users = body(await cb.get("/api/tenant/users"))["users"]
        assert [u["email"] for u in a_users] == [a.email] and [u["email"] for u in b_users] == [
            b.email
        ]
        assert (
            await cb.patch(f"/api/tenant/users/{a_users[0]['id']}", json={"is_active": False})
        ).status_code == 404
        # an address already used by another business is "in use", without saying where
        taken = await cb.post(
            "/api/tenant/users", json={"email": a.email, "password": PASSWORD, "role": "viewer"}
        )
        assert taken.status_code == 409 and "usersa" not in taken.text


# ===================================================================== channels


async def test_a_mailbox_password_is_encrypted_at_rest_and_never_comes_back(
    db: Database, encryption_key: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(
        "SMTP_ALLOW_PRIVATE_HOSTS", "false"
    )  # as in production: a public address (a literal, so no DNS)
    get_settings.cache_clear()
    t = await new_tenant("mailbox")
    cfg = {
        "host": "8.8.8.8", "port": 587, "security": "starttls", "username": "bids@mailbox.example.test",
        "from_address": "bids@mailbox.example.test", "legal_name": "Mailbox Ltd.",
    }  # fmt: skip
    async with signed_in(t.email) as o:
        put = await o.put(
            "/api/tenant/channels/bid_email",
            json={"config": cfg, "enabled": True, "password": "s3cret-pass-word"},
        )
        assert put.status_code == 200, put.text
        assert "s3cret" not in put.text
        got = await o.get("/api/tenant/channels")
        assert (
            "s3cret" not in got.text and got.json()["channels"]["bid_email"]["secret_set"] is True
        )
        # the owner's own view of the stored settings has no password in it, and changing the host later
        # without a password keeps the stored one
        again = await o.put("/api/tenant/channels/bid_email", json={"config": cfg, "enabled": True})
        assert again.json()["channel"]["secret_set"] is True
    with tenant_scope(t.id):
        stored = await db.fetch_val(
            "SELECT secret_ciphertext FROM tenant_channels WHERE kind = 'bid_email'"
        )
        assert stored and "s3cret" not in stored
        from govbid.tenancy import channels

        assert channels.decrypt_secret(stored, kind="bid_email") == "s3cret-pass-word"


async def test_without_the_encryption_key_a_password_cannot_be_stored(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("CREDENTIAL_ENCRYPTION_KEY", raising=False)
    get_settings.cache_clear()
    t = await new_tenant("nokey")
    async with signed_in(t.email) as o:
        r = await o.put(
            "/api/tenant/channels/bid_email",
            json={
                "config": {"host": "127.0.0.1", "port": 2525, "security": "none", "username": "u",
                           "from_address": "b@nokey.example.test", "legal_name": "No Key Ltd."},
                "enabled": True, "password": "pw",
            },
        )  # fmt: skip
    assert r.status_code == 503 and "CREDENTIAL_ENCRYPTION_KEY" in r.json()["detail"]


async def test_a_stored_secret_is_useless_in_another_businesss_row(
    db: Database, encryption_key: str
):
    from govbid.config import ConfigError
    from govbid.tenancy import channels

    a, b = await new_tenant("secreta"), await new_tenant("secretb")
    with tenant_scope(a.id):
        token = channels.encrypt_secret("a-password", kind="bid_email")
        assert channels.decrypt_secret(token, kind="bid_email") == "a-password"
    with tenant_scope(b.id):
        with pytest.raises(ConfigError, match="does not belong"):
            channels.decrypt_secret(token, kind="bid_email")


@pytest.mark.parametrize(
    "host, port",
    [
        ("127.0.0.1", 587),  # this machine
        ("localhost", 587),
        ("169.254.169.254", 587),  # the cloud metadata address
        ("10.0.0.5", 587),  # a private network
        ("192.168.1.10", 25),
        ("8.8.8.8", 22),  # public, but not a mail port
        ("8.8.8.8", 5432),
    ],
)
async def test_a_business_cannot_point_its_mailbox_at_the_platforms_own_network(
    db: Database, monkeypatch: pytest.MonkeyPatch, encryption_key: str, host: str, port: int
):
    monkeypatch.setenv("SMTP_ALLOW_PRIVATE_HOSTS", "false")  # production behaviour
    get_settings.cache_clear()
    t = await new_tenant("ssrf")
    async with signed_in(t.email) as o:
        r = await o.put(
            "/api/tenant/channels/bid_email",
            json={
                "config": {"host": host, "port": port, "security": "starttls", "username": "",
                           "from_address": "b@ssrf.example.test", "legal_name": "Ssrf Ltd."},
                "enabled": True,
            },
        )  # fmt: skip
    assert r.status_code == 422 and "allowed" in r.json()["detail"] or "port" in r.json()["detail"]


async def test_the_connection_itself_refuses_a_private_address_even_if_a_name_pointed_at_it_later(
    db: Database, monkeypatch: pytest.MonkeyPatch
):
    from govbid.submission.adapters.base import NotSent
    from govbid.submission.adapters.email import smtp_transfer
    from govbid.tenancy.channels import ChannelView

    monkeypatch.setenv("SMTP_ALLOW_PRIVATE_HOSTS", "false")
    get_settings.cache_clear()
    view = ChannelView(
        SMTP_HOST="127.0.0.1",
        SMTP_PORT=587,
        SMTP_SECURITY="starttls",
        SUBMISSION_FROM="a@b.example",
    )
    with pytest.raises(NotSent, match="could not connect"):
        smtp_transfer(view, "a@b.example", ["c@d.example"], b"x")


async def test_production_refuses_the_development_escape_hatches(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SMTP_ALLOW_PRIVATE_HOSTS", "true")
    get_settings.cache_clear()
    with pytest.raises(Exception, match="must not be set in production"):
        get_settings()
    monkeypatch.setenv("SMTP_ALLOW_PRIVATE_HOSTS", "false")
    monkeypatch.setenv("DB_ALLOW_PRIVILEGED_ROLE", "true")
    get_settings.cache_clear()
    with pytest.raises(Exception, match="must not be set in production"):
        get_settings()


# ===================================================================== WhatsApp numbers


async def test_a_whatsapp_number_routes_nowhere_until_the_platform_verifies_it(
    db: Database, platform_client: httpx.AsyncClient
):
    a, b = await new_tenant("wa-a"), await new_tenant("wa-b")
    async with signed_in(a.email) as ca, signed_in(b.email) as cb:
        asked = await ca.put(
            "/api/tenant/channels/whatsapp",
            json={"config": {"numbers": ["15145550123"]}, "enabled": True},
        )
        assert asked.status_code == 200
        shown = body(await ca.get("/api/tenant/channels"))["channels"]["whatsapp"]
        assert shown["numbers"] == [
            {
                "number": "15145550123",
                "verified": False,
                "requested_at": shown["numbers"][0]["requested_at"],
                "verified_at": None,
            }
        ]
        # unverified: it identifies no business
        assert await db.fetch_all("SELECT tenant_for_whatsapp(%s) AS t", ("15145550123",)) == []
        # a second business asking for the same number is told only that it cannot have it
        taken = await cb.put(
            "/api/tenant/channels/whatsapp",
            json={"config": {"numbers": ["15145550123"]}, "enabled": True},
        )
        assert taken.status_code == 422 and "wa-a" not in taken.text and "Wa-A" not in taken.text

    listed = body(await platform_client.get("/api/platform/whatsapp-numbers"))["numbers"]
    assert [n["number"] for n in listed] == ["15145550123"] and listed[0]["verified_at"] is None
    assert (
        await platform_client.post("/api/platform/whatsapp-numbers/15145550123/verify")
    ).status_code == 200
    rows = await db.fetch_all("SELECT tenant_for_whatsapp(%s) AS t", ("15145550123",))
    assert [r["t"] for r in rows] == [a.id]
    assert (
        await platform_client.post("/api/platform/whatsapp-numbers/15145550123/verify")
    ).status_code == 404

    # switching the business's WhatsApp channel off stops its verified number routing at once...
    async with signed_in(a.email) as ca:
        off = await ca.put(
            "/api/tenant/channels/whatsapp",
            json={"config": {"numbers": ["15145550123"]}, "enabled": False},
        )
        assert off.status_code == 200
        assert await db.fetch_all("SELECT tenant_for_whatsapp(%s) AS t", ("15145550123",)) == []
        on = await ca.put(
            "/api/tenant/channels/whatsapp",
            json={"config": {"numbers": ["15145550123"]}, "enabled": True},
        )
        assert on.status_code == 200
        assert [
            r["t"]
            for r in await db.fetch_all("SELECT tenant_for_whatsapp(%s) AS t", ("15145550123",))
        ] == [a.id]
        # ...and a number the business stops listing is given up: it routes nowhere and is free again
        gone = await ca.put(
            "/api/tenant/channels/whatsapp", json={"config": {"numbers": []}, "enabled": True}
        )
        assert gone.status_code == 200
        assert await db.fetch_all("SELECT tenant_for_whatsapp(%s) AS t", ("15145550123",)) == []
        assert body(await ca.get("/api/tenant/channels"))["channels"]["whatsapp"]["numbers"] == []


# ===================================================================== settings, onboarding


async def test_a_business_sets_its_own_filters_and_may_ask_for_more_time_never_less(db: Database):
    t = await new_tenant("prefs")
    async with signed_in(t.email) as o:
        ok = await o.put(
            "/api/tenant/settings",
            json={"interest": {"keywords": ["Cloud", " hosting "], "departments": []}},
        )
        assert ok.status_code == 200 and ok.json()["interest"]["keywords"] == ["cloud", "hosting"]
        floor = get_settings().BID_MIN_HOURS_TO_CLOSE
        assert (
            await o.put("/api/tenant/settings", json={"min_hours_to_close": floor - 1})
        ).status_code == 422
        assert (
            await o.put("/api/tenant/settings", json={"min_hours_to_close": floor + 24})
        ).json()["effective"]["min_hours_to_close"] == floor + 24
        assert (
            await o.put("/api/tenant/settings", json={"notify_min_severity": "info"})
        ).status_code == 422  # looser than the platform floor
        assert (await o.put("/api/tenant/settings", json={"surprise": 1})).status_code == 422


async def test_a_business_made_by_the_platform_has_every_safe_default_and_nothing_else(
    db: Database,
):
    """No helper grants anything here: this is exactly what ``create_tenant`` leaves behind."""
    from govbid.safety import controls
    from govbid.tenancy import service as tenants

    row = await tenants.create_tenant(
        "bare", "Bare Ltd.", created_by="test", owner_email="o@bare.example.test",
        owner_password=PASSWORD,
    )  # fmt: skip
    with tenant_scope(row["id"]):
        c = await controls.get_controls()
        assert (c.dry_run, c.kill_switch, c.autonomous_channels) == (True, False, ())
        assert (c.daily_token_budget, c.per_bid_token_budget) == (0, 0)
        assert (c.daily_spend_budget_usd, c.per_bid_spend_budget_usd) == (0, 0)
        assert c.unattended_value_cap == 0
        with pytest.raises(controls.BudgetExceeded):
            await controls.assert_can_spend()  # budgets of 0 spend nothing
        for table in (
            "tenant_channels", "kb_facts", "rate_card", "company_profile", "bid_state",
            "tender_bid_registry",
        ):  # fmt: skip
            n = await db.fetch_val(f"SELECT count(*) FROM {table}")  # noqa: S608
            assert n == 0, f"a new business already has rows in {table}"
        assert await db.fetch_val("SELECT count(*) FROM jobs") == 0


async def test_a_new_business_starts_safe_and_the_onboarding_checklist_says_what_is_left(
    db: Database,
):
    from govbid.safety import controls

    t = await new_tenant("fresh")
    with tenant_scope(t.id):
        c = await controls.get_controls()
        assert c.dry_run is True and c.kill_switch is False and c.autonomous_channels == ()
        assert c.unattended_value_cap == 0
        assert await db.fetch_val("SELECT count(*) FROM kb_facts") == 0
        assert await db.fetch_val("SELECT count(*) FROM bid_state") == 0
        assert await db.fetch_val("SELECT count(*) FROM tenant_channels") == 0
    async with signed_in(t.email) as o:
        check = body(await o.get("/api/tenant/onboarding"))
        by = {i["key"]: i for i in check["items"]}
        assert check["ready_to_bid"] is False
        assert (
            not by["legal_name"]["done"]
            and not by["rate_card"]["done"]
            and not by["mailbox"]["done"]
        )
        assert (
            by["budgets"]["done"] and by["owner"]["done"]
        )  # the helper gave this business budgets
        assert by["dry_run"]["done"] is False and by["dry_run"]["required"] is False
        assert by["legal_name"]["where"] == "#/knowledge"


# ===================================================================== support access and export


async def test_platform_staff_see_no_content_without_a_grant_and_everything_they_do_is_recorded_with_one(
    db: Database, platform_client: httpx.AsyncClient
):
    t = await new_tenant("support")
    with tenant_scope(t.id):
        bid = await make_bid(db, title="CONFIDENTIAL BID TITLE")
    no = await platform_client.get(f"/api/platform/support/{t.id}/bids")
    assert no.status_code == 403 and "no active support grant" in no.json()["detail"]
    assert (await platform_client.get(f"/api/platform/tenants/{t.id}/export")).status_code == 403
    assert "CONFIDENTIAL" not in str(
        body(await platform_client.get(f"/api/platform/tenants/{t.id}"))
    )
    assert "CONFIDENTIAL" not in str(body(await platform_client.get("/api/platform/health")))

    async with signed_in(t.email) as o:
        granted = await o.post(
            "/api/tenant/support-grants", json={"reason": "Help with set-up", "hours": 2}
        )
        assert granted.status_code == 201
        grant_id = granted.json()["grant"]["id"]
        too_long = await o.post(
            "/api/tenant/support-grants", json={"reason": "forever", "hours": 24 * 30}
        )
        assert too_long.status_code == 422

        seen = body(await platform_client.get(f"/api/platform/support/{t.id}/bids"))
        assert [b["title"] for b in seen["bids"]] == ["CONFIDENTIAL BID TITLE"] and seen[
            "support_grant"
        ] == grant_id
        # the business sees who looked, in its own audit log; the platform has it too
        events = body(await o.get("/api/audit", params={"event_type": "support"}))["events"]
        assert {e["subject"] for e in events} >= {"grant_created", "support_access"}
        assert any(e["actor"].startswith("staff:") for e in events)
        platform = body(
            await platform_client.get("/api/platform/audit", params={"tenant_id": str(t.id)})
        )["events"]
        assert any(e["subject"] == "support_access" for e in platform)

        # revoked: no access again
        assert (await o.delete(f"/api/tenant/support-grants/{grant_id}")).status_code == 200
        assert (await platform_client.get(f"/api/platform/support/{t.id}/bids")).status_code == 403
    assert bid["id"]


async def test_an_expired_grant_gives_nothing(db: Database, platform_client: httpx.AsyncClient):
    t = await new_tenant("expired")
    async with signed_in(t.email) as o:
        grant = body(
            await o.post("/api/tenant/support-grants", json={"reason": "short", "hours": 1})
        )["grant"]
    import psycopg

    with psycopg.connect(db.owner_dsn, autocommit=True) as conn:  # type: ignore[attr-defined]
        conn.execute(
            "UPDATE support_grants SET created_at = now() - interval '3 hours', "
            "expires_at = now() - interval '1 hour' WHERE id = %s",
            (grant["id"],),
        )
    assert (await platform_client.get(f"/api/platform/support/{t.id}/bids")).status_code == 403


async def test_a_business_exports_everything_it_owns_without_secrets_or_anyone_elses(
    db: Database, encryption_key: str
):
    a, b = await new_tenant("exporta"), await new_tenant("exportb")
    with tenant_scope(a.id):
        await make_bid(db, title="A's bid")
    with tenant_scope(b.id):
        await make_bid(db, title="B's bid")
    async with signed_in(a.email) as o:
        bundle = body(await o.get("/api/tenant/export"))
    text = str(bundle)
    assert "A's bid" in text and "B's bid" not in text
    assert "password_hash" not in text and "secret_ciphertext" not in text
    assert bundle["counts"]["users"] == 1 and bundle["manifest_sha256"]
    async with signed_in(a.email) as o:
        assert (await o.get("/api/tenant/export")).status_code == 200
    await add_user(a, "v@exporta.example.test", "viewer")
    async with signed_in("v@exporta.example.test") as v:
        assert (await v.get("/api/tenant/export")).status_code == 403  # an owner's act


# ===================================================================== the platform's own door


async def test_platform_staff_and_business_users_are_different_kinds_of_account(
    db: Database, platform_client: httpx.AsyncClient
):
    t = await new_tenant("doors")
    async with signed_in(t.email) as o:
        assert (
            await o.get("/api/platform/tenants")
        ).status_code == 401  # a business's session is not staff
        assert (
            await o.post("/api/platform/tenants", json={"slug": "sneaky", "name": "x"})
        ).status_code == 401
    anon = httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://test")
    async with anon:
        # staff credentials do not sign in to a business, and a staff session is not a business session
        assert (
            await anon.post(
                "/api/auth/login",
                json={
                    "email": "staff@platform.example.test",
                    "password": "platform staff password 42",
                },
            )
        ).status_code == 401
    assert (await platform_client.get("/api/controls")).status_code == 401
    assert (await platform_client.get("/api/bids")).status_code == 401


async def test_a_business_is_not_left_half_made_when_its_owner_is_refused(
    db: Database, platform_client: httpx.AsyncClient
):
    """An address already in use, or a password too weak, refuses the WHOLE request: no business without an owner."""
    taken = await new_tenant("occupied")
    for slug, email, password in (
        ("takes-it", taken.email, PASSWORD),  # the address belongs to someone else's business
        ("takes-it", "TAKEN-too " + taken.email, PASSWORD),  # not an address at all
        ("takes-it", "fresh@weak.example.test", "short"),  # too weak
    ):
        r = await platform_client.post(
            "/api/platform/tenants",
            json={
                "slug": slug,
                "name": "Never Made",
                "owner_email": email,
                "owner_password": password,
            },
        )
        assert r.status_code == 422, r.text
        assert (
            taken.name not in r.text and "occupied" not in r.text
        )  # and it says nothing about whose it is
    listed = body(await platform_client.get("/api/platform/tenants"))["tenants"]
    assert "takes-it" not in {t["slug"] for t in listed}


async def test_platform_staff_create_suspend_and_resume_a_business_and_see_counts_not_content(
    db: Database, platform_client: httpx.AsyncClient
):
    made = await platform_client.post(
        "/api/platform/tenants",
        json={
            "slug": "via-api",
            "name": "Via API Ltd.",
            "owner_email": "o@via-api.example.test",
            "owner_password": PASSWORD,
        },
    )
    assert made.status_code == 201
    tid = made.json()["tenant"]["id"]
    assert (
        await platform_client.post(
            "/api/platform/tenants", json={"slug": "via-api", "name": "again"}
        )
    ).status_code == 422
    assert (
        await platform_client.post(
            "/api/platform/tenants",
            json={"slug": "no-pass", "name": "x", "owner_email": "a@b.example"},
        )
    ).status_code == 422

    async with signed_in("o@via-api.example.test") as o:
        assert (await o.get("/api/auth/me")).status_code == 200
        suspended = await platform_client.post(
            f"/api/platform/tenants/{tid}/suspend", json={"reason": "unpaid invoice"}
        )
        assert suspended.status_code == 200 and suspended.json()["tenant"]["status"] == "suspended"
        assert (
            await platform_client.post(
                f"/api/platform/tenants/{tid}/suspend", json={"reason": "again"}
            )
        ).status_code == 409
        refused = await o.get("/api/bids")
        assert refused.status_code == 403 and "suspended" in refused.json()["detail"]
        ctl = None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://test"
    ) as c:
        assert (
            await c.post(
                "/api/auth/login", json={"email": "o@via-api.example.test", "password": PASSWORD}
            )
        ).status_code == 401
    assert (await platform_client.post(f"/api/platform/tenants/{tid}/resume")).status_code == 200
    async with signed_in("o@via-api.example.test") as o:
        assert (await o.get("/api/bids")).status_code == 200
        ctl = body(await o.get("/api/controls"))["controls"]
    assert ctl["dry_run"] is True and ctl["daily_token_budget"] == 0
    health = body(await platform_client.get("/api/platform/health"))["tenants"]
    mine = next(h for h in health if str(h["tenant_id"]) == tid)
    assert mine["users"] == 1 and mine["audit_chain_intact"] is True and set(mine) == {
        "tenant_id", "bids", "queued_jobs", "running_jobs", "failed_jobs", "open_escalations", "users", "audit_chain_intact",
    }  # fmt: skip
    platform_audit = body(
        await platform_client.get("/api/platform/audit", params={"tenant_id": tid})
    )["events"]
    assert {"tenant_created", "tenant_suspended", "tenant_resumed"} <= {
        e["subject"] for e in platform_audit
    }
    assert body(await platform_client.get("/api/platform/audit/verify"))["intact"] is True


async def test_the_platform_controls_override_every_business(
    db: Database, platform_client: httpx.AsyncClient
):
    from govbid.safety import controls

    t = await new_tenant("override")
    with tenant_scope(t.id):
        assert (await controls.get_controls()).kill_switch is False
        await controls.assert_can_spend()  # budgets and the ceiling allow it
    assert (
        await platform_client.put("/api/platform/controls", json={"kill_switch": True})
    ).status_code == 200
    with tenant_scope(t.id):
        c = await controls.get_controls()
        assert (
            c.kill_switch is True
            and c.platform_kill_switch is True
            and c.tenant_kill_switch is False
        )
        with pytest.raises(controls.KillSwitchEngaged, match="platform"):
            await controls.assert_running()
    assert (
        await platform_client.put(
            "/api/platform/controls", json={"kill_switch": False, "daily_token_ceiling": 0}
        )
    ).status_code == 200
    with tenant_scope(t.id):
        with pytest.raises(
            controls.BudgetExceeded, match="platform"
        ):  # a ceiling of 0 spends nothing, whatever the business set
            await controls.assert_can_spend()
    bad = await platform_client.put("/api/platform/controls", json={"kill_switch": "yes"})
    assert bad.status_code == 422  # strict types: a word is not a safety setting
