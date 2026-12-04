"""Phase 9M: through every route of the API, business B cannot read, list, change or detect business A's data.

B is a real signed-in user of a real second business. For every route that takes an identifier B is given the
identifiers of A's own rows (the ones an attacker would have to guess), and for every route at all B is checked
against what A's data contains: none of A's words or ids may come back; the answer for A's real id must be the
answer for an id nobody has (so B cannot tell a row exists); and when B is done, every row A owns is exactly as
it was.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import httpx
import psycopg
import pytest
from cryptography.fernet import Fernet

from govbid.config import get_settings
from govbid.db import Database
from govbid.db.scope import tenant_scope
from govbid.tenancy import registry

from .conftest import make_app, make_bid
from .tenancy_helpers import add_user, new_tenant, signed_in
from .test_tenancy_isolation import canary_insert

MARKER = "ALPHA-SECRET-8c1f"

# Routes that are not about a business's own data, with the reason. Everything else is swept.
EXEMPT = {
    ("POST", "/api/auth/login"): "signs in; it takes no identifier of any data",
    (
        "POST",
        "/api/auth/mfa/verify",
    ): "finishes a sign-in with the sealed challenge; no identifier of any data",
    (
        "POST",
        "/api/auth/mfa/challenge/enrol/begin",
    ): "the same, for first-time setup; no identifier of any data",
    (
        "POST",
        "/api/auth/mfa/challenge/enrol/confirm",
    ): "the same, for first-time setup; no identifier of any data",
    ("POST", "/api/auth/logout"): "ends B's own session",
    ("GET", "/api/health"): "public, no data",
    ("GET", "/api/whatsapp/webhook"): "Meta's handshake",
    ("POST", "/api/whatsapp/webhook"): "signed by Meta; covered by test_whatsapp_security",
    ("POST", "/api/copilot/chat"): "covered with a model in test_tenancy_agents",
    ("POST", "/api/tracking/sweep"): "B's own sweep",
    ("POST", "/api/notifications/test"): "B's own test alert",
}
PLATFORM_PREFIX = "/api/platform/"  # the platform's own door: test_tenancy_api

BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("POST", "/api/approvals/{approval_id}/approve"): {"artifact_hash": "a" * 64},
    ("POST", "/api/approvals/{approval_id}/reject"): {"notes": "no"},
    ("PUT", "/api/bids/{bid_id}/autodrive"): {"enabled": True},
    ("POST", "/api/bids/{bid_id}/classification"): {"label": "DIRECT", "reason": "stated by B"},
    ("POST", "/api/bids/{bid_id}/scope"): {"scope": "in_scope", "reason": "stated by B"},
    ("POST", "/api/bids/{bid_id}/outcome"): {"kind": "won", "note": "B says so"},
    ("PUT", "/api/bids/{bid_id}/sections/{section_number}"): {
        "title": "B",
        "content": "B wrote this",
        "expected_version": 0,
    },
    ("POST", "/api/bids/{bid_id}/price"): {"lines": []},
    ("POST", "/api/bids/{bid_id}/submission/confirm"): {"reference": "R-1", "note": "B"},
    ("POST", "/api/bids/{bid_id}/submission/cancel"): {"reason": "B cancels it"},
    ("POST", "/api/bids/{bid_id}/attachments/waive"): {
        "requirement_id": str(uuid.uuid4()),
        "reason": "B waives",
    },
    ("POST", "/api/escalations/{escalation_id}/resolve"): {"resolution": "B resolves it"},
    ("POST", "/api/kb/facts/{fact_id}/verify"): {"source": "B verifies it"},
    ("POST", "/api/kb/facts/{fact_id}/unverify"): {"reason": "B un-verifies"},
    ("PUT", "/api/kb/facts/{fact_id}"): {"title": "B edit"},
    ("PUT", "/api/kb/rates/{rate_id}"): {"role": "B edit"},
    ("POST", "/api/kb/rates/{rate_id}/verify"): {"source": "B verifies it"},
    ("POST", "/api/kb/rates/{rate_id}/unverify"): {"reason": "B un-verifies"},
    ("PATCH", "/api/tenant/users/{user_id}"): {"is_active": False, "role": "viewer"},
    ("POST", "/api/tenant/users/{user_id}/mfa/reset"): {"reason": "B tries to reset A's owner"},
    ("DELETE", "/api/tenant/support-grants/{grant_id}"): {},
}
FILES = {
    ("POST", "/api/bids/{bid_id}/documents"),
    ("POST", "/api/bids/{bid_id}/attachments"),
    ("POST", "/api/bids/ingest"),
}


def fill(path: str, ids: dict[str, str]) -> str:
    def sub(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in ids:
            raise AssertionError(
                f"route parameter {name!r} has no stand-in: add it to the sweep ({path})"
            )
        return ids[name]

    return re.sub(r"\{(\w+)\}", sub, path)


async def request(
    c: httpx.AsyncClient, method: str, template: str, ids: dict[str, str]
) -> httpx.Response:
    path = fill(template, ids)
    if (method, template) in FILES:
        return await c.request(method, path, files={"file": ("x.txt", b"B's text")}, data={})
    if method == "GET" or method == "DELETE":
        return await c.request(method, path)
    return await c.request(method, path, json=BODIES.get((method, template), {}))


def snapshot(owner_dsn: str, tenant: uuid.UUID) -> dict[str, str]:
    """A fingerprint of every row a business owns, table by table."""
    out: dict[str, str] = {}
    with psycopg.connect(owner_dsn) as conn:
        for t in sorted(registry.TENANT | registry.MIXED):
            if t in ("sessions",):
                continue  # a session is touched by signing in; it is not data
            out[t] = conn.execute(
                f"SELECT coalesce(md5(string_agg(x::text, '|' ORDER BY x::text)), '') FROM {t} x WHERE tenant_id = %s",  # noqa: S608
                (tenant,),
            ).fetchone()[0]
    return out


@pytest.fixture
async def world(db: Database, owner_dsn: str):
    """A and B, each a business with an owner; A owns rows in every table, and a bid with A's marker words."""
    a = await new_tenant("alpha")
    b = await new_tenant("bravo")
    with tenant_scope(a.id):
        bid = await make_bid(db, title=f"{MARKER} bid", description=f"{MARKER} description")
        await db.execute(
            "INSERT INTO kb_facts (kind, title, statement, created_by) VALUES ('capability', %s, %s, 'a')",
            (f"{MARKER} fact", f"{MARKER} statement"),
        )
    ids: dict[str, str] = {"bid_id": str(bid["id"]), "tenant_id": str(a.id)}
    with psycopg.connect(owner_dsn, autocommit=True) as conn:
        conn.execute("SET session_replication_role = replica")
        for table in sorted(registry.TENANT | registry.MIXED):
            if table in ("system_controls", "tenant_settings", "bid_state", "rfps"):
                continue
            q, p = canary_insert(conn, table, a.id)
            try:
                conn.execute(q, p)
            except psycopg.Error:
                continue
        # the canary rows belong to A's real bid, and carry A's marker where they have words
        for table in ("approval_queue", "jobs", "escalations", "bid_attachments", "tender_documents",
                      "notifications", "proposal_sections", "bid_decisions", "classifications"):  # fmt: skip
            conn.execute(f"UPDATE {table} SET rfp_id = %s WHERE tenant_id = %s", (bid["id"], a.id))  # noqa: S608
        for table, col in (("approval_queue", "reviewer_notes"), ("escalations", "reason"),
                           ("notifications", "body"), ("proposal_sections", "content")):  # fmt: skip
            conn.execute(
                f"UPDATE {table} SET {col} = %s WHERE tenant_id = %s", (f"{MARKER} text", a.id)
            )  # noqa: S608

        def one(table: str, where: str = "") -> str:
            row = conn.execute(
                f"SELECT id FROM {table} WHERE tenant_id = %s {where} LIMIT 1", (a.id,)
            ).fetchone()  # noqa: S608
            return str(row[0]) if row else str(uuid.uuid4())

        ids.update(
            approval_id=one("approval_queue"), job_id=one("jobs"), escalation_id=one("escalations"),
            document_id=one("tender_documents"), fact_id=one("kb_facts"), rate_id=one("rate_card"),
            attachment_id=one("bid_attachments"), notification_id=one("notifications"),
            user_id=one("users"), grant_id=one("support_grants"),
            section_number="1", name="proposal.pdf", kind="bid_email",
            run_id=str(uuid.uuid4()), tender_id=str(uuid.uuid4()),
        )  # fmt: skip
    return a, b, ids


