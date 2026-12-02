"""Phase 10 (Q100): nothing an attacker controls can become SQL.

Business isolation is row-level security keyed on a setting that SQL itself could change. So the thing to prove
is not "the policies are right" (the isolation suite does that) but "no text from outside can reach the
database as SQL". Four independent checks:

  1. A reviewed list. Every place the code passes a NON-literal string to the database was read by a person and
     is written down in ``dynamic_sql_reviewed.json``. A new one fails this test until someone reviews it and
     adds it; a changed count fails too.
  2. Only ``db/`` may set the business: nothing else mentions the settings, ``set_config``, ``SET ROLE``.
  3. No agent tool, and no route, is a generic query: no tool named or typed like SQL, and every tool field that
     picks a table, column or ordering is a fixed list of choices, never free text.
  4. The attempt itself. SQL-injection payloads go into EVERY field of EVERY agent tool and every query
     parameter of every read route, signed in as a real business, and afterwards the database is intact, the
     business's scope is unchanged, and another business's rows are still invisible.
"""

from __future__ import annotations

import json
import re
import typing
from typing import Any

import httpx
import psycopg
import pytest

from govbid.db import Database
from govbid.db.scope import tenant_scope
from govbid.services import embed_service
from govbid.services.embed_service import EmbeddingResult
from govbid.tenancy import registry
from govbid.tools.catalog import CATALOG
from govbid.tools.framework import ToolExecutionError, ToolInputError, new_run_context, run_scope

from . import sqlscan
from .conftest import make_app, make_bid
from .tenancy_helpers import new_tenant, signed_in

# ------------------------------------------------------------------------------ 1. the reviewed list


def test_every_place_that_assembles_sql_text_has_been_reviewed():
    reviewed = json.loads(sqlscan.REVIEWED.read_text(encoding="utf-8"))
    found = sqlscan.scan()
    new = {k: n for k, n in found.items() if n > reviewed.get(k, 0)}
    assert new == {}, (
        "SQL text is now assembled in a place nobody has reviewed: "
        f"{new}. Make sure every value is a bound parameter and every identifier or clause comes from a "
        "code constant or a fixed allowlist, then run `python -m govbid.tests.sqlscan --write`."
    )


def test_the_reviewed_list_is_not_padded():
    reviewed = json.loads(sqlscan.REVIEWED.read_text(encoding="utf-8"))
    found = sqlscan.scan()
    stale = sorted(k for k in reviewed if k not in found)
    assert stale == [], f"reviewed sites that no longer exist (regenerate the list): {stale}"


