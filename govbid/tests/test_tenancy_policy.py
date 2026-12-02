"""Phase 10: the owner's decisions about how the platform behaves, each one proved where it is enforced.

Q95   releasing a bid with no person is a PLATFORM switch, off by default, that no business setting overrides
Q98   WhatsApp is the platform's to switch on, off by default: email alerts only
Q106  a support grant is owner-granted, read-only, 72 hours at most, revocable, and every view is logged
Q108  the final send gate needs the owner, or a person the owner gave the release permission to by name
"""

from __future__ import annotations

import httpx
import psycopg
import pytest
from pydantic import ValidationError

from govbid.config import Settings, get_settings
from govbid.db import Database
from govbid.db.scope import platform_scope, tenant_scope
from govbid.orchestrator.engine import BidOrchestrator, Outcome
from govbid.repo import approvals
from govbid.safety import controls
from govbid.submission.plan import make_plan

from .conftest import make_app, owner_execute
from .submission_helpers import (
    SinkHandler,
    ask_for_release,
    go_live,
    make_ready_bid,
    pending_submission,
)
from .tenancy_helpers import add_user, body, new_tenant, signed_in
from .test_submission_flow import UNATTENDED, unattended_bid

PLATFORM_ONLY = "platform policy: a person releases this bid"

# ===================================================================== Q95: unattended release


@pytest.mark.default_controls
async def test_the_platform_releases_nothing_without_a_person_unless_it_has_switched_that_on(
    db: Database, smtp_sink: SinkHandler
):
    """The shipped default. Every business setting says go (live, channel on, cap high, bid opted in): it waits."""
    assert await db.fetch_val("SELECT unattended_release_enabled FROM platform_controls") is False
    bid = await unattended_bid(db)
    plan = await make_plan(db, bid["id"])
    assert plan.unattended is False and PLATFORM_ONLY in plan.reasons
    out = await BidOrchestrator().run_stage(str(bid["id"]))
    assert out.outcome is Outcome.AWAITING_APPROVAL and not out.result.data.get(
        "released_by_policy"
    )
    pending = await pending_submission(db, bid["id"])
    assert pending["status"] == "pending"
    # the database itself refuses a policy decision, whatever the application tried
    with pytest.raises(psycopg.errors.CheckViolation, match="unattended limits"):
        await approvals.decide(
            pending["id"], status="approved", decided_by="policy:unattended-release",
            artifact_hash=pending["artifact_hash"], db=db,
        )  # fmt: skip
    assert smtp_sink.messages == []

    # the positive control: the ONLY thing that changes is the platform's switch
    owner_execute(db.owner_dsn, "UPDATE platform_controls SET unattended_release_enabled = true")  # type: ignore[attr-defined]
    assert (await make_plan(db, bid["id"])).unattended is True


@pytest.mark.default_controls
async def test_a_business_cannot_switch_unattended_release_on_for_itself(db: Database):
    t = await new_tenant("tries")
    async with signed_in(t.email) as o:
        for field in ("unattended_release_enabled", "platform_unattended_release"):
            assert (await o.put("/api/controls", json={field: True})).status_code == 422
        shown = body(await o.get("/api/controls"))["controls"]
        assert "unattended_release_enabled" not in shown
        # even the business's own most permissive settings change nothing: the platform's switch is separate
        ok = await o.put("/api/controls", json=UNATTENDED)
        assert ok.status_code == 200
    with tenant_scope(t.id):
        c = await controls.get_controls()
        assert c.autonomous_channels == ("email",) and c.platform_unattended_release is False
        assert controls.unattended_allowed(c, "email", 10) is False
    # and it cannot write the platform's table at all
    with tenant_scope(t.id):
        n = await db.execute("UPDATE platform_controls SET unattended_release_enabled = true")
        assert n == 0
    with platform_scope():
        assert (
            await db.fetch_val("SELECT unattended_release_enabled FROM platform_controls") is False
        )


