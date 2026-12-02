"""Helpers for the multi-tenant tests: more businesses, and clients signed in to each."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import httpx

from govbid.db import Database
from govbid.db.scope import tenant_scope
from govbid.tenancy import service as tenants

from .conftest import make_app

PASSWORD = "a long enough password 42"


async def new_tenant(
    slug: str, name: str | None = None, *, db: Database | None = None
) -> SimpleNamespace:
    """A business with an owner (``owner@<slug>.example.test``) and generous budgets, as a platform admin makes it."""
    from govbid.safety import controls

    email = f"owner@{slug}.example.test"
    row = await tenants.create_tenant(
        slug,
        name or f"{slug.title()} Ltd.",
        created_by="test",
        owner_email=email,
        owner_password=PASSWORD,
        db=db,
    )
    with tenant_scope(row["id"]):
        await controls.update_controls(
            {"daily_token_budget": 10_000_000, "per_bid_token_budget": 10_000_000},
            updated_by="test-setup",
            db=db,
        )
    return SimpleNamespace(
        id=row["id"], slug=slug, name=row["name"], email=email, password=PASSWORD
    )


async def add_user(tenant: SimpleNamespace, email: str, role: str) -> None:
    from govbid.auth import service

    with tenant_scope(tenant.id):
        await service.create_user(email, PASSWORD, role=role)


@asynccontextmanager
async def signed_in(
    email: str, password: str = PASSWORD, *, transport: str = "bearer"
) -> AsyncIterator[httpx.AsyncClient]:
    """An in-process client signed in as ``email``: a bearer token (no CSRF needed) or, with
    ``transport="cookie"``, the browser's way (HttpOnly cookie plus the CSRF header the page would send)."""
    transport_ = httpx.ASGITransport(app=make_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport_, base_url="http://test") as c:
        r = await c.post(
            "/api/auth/login", json={"email": email, "password": password, "transport": transport}
        )
        assert r.status_code == 200, r.text
        if transport == "bearer":
            c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        else:
            c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        yield c


def body(r: httpx.Response) -> Any:
    assert r.status_code < 300, (r.status_code, r.text)
    return r.json()
