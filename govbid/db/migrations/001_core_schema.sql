-- =============================================================================
-- Migration 001: Core Schema
-- GovBid AI — Core tables for RFP management, requirements, proposals, pricing,
-- compliance, and bid pipeline state.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. rfps — Central table for Request for Proposals
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rfps (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title           text NOT NULL,
    solicitation_number text,
    description     text,
    department      text,
    category        text,
    naics_code      text,
    estimated_value numeric,
    closing_date    timestamptz,
    published_date  timestamptz,
    source_url      text,
    pdf_url         text,
    status          text NOT NULL DEFAULT 'active',
    raw_text        text,               -- extracted PDF content
    -- NOTE: embedding column added in migration 004 (pgvector)
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE rfps IS 'Government Requests for Proposals ingested from PSPC / CanadaBuys.';
COMMENT ON COLUMN rfps.raw_text IS 'Full extracted text from the RFP PDF, used for embedding and search.';
COMMENT ON COLUMN rfps.status IS 'Lifecycle status: active, closed, cancelled, awarded.';

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_rfps_status ON rfps (status);
CREATE INDEX IF NOT EXISTS idx_rfps_department ON rfps (department);
CREATE INDEX IF NOT EXISTS idx_rfps_naics_code ON rfps (naics_code);
CREATE INDEX IF NOT EXISTS idx_rfps_closing_date ON rfps (closing_date);
CREATE INDEX IF NOT EXISTS idx_rfps_solicitation_number ON rfps (solicitation_number);

-- Enable Row Level Security
ALTER TABLE rfps ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 2. requirements — Extracted requirements from RFPs
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS requirements (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id            uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    section_number    text,
    title             text,
    description       text,
    requirement_type  text NOT NULL DEFAULT 'mandatory'
                      CHECK (requirement_type IN ('mandatory', 'rated', 'informational')),
    weight            numeric,
    compliance_status text,
    response_text     text,
    created_at        timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE requirements IS 'Individual requirements extracted from an RFP, used for compliance checking.';
COMMENT ON COLUMN requirements.requirement_type IS 'mandatory = must meet; rated = scored; informational = no score impact.';

CREATE INDEX IF NOT EXISTS idx_requirements_rfp_id ON requirements (rfp_id);
CREATE INDEX IF NOT EXISTS idx_requirements_type ON requirements (requirement_type);

ALTER TABLE requirements ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 3. proposal_sections — Drafted proposal content
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS proposal_sections (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id          uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    section_number  text,
    title           text,
    content         text,
    status          text NOT NULL DEFAULT 'draft'
                    CHECK (status IN ('draft', 'review', 'final')),
    agent_id        text,               -- which AI agent authored this section
    version         int NOT NULL DEFAULT 1,
    word_count      int,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE proposal_sections IS 'AI-drafted proposal sections, versioned and tracked through review workflow.';

CREATE INDEX IF NOT EXISTS idx_proposal_sections_rfp_id ON proposal_sections (rfp_id);
CREATE INDEX IF NOT EXISTS idx_proposal_sections_status ON proposal_sections (status);

ALTER TABLE proposal_sections ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 4. pricing_models — Pricing data for bids
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pricing_models (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id               uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    labour_category      text,
    unit_price           numeric,
    quantity             int,
    total_price          numeric,
    benchmark_percentile numeric,        -- where this price sits vs. historical awards
    margin_pct           numeric,
    notes                text,
    created_at           timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE pricing_models IS 'Line-item pricing for bid proposals with benchmark comparisons.';

CREATE INDEX IF NOT EXISTS idx_pricing_models_rfp_id ON pricing_models (rfp_id);

ALTER TABLE pricing_models ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 5. compliance_checklists — Compliance validation results
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS compliance_checklists (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id          uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    requirement_id  uuid REFERENCES requirements (id) ON DELETE SET NULL,
    status          text NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('compliant', 'non_compliant', 'partial', 'pending')),
    evidence_text   text,
    risk_level      text,
    reviewer_notes  text,
    created_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE compliance_checklists IS 'Per-requirement compliance validation results for an RFP bid.';

CREATE INDEX IF NOT EXISTS idx_compliance_checklists_rfp_id ON compliance_checklists (rfp_id);
CREATE INDEX IF NOT EXISTS idx_compliance_checklists_status ON compliance_checklists (status);

ALTER TABLE compliance_checklists ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 6. bid_state — Tracks bid progression through the 7-stage pipeline
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bid_state (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id              uuid NOT NULL UNIQUE REFERENCES rfps (id) ON DELETE CASCADE,
    current_stage       text NOT NULL DEFAULT 'discovered'
                        CHECK (current_stage IN (
                            'discovered', 'qualified', 'decomposition',
                            'drafting', 'review', 'ready', 'submitted'
                        )),
    priority            text NOT NULL DEFAULT 'MEDIUM'
                        CHECK (priority IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')),
    assigned_to         text,
    qualification_score numeric,
    go_no_go            boolean,
    stage_entered_at    timestamptz NOT NULL DEFAULT now(),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE bid_state IS 'Tracks each RFP through the 7-stage bid pipeline: discovered -> submitted.';
COMMENT ON COLUMN bid_state.current_stage IS 'Pipeline stage: discovered, qualified, decomposition, drafting, review, ready, submitted.';
COMMENT ON COLUMN bid_state.priority IS 'Bid priority: CRITICAL, HIGH, MEDIUM, LOW.';

CREATE INDEX IF NOT EXISTS idx_bid_state_rfp_id ON bid_state (rfp_id);
CREATE INDEX IF NOT EXISTS idx_bid_state_current_stage ON bid_state (current_stage);
CREATE INDEX IF NOT EXISTS idx_bid_state_priority ON bid_state (priority);

ALTER TABLE bid_state ENABLE ROW LEVEL SECURITY;