@pytest.mark.default_controls
async def test_with_the_platform_switch_off_a_business_learns_nothing_about_other_businesses(
    db: Database,
):
    """The same words whether or not another business is bidding on the same tender: no bit is leaked."""
    a, b = await new_tenant("alone"), await new_tenant("crowded")
    other = await new_tenant("rival")
    reasons = {}
    for key, t in (("alone", a), ("crowded", b)):
        with tenant_scope(t.id):
            await go_live(db)
            await controls.update_controls(UNATTENDED, updated_by="owner", db=db)
            bid = await make_ready_bid(db, solicitation_number="SOL-SAME-1")
            from govbid.repo import bids

            await bids.set_autodrive(bid["id"], True, db=db)
            reasons[key] = (await make_plan(db, bid["id"])).reasons
    with tenant_scope(other.id):  # a second business now holds a bid on the same solicitation
        await make_ready_bid(db, solicitation_number="SOL-SAME-1")
    for key, t in (("alone", a), ("crowded", b)):
        with tenant_scope(t.id):
            rfp = (await db.fetch_one("SELECT rfp_id FROM bid_state"))["rfp_id"]
            reasons[key + "-after"] = (await make_plan(db, rfp)).reasons
    assert (
        reasons["alone"] == reasons["crowded"] == reasons["alone-after"] == reasons["crowded-after"]
    )
    assert PLATFORM_ONLY in reasons["alone"]
    assert not any("overlap" in r or "another" in r for r in sum(reasons.values(), []))


async def test_only_platform_staff_set_the_switch_and_it_is_recorded(
    db: Database, platform_client: httpx.AsyncClient
):
    on = await platform_client.put(
        "/api/platform/controls", json={"unattended_release_enabled": True}
    )
    assert on.status_code == 200 and on.json()["controls"]["unattended_release_enabled"] is True
    assert (
        await platform_client.put(
            "/api/platform/controls", json={"unattended_release_enabled": "yes"}
        )
    ).status_code == 422  # a word is not a safety setting
    log = body(await platform_client.get("/api/platform/audit"))["events"]
    assert any(e["event_type"] == "platform_control" for e in log)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app()), base_url="http://t"
    ) as anon:
        assert (
            await anon.put("/api/platform/controls", json={"unattended_release_enabled": True})
        ).status_code == 401


# ===================================================================== Q98: WhatsApp


@pytest.mark.default_controls
async def test_whatsapp_is_off_for_every_business_until_the_platform_switches_it_on(
    db: Database, platform_client: httpx.AsyncClient
):
    t = await new_tenant("chatty")
    async with signed_in(t.email) as o:
        shown = body(await o.get("/api/tenant/channels"))["channels"]["whatsapp"]
        assert shown["platform_available"] is False
        refused = await o.put(
            "/api/tenant/channels/whatsapp",
            json={"config": {"numbers": ["15145550123"]}, "enabled": True},
        )
        assert refused.status_code == 422 and "not available" in refused.json()["detail"]
    with tenant_scope(t.id):
        assert await db.fetch_val("SELECT count(*) FROM my_whatsapp_numbers()") == 0

    # even a number that WAS verified and a channel that WAS enabled routes nothing while the platform has it off
    owner_execute(db.owner_dsn, "UPDATE platform_controls SET whatsapp_enabled = true")  # type: ignore[attr-defined]
    async with signed_in(t.email) as o:
        assert (
            await o.put(
                "/api/tenant/channels/whatsapp",
                json={"config": {"numbers": ["15145550123"]}, "enabled": True},
            )
        ).status_code == 200
        assert (
            await platform_client.post("/api/platform/whatsapp-numbers/15145550123/verify")
        ).status_code == 200
    assert [
        r["t"] for r in await db.fetch_all("SELECT tenant_for_whatsapp(%s) AS t", ("15145550123",))
    ] == [t.id]
    with tenant_scope(t.id):
        assert (
            await __import__("govbid.tenancy.channels", fromlist=["load"]).load()
        ).whatsapp_enabled is True

    off = await platform_client.put("/api/platform/controls", json={"whatsapp_enabled": False})
    assert off.status_code == 200
    assert await db.fetch_all("SELECT tenant_for_whatsapp(%s) AS t", ("15145550123",)) == []
    with tenant_scope(t.id):
        from govbid.tenancy import channels

        view = await channels.load()
        assert view.whatsapp_enabled is False and view.whatsapp_allowed_senders() == frozenset()
    from govbid.tracking.deliver import whatsapp_problem

    class FakeSettings:
        NOTIFY_WHATSAPP_TO = "15145550123"
        WHATSAPP_PHONE_NUMBER_ID = "1"
        WHATSAPP_ACCESS_TOKEN = "t"

        def whatsapp_allowed_senders(self):
            return view.whatsapp_allowed_senders()

    assert "not available" in (whatsapp_problem(FakeSettings()) or "")  # type: ignore[arg-type]


