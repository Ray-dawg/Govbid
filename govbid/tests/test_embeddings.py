"""Embedding service, tools and generation pipeline (real PostgreSQL + pgvector; fake provider)."""

from __future__ import annotations

import hashlib
import random
from types import SimpleNamespace
from typing import Any

import openai
import pytest

from govbid.config import EMBEDDING_DIMENSIONS, get_settings
from govbid.db import Database
from govbid.pipeline.embeddings import generate_all_embeddings
from govbid.pipeline.validation import audit_embeddings, run_integrity_checks
from govbid.services import embed_service
from govbid.tools.embed_tools import execute_embed_batch, execute_embed_search, execute_embed_text

from .conftest import make_bid


def fake_vector(text: str, dims: int = EMBEDDING_DIMENSIONS) -> list[float]:
    """Deterministic unit-ish vector derived from the text (same text => identical vector)."""
    rng = random.Random(hashlib.sha256(text.encode()).digest())
    return [rng.uniform(-1, 1) for _ in range(dims)]


class FakeOpenAI:
    dims = EMBEDDING_DIMENSIONS
    calls: list[list[str]] = []

    def __init__(self, api_key: str) -> None:
        self.embeddings = SimpleNamespace(create=self._create)

    async def _create(self, *, input: list[str], model: str) -> Any:
        FakeOpenAI.calls.append(list(input))
        data = [
            SimpleNamespace(index=i, embedding=fake_vector(t, FakeOpenAI.dims))
            for i, t in reversed(list(enumerate(input)))  # out of order on purpose
        ]
        return SimpleNamespace(data=data, usage=SimpleNamespace(total_tokens=len(input) * 3))


@pytest.fixture
def fake_openai(monkeypatch: pytest.MonkeyPatch) -> type[FakeOpenAI]:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    get_settings.cache_clear()
    FakeOpenAI.calls = []
    FakeOpenAI.dims = EMBEDDING_DIMENSIONS
    monkeypatch.setattr(openai, "AsyncOpenAI", FakeOpenAI)
    return FakeOpenAI


# ----------------------------------------------------------------------------- generation


async def test_single_embedding(fake_openai):
    r = await embed_service.generate_embedding("hello")
    assert r.vector == fake_vector("hello") and r.dimensions == 1536 and r.token_count == 3


async def test_batch_embedding_preserves_order_and_batches(fake_openai):
    texts = [f"t{i}" for i in range(7)]
    vectors = await embed_service.batch_embed(texts, batch_size=3)
    assert vectors == [fake_vector(t) for t in texts]
    assert [len(c) for c in FakeOpenAI.calls] == [3, 3, 1]


@pytest.mark.parametrize("bad", ["", "   "])
async def test_empty_text_is_rejected(fake_openai, bad: str):
    with pytest.raises(ValueError):
        await embed_service.generate_embedding(bad)
    with pytest.raises(ValueError):
        await embed_service.batch_embed([])


async def test_wrong_vector_width_fails_closed(fake_openai):
    FakeOpenAI.dims = 1024  # e.g. someone configures a 1024-dim model
    with pytest.raises(ValueError, match="1024 dimensions"):
        await embed_service.generate_embedding("x")


async def test_missing_provider_key_is_an_error():
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        await embed_service.generate_embedding("x")


async def test_voyage_provider_requires_its_own_key_not_the_anthropic_key(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "voyage")
    monkeypatch.setenv("EMBEDDING_MODEL", "voyage-3")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "an-anthropic-key")
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="VOYAGE_API_KEY"):
        await embed_service.generate_embedding("x")


# ----------------------------------------------------------------------------- search


async def _embedded_rfp(db: Database, title: str, text: str, **kw: Any) -> dict:
    bid = await make_bid(db, title=title, description=text, **kw)
    lit = "[" + ",".join(repr(x) for x in fake_vector(text)) + "]"
    await db.execute("UPDATE rfps SET embedding = %s::vector WHERE id = %s", (lit, bid["id"]))
    return bid


async def test_similarity_search_ranks_the_matching_document_first(db: Database, fake_openai):
    a = await _embedded_rfp(db, "A", "cloud migration services")
    await _embedded_rfp(db, "B", "uniform procurement")
    await _embedded_rfp(db, "C", "janitorial supplies")
    results = await embed_service.similarity_search(
        "cloud migration services", "rfps", match_count=2
    )
    assert results[0].id == str(a["id"]) and results[0].score > 0.999
    assert len(results) == 2 and results[0].score >= results[1].score
    assert results[0].metadata["title"] == "A"


async def test_similarity_search_filters_on_metadata(db: Database, fake_openai):
    await _embedded_rfp(db, "A", "same text", department="DND")
    await _embedded_rfp(db, "B", "same text", department="PSPC")
    results = await embed_service.similarity_search(
        "same text", "rfps", filter_dict={"department": "PSPC"}
    )
    assert [r.metadata["title"] for r in results] == ["B"]


