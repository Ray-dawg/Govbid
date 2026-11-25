-- =============================================================================
-- Migration 010: reconcile the schema with the application (Phase 0)
-- Fixes the mismatches catalogued in STATUS_REPORT.md section 6.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. approval_queue
--    * gate names the code actually uses (the old CHECK rejected every insert)
--    * each approval is bound to the stage transition it authorises
--    * at most ONE pending approval per (bid, gate): duplicates are impossible
--    * applied_at separates "a human decided" from "the orchestrator acted on it"
-- ---------------------------------------------------------------------------
ALTER TABLE approval_queue DROP CONSTRAINT IF EXISTS approval_queue_checkpoint_type_check;
ALTER TABLE approval_queue ADD CONSTRAINT approval_queue_checkpoint_type_check
    CHECK (checkpoint_type IN ('qualification', 'compliance', 'review', 'submission'));

ALTER TABLE approval_queue
    ADD COLUMN IF NOT EXISTS stage_from text,
    ADD COLUMN IF NOT EXISTS stage_to   text,
    ADD COLUMN IF NOT EXISTS applied_at timestamptz,
    ADD COLUMN IF NOT EXISTS apply_note text;

CREATE UNIQUE INDEX IF NOT EXISTS uq_approval_pending_per_gate
    ON approval_queue (rfp_id, checkpoint_type) WHERE status = 'pending';

COMMENT ON COLUMN approval_queue.checkpoint_type IS
    'Gate: qualification (discovered->qualified), compliance (drafting->review), review (review->ready), submission (ready->submitted).';

-- ---------------------------------------------------------------------------
-- 2. awards: a real natural key so upserts can work
-- ---------------------------------------------------------------------------
ALTER TABLE awards ADD COLUMN IF NOT EXISTS dedupe_key text;
CREATE UNIQUE INDEX IF NOT EXISTS uq_awards_dedupe_key ON awards (dedupe_key);

-- ---------------------------------------------------------------------------
-- 3. rfps: where did this opportunity come from
-- ---------------------------------------------------------------------------
ALTER TABLE rfps ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'manual';

-- ---------------------------------------------------------------------------
-- 4. rfp_chunks: extracted, chunked, embedded tender text
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rfp_chunks (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id         uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    chunk_index    int  NOT NULL,
    content        text NOT NULL,
    page_start     int,
    page_end       int,
    section        text,
    token_estimate int,
    embedding      vector(1536),
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rfp_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_rfp_chunks_rfp_id ON rfp_chunks (rfp_id);
CREATE INDEX IF NOT EXISTS idx_rfp_chunks_embedding_hnsw
    ON rfp_chunks USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
ALTER TABLE rfp_chunks ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 5. user_preferences (WhatsApp channel settings)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_preferences (
    phone       text PRIMARY KEY,
    preferences jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE user_preferences ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 6. reference tables used by the normalizer and the UI
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS naics_reference (
    code        text PRIMARY KEY,
    description text NOT NULL,
    category    text NOT NULL
);
CREATE TABLE IF NOT EXISTS department_reference (
    code         text PRIMARY KEY,
    full_name    text NOT NULL,
    abbreviation text NOT NULL
);
ALTER TABLE naics_reference ENABLE ROW LEVEL SECURITY;
ALTER TABLE department_reference ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 7. verification metadata: nothing is trusted until a human verifies it
--    (full per-fact knowledge base arrives in Phase 6)
-- ---------------------------------------------------------------------------
ALTER TABLE company_profile
    ADD COLUMN IF NOT EXISTS verified boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS verification_source text,
    ADD COLUMN IF NOT EXISTS expires_at date,
    ADD COLUMN IF NOT EXISTS business_number text;
ALTER TABLE templates
    ADD COLUMN IF NOT EXISTS verified boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS verification_source text,
    ADD COLUMN IF NOT EXISTS expires_at date;

-- ---------------------------------------------------------------------------
-- 8. vendor_intelligence: case-insensitive natural key so aggregation can upsert
-- ---------------------------------------------------------------------------
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_intelligence_name
    ON vendor_intelligence ((lower(vendor_name)));
