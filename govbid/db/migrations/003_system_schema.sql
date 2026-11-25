-- =============================================================================
-- Migration 003: System Schema
-- GovBid AI — Agent logging, HITL approval queue, proposal templates, and
-- company profile for the user organisation.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. agent_logs — Logging for all agent executions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_logs (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_name      text NOT NULL,
    rfp_id          uuid REFERENCES rfps (id) ON DELETE SET NULL,
    action          text NOT NULL,
    status          text NOT NULL DEFAULT 'started'
                    CHECK (status IN ('started', 'completed', 'failed', 'tool_call')),
    input_summary   text,
    output_summary  text,
    error_message   text,
    duration_ms     int,
    token_count     int,
    tool_calls      jsonb DEFAULT '[]'::jsonb,  -- array of tool call records
    created_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE agent_logs IS 'Audit trail for every AI agent execution, including tool calls and token usage.';

CREATE INDEX IF NOT EXISTS idx_agent_logs_agent_name ON agent_logs (agent_name);
CREATE INDEX IF NOT EXISTS idx_agent_logs_rfp_id ON agent_logs (rfp_id);
CREATE INDEX IF NOT EXISTS idx_agent_logs_status ON agent_logs (status);
CREATE INDEX IF NOT EXISTS idx_agent_logs_created_at ON agent_logs (created_at DESC);

ALTER TABLE agent_logs ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 2. approval_queue — Human-in-the-loop approval items
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS approval_queue (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id           uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    checkpoint_type  text NOT NULL
                     CHECK (checkpoint_type IN ('qualification', 'compliance', 'submission')),
    status           text NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'approved', 'rejected')),
    requested_by     text,              -- agent name that requested approval
    context          jsonb,             -- summary data for the human reviewer
    reviewer_notes   text,
    decided_by       text,              -- human who approved/rejected
    decided_at       timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE approval_queue IS 'HITL (Human-in-the-Loop) checkpoints requiring human approval before pipeline advances.';
COMMENT ON COLUMN approval_queue.checkpoint_type IS 'Type: qualification (go/no-go), compliance (checklist sign-off), submission (final).';

CREATE INDEX IF NOT EXISTS idx_approval_queue_rfp_id ON approval_queue (rfp_id);
CREATE INDEX IF NOT EXISTS idx_approval_queue_status ON approval_queue (status);
CREATE INDEX IF NOT EXISTS idx_approval_queue_checkpoint_type ON approval_queue (checkpoint_type);

ALTER TABLE approval_queue ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 3. templates — Proposal section templates
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS templates (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title           text NOT NULL,
    category        text NOT NULL
                    CHECK (category IN (
                        'executive_summary', 'technical_approach', 'management_approach',
                        'past_performance', 'pricing', 'staffing', 'risk_mitigation',
                        'quality_assurance', 'transition_plan', 'other'
                    )),
    content         text NOT NULL,
    naics_codes     text[],             -- applicable NAICS codes
    department_tags text[],             -- applicable departments
    usage_count     int NOT NULL DEFAULT 0,
    avg_rating      numeric,
    -- NOTE: embedding column added in migration 004 (pgvector)
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE templates IS 'Reusable proposal section templates, tagged by NAICS and department for relevance matching.';

CREATE INDEX IF NOT EXISTS idx_templates_category ON templates (category);
CREATE INDEX IF NOT EXISTS idx_templates_naics_codes ON templates USING GIN (naics_codes);
CREATE INDEX IF NOT EXISTS idx_templates_department_tags ON templates USING GIN (department_tags);

ALTER TABLE templates ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 4. company_profile — User's company info for proposals
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS company_profile (
    id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_name            text NOT NULL,
    legal_name              text,
    address                 jsonb,          -- structured address object
    website                 text,
    certifications          text[],         -- e.g., Indigenous, Small Business, etc.
    naics_codes             text[],
    cage_code               text,
    duns_number             text,
    key_personnel           jsonb DEFAULT '[]'::jsonb,   -- array of personnel objects
    past_contracts          jsonb DEFAULT '[]'::jsonb,   -- array of past contract summaries
    capabilities_statement  text,
    created_at              timestamptz NOT NULL DEFAULT now(),
    updated_at              timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE company_profile IS 'The bidding company''s profile data used to populate proposals automatically.';

ALTER TABLE company_profile ENABLE ROW LEVEL SECURITY;
