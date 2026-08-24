"""
Shared fixtures for data-pipeline tests.

Provides mock Supabase client, sample award data, and sample RFP data.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import uuid
from datetime import date, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Make `data_pipeline` importable (directory is named `data-pipeline`)
# ---------------------------------------------------------------------------

_DP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if "data_pipeline" not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        "data_pipeline",
        os.path.join(_DP_DIR, "__init__.py"),
        submodule_search_locations=[_DP_DIR],
    )
    if spec and spec.loader:
        mod = importlib.util.module_from_spec(spec)
        sys.modules["data_pipeline"] = mod
        spec.loader.exec_module(mod)


# ---------------------------------------------------------------------------
# Sample data factories
# ---------------------------------------------------------------------------

def make_rfp(**overrides: Any) -> dict[str, Any]:
    """Return a sample RFP record with sensible defaults."""
    defaults = {
        "id": str(uuid.uuid4()),
        "title": "Cloud Migration Services for SSC",
        "solicitation_number": "EN578-24-0042",
        "description": "Migration of legacy workloads to GC cloud.",
        "department": "Shared Services Canada",
        "category": "Information Technology",
        "naics_code": "541512",
        "estimated_value": 2_500_000.00,
        "closing_date": "2026-05-15T23:59:00+00:00",
        "published_date": "2026-03-01T12:00:00+00:00",
        "source_url": "https://canadabuys.canada.ca/en/tender-opportunities/tender-notice/pw-24-0042",
        "status": "active",
        "raw_text": "The Government of Canada requires cloud migration services...",
        "embedding": [0.01] * 1536,
        "created_at": "2026-03-01T12:00:00+00:00",
        "updated_at": "2026-03-01T12:00:00+00:00",
    }
    defaults.update(overrides)
    return defaults


def make_award(**overrides: Any) -> dict[str, Any]:
    """Return a sample award record with sensible defaults."""
    defaults = {
        "id": str(uuid.uuid4()),
        "solicitation_number": "W8474-23-0100",
        "title": "Enterprise Data Analytics Platform",
        "vendor_name": "TechCorp Solutions Inc.",
        "vendor_id": "K1A0A6",
        "department": "Department of National Defence",
        "category": "Information Technology",
        "naics_code": "541512",
        "award_value": 3_200_000.00,
        "award_date": "2025-06-15",
        "contract_period_start": "2025-07-01",
        "contract_period_end": "2028-06-30",
        "source": "pspc",
        "source_url": "https://open.canada.ca/data/en/dataset/example",
        "description": "Enterprise data analytics platform modernization.",
        "raw_data": {"original": "raw"},
        "content": "Enterprise data analytics platform modernization for DND.",
        "embedding": [0.02] * 1536,
        "created_at": "2025-06-20T00:00:00+00:00",
    }
    defaults.update(overrides)
    return defaults


def make_bid_state(**overrides: Any) -> dict[str, Any]:
    """Return a sample bid_state record."""
    defaults = {
        "id": str(uuid.uuid4()),
        "rfp_id": str(uuid.uuid4()),
        "current_stage": "discovered",
        "priority": "MEDIUM",
        "assigned_to": None,
        "qualification_score": None,
        "go_no_go": None,
        "stage_entered_at": "2026-03-01T12:00:00+00:00",
        "created_at": "2026-03-01T12:00:00+00:00",
        "updated_at": "2026-03-01T12:00:00+00:00",
    }
    defaults.update(overrides)
    return defaults


def make_requirement(**overrides: Any) -> dict[str, Any]:
    """Return a sample requirement record."""
    defaults = {
        "id": str(uuid.uuid4()),
        "rfp_id": str(uuid.uuid4()),
        "section_number": "4.1.1",
        "title": "Security Clearance",
        "description": "All personnel must hold Secret clearance.",
        "requirement_type": "mandatory",
        "weight": None,
        "compliance_status": None,
        "response_text": None,
        "created_at": "2026-03-01T12:00:00+00:00",
    }
    defaults.update(overrides)
    return defaults


def make_template(**overrides: Any) -> dict[str, Any]:
    """Return a sample template record."""
    defaults = {
        "id": str(uuid.uuid4()),
        "title": "Executive Summary Template - IT",
        "category": "executive_summary",
        "content": "Our company brings extensive experience in ...",
        "naics_codes": ["541512"],
        "department_tags": ["SSC"],
        "usage_count": 5,
        "avg_rating": 4.2,
        "embedding": [0.03] * 1536,
        "created_at": "2026-01-15T00:00:00+00:00",
        "updated_at": "2026-01-15T00:00:00+00:00",
    }
    defaults.update(overrides)
    return defaults


# ---------------------------------------------------------------------------
# Mock Supabase client
# ---------------------------------------------------------------------------

class _NotFilter:
    """Helper for Supabase's `not_` filter chaining (e.g. `.not_.is_("col", "null")`)."""

    def __init__(self, query: "MockSupabaseQuery"):
        self._query = query

    def is_(self, col: str, val: Any) -> "MockSupabaseQuery":
        """Invert an IS NULL check: keep rows where column is NOT null."""
        if val == "null":
            filtered = [r for r in self._query._data if r.get(col) is not None]
            return MockSupabaseQuery(filtered, count=len(filtered))
        filtered = [r for r in self._query._data if r.get(col) != val]
        return MockSupabaseQuery(filtered, count=len(filtered))


