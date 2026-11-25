"""
GovBid AI - Canadian Government Procurement Scrapers

Provides async scrapers for:
- PSPC Proactive Disclosure (contracts over $10K via Open Canada API)
- CanadaBuys award notices (formerly BuyAndSell/MERX)
"""

from .canadabuys import run_scraper as run_canadabuys_scraper
from .pspc_scraper import run_scraper as run_pspc_scraper

__all__ = ["run_pspc_scraper", "run_canadabuys_scraper"]