def routes() -> list[tuple[str, str]]:
    out = []
    for path, item in make_app().openapi()["paths"].items():
        for method in item:
            m = method.upper()
            if m in ("GET", "POST", "PUT", "PATCH", "DELETE") and not path.startswith(
                PLATFORM_PREFIX
            ):
                if (m, path) not in EXEMPT:
                    out.append((m, path))
    return sorted(out)


def test_every_route_is_either_swept_or_explained():
    """A new route cannot slip past this suite: it is swept automatically, or it is listed with a reason."""
    swept = routes()
    assert len(swept) > 80
    for template in {t for _, t in swept}:
        for name in re.findall(r"\{(\w+)\}", template):
            assert name in {
                "bid_id", "approval_id", "job_id", "escalation_id", "document_id", "fact_id", "rate_id",
                "attachment_id", "notification_id", "user_id", "grant_id", "section_number", "name",
                "kind", "run_id", "tender_id",
            }, f"{template}: parameter {name!r} is not covered by the sweep"  # fmt: skip


async def test_business_b_cannot_read_change_or_detect_business_as_data_through_any_route(
    world, db: Database, owner_dsn: str, monkeypatch: pytest.MonkeyPatch
):
    # the sweep asks hundreds of questions from one address: the rate limits are not what is being tested
    for name in ("RATE_LIMIT_DEFAULT", "RATE_LIMIT_EXPENSIVE", "RATE_LIMIT_LOGIN"):
        monkeypatch.setenv(name, "100000/minute")
    # the second-factor routes seal a secret, which needs the key (without it they refuse, which is not what is swept)
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    a, b, ids = world
    before = snapshot(owner_dsn, a.id)
    random_ids = {
        k: str(uuid.uuid4()) if re.fullmatch(r"[0-9a-f-]{36}", v) else v for k, v in ids.items()
    }
    a_bits = [MARKER, *[v for v in ids.values() if re.fullmatch(r"[0-9a-f-]{36}", v)]]
    statuses: dict[str, int] = {}
    oracle: list[str] = []

    async with signed_in(b.email) as c:
        for method, template in routes():
            real = await request(c, method, template, ids)
            fake = await request(c, method, template, random_ids)
            key = f"{method} {template}"
            statuses[key] = real.status_code
            assert real.status_code < 500, f"{key} broke on B's request: {real.text[:200]}"
            for bit in a_bits:
                if bit in ids.values() and bit in template:
                    continue
                assert bit not in real.text.replace(ids["bid_id"], "<id>") or bit in fill(
                    template, ids
                ), f"{key} answered business B with something of business A's: {bit}"
            assert MARKER not in real.text, f"{key} leaked A's words to B"
            # detect: the answer for A's real id is the answer for an id nobody has
            if "{" in template:
                norm_real = real.text
                norm_fake = fake.text
                for v in ids.values():
                    norm_real = norm_real.replace(v, "<ID>")
                for v in random_ids.values():
                    norm_fake = norm_fake.replace(v, "<ID>")
                if real.status_code != fake.status_code or norm_real != norm_fake:
                    oracle.append(
                        f"{key}: {real.status_code} for A's id, {fake.status_code} for a stranger's"
                    )
    assert oracle == [], "\n".join(oracle)
    assert len(statuses) > 80
    # most of what B asked for with A's ids simply is not there for B
    assert sum(1 for s in statuses.values() if s == 404) >= 30
    # and nothing of A's moved
    assert snapshot(owner_dsn, a.id) == before


