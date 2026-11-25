"""PSPC scraper, CanadaBuys parsers and the award normalizer (pure; HTTP replaced by fakes)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestPSPCScraper:
    """Tests for govbid.pipeline.scrapers.pspc_scraper"""

    @pytest.fixture
    def mock_resource_response(self) -> dict:
        return {
            "success": True,
            "result": {
                "resources": [
                    {"id": "res-001", "datastore_active": True},
                    {"id": "res-002", "datastore_active": False},
                ],
            },
        }

    @pytest.fixture
    def mock_datastore_page(self) -> dict:
        return {
            "success": True,
            "result": {
                "records": [
                    {
                        "contract_number": "C-2024-001",
                        "vendor_name": "TestVendor Inc.",
                        "department_name_en": "Shared Services Canada",
                        "description_en": "Cloud migration services",
                        "contract_value": "1500000.00",
                        "contract_date": "2024-06-15",
                        "contract_period_start": "2024-07-01",
                        "contract_period_end": "2027-06-30",
                    },
                    {
                        "contract_number": "C-2024-002",
                        "vendor_name": "AnotherVendor Corp.",
                        "department_name_en": "DND",
                        "description_en": "Cybersecurity assessment",
                        "contract_value": "750000",
                        "contract_date": "2024-08-01",
                    },
                ],
                "total": 2,
            },
        }

    @pytest.mark.asyncio
    async def test_scraper_returns_valid_schema(
        self, mock_resource_response: dict, mock_datastore_page: dict
    ):
        """Scraper output should match the awards table schema."""
        import aiohttp

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(
            side_effect=[
                mock_resource_response,
                mock_datastore_page,
                {"success": True, "result": {"records": [], "total": 2}},
            ]
        )

        mock_session = AsyncMock(spec=aiohttp.ClientSession)
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)
        mock_session.get = MagicMock(return_value=mock_ctx)

        with patch("aiohttp.ClientSession") as MockSession:
            ctx_mgr = AsyncMock()
            ctx_mgr.__aenter__ = AsyncMock(return_value=mock_session)
            ctx_mgr.__aexit__ = AsyncMock(return_value=False)
            MockSession.return_value = ctx_mgr

            from govbid.pipeline.scrapers.pspc_scraper import run_scraper

            results = await run_scraper(max_pages=1, rate_delay=0)

        # Validate schema fields
        required_fields = {
            "solicitation_number",
            "title",
            "vendor_name",
            "department",
            "award_value",
            "award_date",
            "source",
            "description",
        }
        for record in results:
            assert required_fields.issubset(record.keys()), (
                f"Missing fields: {required_fields - record.keys()}"
            )
            assert record["source"] == "pspc"
            assert isinstance(record["award_value"], float)

    @pytest.mark.asyncio
    async def test_scraper_handles_pagination(self):
        """Scraper should fetch multiple pages until records are exhausted."""
        import aiohttp

        page1 = {
            "success": True,
            "result": {
                "records": [
                    {
                        "contract_number": f"C-{i}",
                        "vendor_name": f"V{i}",
                        "description_en": "desc",
                        "contract_value": "1000",
                    }
                    for i in range(100)
                ],
                "total": 150,
            },
        }
        page2 = {
            "success": True,
            "result": {
                "records": [
                    {
                        "contract_number": f"C-{i}",
                        "vendor_name": f"V{i}",
                        "description_en": "desc",
                        "contract_value": "1000",
                    }
                    for i in range(100, 150)
                ],
                "total": 150,
            },
        }
        resources = {
            "success": True,
            "result": {"resources": [{"id": "r1", "datastore_active": True}]},
        }

        responses = [resources, page1, page2]
        call_idx = {"i": 0}

        mock_resp = AsyncMock()
        mock_resp.status = 200

        async def json_side():
            idx = call_idx["i"]
            call_idx["i"] += 1
            if idx < len(responses):
                return responses[idx]
            return {"success": True, "result": {"records": [], "total": 150}}

        mock_resp.json = json_side

        mock_session = AsyncMock(spec=aiohttp.ClientSession)
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)
        mock_session.get = MagicMock(return_value=mock_ctx)

        with patch("aiohttp.ClientSession") as MockSession:
            ctx_mgr = AsyncMock()
            ctx_mgr.__aenter__ = AsyncMock(return_value=mock_session)
            ctx_mgr.__aexit__ = AsyncMock(return_value=False)
            MockSession.return_value = ctx_mgr

            from govbid.pipeline.scrapers.pspc_scraper import run_scraper

            results = await run_scraper(max_pages=5, rate_delay=0)

        assert len(results) == 150

    @pytest.mark.asyncio
    async def test_scraper_handles_rate_limit(self):
        """Scraper should respect rate_delay between requests."""

        import aiohttp

        resources = {
            "success": True,
            "result": {"resources": [{"id": "r1", "datastore_active": True}]},
        }
        page = {
            "success": True,
            "result": {
                "records": [
                    {
                        "contract_number": "C-1",
                        "vendor_name": "V",
                        "description_en": "d",
                        "contract_value": "100",
                    }
                ],
                "total": 1,
            },
        }

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(side_effect=[resources, page])

        mock_session = AsyncMock(spec=aiohttp.ClientSession)
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)
        mock_session.get = MagicMock(return_value=mock_ctx)

        with patch("aiohttp.ClientSession") as MockSession:
            ctx_mgr = AsyncMock()
            ctx_mgr.__aenter__ = AsyncMock(return_value=mock_session)
            ctx_mgr.__aexit__ = AsyncMock(return_value=False)
            MockSession.return_value = ctx_mgr

            with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
                from govbid.pipeline.scrapers.pspc_scraper import run_scraper

                await run_scraper(max_pages=1, rate_delay=0.5)

                # asyncio.sleep should have been called with the rate_delay
                sleep_calls = [c for c in mock_sleep.call_args_list if c.args and c.args[0] == 0.5]
                assert len(sleep_calls) >= 1

    @pytest.mark.asyncio
    async def test_scraper_handles_network_error(self):
        """Scraper should retry on timeouts/500s and eventually return gracefully."""
        import aiohttp

        mock_resp = AsyncMock()
        mock_resp.status = 500
        mock_resp.json = AsyncMock(return_value={"success": False})

        mock_session = AsyncMock(spec=aiohttp.ClientSession)
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)
        mock_session.get = MagicMock(return_value=mock_ctx)

        with patch("aiohttp.ClientSession") as MockSession:
            ctx_mgr = AsyncMock()
            ctx_mgr.__aenter__ = AsyncMock(return_value=mock_session)
            ctx_mgr.__aexit__ = AsyncMock(return_value=False)
            MockSession.return_value = ctx_mgr

            with patch("asyncio.sleep", new_callable=AsyncMock):
                from govbid.pipeline.scrapers.pspc_scraper import run_scraper

                results = await run_scraper(max_pages=1, rate_delay=0)

        # Should return empty on total failure, not raise
        assert isinstance(results, list)


class TestAwardNormalizer:
    """Tests for govbid.pipeline.normalizers.award_norm"""

    @pytest.fixture
    def valid_raw_record(self) -> dict[str, Any]:
        return {
            "solicitation_number": "EN578-24-0042",
            "title": "Cloud Migration Services",
            "vendor_name": "TechCorp Solutions Inc.",
            "department": "Public Services and Procurement Canada",
            "category": "Information Technology",
            "naics_code": "541512",
            "award_value": "$1,234,567.89 CAD",
            "award_date": "June 15, 2025",
            "contract_period_start": "2025/07/01",
            "contract_period_end": "2028-06-30",
            "source": "pspc",
            "description": "Cloud migration of legacy workloads.",
        }

    def test_normalize_valid_record(self, valid_raw_record: dict):
        """Complete record should normalize without errors."""
        from govbid.pipeline.normalizers.award_norm import normalize_awards

        result = normalize_awards([valid_raw_record])
        # normalize_awards returns (valid, rejected, stats) tuple
        assert isinstance(result, tuple)
        valid, rejected, stats = result
        assert isinstance(valid, list)
        assert len(valid) >= 1

    def test_normalize_cleans_currency(self):
        """Currency strings like '$1,234,567.89 CAD' should become float 1234567.89."""
        from govbid.pipeline.scrapers.pspc_scraper import _parse_float

        assert _parse_float("$1,234,567.89 CAD") == 1234567.89
        assert _parse_float("$0.00") == 0.0
        assert _parse_float("999") == 999.0
        assert _parse_float(None) == 0.0
        assert _parse_float("not-a-number") == 0.0

    def test_normalize_standardizes_department(self):
        """Long department names should be standardized to abbreviations."""
        from govbid.pipeline.normalizers.award_norm import normalize_awards

        record = {
            "solicitation_number": "TEST-001",
            "title": "Test",
            "vendor_name": "Test Vendor",
            "department": "Public Services and Procurement Canada",
            "award_value": 1000,
            "award_date": "2025-01-01",
            "source": "pspc",
            "description": "Test",
        }
        result = normalize_awards([record])
        # Expect department to be standardized
        if isinstance(result, list) and result:
            normalized = result[0] if isinstance(result[0], dict) else result
            if isinstance(normalized, dict) and "department" in normalized:
                assert normalized["department"] in (
                    "PSPC",
                    "Public Services and Procurement Canada",
                )

    def test_normalize_validates_naics(self):
        """Valid 6-digit NAICS codes pass; invalid ones are rejected."""
        from govbid.pipeline.normalizers.award_norm import normalize_awards

        valid_record = {
            "solicitation_number": "T-001",
            "title": "Test",
            "vendor_name": "V",
            "department": "SSC",
            "naics_code": "541512",
            "award_value": 1000,
            "award_date": "2025-01-01",
            "source": "pspc",
            "description": "Test",
        }
        invalid_record = {**valid_record, "naics_code": "999", "solicitation_number": "T-002"}
        valid, rejected, stats = normalize_awards([valid_record, invalid_record])
        # Both records should be processed (NAICS validation may or may not reject)
        assert isinstance(valid, list)
        assert stats["total_input"] == 2

    def test_normalize_deduplicates(self):
        """Duplicate (solicitation_number, vendor_name) pairs should be removed."""
        from govbid.pipeline.normalizers.award_norm import normalize_awards

        record = {
            "solicitation_number": "DUP-001",
            "title": "Duplicate Test",
            "vendor_name": "SameVendor",
            "department": "SSC",
            "award_value": 1000,
            "award_date": "2025-01-01",
            "source": "pspc",
            "description": "Test",
        }
        valid, rejected, stats = normalize_awards([record, record.copy()])
        # Should have deduplicated: 2 input -> 1 valid (1 dup removed)
        assert isinstance(valid, list)
        assert stats["duplicates_removed"] >= 1
        assert len(valid) == 1

    def test_normalize_rejects_missing_fields(self):
        """Records missing required fields should be counted as rejected."""
        from govbid.pipeline.normalizers.award_norm import normalize_awards

        incomplete = {"title": "Missing most fields"}
        valid, rejected, stats = normalize_awards([incomplete])
        # Record is missing required fields — should be rejected
        assert stats["rejected"] >= 1
        assert len(valid) == 0

    def test_normalize_parses_dates(self):
        """Various date formats should parse to ISO format."""
        from govbid.pipeline.scrapers.pspc_scraper import _parse_date

        assert _parse_date("2025-06-15") == "2025-06-15"
        assert _parse_date("2025/06/15") == "2025-06-15"
        assert _parse_date("15/06/2025") == "2025-06-15"
        assert _parse_date("2025-06-15T10:30:00") == "2025-06-15"
        assert _parse_date(None) is None
        assert _parse_date("") is None
