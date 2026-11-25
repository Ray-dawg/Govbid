"""CanadaBuys HTML parsers against synthetic fixture pages.

These pages are hand-written to exercise the parsing logic. They are NOT recordings of the real
site: Phase 3/4 replace this scraper with the official open-data tender-notice feed and add
recorded real fixtures. Until then nothing here proves the selectors match the live website.
"""

from __future__ import annotations

from govbid.pipeline.scrapers.canadabuys import (
    _build_search_url,
    _normalize_record,
    _parse_currency,
    _parse_date,
    _parse_detail_page,
    _parse_search_results,
)

SEARCH_HTML = """
<html><body>
  <div class="search-result">
    <a href="/en/tender-opportunities/award-notice/pw-24-0042">Cloud migration services</a>
    <span>Solicitation number</span><span>EN578-24-0042</span>
  </div>
  <div class="search-result">
    <a href="https://canadabuys.canada.ca/en/tender-opportunities/award-notice/pw-24-0043">Network upgrade</a>
  </div>
</body></html>
"""

DETAIL_HTML = """
<html><body><h1>Cloud migration services</h1><dl>
  <dt>Solicitation number</dt><dd>EN578-24-0042</dd>
  <dt>Vendor name</dt><dd>TechCorp Solutions Inc.</dd>
  <dt>Department</dt><dd>Shared Services Canada</dd>
  <dt>Contract value</dt><dd>$1,234,567.89 CAD</dd>
  <dt>Award date</dt><dd>June 15, 2025</dd>
  <dt>NAICS</dt><dd>541512</dd>
</dl></body></html>
"""


def test_search_results_parse_links_titles_and_solicitation_numbers():
    results = _parse_search_results(SEARCH_HTML)
    assert [r["title"] for r in results] == ["Cloud migration services", "Network upgrade"]
    assert (
        results[0]["url"]
        == "https://canadabuys.canada.ca/en/tender-opportunities/award-notice/pw-24-0042"
    )
    assert results[0]["solicitation_number"] == "EN578-24-0042"
    assert results[1]["url"].startswith("https://canadabuys.canada.ca/")


def test_search_results_fall_back_to_notice_links_and_handle_empty_pages():
    html = '<a href="/en/tender-opportunities/tender-notice/abc">A tender</a><a href="/about">x</a>'
    assert [r["title"] for r in _parse_search_results(html)] == ["A tender"]
    assert _parse_search_results("<html><body><p>No results</p></body></html>") == []


def test_detail_page_fields_are_extracted_and_normalized():
    raw = _parse_detail_page(DETAIL_HTML, "https://canadabuys.canada.ca/x")
    rec = _normalize_record(raw)
    assert rec["solicitation_number"] == "EN578-24-0042"
    assert rec["vendor_name"] == "TechCorp Solutions Inc."
    assert rec["award_value"] == 1234567.89
    assert rec["award_date"] == "2025-06-15"
    assert rec["naics_code"] == "541512" and rec["source"] == "canadabuys"


def test_detail_page_with_missing_fields_yields_empty_values_not_guesses():
    rec = _normalize_record(_parse_detail_page("<html><h1>Only a title</h1></html>", "u"))
    assert rec["title"] == "Only a title"
    assert rec["vendor_name"] == "" and rec["award_value"] == 0.0 and rec["award_date"] == ""


def test_date_and_currency_parsing():
    assert _parse_date("January 15, 2024") == "2024-01-15"
    assert _parse_date("2024/02/03") == "2024-02-03"
    assert _parse_date("nonsense") is None and _parse_date(None) is None
    assert _parse_currency("$1,234.50 CAD") == 1234.5
    assert _parse_currency("") == 0.0 and _parse_currency(None) == 0.0


def test_search_url_includes_filters():
    url = _build_search_url(3, since_date="2024-01-01", naics_code="541512", department="DND")
    assert "page=3" in url and "date_from=2024-01-01" in url and "naics_code=541512" in url
