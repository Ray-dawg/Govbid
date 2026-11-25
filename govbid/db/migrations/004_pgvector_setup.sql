-- =============================================================================
-- Migration 004: pgvector Setup
-- GovBid AI — Enable the vector extension, add embedding columns, and create
-- HNSW indexes for fast approximate nearest-neighbour search.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Enable pgvector extension
-- ---------------------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------
-- Add embedding columns
-- Using vector(1536) which matches OpenAI text-embedding-3-small default.
-- If using a different model, adjust dimension accordingly:
--   text-embedding-3-large = 3072, voyage-3 = 1024, voyage-3-lite = 512
-- ---------------------------------------------------------------------------

-- rfps: embed the RFP raw_text / description for semantic search
ALTER TABLE rfps
    ADD COLUMN IF NOT EXISTS embedding vector(1536);

COMMENT ON COLUMN rfps.embedding IS 'pgvector embedding of RFP raw_text for semantic similarity search.';

-- awards: add content column for the text that was embedded, plus embedding
ALTER TABLE awards
    ADD COLUMN IF NOT EXISTS content text,
    ADD COLUMN IF NOT EXISTS embedding vector(1536);

COMMENT ON COLUMN awards.content IS 'Combined text content used to generate the embedding (title + description).';
COMMENT ON COLUMN awards.embedding IS 'pgvector embedding for semantic search over historical awards.';

-- templates: embed template content for matching against RFP requirements
ALTER TABLE templates
    ADD COLUMN IF NOT EXISTS embedding vector(1536);

COMMENT ON COLUMN templates.embedding IS 'pgvector embedding of template content for semantic matching.';

-- ---------------------------------------------------------------------------
-- HNSW indexes for approximate nearest-neighbour search
-- Using cosine distance operator (vector_cosine_ops) which is standard for
-- normalised embeddings from OpenAI and Voyage models.
-- Parameters: m=16, ef_construction=64 (good balance of speed vs recall)
-- ---------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_rfps_embedding_hnsw
    ON rfps
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_awards_embedding_hnsw
    ON awards
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_templates_embedding_hnsw
    ON templates
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
