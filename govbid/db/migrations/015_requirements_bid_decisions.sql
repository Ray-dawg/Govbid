-- =============================================================================
-- Migration 015: requirements with evidence, and the bid / no-bid decision (Phase 5, W8 + W9)
--
--   requirements          each one now says where it came from (rules, a model, an agent or a person),
--                         which document and page, and carries the verbatim quotation
--   requirement_extractions  one row per extraction run: was every document read, did every item verify
--   bid_decisions         append-only: the deterministic hard-stop verdict for a tender (NO_BID /
--                         NEEDS_INPUT / PROCEED), the stops, the facts they rest on, and the controls used
-- =============================================================================

ALTER TABLE requirements
    ADD COLUMN IF NOT EXISTS category text NOT NULL DEFAULT 'technical',
    ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT 'agent',
    ADD COLUMN IF NOT EXISTS criterion_id text,
    ADD COLUMN IF NOT EXISTS source_document_id uuid REFERENCES tender_documents (id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS source_label text,
    ADD COLUMN IF NOT EXISTS source_page int,
    ADD COLUMN IF NOT EXISTS source_quote text,
    ADD COLUMN IF NOT EXISTS content_hash text,
    ADD COLUMN IF NOT EXISTS extraction_id uuid;

ALTER TABLE requirements ADD CONSTRAINT requirements_category_check CHECK (category IN (
    'technical', 'security', 'certification', 'insurance', 'form', 'financial', 'eligibility',
    'deadline', 'other'));
ALTER TABLE requirements ADD CONSTRAINT requirements_origin_check
    CHECK (origin IN ('rules', 'model', 'agent', 'manual'));
-- Rules and model rows are evidence-backed: they always carry the quotation they came from.
ALTER TABLE requirements ADD CONSTRAINT requirements_extracted_rows_quote
    CHECK (origin NOT IN ('rules', 'model') OR (source_quote IS NOT NULL AND length(btrim(source_quote)) > 0));

CREATE TABLE IF NOT EXISTS requirement_extractions (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id         uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    content_hash   text,
    docs_digest    text NOT NULL,
    status         text NOT NULL CHECK (status IN ('complete', 'incomplete')),
    note           text NOT NULL DEFAULT '',
    rules_count    int NOT NULL DEFAULT 0,
    model_count    int NOT NULL DEFAULT 0,
    rejected_count int NOT NULL DEFAULT 0,   -- model items whose quotation was not in the document
    windows_total  int NOT NULL DEFAULT 0,
    windows_done   int NOT NULL DEFAULT 0,
    created_by     text NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_requirement_extractions_rfp ON requirement_extractions (rfp_id, created_at DESC);
ALTER TABLE requirement_extractions ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS bid_decisions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    seq           bigint GENERATED ALWAYS AS IDENTITY,
    rfp_id        uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    content_hash  text,
    docs_digest   text NOT NULL,
    verdict       text NOT NULL CHECK (verdict IN ('NO_BID', 'NEEDS_INPUT', 'PROCEED')),
    stops         jsonb NOT NULL DEFAULT '[]'::jsonb,       -- [{code, detail, quote?, source?}] reasons not to bid
    needs_input   jsonb NOT NULL DEFAULT '[]'::jsonb,       -- facts a person must supply
    facts         jsonb NOT NULL DEFAULT '[]'::jsonb,       -- what was read: clearance, set-aside, value ...
    controls      jsonb NOT NULL DEFAULT '{}'::jsonb,       -- the cap and the minimum hours that were applied
    rules_version text NOT NULL,
    decided_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT bid_decisions_proceed_is_clean
        CHECK (verdict <> 'PROCEED' OR (jsonb_array_length(stops) = 0 AND jsonb_array_length(needs_input) = 0)),
    CONSTRAINT bid_decisions_no_bid_has_a_reason
        CHECK (verdict <> 'NO_BID' OR jsonb_array_length(stops) > 0),
    CONSTRAINT bid_decisions_needs_input_has_a_question
        CHECK (verdict <> 'NEEDS_INPUT' OR jsonb_array_length(needs_input) > 0)
);
CREATE INDEX IF NOT EXISTS idx_bid_decisions_rfp ON bid_decisions (rfp_id, seq DESC);
ALTER TABLE bid_decisions ENABLE ROW LEVEL SECURITY;

DROP TRIGGER IF EXISTS trg_bid_decisions_immutable ON bid_decisions;
CREATE TRIGGER trg_bid_decisions_immutable
    BEFORE UPDATE ON bid_decisions
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

CREATE OR REPLACE VIEW current_bid_decisions AS
    SELECT DISTINCT ON (rfp_id) *
      FROM bid_decisions
     ORDER BY rfp_id, seq DESC;