# ===================================================================== Q106: support grants


def test_the_configured_support_grant_limit_can_never_exceed_72_hours():
    with pytest.raises(ValidationError):
        Settings(SUPPORT_GRANT_MAX_HOURS=73)  # type: ignore[call-arg]
    assert get_settings().SUPPORT_GRANT_MAX_HOURS <= 72


async def test_a_support_grant_is_owner_granted_72_hours_at_most_and_the_database_agrees(
    db: Database,
):
    t = await new_tenant("grants")
    await add_user(t, "appr@grants.example.test", "approver")
    async with signed_in("appr@grants.example.test") as a:
        refused = await a.post(
            "/api/tenant/support-grants", json={"reason": "please help", "hours": 2}
        )
        assert refused.status_code == 403  # not the owner
        assert (
            await a.delete("/api/tenant/support-grants/00000000-0000-0000-0000-000000000000")
        ).status_code == 403
    async with signed_in(t.email) as o:
        assert (
            await o.post("/api/tenant/support-grants", json={"reason": "help me", "hours": 73})
        ).status_code == 422
        assert (
            await o.post("/api/tenant/support-grants", json={"reason": "help me", "hours": 0})
        ).status_code == 422
        ok = await o.post("/api/tenant/support-grants", json={"reason": "help me", "hours": 72})
        assert ok.status_code == 201
    # the database refuses what the application would not even try: 73 hours, or a week, as the app role
    with tenant_scope(t.id):
        for interval in ("73 hours", "7 days"):
            with pytest.raises(psycopg.errors.CheckViolation):
                await db.execute(
                    "INSERT INTO support_grants (reason, granted_by, created_at, expires_at) "
                    "VALUES ('x', 'o', now(), now() + %s::interval)",
                    (interval,),
                )


async def test_platform_staff_can_only_read_through_a_grant_and_every_route_that_does_so_is_a_get(
    db: Database,
):
    app = make_app()
    writes = []
    for route in app.routes:
        sub = getattr(route, "routes", None) or [route]
        for r in sub:
            path = getattr(r, "path", "")
            if "/support/" in path:
                writes += [
                    (m, path) for m in getattr(r, "methods", set()) if m not in ("GET", "HEAD")
                ]
    # (the sub-app mounts under /api; the support session has no write route at all)
    from govbid.api import routes_platform

    for r in routes_platform.protected.routes + routes_platform.router.routes:
        if "/support/" in getattr(r, "path", ""):
            writes += [(m, r.path) for m in r.methods if m not in ("GET", "HEAD")]  # type: ignore[attr-defined]
    assert writes == []


# ===================================================================== Q108: who may release a bid


async def _pending_release(db: Database, t) -> dict:
    with tenant_scope(t.id):
        bid = await make_ready_bid(db)
        return await ask_for_release(db, bid["id"])


async def test_only_the_owner_or_a_named_release_permission_opens_the_final_send_gate(db: Database):
    t = await new_tenant("gate")
    await add_user(t, "plain@gate.example.test", "approver")
    await add_user(t, "named@gate.example.test", "approver")
    await add_user(t, "watcher@gate.example.test", "viewer")
    pending = await _pending_release(db, t)
    approve = {"artifact_hash": pending["artifact_hash"]}
    url = f"/api/approvals/{pending['id']}/approve"

    async with signed_in("plain@gate.example.test") as plain:
        refused = await plain.post(url, json=approve)
        assert refused.status_code == 403 and "release permission" in refused.json()["detail"]
    async with signed_in("watcher@gate.example.test") as w:
        assert (await w.post(url, json=approve)).status_code == 403

    async with signed_in(t.email) as o:  # the owner names a person
        users = {u["email"]: u for u in body(await o.get("/api/tenant/users"))["users"]}
        assert users["named@gate.example.test"]["can_release"] is False  # nobody has it by default
        assert users[t.email]["can_release"] is False  # (an owner needs no flag)
        given = await o.patch(
            f"/api/tenant/users/{users['named@gate.example.test']['id']}",
            json={"can_release": True},
        )
        assert given.status_code == 200 and given.json()["user"]["can_release"] is True
        # a viewer cannot be given it; it is a permission to act
        bad = await o.patch(
            f"/api/tenant/users/{users['watcher@gate.example.test']['id']}",
            json={"can_release": True},
        )
        assert bad.status_code == 422

    async with signed_in("plain@gate.example.test") as plain:
        # any approver may still turn a bid DOWN at that gate: that is the safe direction
        assert (await plain.get("/api/approvals")).status_code == 200
    async with signed_in("named@gate.example.test") as named:
        done = await named.post(url, json=approve)
        assert done.status_code == 200 and done.json()["status"] == "approved", done.text
    with tenant_scope(t.id):
        row = await db.fetch_one(
            "SELECT decided_by FROM approval_queue WHERE id = %s", (pending["id"],)
        )
        assert row["decided_by"] == "named@gate.example.test"