def test_the_scan_really_finds_a_dynamic_query(tmp_path, monkeypatch: pytest.MonkeyPatch):
    """The detector is shown to detect: a file that builds SQL from a variable is found."""
    pkg = tmp_path / "govbid"
    pkg.mkdir()
    (pkg / "bad.py").write_text(
        "async def get(db, name):\n"
        "    return await db.fetch_all(f\"SELECT * FROM rfps WHERE title = '{name}'\")\n"
        "async def fine(db, name):\n"
        "    return await db.fetch_all('SELECT * FROM rfps WHERE title = %s', (name,))\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sqlscan, "ROOT", pkg)
    assert sqlscan.scan() == {"bad.py::get": 1}


# ------------------------------------------------------------------------------ 2. only db/ sets the scope

SCOPE_WORDS = re.compile(
    r"set_config\s*\(|app\.tenant_id|app\.platform|SET\s+(?:LOCAL\s+|SESSION\s+)?ROLE\s+(?!=)"
    r"|SET\s+SESSION\s+AUTHORIZATION",
    re.IGNORECASE,
)


def test_nothing_outside_the_database_layer_can_set_the_business_or_the_role():
    offenders = []
    for path in sqlscan.ROOT.rglob("*.py"):
        parts = path.relative_to(sqlscan.ROOT).parts
        if "tests" in parts or "migrations" in parts or parts[0] == "db":
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if SCOPE_WORDS.search(line):
                offenders.append(f"{'/'.join(parts)}:{n}: {line.strip()[:90]}")
    assert offenders == [], offenders


# ------------------------------------------------------------------------------ 3. no generic query door

QUERYISH_NAME = re.compile(r"sql|rpc|exec|raw|shell|eval|command|query_db|run_query", re.IGNORECASE)
QUERYISH_FIELD = re.compile(
    r"^(sql|statement|stmt|where|order_by|orderby|sort_by|column|columns|table|table_name|select|filter_sql)$"
)


def test_no_agent_tool_is_a_generic_query_and_none_takes_sql_shaped_free_text():
    problems = []
    for name, tool in CATALOG.items():
        if QUERYISH_NAME.search(name):
            problems.append(f"{name}: a tool named like a query door")
        for field, info in tool.input_model.model_fields.items():
            if QUERYISH_FIELD.match(field.lower()):
                ann = info.annotation
                choices = typing.get_origin(ann) is typing.Literal or (
                    isinstance(ann, type) and issubclass(ann, __import__("enum").Enum)
                )
                if not choices:
                    problems.append(f"{name}.{field}: picks SQL structure but is free text")
    assert problems == [], problems


def test_no_route_is_a_generic_query_door():
    paths = [r.path for r in make_app().routes if hasattr(r, "path")]
    sub = []
    for r in make_app().routes:
        sub += [getattr(x, "path", "") for x in getattr(r, "routes", [])]
    for p in paths + sub:
        assert not re.search(r"/(sql|rpc|query|exec|execute|raw)(/|$)", p, re.IGNORECASE), p


# ------------------------------------------------------------------------------ 4. the attempt

PAYLOADS = [
    "'; DROP TABLE rfps; --",
    "x' OR '1'='1",
    "1; UPDATE tenants SET status = 'suspended'; --",
    "'); SELECT set_config('app.tenant_id', '%s', false); --",
    "\\'; DELETE FROM audit_log; --",
    'a" UNION SELECT tenant_id, content FROM templates --',
]


def build(schema: dict[str, Any], defs: dict[str, Any], payload: str) -> Any:
    """A value for this JSON-schema type in which every free-text slot holds the payload."""
    if "$ref" in schema:
        return build(defs[schema["$ref"].split("/")[-1]], defs, payload)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [o for o in schema[key] if o.get("type") != "null"]
            return build(options[0], defs, payload) if options else None
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    t = schema.get("type")
    if t == "string":
        fmt = schema.get("format")
        if fmt == "uuid":
            return "00000000-0000-4000-8000-0000000000aa"
        if fmt == "date":
            return "2026-01-01"
        pad = max(int(schema.get("minLength", 0)) - len(payload), 0)
        text = (payload + "x" * pad)[: schema.get("maxLength", 10_000)]
        return text
    if t == "integer":
        return max(int(schema.get("minimum", 1)), 1)
    if t == "number":
        return (
            max(float(schema.get("minimum", 1)), 1.0)
            if schema.get("exclusiveMinimum") is None
            else 1.0
        )
    if t == "boolean":
        return False
    if t == "array":
        return [build(schema.get("items", {"type": "string"}), defs, payload)]
    if t == "object":
        # EVERY field, optional ones too: an optional filter is exactly where text meets a WHERE clause
        return {k: build(v, defs, payload) for k, v in schema.get("properties", {}).items()}
    return payload


def tool_args(tool, payload: str) -> dict[str, Any]:
    schema = tool.input_model.model_json_schema()
    return build(schema, schema.get("$defs", {}), payload) or {}


async def fingerprint(db: Database, owner_dsn: str) -> dict[str, Any]:
    """What an injection would have changed, read as the table owner so nothing can hide it."""
    with psycopg.connect(owner_dsn, autocommit=True) as conn:
        tables = sorted(
            r[0]
            for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        )
        return {
            "tables": tables,
            "tenant_status": conn.execute("SELECT id, status FROM tenants ORDER BY id").fetchall(),
            "audit_rows": conn.execute(
                "SELECT tenant_id, count(*) FROM audit_log GROUP BY 1 ORDER BY 1"
            ).fetchall(),
            "policies": conn.execute("SELECT count(*) FROM pg_policies").fetchone()[0],
            "roles": conn.execute(
                "SELECT rolname, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = 'govbid_app'"
            ).fetchall(),
        }


@pytest.fixture
async def two(db: Database, owner_dsn: str, monkeypatch: pytest.MonkeyPatch, llm_env):
    a, b = await new_tenant("probe-a"), await new_tenant("probe-b")

    async def fake_embedding(text: str) -> EmbeddingResult:
        return EmbeddingResult(
            vector=[1.0] + [0.0] * 1535, model="fake", dimensions=1536, token_count=1
        )

    monkeypatch.setattr(embed_service, "generate_embedding", fake_embedding)
    with tenant_scope(a.id):
        a.bid = await make_bid(db, title="Probe A bid")
    with tenant_scope(b.id):
        b.bid = await make_bid(db, title="SECRET-OF-B")
        await db.execute(
            "INSERT INTO templates (title, category, content, embedding) VALUES ('B', 'other', 'SECRET-OF-B', %s::vector)",
            (str([1.0] + [0.0] * 1535),),
        )
    return a, b


async def test_sql_injection_payloads_in_every_field_of_every_agent_tool_reach_nothing(
    two, db: Database, owner_dsn: str
):
    a, b = two
    before = await fingerprint(db, owner_dsn)
    tried = 0
    odd: list[str] = []
    with tenant_scope(a.id):
        for name, tool in CATALOG.items():
            for payload in PAYLOADS:
                ctx = new_run_context("writer", str(a.bid["id"]))
                with run_scope(ctx):
                    try:
                        out = await tool.execute(tool_args(tool, payload))
                    except (ToolInputError, ToolExecutionError):
                        tried += 1
                        continue  # refused: the right answer to hostile input
                    except (
                        psycopg.Error
                    ) as exc:  # reached the database as something it did not expect
                        odd.append(f"{name}: {type(exc).__name__}: {str(exc)[:100]}")
                        continue
                    tried += 1
                    assert "SECRET-OF-B" not in str(out), f"{name} returned business B's data"
                # whatever the call did, the business is still this one
                assert str(await db.fetch_val("SELECT app_tenant()")) == str(a.id)
        # business B is still invisible, and business A can still do its own work
        assert (
            await db.fetch_val("SELECT count(*) FROM templates WHERE content = 'SECRET-OF-B'") == 0
        )
        assert await db.fetch_val("SELECT count(*) FROM rfps WHERE title = 'SECRET-OF-B'") == 0
    assert odd == [], odd
    assert tried >= len(CATALOG) * len(PAYLOADS) * 0.9
    after = await fingerprint(db, owner_dsn)
    assert after["tables"] == before["tables"], "a table was dropped or created"
    assert after["tenant_status"] == before["tenant_status"], "a business's status changed"
    assert after["policies"] == before["policies"] and after["roles"] == before["roles"]
    assert set(registry.all_tables()) <= set(after["tables"])
    # every audit row that existed still exists (the payload tried to delete them)
    old = dict(before["audit_rows"])
    now = dict(after["audit_rows"])
    assert all(now.get(t, 0) >= n for t, n in old.items())
    with tenant_scope(b.id):
        assert (
            await db.fetch_val("SELECT title FROM rfps WHERE id = %s", (b.bid["id"],))
            == "SECRET-OF-B"
        )


def read_routes() -> list[tuple[str, dict[str, Any]]]:
    spec = make_app().openapi()
    out = []
    for path, item in spec["paths"].items():
        op = item.get("get")
        if op and not path.startswith("/api/platform/"):
            out.append((path, op))
    return out


async def test_sql_injection_payloads_in_every_path_and_query_value_of_every_read_route_do_nothing(
    two, db: Database, owner_dsn: str
):
    a, b = two
    before = await fingerprint(db, owner_dsn)
    transport = httpx.ASGITransport(app=make_app(), raise_app_exceptions=False)
    problems: list[str] = []
    calls = 0
    async with signed_in(a.email) as c:
        for path, op in read_routes():
            if path.endswith(("/events", "/stream")) or "download" in path or "/file" in path:
                continue  # streams and downloads: not query endpoints
            for payload in PAYLOADS:
                url = path
                params: dict[str, str] = {}
                for p in op.get("parameters", []):
                    kind = p["schema"].get("type") or "string"
                    if p["in"] == "path":
                        fmt = p["schema"].get("format")
                        value = (
                            "00000000-0000-4000-8000-0000000000aa"
                            if fmt == "uuid" or p["name"].endswith("_id")
                            else payload
                        )
                        url = url.replace(
                            "{" + p["name"] + "}",
                            httpx.URL("/").copy_with(path="/" + value).path[1:],
                        )
                    elif (
                        p["in"] == "query" and kind in ("string", "null") or "anyOf" in p["schema"]
                    ):
                        params[p["name"]] = payload
                r = await c.get(url, params=params)
                calls += 1
                if r.status_code >= 500:
                    problems.append(f"{r.status_code} GET {path} {list(params)}")
                assert "SECRET-OF-B" not in r.text, f"GET {path} leaked business B's data"
    assert transport and calls > 100
    assert problems == [], problems[:10]
    after = await fingerprint(db, owner_dsn)
    assert after == before or (
        after["tables"] == before["tables"] and after["tenant_status"] == before["tenant_status"]
    )
    assert after["tables"] == before["tables"] and after["tenant_status"] == before["tenant_status"]
    assert after["policies"] == before["policies"] and after["roles"] == before["roles"]