class MockSupabaseQuery:
    """Chainable mock for Supabase query builder pattern."""

    def __init__(self, data: list[dict] | None = None, count: int | None = None):
        self._data = data or []
        self._count = count

    def select(self, *args: Any, **kwargs: Any) -> "MockSupabaseQuery":
        if kwargs.get("count") == "exact":
            return MockSupabaseQuery(self._data, count=len(self._data))
        return self

    def eq(self, col: str, val: Any) -> "MockSupabaseQuery":
        filtered = [r for r in self._data if r.get(col) == val]
        return MockSupabaseQuery(filtered, count=len(filtered))

    @property
    def not_(self) -> _NotFilter:
        """Return a not-filter helper (mirrors Supabase client's `.not_` property)."""
        return _NotFilter(self)

    def is_(self, col: str, val: Any) -> "MockSupabaseQuery":
        if val == "null":
            filtered = [r for r in self._data if r.get(col) is None]
            return MockSupabaseQuery(filtered, count=len(filtered))
        return self

    def limit(self, n: int) -> "MockSupabaseQuery":
        return MockSupabaseQuery(self._data[:n], count=self._count)

    def execute(self) -> Any:
        result = MagicMock()
        result.data = self._data
        result.count = self._count if self._count is not None else len(self._data)
        return result


class MockSupabaseTable:
    """Mock for supabase.table('name') that returns chainable queries."""

    def __init__(self, table_data: dict[str, list[dict]]):
        self._table_data = table_data
        self._current: str = ""

    def __call__(self, table_name: str) -> "MockSupabaseQuery":
        data = self._table_data.get(table_name, [])
        return MockSupabaseQuery(data)


class MockSupabaseClient:
    """
    Lightweight mock for Supabase client.

    Usage:
        client = MockSupabaseClient({
            "rfps": [make_rfp(), make_rfp()],
            "awards": [make_award()],
        })
        resp = client.table("rfps").select("id").execute()
        assert len(resp.data) == 2
    """

    def __init__(self, table_data: dict[str, list[dict]] | None = None):
        self._table_data = table_data or {}

    def table(self, name: str) -> MockSupabaseQuery:
        data = self._table_data.get(name, [])
        return MockSupabaseQuery(data)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_rfps() -> list[dict[str, Any]]:
    """Three sample RFPs with unique IDs."""
    return [
        make_rfp(id="rfp-001", title="Cloud Migration"),
        make_rfp(id="rfp-002", title="Cybersecurity Audit", embedding=None),
        make_rfp(id="rfp-003", title="AI/ML Platform"),
    ]


@pytest.fixture
def sample_awards() -> list[dict[str, Any]]:
    """Three sample awards."""
    return [
        make_award(id="award-001", vendor_name="AlphaTech"),
        make_award(id="award-002", vendor_name="BetaSolutions"),
        make_award(id="award-003", vendor_name="AlphaTech", solicitation_number="W8474-23-0100"),
    ]


@pytest.fixture
def sample_bid_states(sample_rfps: list[dict]) -> list[dict[str, Any]]:
    """Bid states matching sample RFPs."""
    return [
        make_bid_state(id="bs-001", rfp_id="rfp-001", current_stage="qualified"),
        make_bid_state(id="bs-002", rfp_id="rfp-002", current_stage="discovered"),
        make_bid_state(id="bs-003", rfp_id="rfp-003", current_stage="drafting"),
    ]


@pytest.fixture
def sample_requirements(sample_rfps: list[dict]) -> list[dict[str, Any]]:
    """Requirements referencing sample RFPs."""
    return [
        make_requirement(id="req-001", rfp_id="rfp-001"),
        make_requirement(id="req-002", rfp_id="rfp-002"),
    ]


@pytest.fixture
def sample_templates() -> list[dict[str, Any]]:
    """Sample templates."""
    return [
        make_template(id="tpl-001"),
        make_template(id="tpl-002", embedding=None),
    ]


@pytest.fixture
def mock_supabase(
    sample_rfps: list[dict],
    sample_awards: list[dict],
    sample_bid_states: list[dict],
    sample_requirements: list[dict],
    sample_templates: list[dict],
) -> MockSupabaseClient:
    """Pre-populated mock Supabase client."""
    return MockSupabaseClient({
        "rfps": sample_rfps,
        "awards": sample_awards,
        "bid_state": sample_bid_states,
        "requirements": sample_requirements,
        "templates": sample_templates,
        "proposal_sections": [],
        "pricing_models": [],
        "compliance_checklists": [],
        "award_line_items": [],
        "approval_queue": [],
    })