async def test_similarity_search_refuses_unsafe_requests(db: Database, fake_openai):
    for kwargs in (
        {"table": "approval_queue"},
        {"table": "rfps; DROP TABLE rfps"},
        {"table": "rfps", "match_column": "title"},
        {"table": "rfps", "filter_dict": {"id; DROP TABLE rfps": 1}},
        {"table": "rfps", "filter_dict": {"raw_text": "x"}},
    ):
        with pytest.raises(ValueError):
            await embed_service.similarity_search("q", **kwargs)
    with pytest.raises(ValueError):
        await embed_service.similarity_search("   ", "rfps")


async def test_search_over_chunks_and_templates_tables(db: Database, fake_openai):
    bid = await make_bid(db)
    lit = "[" + ",".join(repr(x) for x in fake_vector("chunk text")) + "]"
    await db.execute(
        "INSERT INTO rfp_chunks (rfp_id, chunk_index, content, section, embedding) "
        "VALUES (%s, 0, 'chunk text', '1.0 Scope', %s::vector)",
        (bid["id"], lit),
    )
    [hit] = await embed_service.similarity_search("chunk text", "rfp_chunks")
    assert hit.content == "chunk text" and hit.metadata["section"] == "1.0 Scope"
    assert await embed_service.similarity_search("anything", "templates") == []


# ----------------------------------------------------------------------------- tools


async def test_embed_tools_return_results_or_error_dicts(db: Database, fake_openai):
    one = await execute_embed_text({"text": "hello"})
    assert one["dimensions"] == 1536 and len(one["vector"]) == 1536
    many = await execute_embed_batch({"texts": ["a", "b"]})
    assert many["count"] == 2
    bad = await execute_embed_text({"text": ""})
    assert "error" in bad
    search = await execute_embed_search({"query": "x", "table": "rfps"})
    assert search["results"] == []
    assert "error" in await execute_embed_search({"query": "x", "table": "approval_queue"})


# ----------------------------------------------------------------------------- pipeline


async def test_generate_all_embeddings_fills_only_missing_rows(db: Database, fake_openai):
    for i in range(5):
        await db.execute(
            "INSERT INTO awards (title, description) VALUES (%s, 'd')", (f"award {i}",)
        )
    await db.execute(
        "INSERT INTO awards (title, description) VALUES (NULL, NULL)"
    )  # nothing to embed
    out = await generate_all_embeddings("awards", batch_size=2, db=db)
    assert out["total"] == 6 and out["embedded"] == 5 and out["skipped"] == 1
    assert await db.fetch_val("SELECT count(*) FROM awards WHERE embedding IS NOT NULL") == 5
    again = await generate_all_embeddings("awards", db=db)
    assert again["embedded"] == 0  # idempotent: only the unembeddable row is left
    with pytest.raises(ValueError):
        await generate_all_embeddings("approval_queue", db=db)


async def test_generation_failure_propagates_and_keeps_completed_batches(db: Database, fake_openai):
    for i in range(4):
        await db.execute("INSERT INTO awards (title) VALUES (%s)", (f"award {i}",))
    FakeOpenAI.dims = 12  # provider returns the wrong width
    with pytest.raises(ValueError):
        await generate_all_embeddings("awards", db=db)
    assert await db.fetch_val("SELECT count(*) FROM awards WHERE embedding IS NOT NULL") == 0


async def test_embedding_audit_flags_zero_vectors(db: Database, fake_openai):
    await db.execute("INSERT INTO awards (title) VALUES ('good')")
    await generate_all_embeddings("awards", db=db)
    audit = await audit_embeddings(db)
    assert audit["healthy"] and audit["tables"]["awards"]["embedded"] == 1
    zero = "[" + ",".join(["0"] * 1536) + "]"
    await db.execute("INSERT INTO awards (title, embedding) VALUES ('zero', %s::vector)", (zero,))
    audit = await audit_embeddings(db)
    assert not audit["healthy"] and audit["tables"]["awards"]["zero_vectors"] == 1


async def test_integrity_checks_detect_real_problems(db: Database):
    clean = await run_integrity_checks(db)
    assert clean["passed"]
    bid = await make_bid(db)
    await db.execute("DELETE FROM bid_state WHERE rfp_id = %s", (bid["id"],))
    broken = await run_integrity_checks(db)
    failed = {c["name"] for c in broken["checks"] if not c["passed"]}
    assert failed == {"rfp_without_bid_state"}
    # a bid forced to 'submitted' with no approved submission gate is flagged
    other = await make_bid(db)
    await db.execute(
        "UPDATE bid_state SET current_stage='submitted' WHERE rfp_id=%s", (other["id"],)
    )
    failed = {c["name"] for c in (await run_integrity_checks(db))["checks"] if not c["passed"]}
    assert "submitted_without_submission_approval" in failed
