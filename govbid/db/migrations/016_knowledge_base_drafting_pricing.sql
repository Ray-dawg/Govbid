-- =============================================================================
-- Migration 016: company knowledge base, evidence-backed drafts, rate-card pricing (Phase 6)
--
--   kb_facts          every claim the company may make: a certification, a registration, a status, a
--                     person, a past project, a capability. Each carries verified / who / when, a source
--                     and an expiry. Nothing is usable until a person verifies it, editing a verified
--                     fact un-verifies it, and an expired one is not usable.
--   kb_fact_events    append-only history of every create / edit / verify / un-verify
--   rate_card         the company's own rates, with the same verification discipline. Pricing uses
--                     nothing else.
--   proposal_sections which facts a draft cites, what it said they were, and what is still missing
--   price_proposals   append-only: a price built ONLY from verified rate-card entries
-- =============================================================================

CREATE TABLE IF NOT EXISTS kb_facts (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind         text NOT NULL CHECK (kind IN (
                     'certification', 'registration', 'status', 'personnel', 'past_performance',
                     'capability', 'insurance', 'corporate')),
    key          text,                                   -- stable name a rule can look up: 'iso 9001'
    title        text NOT NULL CHECK (length(btrim(title)) > 0),
    -- The exact words a draft may assert. A draft quotes this; it never paraphrases a claim.
    statement    text NOT NULL CHECK (length(btrim(statement)) > 0),
    data         jsonb NOT NULL DEFAULT '{}'::jsonb,
    verified     boolean NOT NULL DEFAULT false,
    verified_by  text,
    verified_at  timestamptz,
    source       text,                                   -- where a person checked it
    expires_at   date,
    active       boolean NOT NULL DEFAULT true,
    version      int NOT NULL DEFAULT 1,
    created_by   text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT kb_facts_verified_is_complete CHECK (
        NOT verified OR (verified_by IS NOT NULL AND verified_at IS NOT NULL
                         AND source IS NOT NULL AND length(btrim(source)) > 0)
    )
);
CREATE INDEX IF NOT EXISTS idx_kb_facts_kind ON kb_facts (kind) WHERE active;
CREATE INDEX IF NOT EXISTS idx_kb_facts_key ON kb_facts (lower(key)) WHERE key IS NOT NULL AND active;
ALTER TABLE kb_facts ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS rate_card (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    role         text NOT NULL CHECK (length(btrim(role)) > 0),
    unit         text NOT NULL CHECK (unit IN ('hour', 'day', 'month', 'unit', 'fixed')),
    rate         numeric(14, 2) NOT NULL CHECK (rate > 0),
    currency     text NOT NULL DEFAULT 'CAD' CHECK (currency = 'CAD'),
    verified     boolean NOT NULL DEFAULT false,
    verified_by  text,
    verified_at  timestamptz,
    source       text,
    expires_at   date,
    active       boolean NOT NULL DEFAULT true,
    version      int NOT NULL DEFAULT 1,
    created_by   text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT rate_card_verified_is_complete CHECK (
        NOT verified OR (verified_by IS NOT NULL AND verified_at IS NOT NULL
                         AND source IS NOT NULL AND length(btrim(source)) > 0)
    )
);
ALTER TABLE rate_card ENABLE ROW LEVEL SECURITY;

-- Editing what a verified record SAYS un-verifies it, in the database, whoever edits.
CREATE OR REPLACE FUNCTION kb_unverify_on_edit() RETURNS trigger AS $$
BEGIN
    IF TG_TABLE_NAME = 'kb_facts' THEN
        IF (OLD.kind, OLD.key, OLD.title, OLD.statement, OLD.data, OLD.source, OLD.expires_at)
           IS DISTINCT FROM (NEW.kind, NEW.key, NEW.title, NEW.statement, NEW.data, NEW.source, NEW.expires_at)
           AND NEW.verified_at IS NOT DISTINCT FROM OLD.verified_at THEN
            NEW.verified := false; NEW.verified_by := NULL; NEW.verified_at := NULL;
        END IF;
    ELSE
        IF (OLD.role, OLD.unit, OLD.rate, OLD.currency, OLD.source, OLD.expires_at)
           IS DISTINCT FROM (NEW.role, NEW.unit, NEW.rate, NEW.currency, NEW.source, NEW.expires_at)
           AND NEW.verified_at IS NOT DISTINCT FROM OLD.verified_at THEN
            NEW.verified := false; NEW.verified_by := NULL; NEW.verified_at := NULL;
        END IF;
    END IF;
    NEW.version := OLD.version + 1;
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_kb_facts_unverify ON kb_facts;
CREATE TRIGGER trg_kb_facts_unverify BEFORE UPDATE ON kb_facts
    FOR EACH ROW EXECUTE FUNCTION kb_unverify_on_edit();
