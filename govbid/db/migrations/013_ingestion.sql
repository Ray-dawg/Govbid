-- =============================================================================
-- Migration 013: open-tender ingestion (Phase 3, W5)
--
-- Source of truth is the official CanadaBuys open-data tender-notice feed. These tables record
--   * what a tender looked like each time it changed (tender_versions),
--   * what changed and when (tender_events: new / amended / closing date moved / cancelled ...),
--   * every feed fetch and its outcome (feed_runs), and rows we refused (feed_rejects).
-- Version and event rows are append-only: the history of a tender is evidence.
-- =============================================================================

-- ---------------------------------------------------------------------------------------------
-- rfps: facts that come from the feed
-- ---------------------------------------------------------------------------------------------
ALTER TABLE rfps
    ADD COLUMN IF NOT EXISTS reference_number text,       -- CanadaBuys' own key; the dedupe key
    ADD COLUMN IF NOT EXISTS amendment_number text,
    ADD COLUMN IF NOT EXISTS amendment_date date,
    ADD COLUMN IF NOT EXISTS notice_type text,
    ADD COLUMN IF NOT EXISTS procurement_method text,
    ADD COLUMN IF NOT EXISTS selection_criteria text,
    ADD COLUMN IF NOT EXISTS procurement_categories text[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS scope_status text NOT NULL DEFAULT 'unknown',
    ADD COLUMN IF NOT EXISTS scope_reason text,
    ADD COLUMN IF NOT EXISTS notice_url text,              -- where the notice itself lives
    ADD COLUMN IF NOT EXISTS attachment_urls text[] NOT NULL DEFAULT '{}',
    ADD COLUMN IF NOT EXISTS feed jsonb NOT NULL DEFAULT '{}'::jsonb,   -- the rest, normalized
    ADD COLUMN IF NOT EXISTS content_hash text,
    ADD COLUMN IF NOT EXISTS feed_state text,
    ADD COLUMN IF NOT EXISTS first_seen_at timestamptz,
    ADD COLUMN IF NOT EXISTS last_seen_at timestamptz,
    ADD COLUMN IF NOT EXISTS closed_at timestamptz,
    ADD COLUMN IF NOT EXISTS cancelled_at timestamptz;

ALTER TABLE rfps ADD CONSTRAINT rfps_scope_status_check
    CHECK (scope_status IN ('in_scope', 'out_of_scope', 'unknown'));
-- NOT VALID: enforced for every new write without rescanning rows written before this existed.
ALTER TABLE rfps ADD CONSTRAINT rfps_status_check
    CHECK (status IN ('active', 'closed', 'cancelled', 'awarded')) NOT VALID;
ALTER TABLE rfps ADD CONSTRAINT rfps_feed_state_check
    CHECK (feed_state IS NULL OR feed_state IN ('listed', 'missing'));

COMMENT ON COLUMN rfps.reference_number IS
    'CanadaBuys referenceNumber. Unique: one row per tender no matter how often it is amended.';
COMMENT ON COLUMN rfps.scope_status IS
    'Owner scope (goods, services, goods related to services). Construction-only is out_of_scope; '
    'no category or construction mixed with other categories is unknown (a human decides).';
COMMENT ON COLUMN rfps.feed_state IS
    'listed = present in the latest open-tender snapshot; missing = it was and now is not, '
    'without a cancelled/expired status to explain it.';

CREATE UNIQUE INDEX IF NOT EXISTS uq_rfps_reference_number
    ON rfps (reference_number) WHERE reference_number IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_rfps_scope_status ON rfps (scope_status);
CREATE INDEX IF NOT EXISTS idx_rfps_feed_state ON rfps (feed_state) WHERE feed_state IS NOT NULL;

-- ---------------------------------------------------------------------------------------------
-- feed_runs: every fetch of a feed, successful or not
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS feed_runs (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    feed          text NOT NULL CHECK (feed ~ '^(open|new|status_[0-9]{4}_[0-9]{4})$'),
    url           text NOT NULL,
    trigger       text NOT NULL CHECK (trigger IN ('schedule', 'manual', 'cli', 'reconcile')),
    requested_by  text NOT NULL,
    status        text NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running', 'succeeded', 'unchanged', 'failed')),
    started_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    -- ETag / Last-Modified / Content-MD5 / sha256 / bytes of what was downloaded
    http          jsonb NOT NULL DEFAULT '{}'::jsonb,
    counts        jsonb NOT NULL DEFAULT '{}'::jsonb,
    error         text,
    CONSTRAINT feed_runs_finished_consistent
        CHECK ((status = 'running') = (finished_at IS NULL))
);

-- Two runs of one feed can never overlap, whichever process started them.
CREATE UNIQUE INDEX IF NOT EXISTS uq_feed_runs_one_running ON feed_runs (feed) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS idx_feed_runs_started ON feed_runs (feed, started_at DESC);
ALTER TABLE feed_runs ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------------------------
-- feed_rejects: rows refused (fail closed). They are kept so a human can see why.
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS feed_rejects (
    id               bigserial PRIMARY KEY,
    run_id           uuid NOT NULL REFERENCES feed_runs (id) ON DELETE CASCADE,
    row_number       integer NOT NULL,
    reference_number text,
    reason           text NOT NULL,
    raw              jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_feed_rejects_run ON feed_rejects (run_id);
ALTER TABLE feed_rejects ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------------------------
-- tender_versions: one row per distinct content a tender has had (append-only)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tender_versions (
    id               bigserial PRIMARY KEY,
    rfp_id           uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    amendment_number text,
    content_hash     text NOT NULL,
    record           jsonb NOT NULL,   -- normalized fields
    raw              jsonb NOT NULL,   -- the feed row exactly as published
    run_id           uuid REFERENCES feed_runs (id),
    seen_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rfp_id, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_tender_versions_rfp ON tender_versions (rfp_id, id);
ALTER TABLE tender_versions ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------------------------
-- tender_events: what happened to a tender, in order (append-only)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tender_events (
    id          bigserial PRIMARY KEY,
    rfp_id      uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    run_id      uuid REFERENCES feed_runs (id),
    kind        text NOT NULL CHECK (kind IN (
                    'new', 'amended', 'closing_date_changed', 'cancelled', 'closed', 'reopened',
                    'missing', 'reappeared', 'stale_ignored', 'scope_changed')),
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tender_events_rfp ON tender_events (rfp_id, id);
CREATE INDEX IF NOT EXISTS idx_tender_events_kind ON tender_events (kind, created_at DESC);
ALTER TABLE tender_events ENABLE ROW LEVEL SECURITY;

-- History is evidence: it can be added to, never rewritten. (Deleting a bid still removes its
-- history through the foreign key; the audit log, which outlives bids, keeps the trail.)
DROP TRIGGER IF EXISTS trg_tender_versions_immutable ON tender_versions;
CREATE TRIGGER trg_tender_versions_immutable
    BEFORE UPDATE ON tender_versions
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

DROP TRIGGER IF EXISTS trg_tender_events_immutable ON tender_events;
CREATE TRIGGER trg_tender_events_immutable
    BEFORE UPDATE ON tender_events
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------------------------------
-- audit_log: ingestion is an audited event type
-- ---------------------------------------------------------------------------------------------
ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_event_type_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_event_type_check CHECK (event_type IN (
    'tool_call', 'llm_call', 'decision', 'approval', 'stage_change',
    'control_change', 'auth', 'webhook', 'outbound', 'system', 'job', 'escalation',
    'ingestion'));