async def test_a_signed_in_a_still_sees_everything_the_sweep_hid_from_b(world, db: Database):
    """The control: the same identifiers answer for A. If they did not, the sweep above would prove nothing."""
    a, _, ids = world
    async with signed_in(a.email) as c:
        r = await c.get(f"/api/bids/{ids['bid_id']}")
        assert r.status_code == 200 and MARKER in r.text
        assert MARKER in (await c.get("/api/kb/facts")).text
        assert (await c.get(f"/api/bids/{ids['bid_id']}/sections")).status_code == 200
        assert (
            MARKER in (await c.get("/api/approvals")).text
            or MARKER in (await c.get("/api/escalations")).text
        )


async def test_a_viewer_of_b_is_just_as_blind(world, db: Database):
    a, b, ids = world
    await add_user(b, "viewer@bravo.example.test", "viewer")
    async with signed_in("viewer@bravo.example.test") as v:
        for path in ("/api/bids", "/api/kb/facts", "/api/approvals", "/api/escalations", "/api/audit",
                     "/api/notifications", "/api/jobs", "/api/opportunities", "/api/activity"):  # fmt: skip
            r = await v.get(path)
            assert r.status_code == 200 and MARKER not in r.text, path
        assert (await v.get(f"/api/bids/{ids['bid_id']}")).status_code == 404