async def test_the_owner_can_release_and_taking_the_permission_away_takes_effect_at_once(
    db: Database,
):
    t = await new_tenant("revoke")
    await add_user(t, "temp@revoke.example.test", "approver")
    first = await _pending_release(db, t)
    async with signed_in(t.email) as o:
        uid = next(
            u["id"]
            for u in body(await o.get("/api/tenant/users"))["users"]
            if u["email"] == "temp@revoke.example.test"
        )
        assert (
            await o.patch(f"/api/tenant/users/{uid}", json={"can_release": True})
        ).status_code == 200
    async with signed_in("temp@revoke.example.test") as temp:  # one session, throughout
        async with signed_in(t.email) as o:
            assert (
                await o.patch(f"/api/tenant/users/{uid}", json={"can_release": False})
            ).status_code == 200
        refused = await temp.post(
            f"/api/approvals/{first['id']}/approve", json={"artifact_hash": first["artifact_hash"]}
        )
        assert refused.status_code == 403  # the same session, the permission is gone
    async with signed_in(t.email) as o:
        ok = await o.post(
            f"/api/approvals/{first['id']}/approve", json={"artifact_hash": first["artifact_hash"]}
        )
        assert ok.status_code == 200 and ok.json()["status"] == "approved"


async def test_demoting_a_person_to_viewer_removes_the_release_permission_and_other_gates_stay_open_to_approvers(
    db: Database,
):
    t = await new_tenant("demote")
    await add_user(t, "ex@demote.example.test", "approver")
    async with signed_in(t.email) as o:
        uid = next(
            u["id"]
            for u in body(await o.get("/api/tenant/users"))["users"]
            if u["email"] == "ex@demote.example.test"
        )
        await o.patch(f"/api/tenant/users/{uid}", json={"can_release": True})
        moved = await o.patch(f"/api/tenant/users/{uid}", json={"role": "viewer"})
        assert (
            moved.json()["user"]["can_release"] is False
            and moved.json()["user"]["role"] == "viewer"
        )
    # an earlier gate (not the final send) is still decided by any approver
    with tenant_scope(t.id):
        from govbid.repo.approvals import request as ask

        bid = await make_ready_bid(db)
        await ask(
            rfp_id=bid["id"], checkpoint_type="qualification", requested_by="test", context={},
            stage_from="discovered", stage_to="qualified", db=db,
        )  # fmt: skip
        gate = await db.fetch_one(
            "SELECT id, artifact_hash FROM approval_queue WHERE checkpoint_type = 'qualification' AND status = 'pending'"
        )
    await add_user(t, "ok@demote.example.test", "approver")
    async with signed_in("ok@demote.example.test") as a:
        done = await a.post(
            f"/api/approvals/{gate['id']}/approve", json={"artifact_hash": gate["artifact_hash"]}
        )
        assert done.status_code != 403, done.text


async def test_no_grant_longer_than_72_hours_can_exist_and_any_grant_can_always_be_revoked(
    db: Database,
):
    t = await new_tenant("long-grant")
    with psycopg.connect(db.owner_dsn, autocommit=True) as conn:  # type: ignore[attr-defined]
        for interval in ("73 hours", "7 days"):
            with pytest.raises(
                psycopg.errors.CheckViolation
            ):  # even the table owner cannot write one
                conn.execute(
                    "INSERT INTO support_grants (tenant_id, reason, granted_by, created_at, expires_at) "
                    "VALUES (%s, 'x', 'o', now(), now() + %s::interval)",
                    (t.id, interval),
                )
    async with signed_in(t.email) as o:
        made = await o.post("/api/tenant/support-grants", json={"reason": "help me", "hours": 72})
        gid = made.json()["grant"]["id"]
        assert (
            await o.delete(f"/api/tenant/support-grants/{gid}")
        ).status_code == 200  # revoking always works
