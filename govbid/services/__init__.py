"""Core services for GovBid AI — PDF, embedding, pricing, scraping, assembly."""

from govbid.services.pdf_service import (
    DocumentChunk,
    ExtractedTable,
    PdfExtractResult,
    PdfMetadata,
    PdfPage,
    chunk_document,
    extract_tables,
    extract_text,
    pages_to_text,
)
from govbid.services.embed_service import (
    EmbeddingResult,
    SearchResult,
    batch_embed,
    generate_embedding,
    similarity_search,
)
from govbid.services.pricing_service import (
    adjust_inflation,
    build_pricing_model,
    compare_pricing,
    compute_benchmarks,
)
from govbid.services.scraper_service import (
    get_latest_awards,
    ingest_awards,
    normalize_award,
    scrape_canadabuys,
    scrape_pspc_awards,
)
from govbid.services.assembly_service import (
    assemble_proposal,
    generate_compliance_matrix,
    generate_pricing_table,
)

__all__ = [
    # PDF
    "extract_text",
    "extract_tables",
    "chunk_document",
    "pages_to_text",
    "PdfPage",
    "ExtractedTable",
    "PdfMetadata",
    "PdfExtractResult",
    "DocumentChunk",
    # Embedding
    "generate_embedding",
    "batch_embed",
    "similarity_search",
    "EmbeddingResult",
    "SearchResult",
    # Pricing
    "compute_benchmarks",
    "build_pricing_model",
    "adjust_inflation",
    "compare_pricing",
    # Scraper
    "scrape_canadabuys",
    "scrape_pspc_awards",
    "normalize_award",
    "ingest_awards",
    "get_latest_awards",
    # Assembly
    "assemble_proposal",
    "generate_compliance_matrix",
    "generate_pricing_table",
]