DROP TRIGGER IF EXISTS trg_rate_card_unverify ON rate_card;
CREATE TRIGGER trg_rate_card_unverify BEFORE UPDATE ON rate_card
    FOR EACH ROW EXECUTE FUNCTION kb_unverify_on_edit();

-- What may be relied on TODAY: active, verified, sourced, and not expired.
CREATE OR REPLACE VIEW kb_usable_facts AS
    SELECT * FROM kb_facts
     WHERE active AND verified AND source IS NOT NULL
       AND (expires_at IS NULL OR expires_at >= current_date);
CREATE OR REPLACE VIEW rate_card_usable AS
    SELECT * FROM rate_card
     WHERE active AND verified AND source IS NOT NULL
       AND (expires_at IS NULL OR expires_at >= current_date);

CREATE TABLE IF NOT EXISTS kb_events (
    id          bigserial PRIMARY KEY,
    subject     text NOT NULL CHECK (subject IN ('fact', 'rate')),
    subject_id  uuid NOT NULL,
    event       text NOT NULL CHECK (event IN ('created', 'edited', 'verified', 'unverified', 'deactivated', 'reactivated')),
    actor       text NOT NULL,
    snapshot    jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_kb_events_subject ON kb_events (subject, subject_id, id);
ALTER TABLE kb_events ENABLE ROW LEVEL SECURITY;
DROP TRIGGER IF EXISTS trg_kb_events_immutable ON kb_events;
CREATE TRIGGER trg_kb_events_immutable BEFORE UPDATE ON kb_events
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------------------------------
-- Drafts: which facts a section cites and what it still lacks
-- ---------------------------------------------------------------------------------------------
ALTER TABLE proposal_sections
    ADD COLUMN IF NOT EXISTS fact_ids uuid[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS fact_snapshots jsonb NOT NULL DEFAULT '{}'::jsonb,  -- {fact id: sha256 of the claim as rendered}
    ADD COLUMN IF NOT EXISTS issues jsonb NOT NULL DEFAULT '[]'::jsonb,          -- NEEDS INPUT items and unsupported claims
    ADD COLUMN IF NOT EXISTS blocking boolean NOT NULL DEFAULT false;
-- A section with issues is blocking, in the database: no code path can store "clean" over open issues.
ALTER TABLE proposal_sections ADD CONSTRAINT proposal_sections_issues_block
    CHECK (jsonb_array_length(issues) = 0 OR blocking);
-- ...and only a DRAFT can be blocking: 'review' and 'final' sections have no open issue.
ALTER TABLE proposal_sections ADD CONSTRAINT proposal_sections_only_drafts_block
    CHECK (status = 'draft' OR NOT blocking);

-- ---------------------------------------------------------------------------------------------
-- Prices: from the company's own verified rate card, or not at all
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS price_proposals (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    seq           bigint GENERATED ALWAYS AS IDENTITY,
    rfp_id        uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    content_hash  text,
    status        text NOT NULL CHECK (status IN ('ready', 'needs_input')),
    lines         jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{rate_card_id, role, unit, rate, quantity, extended, description}]
    total         numeric(16, 2),
    currency      text NOT NULL DEFAULT 'CAD',
    issues        jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT price_proposals_ready_has_a_price
        CHECK (status <> 'ready' OR (jsonb_array_length(lines) > 0 AND total IS NOT NULL AND total > 0
                                     AND jsonb_array_length(issues) = 0)),
    CONSTRAINT price_proposals_needs_input_has_no_price
        CHECK (status <> 'needs_input' OR total IS NULL)
);
CREATE INDEX IF NOT EXISTS idx_price_proposals_rfp ON price_proposals (rfp_id, seq DESC);
ALTER TABLE price_proposals ENABLE ROW LEVEL SECURITY;
DROP TRIGGER IF EXISTS trg_price_proposals_immutable ON price_proposals;
CREATE TRIGGER trg_price_proposals_immutable BEFORE UPDATE ON price_proposals
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE OR REPLACE VIEW current_price_proposals AS
    SELECT DISTINCT ON (rfp_id) * FROM price_proposals ORDER BY rfp_id, seq DESC;

ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_event_type_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_event_type_check CHECK (event_type IN (
    'tool_call', 'llm_call', 'decision', 'approval', 'stage_change',
    'control_change', 'auth', 'webhook', 'outbound', 'system', 'job', 'escalation',
    'ingestion', 'document', 'classification', 'knowledge', 'draft', 'pricing'));
