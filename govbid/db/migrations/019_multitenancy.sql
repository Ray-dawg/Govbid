-- =============================================================================
-- Migration 019: multi-tenancy (Phase 9M)
--
-- Each tenant is a separate business bidding under its own legal entity. One tenant must never be able to
-- read, infer or influence another tenant's data, and the database itself enforces it:
--
--   * Every tenant-owned table carries tenant_id and row-level security. A transaction reads which tenant
--     it works for from the setting app.tenant_id (set by the application, per transaction, from the
--     authenticated session or from the job, never from a client). With no tenant set, a tenant table
--     returns nothing and accepts nothing.
--   * Tables that hold both shared tender data and a tenant's own private rows (tender notices, documents,
--     classifications, requirements) have a NULLABLE tenant_id: NULL = shared with every tenant and
--     writable only by platform work (app.platform = 'on'); otherwise one tenant's own.
--   * The application connects as govbid_app: not the owner of any table, no BYPASSRLS, not a superuser.
--   * Views run with the caller's rights (security_invoker), so they cannot be used to get around a policy.
--   * The few SECURITY DEFINER functions are the only code that crosses tenants, each narrow and each
--     refusing to run outside the scope it is meant for.
--
-- Existing single-operator data becomes tenant number one (id 00000000-0000-4000-8000-000000000001).
-- A database with no such data starts with no tenant at all: a platform administrator creates them.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 0. The application role: it can use the schema but cannot bypass row-level security.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'govbid_app') THEN
        CREATE ROLE govbid_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB NOINHERIT;
    END IF;
END
$$;
ALTER ROLE govbid_app NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB;
GRANT USAGE ON SCHEMA public TO govbid_app;
-- nobody but the owner makes objects here: the application role cannot create a table, a function or a policy
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM govbid_app;

-- ---------------------------------------------------------------------------
-- 1. Who is asking: two per-transaction settings, read by every policy.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION app_tenant() RETURNS uuid
LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.tenant_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION app_is_platform() RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce(nullif(current_setting('app.platform', true), ''), 'off') = 'on'
$$;

-- NULL (shared) as a comparable value, for unique indexes over mixed tables.
CREATE OR REPLACE FUNCTION tenant_key(t uuid) RETURNS uuid
LANGUAGE sql IMMUTABLE AS $$
    SELECT coalesce(t, '00000000-0000-0000-0000-000000000000'::uuid)
$$;

-- ---------------------------------------------------------------------------
-- 2. Tenants and the platform's own tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenants (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug            text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    name            text NOT NULL CHECK (length(btrim(name)) > 0),
    status          text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
    suspended_at    timestamptz,
    suspended_by    text,
    suspended_reason text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    created_by      text NOT NULL DEFAULT 'system',
    CONSTRAINT tenants_suspension_complete CHECK ((status = 'suspended') = (suspended_at IS NOT NULL))
);
COMMENT ON TABLE tenants IS
    'One row per business. Deleting a tenant is deliberately not possible from the application '
    '(retention and deletion are an owner decision, DEFERRED_TO_PLATFORM).';

CREATE TABLE IF NOT EXISTS platform_users (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email           text NOT NULL,
    password_hash   text NOT NULL,
    is_active       boolean NOT NULL DEFAULT true,
    failed_attempts int NOT NULL DEFAULT 0,
    locked_until    timestamptz,
    last_login_at   timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_users_email ON platform_users ((lower(email)));

CREATE TABLE IF NOT EXISTS platform_sessions (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    staff_id     uuid NOT NULL REFERENCES platform_users (id) ON DELETE CASCADE,
    token_hash   text NOT NULL UNIQUE,
    csrf_hash    text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    revoked_at   timestamptz,
    last_seen_at timestamptz,
    client_ip    text
);

-- The platform's own audit trail: tenant administration, support access, platform controls. Same
-- tamper-evidence as a tenant's (append-only, hash-chained), a separate chain.
CREATE TABLE IF NOT EXISTS platform_audit_log (
    seq         bigint PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    event_type  text NOT NULL CHECK (event_type IN (
                    'tenant', 'support', 'platform_control', 'auth', 'ingestion', 'job', 'overlap',
                    'document', 'classification', 'decision', 'system')),
    actor       text NOT NULL,
    tenant_id   uuid,            -- the tenant the event is about, when there is one (no FK: it outlives it)
    subject     text,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    prev_hash   text NOT NULL,
    row_hash    text NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_platform_audit_tenant ON platform_audit_log (tenant_id, seq DESC);

-- Global controls: they override every tenant's. Fail closed: a ceiling of 0 means nothing may be spent.
CREATE TABLE IF NOT EXISTS platform_controls (
    singleton             boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    kill_switch           boolean NOT NULL DEFAULT false,
    daily_token_ceiling   bigint  NOT NULL DEFAULT 0 CHECK (daily_token_ceiling >= 0),
    daily_spend_ceiling_usd numeric NOT NULL DEFAULT 0 CHECK (daily_spend_ceiling_usd >= 0),
    updated_at            timestamptz NOT NULL DEFAULT now(),
    updated_by            text
);
INSERT INTO platform_controls (singleton) VALUES (true) ON CONFLICT DO NOTHING;

-- Which tenants hold a bid on which solicitation. Platform-only; tenants can ask one question of it (is
-- another tenant bidding on this?) through bid_overlap(), which answers yes or no and nothing else.
CREATE TABLE IF NOT EXISTS tender_bid_registry (
    tenant_id uuid NOT NULL REFERENCES tenants (id),
    rfp_id    uuid NOT NULL,
    keys      text[] NOT NULL,    -- normalised solicitation / reference numbers
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, rfp_id)
);
CREATE INDEX IF NOT EXISTS idx_tender_bid_registry_keys ON tender_bid_registry USING gin (keys);

-- A WhatsApp number belongs to one business and routes that number's messages to it, so claiming one needs
-- the platform's say-so: a business REQUESTS a number, platform staff VERIFY that it is really theirs. Until
-- then the number routes nowhere. (A number someone else asked for first is simply "unavailable": a business
-- is never told who has it.)
CREATE TABLE IF NOT EXISTS whatsapp_numbers (
    number       text PRIMARY KEY CHECK (number ~ '^[0-9]{6,20}$'),
    tenant_id    uuid NOT NULL REFERENCES tenants (id),
    requested_by text NOT NULL,
    requested_at timestamptz NOT NULL DEFAULT now(),
    verified_at  timestamptz,
    verified_by  text,
    CONSTRAINT whatsapp_numbers_verified_complete CHECK ((verified_at IS NULL) = (verified_by IS NULL))
);

-- ---------------------------------------------------------------------------
-- 3. Legacy single-operator data becomes tenant number one (only if there is any)
-- ---------------------------------------------------------------------------
DO $mig$
DECLARE
    t       text;
    has     boolean;
    legacy  boolean := false;
    legal   text;
BEGIN
    FOREACH t IN ARRAY ARRAY['agent_logs', 'approval_queue', 'audit_log', 'bid_attachments', 'bid_decisions', 'bid_feedback', 'bid_intel', 'bid_outcomes', 'bid_state', 'bid_steps', 'company_profile', 'compliance_checklists', 'escalations', 'jobs', 'kb_events', 'kb_facts', 'llm_usage', 'notification_deliveries', 'notifications', 'price_proposals', 'pricing_models', 'proposal_sections', 'rate_card', 'rfp_chunks', 'sessions', 'submission_packages', 'submissions', 'templates', 'user_preferences', 'users', 'whatsapp_seen']
    LOOP
        EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I)', t) INTO has;
        legacy := legacy OR has;
    END LOOP;
    IF NOT legacy THEN
        SELECT EXISTS (SELECT 1 FROM system_controls WHERE updated_by IS NOT NULL) INTO has;
        legacy := has;
    END IF;
    IF legacy THEN
        SELECT coalesce(nullif(btrim(data ->> 'value'), ''), statement) INTO legal FROM kb_facts
         WHERE lower(key) = 'legal_name' AND active ORDER BY verified DESC, created_at LIMIT 1;
        INSERT INTO tenants (id, slug, name, created_by)
        VALUES ('00000000-0000-4000-8000-000000000001', 'tenant-one', coalesce(nullif(btrim(legal), ''), 'Tenant one (migrated)'),
                'migration:019');
    ELSE
        -- A fresh database starts with no tenant, so the old one-row controls table has no owner.
        ALTER TABLE system_controls DISABLE TRIGGER trg_system_controls_no_delete;
        DELETE FROM system_controls;
        ALTER TABLE system_controls ENABLE TRIGGER trg_system_controls_no_delete;
    END IF;
END
$mig$;


-- ---------------------------------------------------------------------------
-- 4. tenant_id on every tenant-owned table (existing rows -> tenant one), nullable on mixed tables
-- ---------------------------------------------------------------------------
-- A constant column default fills existing rows WITHOUT firing the append-only triggers; the default is
-- then replaced by the per-transaction tenant, so a new row belongs to the tenant that writes it.

ALTER TABLE agent_logs ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE agent_logs ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_agent_logs_tenant ON agent_logs (tenant_id);
ALTER TABLE approval_queue ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE approval_queue ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_approval_queue_tenant ON approval_queue (tenant_id);
ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE audit_log ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_audit_log_tenant ON audit_log (tenant_id);
ALTER TABLE bid_attachments ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE bid_attachments ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_bid_attachments_tenant ON bid_attachments (tenant_id);
ALTER TABLE bid_decisions ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE bid_decisions ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_bid_decisions_tenant ON bid_decisions (tenant_id);
ALTER TABLE bid_feedback ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE bid_feedback ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_bid_feedback_tenant ON bid_feedback (tenant_id);
ALTER TABLE bid_intel ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE bid_intel ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_bid_intel_tenant ON bid_intel (tenant_id);
ALTER TABLE bid_outcomes ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE bid_outcomes ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_bid_outcomes_tenant ON bid_outcomes (tenant_id);
ALTER TABLE bid_state ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE bid_state ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_bid_state_tenant ON bid_state (tenant_id);
ALTER TABLE bid_steps ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE bid_steps ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_bid_steps_tenant ON bid_steps (tenant_id);
ALTER TABLE company_profile ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE company_profile ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_company_profile_tenant ON company_profile (tenant_id);
ALTER TABLE compliance_checklists ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE compliance_checklists ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_compliance_checklists_tenant ON compliance_checklists (tenant_id);
ALTER TABLE escalations ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE escalations ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_escalations_tenant ON escalations (tenant_id);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE jobs ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_jobs_tenant ON jobs (tenant_id);
ALTER TABLE kb_events ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE kb_events ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_kb_events_tenant ON kb_events (tenant_id);
ALTER TABLE kb_facts ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE kb_facts ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_kb_facts_tenant ON kb_facts (tenant_id);
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE llm_usage ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_llm_usage_tenant ON llm_usage (tenant_id);
ALTER TABLE notification_deliveries ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE notification_deliveries ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_notification_deliveries_tenant ON notification_deliveries (tenant_id);
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE notifications ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_notifications_tenant ON notifications (tenant_id);
ALTER TABLE price_proposals ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE price_proposals ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_price_proposals_tenant ON price_proposals (tenant_id);
ALTER TABLE pricing_models ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE pricing_models ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_pricing_models_tenant ON pricing_models (tenant_id);
ALTER TABLE proposal_sections ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE proposal_sections ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_proposal_sections_tenant ON proposal_sections (tenant_id);
ALTER TABLE rate_card ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE rate_card ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_rate_card_tenant ON rate_card (tenant_id);
ALTER TABLE rfp_chunks ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE rfp_chunks ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_rfp_chunks_tenant ON rfp_chunks (tenant_id);
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE sessions ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_sessions_tenant ON sessions (tenant_id);
ALTER TABLE submission_packages ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE submission_packages ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_submission_packages_tenant ON submission_packages (tenant_id);
ALTER TABLE submissions ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE submissions ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_submissions_tenant ON submissions (tenant_id);
ALTER TABLE system_controls ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE system_controls ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_system_controls_tenant ON system_controls (tenant_id);
ALTER TABLE templates ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE templates ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_templates_tenant ON templates (tenant_id);
ALTER TABLE user_preferences ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE user_preferences ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_user_preferences_tenant ON user_preferences (tenant_id);
ALTER TABLE users ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE users ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_users_tenant ON users (tenant_id);
ALTER TABLE whatsapp_seen ADD COLUMN IF NOT EXISTS tenant_id uuid NOT NULL DEFAULT '00000000-0000-4000-8000-000000000001'::uuid REFERENCES tenants (id);
ALTER TABLE whatsapp_seen ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_whatsapp_seen_tenant ON whatsapp_seen (tenant_id);
ALTER TABLE rfps ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants (id);
ALTER TABLE rfps ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_rfps_tenant ON rfps (tenant_id) WHERE tenant_id IS NOT NULL;
ALTER TABLE requirements ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants (id);
ALTER TABLE requirements ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_requirements_tenant ON requirements (tenant_id) WHERE tenant_id IS NOT NULL;
ALTER TABLE requirement_extractions ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants (id);
ALTER TABLE requirement_extractions ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_requirement_extractions_tenant ON requirement_extractions (tenant_id) WHERE tenant_id IS NOT NULL;
ALTER TABLE tender_documents ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants (id);
ALTER TABLE tender_documents ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_tender_documents_tenant ON tender_documents (tenant_id) WHERE tenant_id IS NOT NULL;
ALTER TABLE classifications ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants (id);
ALTER TABLE classifications ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_classifications_tenant ON classifications (tenant_id) WHERE tenant_id IS NOT NULL;
ALTER TABLE tender_preparations ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES tenants (id);
ALTER TABLE tender_preparations ALTER COLUMN tenant_id SET DEFAULT app_tenant();
CREATE INDEX IF NOT EXISTS idx_tender_preparations_tenant ON tender_preparations (tenant_id) WHERE tenant_id IS NOT NULL;

-- Tender data the single operator kept PRIVATE stays private to tenant one. Only what came from the public feed
-- is shared; a tender entered by hand or forwarded on WhatsApp, and everything a person or a model added to
-- any tender (their uploads, their requirements, their own classification), belongs to the business.
DO $mig$
DECLARE
    one constant uuid := '00000000-0000-4000-8000-000000000001';
BEGIN
    IF NOT EXISTS (SELECT 1 FROM tenants WHERE id = one) THEN
        RETURN;
    END IF;
    UPDATE rfps SET tenant_id = one WHERE source <> 'canadabuys';
    -- A document is private if the operator uploaded it, if it sits on a private tender, or if it was unpacked
    -- from a private document (an uploaded zip's members are 'archive', not 'upload', and carry the upload's text).
    CREATE TEMP TABLE _private_docs ON COMMIT DROP AS
    WITH RECURSIVE d AS (
        SELECT id FROM tender_documents
         WHERE origin = 'upload' OR rfp_id IN (SELECT id FROM rfps WHERE tenant_id = one)
        UNION
        SELECT c.id FROM tender_documents c JOIN d ON c.parent_id = d.id
    )
    SELECT id FROM d;
    -- A shared tender that now has a private document had its derived rows (requirements, extractions, its
    -- classification, its preparation) computed over that document's text, so they quote it: they are tenant one's
    -- too, and the shared pipeline makes the shared copy again from the shared documents alone.
    CREATE TEMP TABLE _private_rfps ON COMMIT DROP AS
    SELECT id FROM rfps WHERE tenant_id = one
    UNION
    SELECT rfp_id FROM tender_documents WHERE id IN (SELECT id FROM _private_docs);
    UPDATE tender_documents SET tenant_id = one WHERE id IN (SELECT id FROM _private_docs);
    UPDATE requirements SET tenant_id = one
     WHERE origin <> 'rules' OR rfp_id IN (SELECT id FROM _private_rfps);
    UPDATE requirement_extractions SET tenant_id = one
     WHERE rfp_id IN (SELECT id FROM _private_rfps);
    -- (the table is append-only; this is a one-time assignment of ownership, so its guard is lifted for it alone)
    ALTER TABLE classifications DISABLE TRIGGER USER;
    UPDATE classifications SET tenant_id = one
     WHERE method <> 'rules' OR rfp_id IN (SELECT id FROM _private_rfps);
    ALTER TABLE classifications ENABLE TRIGGER USER;
    -- A tender's preparation is keyed by the tender alone. The platform prepares every shared tender with no
    -- tenant, so a shared tender must not be left holding tenant one's row (the platform could never write its own
    -- again): its old row is dropped and made again from the public documents. Only tenant one's own tenders keep theirs.
    DELETE FROM tender_preparations
     WHERE rfp_id IN (SELECT id FROM _private_rfps) AND rfp_id IN (SELECT id FROM rfps WHERE tenant_id IS NULL);
    UPDATE tender_preparations SET tenant_id = one
     WHERE rfp_id IN (SELECT id FROM rfps WHERE tenant_id = one);
END
$mig$;

-- ---------------------------------------------------------------------------
-- 5. keys that were global become per tenant
-- ---------------------------------------------------------------------------
-- audit_log: one chain per tenant
ALTER TABLE audit_log DROP CONSTRAINT audit_log_pkey;
ALTER TABLE audit_log ADD PRIMARY KEY (tenant_id, seq);

-- system_controls: one row per tenant (it was one row in total)
ALTER TABLE system_controls DROP CONSTRAINT system_controls_pkey;
ALTER TABLE system_controls DROP COLUMN singleton;
ALTER TABLE system_controls ADD PRIMARY KEY (tenant_id);

ALTER TABLE bid_state DROP CONSTRAINT bid_state_rfp_id_key;
ALTER TABLE bid_state ADD CONSTRAINT bid_state_tenant_rfp_key UNIQUE (tenant_id, rfp_id);

ALTER TABLE bid_steps DROP CONSTRAINT bid_steps_pkey;
ALTER TABLE bid_steps ADD PRIMARY KEY (tenant_id, rfp_id, stage_seq, agent_name);

DROP INDEX IF EXISTS uq_jobs_one_active;
CREATE UNIQUE INDEX uq_jobs_one_active ON jobs (tenant_id, rfp_id, kind)
    WHERE status IN ('queued', 'running');

DROP INDEX IF EXISTS uq_escalations_one_open;
CREATE UNIQUE INDEX uq_escalations_one_open ON escalations (tenant_id, rfp_id, kind)
    WHERE resolved_at IS NULL;

DROP INDEX IF EXISTS uq_approval_pending_per_gate;
CREATE UNIQUE INDEX uq_approval_pending_per_gate ON approval_queue (tenant_id, rfp_id, checkpoint_type)
    WHERE status = 'pending';

ALTER TABLE notifications DROP CONSTRAINT notifications_dedupe_key_key;
ALTER TABLE notifications ADD CONSTRAINT notifications_tenant_dedupe_key UNIQUE (tenant_id, dedupe_key);

ALTER TABLE bid_outcomes DROP CONSTRAINT bid_outcomes_dedupe_key_key;
ALTER TABLE bid_outcomes ADD CONSTRAINT bid_outcomes_tenant_dedupe_key UNIQUE (tenant_id, dedupe_key);

DROP INDEX IF EXISTS uq_submissions_one_live;
CREATE UNIQUE INDEX uq_submissions_one_live ON submissions (tenant_id, rfp_id)
    WHERE mode = 'live' AND status IN ('sending', 'awaiting_confirmation', 'sent', 'unknown');

ALTER TABLE rfp_chunks DROP CONSTRAINT rfp_chunks_rfp_id_chunk_index_key;
ALTER TABLE rfp_chunks ADD CONSTRAINT rfp_chunks_tenant_chunk_key UNIQUE (tenant_id, rfp_id, chunk_index);

ALTER TABLE user_preferences DROP CONSTRAINT user_preferences_pkey;
ALTER TABLE user_preferences ADD PRIMARY KEY (tenant_id, phone);

ALTER TABLE whatsapp_seen DROP CONSTRAINT whatsapp_seen_pkey;
ALTER TABLE whatsapp_seen ADD PRIMARY KEY (tenant_id, message_id);

-- two tenants may each upload the same file against the same shared tender
DROP INDEX IF EXISTS uq_tender_documents_listed;
CREATE UNIQUE INDEX uq_tender_documents_listed
    ON tender_documents (rfp_id, source_url, tenant_key(tenant_id)) WHERE parent_id IS NULL;

-- roles: the one 'admin' of a single-operator system is the tenant's owner
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;
UPDATE users SET role = 'owner' WHERE role = 'admin';
ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('owner', 'approver', 'viewer'));
ALTER TABLE users ALTER COLUMN role SET DEFAULT 'viewer';

-- a double-submit CSRF token is bound to each session
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS csrf_hash text;

-- a business's own upload that stands in for a document the platform could not read says so ON THE UPLOAD (a
-- tenant-owned row); it used to be written onto the shared document, which no business may change
ALTER TABLE tender_documents
    ADD COLUMN IF NOT EXISTS replaces uuid REFERENCES tender_documents (id) ON DELETE SET NULL;
UPDATE tender_documents u SET replaces = d.id FROM tender_documents d
 WHERE d.resolved_by = u.id AND u.replaces IS NULL;

-- which classification this bid's human-queue item was last settled against (level-triggered settling)
ALTER TABLE bid_state ADD COLUMN IF NOT EXISTS queue_sync_classification uuid;

-- a person's own classification of a shared tender stands over the platform's while the tender is the
-- version they decided on; otherwise the newest decision wins
CREATE OR REPLACE VIEW current_classifications WITH (security_invoker = true) AS
    SELECT DISTINCT ON (c.rfp_id) c.*
      FROM classifications c
      JOIN rfps r ON r.id = c.rfp_id
     ORDER BY c.rfp_id,
              (c.tenant_id IS NOT NULL AND c.method = 'human'
               AND c.content_hash IS NOT DISTINCT FROM r.content_hash) DESC,
              c.seq DESC;

-- a bid's scope is a decision a tenant makes about a tender; it must not change the shared notice
ALTER TABLE bid_state
    ADD COLUMN IF NOT EXISTS scope_decision text CHECK (scope_decision IN ('in_scope', 'out_of_scope')),
    ADD COLUMN IF NOT EXISTS scope_decision_reason text,
    ADD COLUMN IF NOT EXISTS scope_decided_by text,
    ADD COLUMN IF NOT EXISTS scope_decided_at timestamptz;
-- (existing decisions made on the shared notice by the one operator move onto their bid)
UPDATE bid_state b SET scope_decision = r.scope_status, scope_decision_reason = r.scope_reason,
       scope_decided_by = 'migration:019', scope_decided_at = now()
  FROM rfps r
 WHERE r.id = b.rfp_id AND r.scope_status IN ('in_scope', 'out_of_scope')
   AND r.scope_reason LIKE 'decided by %';


-- ---------------------------------------------------------------------------
-- 6. new tenant-owned tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenant_settings (
    tenant_id    uuid PRIMARY KEY DEFAULT app_tenant() REFERENCES tenants (id),
    settings     jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- the last tender event this tenant's bids have reacted to (reactions are level-triggered)
    event_cursor bigint NOT NULL DEFAULT 0,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    updated_by   text
);

-- A tenant's own mailboxes and numbers. The secret is encrypted by the application before it is stored
-- and is never returned by the API.
CREATE TABLE IF NOT EXISTS tenant_channels (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL DEFAULT app_tenant() REFERENCES tenants (id),
    kind        text NOT NULL CHECK (kind IN ('bid_email', 'notify', 'whatsapp')),
    config      jsonb NOT NULL DEFAULT '{}'::jsonb,
    secret_ciphertext text,
    enabled     boolean NOT NULL DEFAULT false,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  text,
    UNIQUE (tenant_id, kind)
);

-- Which tenders a tenant's filters matched (and, for those that did not, why not).
CREATE TABLE IF NOT EXISTS tenant_matches (
    tenant_id    uuid NOT NULL DEFAULT app_tenant() REFERENCES tenants (id),
    rfp_id       uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    matched      boolean NOT NULL,
    reason       text,
    content_hash text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, rfp_id)
);

-- the tenders the one operator already has a bid on are matched, so matching does not open them a second time
INSERT INTO tenant_matches (tenant_id, rfp_id, matched, reason, content_hash)
SELECT b.tenant_id, b.rfp_id, true, 'migrated: already a bid', r.content_hash
  FROM bid_state b JOIN rfps r ON r.id = b.rfp_id
 WHERE r.tenant_id IS NULL
ON CONFLICT (tenant_id, rfp_id) DO NOTHING;

-- A tenant lets platform staff look at its data for a limited time. Read-only; every use is audited.
CREATE TABLE IF NOT EXISTS support_grants (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL DEFAULT app_tenant() REFERENCES tenants (id),
    staff_id    uuid REFERENCES platform_users (id),   -- NULL: any platform staff member
    reason      text NOT NULL CHECK (length(btrim(reason)) > 0),
    granted_by  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    revoked_at  timestamptz,
    revoked_by  text,
    CONSTRAINT support_grants_short CHECK (expires_at > created_at AND expires_at <= created_at + interval '7 days')
);
CREATE INDEX IF NOT EXISTS idx_support_grants_tenant ON support_grants (tenant_id, expires_at DESC);


-- ---------------------------------------------------------------------------
-- 7. a row may point only at rows the writer can see (the foreign-key check itself bypasses row security)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION assert_refs_visible() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    a     text;
    col   text;
    ref   text;
    v     uuid;
    j     jsonb := to_jsonb(NEW);
    seen  boolean;
BEGIN
    FOREACH a IN ARRAY TG_ARGV LOOP
        col := split_part(a, ':', 1);
        ref := split_part(a, ':', 2);
        v := nullif(j ->> col, '')::uuid;
        IF v IS NULL THEN CONTINUE; END IF;
        EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I WHERE id = $1)', ref) INTO seen USING v;
        IF NOT seen THEN
            RAISE EXCEPTION '% % does not exist', col, v USING ERRCODE = 'foreign_key_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_approval_queue_refs_visible ON approval_queue;
CREATE TRIGGER trg_approval_queue_refs_visible BEFORE INSERT OR UPDATE ON approval_queue FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_bid_attachments_refs_visible ON bid_attachments;
CREATE TRIGGER trg_bid_attachments_refs_visible BEFORE INSERT OR UPDATE ON bid_attachments FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps', 'requirement_id:requirements');
DROP TRIGGER IF EXISTS trg_bid_decisions_refs_visible ON bid_decisions;
CREATE TRIGGER trg_bid_decisions_refs_visible BEFORE INSERT OR UPDATE ON bid_decisions FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_bid_feedback_refs_visible ON bid_feedback;
CREATE TRIGGER trg_bid_feedback_refs_visible BEFORE INSERT OR UPDATE ON bid_feedback FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps', 'approval_id:approval_queue');
DROP TRIGGER IF EXISTS trg_bid_intel_refs_visible ON bid_intel;
CREATE TRIGGER trg_bid_intel_refs_visible BEFORE INSERT OR UPDATE ON bid_intel FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_bid_outcomes_refs_visible ON bid_outcomes;
CREATE TRIGGER trg_bid_outcomes_refs_visible BEFORE INSERT OR UPDATE ON bid_outcomes FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_bid_state_refs_visible ON bid_state;
CREATE TRIGGER trg_bid_state_refs_visible BEFORE INSERT OR UPDATE ON bid_state FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_bid_steps_refs_visible ON bid_steps;
CREATE TRIGGER trg_bid_steps_refs_visible BEFORE INSERT OR UPDATE ON bid_steps FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_compliance_checklists_refs_visible ON compliance_checklists;
CREATE TRIGGER trg_compliance_checklists_refs_visible BEFORE INSERT OR UPDATE ON compliance_checklists FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps', 'requirement_id:requirements');
DROP TRIGGER IF EXISTS trg_escalations_refs_visible ON escalations;
CREATE TRIGGER trg_escalations_refs_visible BEFORE INSERT OR UPDATE ON escalations FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_jobs_refs_visible ON jobs;
CREATE TRIGGER trg_jobs_refs_visible BEFORE INSERT OR UPDATE ON jobs FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_notification_deliveries_refs_visible ON notification_deliveries;
CREATE TRIGGER trg_notification_deliveries_refs_visible BEFORE INSERT OR UPDATE ON notification_deliveries FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('notification_id:notifications');
DROP TRIGGER IF EXISTS trg_notifications_refs_visible ON notifications;
CREATE TRIGGER trg_notifications_refs_visible BEFORE INSERT OR UPDATE ON notifications FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_price_proposals_refs_visible ON price_proposals;
CREATE TRIGGER trg_price_proposals_refs_visible BEFORE INSERT OR UPDATE ON price_proposals FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_pricing_models_refs_visible ON pricing_models;
CREATE TRIGGER trg_pricing_models_refs_visible BEFORE INSERT OR UPDATE ON pricing_models FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_proposal_sections_refs_visible ON proposal_sections;
CREATE TRIGGER trg_proposal_sections_refs_visible BEFORE INSERT OR UPDATE ON proposal_sections FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_rfp_chunks_refs_visible ON rfp_chunks;
CREATE TRIGGER trg_rfp_chunks_refs_visible BEFORE INSERT OR UPDATE ON rfp_chunks FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_sessions_refs_visible ON sessions;
CREATE TRIGGER trg_sessions_refs_visible BEFORE INSERT OR UPDATE ON sessions FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('user_id:users');
DROP TRIGGER IF EXISTS trg_submission_packages_refs_visible ON submission_packages;
CREATE TRIGGER trg_submission_packages_refs_visible BEFORE INSERT OR UPDATE ON submission_packages FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_submissions_refs_visible ON submissions;
CREATE TRIGGER trg_submissions_refs_visible BEFORE INSERT OR UPDATE ON submissions FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps', 'package_id:submission_packages', 'approval_id:approval_queue');
DROP TRIGGER IF EXISTS trg_requirements_refs_visible ON requirements;
CREATE TRIGGER trg_requirements_refs_visible BEFORE INSERT OR UPDATE ON requirements FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_requirement_extractions_refs_visible ON requirement_extractions;
CREATE TRIGGER trg_requirement_extractions_refs_visible BEFORE INSERT OR UPDATE ON requirement_extractions FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_tender_documents_refs_visible ON tender_documents;
CREATE TRIGGER trg_tender_documents_refs_visible BEFORE INSERT OR UPDATE ON tender_documents FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps', 'replaces:tender_documents');
DROP TRIGGER IF EXISTS trg_classifications_refs_visible ON classifications;
CREATE TRIGGER trg_classifications_refs_visible BEFORE INSERT OR UPDATE ON classifications FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');
DROP TRIGGER IF EXISTS trg_tender_preparations_refs_visible ON tender_preparations;
CREATE TRIGGER trg_tender_preparations_refs_visible BEFORE INSERT OR UPDATE ON tender_preparations FOR EACH ROW EXECUTE FUNCTION assert_refs_visible('rfp_id:rfps');

-- ---------------------------------------------------------------------------
-- 8. audit: one hash chain per tenant, and one for the platform
-- ---------------------------------------------------------------------------
ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_event_type_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_event_type_check CHECK (event_type IN (
    'tool_call', 'llm_call', 'decision', 'approval', 'stage_change',
    'control_change', 'auth', 'webhook', 'outbound', 'system', 'job', 'escalation',
    'ingestion', 'document', 'classification', 'knowledge', 'draft', 'pricing', 'submission',
    'support', 'tenant'));

CREATE OR REPLACE FUNCTION audit_log_before_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    last_seq  bigint;
    last_hash text;
BEGIN
    IF NEW.tenant_id IS NULL THEN
        RAISE EXCEPTION 'an audit event needs a tenant' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM pg_advisory_xact_lock(7305001, hashtext(NEW.tenant_id::text));
    SELECT seq, row_hash INTO last_seq, last_hash
      FROM audit_log WHERE tenant_id = NEW.tenant_id ORDER BY seq DESC LIMIT 1;
    NEW.seq := coalesce(last_seq, 0) + 1;
    NEW.prev_hash := coalesce(last_hash, repeat('0', 64));
    NEW.row_hash := audit_log_compute_hash(
        NEW.seq, NEW.occurred_at, NEW.event_type, NEW.actor, NEW.rfp_id,
        NEW.subject, NEW.detail, NEW.prev_hash);
    RETURN NEW;
END;
$$;

-- Returns zero rows when the current tenant's chain is intact, otherwise the first broken link.
CREATE OR REPLACE FUNCTION audit_log_verify_chain(p_tenant uuid)
RETURNS TABLE (bad_seq bigint, reason text)
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    r        record;
    expected text := repeat('0', 64);
    n        bigint := 0;
BEGIN
    FOR r IN SELECT * FROM audit_log WHERE tenant_id = p_tenant ORDER BY seq LOOP
        n := n + 1;
        IF r.seq <> n THEN
            bad_seq := r.seq; reason := 'sequence gap (rows were removed)'; RETURN NEXT; RETURN;
        END IF;
        IF r.prev_hash <> expected THEN
            bad_seq := r.seq; reason := 'previous hash does not match'; RETURN NEXT; RETURN;
        END IF;
        IF r.row_hash <> audit_log_compute_hash(
               r.seq, r.occurred_at, r.event_type, r.actor, r.rfp_id,
               r.subject, r.detail, r.prev_hash) THEN
            bad_seq := r.seq; reason := 'row content was altered'; RETURN NEXT; RETURN;
        END IF;
        expected := r.row_hash;
    END LOOP;
END;
$$;

CREATE OR REPLACE FUNCTION audit_log_verify()
RETURNS TABLE (bad_seq bigint, reason text)
LANGUAGE sql
STABLE
AS $$
    SELECT * FROM audit_log_verify_chain(app_tenant())
$$;

-- platform chain
CREATE OR REPLACE FUNCTION platform_audit_compute_hash(
    p_seq bigint, p_at timestamptz, p_type text, p_actor text, p_tenant uuid,
    p_subject text, p_detail jsonb, p_prev text)
RETURNS text
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT encode(sha256(convert_to(
        p_seq::text || '|' ||
        to_char(p_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') || '|' ||
        p_type || '|' || p_actor || '|' || coalesce(p_tenant::text, '') || '|' ||
        coalesce(p_subject, '') || '|' || p_detail::text || '|' || p_prev,
        'UTF8')), 'hex');
$$;

CREATE OR REPLACE FUNCTION platform_audit_before_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    last_seq  bigint;
    last_hash text;
BEGIN
    PERFORM pg_advisory_xact_lock(7305002);
    SELECT seq, row_hash INTO last_seq, last_hash
      FROM platform_audit_log ORDER BY seq DESC LIMIT 1;
    NEW.seq := coalesce(last_seq, 0) + 1;
    NEW.prev_hash := coalesce(last_hash, repeat('0', 64));
    NEW.row_hash := platform_audit_compute_hash(
        NEW.seq, NEW.occurred_at, NEW.event_type, NEW.actor, NEW.tenant_id,
        NEW.subject, NEW.detail, NEW.prev_hash);
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_platform_audit_chain ON platform_audit_log;
CREATE TRIGGER trg_platform_audit_chain BEFORE INSERT ON platform_audit_log
    FOR EACH ROW EXECUTE FUNCTION platform_audit_before_insert();
DROP TRIGGER IF EXISTS trg_platform_audit_immutable ON platform_audit_log;
CREATE TRIGGER trg_platform_audit_immutable BEFORE UPDATE OR DELETE ON platform_audit_log
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
DROP TRIGGER IF EXISTS trg_platform_audit_no_truncate ON platform_audit_log;
CREATE TRIGGER trg_platform_audit_no_truncate BEFORE TRUNCATE ON platform_audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

CREATE OR REPLACE FUNCTION platform_audit_verify()
RETURNS TABLE (bad_seq bigint, reason text)
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    r        record;
    expected text := repeat('0', 64);
    n        bigint := 0;
BEGIN
    FOR r IN SELECT * FROM platform_audit_log ORDER BY seq LOOP
        n := n + 1;
        IF r.seq <> n THEN
            bad_seq := r.seq; reason := 'sequence gap (rows were removed)'; RETURN NEXT; RETURN;
        END IF;
        IF r.prev_hash <> expected THEN
            bad_seq := r.seq; reason := 'previous hash does not match'; RETURN NEXT; RETURN;
        END IF;
        IF r.row_hash <> platform_audit_compute_hash(
               r.seq, r.occurred_at, r.event_type, r.actor, r.tenant_id,
               r.subject, r.detail, r.prev_hash) THEN
            bad_seq := r.seq; reason := 'row content was altered'; RETURN NEXT; RETURN;
        END IF;
        expected := r.row_hash;
    END LOOP;
END;
$$;

-- ---------------------------------------------------------------------------
-- 9. controls: a tenant's own, and the platform's (which override every tenant)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION system_controls_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'system_controls cannot be deleted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'system_controls cannot move to another tenant' USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- every change is recorded in the tenant's append-only audit log, by the database itself
    INSERT INTO audit_log (tenant_id, event_type, actor, subject, detail)
    VALUES (NEW.tenant_id, 'control_change', coalesce(NEW.updated_by, 'unknown'), 'system_controls',
            jsonb_build_object('old', to_jsonb(OLD) - 'updated_at', 'new', to_jsonb(NEW) - 'updated_at'));
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION platform_controls_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'platform_controls cannot be deleted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    INSERT INTO platform_audit_log (event_type, actor, subject, detail)
    VALUES ('platform_control', coalesce(NEW.updated_by, 'unknown'), 'platform_controls',
            jsonb_build_object('old', to_jsonb(OLD) - 'updated_at', 'new', to_jsonb(NEW) - 'updated_at'));
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_platform_controls_guard ON platform_controls;
CREATE TRIGGER trg_platform_controls_guard BEFORE UPDATE OR DELETE ON platform_controls
    FOR EACH ROW EXECUTE FUNCTION platform_controls_guard();

-- Is anything allowed to run for this tenant? Not if the platform kill switch is on, the tenant is
-- suspended or missing, or the tenant's own kill switch is on (or its controls row is missing).
CREATE OR REPLACE FUNCTION tenant_halted(p_tenant uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce(
        (SELECT pc.kill_switch FROM platform_controls pc WHERE pc.singleton), true)
        OR NOT EXISTS (SELECT 1 FROM tenants t WHERE t.id = p_tenant AND t.status = 'active')
        OR coalesce((SELECT c.kill_switch FROM system_controls c WHERE c.tenant_id = p_tenant), true)
$$;

CREATE OR REPLACE FUNCTION tenant_dry_run(p_tenant uuid) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT c.dry_run FROM system_controls c WHERE c.tenant_id = p_tenant), true)
$$;


-- ---------------------------------------------------------------------------
-- 10. database guards that read the owner's controls now read the tenant's (and the platform's)
-- ---------------------------------------------------------------------------
-- Is a UNATTENDED release of exactly this bid allowed right now? The tenant's settings, the platform's
-- switches, and the platform's own overlap rule (two tenants on one solicitation: a person at each
-- tenant releases it) must all agree.
CREATE OR REPLACE FUNCTION policy_release_allowed(p_rfp uuid, p_context jsonb)
RETURNS boolean LANGUAGE plpgsql STABLE AS $$
DECLARE
    c       system_controls%ROWTYPE;
    channel text;
    val     numeric;
BEGIN
    SELECT * INTO c FROM system_controls WHERE tenant_id = app_tenant();
    IF NOT FOUND OR tenant_halted(app_tenant()) OR c.dry_run OR c.unattended_value_cap <= 0 THEN
        RETURN false;
    END IF;
    channel := p_context -> 'submission' ->> 'channel';
    val := nullif(p_context -> 'submission' ->> 'bid_value', '')::numeric;
    RETURN channel IS NOT NULL
       AND channel = ANY (c.autonomous_channels)
       AND val IS NOT NULL AND val <= c.unattended_value_cap
       AND EXISTS (SELECT 1 FROM bid_state b WHERE b.rfp_id = p_rfp AND b.autodrive)
       AND EXISTS (SELECT 1 FROM current_classifications k
                    WHERE k.rfp_id = p_rfp AND k.autonomous_eligible)
       AND NOT bid_overlap(p_rfp);
END;
$$;

CREATE OR REPLACE FUNCTION submissions_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    c   system_controls%ROWTYPE;
    pkg submission_packages%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'submissions is append-only' USING ERRCODE = 'insufficient_privilege';
    END IF;

    IF TG_OP = 'INSERT' THEN
        SELECT * INTO pkg FROM submission_packages WHERE id = NEW.package_id;
        IF pkg.rfp_id IS DISTINCT FROM NEW.rfp_id OR pkg.status <> 'ready'
           OR pkg.id IS DISTINCT FROM
              (SELECT id FROM current_submission_packages WHERE rfp_id = NEW.rfp_id) THEN
            RAISE EXCEPTION 'a submission needs the current, ready package of the same bid'
                USING ERRCODE = 'check_violation';
        END IF;
        -- an attempt starts as an attempt: 'sent' is only ever reached by finishing one
        IF NEW.status NOT IN ('sending', 'awaiting_confirmation', 'rehearsed') THEN
            RAISE EXCEPTION 'a submission is recorded as an attempt, never as already sent'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.mode = 'live' THEN
            SELECT * INTO c FROM system_controls WHERE tenant_id = NEW.tenant_id;
            IF NOT FOUND OR tenant_halted(NEW.tenant_id) OR c.dry_run THEN
                RAISE EXCEPTION 'a live submission is refused while the kill switch or dry-run is on'
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM approval_queue a
             WHERE a.id = NEW.approval_id AND a.rfp_id = NEW.rfp_id
               AND a.checkpoint_type = 'submission' AND a.status = 'approved'
               AND a.applied_at IS NULL AND a.decided_by IS NOT NULL
               AND a.stage_from = 'ready' AND a.stage_to = 'submitted'
               AND a.artifact_hash IS NOT NULL AND a.decided_artifact_hash = a.artifact_hash
               AND a.decided_by = NEW.authorised_by
        ) THEN
            RAISE EXCEPTION 'a submission needs an approved "submission" gate bound to its artifact'
                USING ERRCODE = 'check_violation';
        END IF;
        -- a policy's release holds at the moment of the attempt too, not only when it was decided
        IF NEW.mode = 'live' AND NEW.authorisation = 'policy' AND NOT policy_release_allowed(
               NEW.rfp_id, (SELECT a.context FROM approval_queue a WHERE a.id = NEW.approval_id)) THEN
            RAISE EXCEPTION 'a policy may send a submission only inside the owner''s unattended limits'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    -- UPDATE: what was authorised never changes
    IF (NEW.rfp_id, NEW.package_id, NEW.approval_id, NEW.channel, NEW.mode, NEW.destination,
        NEW.authorisation, NEW.authorised_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.rfp_id, OLD.package_id, OLD.approval_id, OLD.channel, OLD.mode, OLD.destination,
        OLD.authorisation, OLD.authorised_by, OLD.created_at) THEN
        RAISE EXCEPTION 'a submission''s authorisation cannot be changed'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND NOT (
           (OLD.status = 'sending'               AND NEW.status IN ('sent', 'failed', 'unknown'))
        OR (OLD.status = 'awaiting_confirmation' AND NEW.status IN ('sent', 'failed'))
        OR (OLD.status = 'unknown'               AND NEW.status IN ('sent', 'failed'))) THEN
        RAISE EXCEPTION 'a submission cannot go from % to %', OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status IN ('sent', 'failed', 'rehearsed') AND (
           NEW.receipt IS DISTINCT FROM OLD.receipt OR NEW.error IS DISTINCT FROM OLD.error
        OR NEW.finished_at IS DISTINCT FROM OLD.finished_at) THEN
        RAISE EXCEPTION 'a finished submission cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION notification_deliveries_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;  -- the notification itself going away (a deleted bid) takes its deliveries
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'pending' THEN
            RAISE EXCEPTION 'a delivery starts as pending' USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.notification_id, NEW.channel, NEW.created_at)
       IS DISTINCT FROM (OLD.notification_id, OLD.channel, OLD.created_at) THEN
        RAISE EXCEPTION 'a delivery is never re-pointed' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status IN ('sent', 'unknown', 'suppressed')
       AND NEW.status IS DISTINCT FROM OLD.status THEN
        RAISE EXCEPTION 'a delivery that reached % is final', OLD.status
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- A rehearsal (dry-run) is the only "final" state that can be re-armed: when the owner goes live, an
    -- alert still fresh enough to matter is queued again. Nothing else ever comes back.
    IF OLD.status = 'would_send' AND NEW.status NOT IN ('would_send', 'pending') THEN
        RAISE EXCEPTION 'a rehearsed delivery can only be queued again' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'failed' AND NEW.status NOT IN ('failed', 'pending') THEN
        RAISE EXCEPTION 'a failed delivery can only be tried again' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'pending' AND NEW.status NOT IN ('pending', 'sending', 'would_send', 'suppressed', 'failed') THEN
        RAISE EXCEPTION 'a pending delivery cannot jump to %', NEW.status
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- 'pending' again is for an attempt that is KNOWN not to have been made or not to have been accepted
    -- (refused before the message was handed over, or held back at the last moment).
    IF OLD.status = 'sending' AND NEW.status NOT IN ('sending', 'sent', 'failed', 'unknown', 'pending') THEN
        RAISE EXCEPTION 'a delivery being sent cannot go to %', NEW.status
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- an attempt is recorded before it is made: 'sending' always counts one more attempt
    IF NEW.status = 'sending' AND OLD.status <> 'sending' AND NEW.attempts <> OLD.attempts + 1 THEN
        RAISE EXCEPTION 'an attempt is counted when it starts' USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- The owner's controls are enforced here too, not only in the worker: nothing starts sending while the
    -- kill switch is on or dry-run is on.
    IF NEW.status = 'sending' AND OLD.status <> 'sending' THEN
        IF tenant_halted(NEW.tenant_id) OR tenant_dry_run(NEW.tenant_id) THEN
            RAISE EXCEPTION 'nothing is sent while the kill switch or dry-run is on'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END $$;


-- The stage and approval triggers write the audit trail on the tenant's own chain.
CREATE OR REPLACE FUNCTION trigger_log_stage_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    IF OLD.current_stage IS DISTINCT FROM NEW.current_stage THEN
        INSERT INTO agent_logs (tenant_id, agent_name, rfp_id, action, status, input_summary, output_summary)
        VALUES (NEW.tenant_id, 'system:stage_trigger', NEW.rfp_id, 'stage_change', 'completed',
                format('Stage changed from %s to %s', OLD.current_stage, NEW.current_stage),
                format('{"previous_stage": "%s", "new_stage": "%s", "rfp_id": "%s"}',
                       OLD.current_stage, NEW.current_stage, NEW.rfp_id));
        INSERT INTO audit_log (tenant_id, event_type, actor, rfp_id, subject, detail)
        VALUES (NEW.tenant_id, 'stage_change', 'system:db', NEW.rfp_id, 'bid_state',
                jsonb_build_object('from', OLD.current_stage, 'to', NEW.current_stage));
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION trigger_log_approval_decision()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    IF OLD.status = 'pending' AND NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO agent_logs (tenant_id, agent_name, rfp_id, action, status, input_summary, output_summary)
        VALUES (NEW.tenant_id, COALESCE(NEW.decided_by, 'system:approval_trigger'), NEW.rfp_id,
                'approval_decision', 'completed',
                format('Approval %s: %s (checkpoint: %s)', NEW.status, NEW.rfp_id, NEW.checkpoint_type),
                format('{"approval_id": "%s", "decision": "%s", "checkpoint_type": "%s", "decided_by": "%s"}',
                       NEW.id, NEW.status, NEW.checkpoint_type, COALESCE(NEW.decided_by, 'unknown')));
        INSERT INTO audit_log (tenant_id, event_type, actor, rfp_id, subject, detail)
        VALUES (NEW.tenant_id, 'approval', coalesce(NEW.decided_by, 'unknown'), NEW.rfp_id, NEW.id::text,
                jsonb_build_object('decision', NEW.status, 'gate', NEW.checkpoint_type,
                                   'stage_from', NEW.stage_from, 'stage_to', NEW.stage_to,
                                   'artifact_hash', NEW.artifact_hash,
                                   'decided_artifact_hash', NEW.decided_artifact_hash,
                                   'notes', NEW.reviewer_notes));
    END IF;
    RETURN NEW;
END;
$$;


-- tenders the status files could not explain are recorded once, so each tenant can react for its own bids
ALTER TABLE tender_events DROP CONSTRAINT IF EXISTS tender_events_kind_check;
ALTER TABLE tender_events ADD CONSTRAINT tender_events_kind_check CHECK (kind IN (
    'new', 'amended', 'closing_date_changed', 'cancelled', 'closed', 'reopened',
    'missing', 'reappeared', 'stale_ignored', 'scope_changed', 'unexplained'));


-- ---------------------------------------------------------------------------
-- 11. same-tender overlap: recorded at platform level, invisible to the tenants involved
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION solicitation_keys(p_rfp uuid) RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT coalesce(array_agg(DISTINCT k), ARRAY[]::text[]) FROM (
        SELECT lower(regexp_replace(v, '\s+', '', 'g')) AS k
          FROM rfps r, LATERAL (VALUES (r.solicitation_number), (r.reference_number)) AS x(v)
         WHERE r.id = p_rfp AND v IS NOT NULL AND btrim(v) <> ''
    ) s
$$;
REVOKE ALL ON FUNCTION solicitation_keys(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION bid_registry_sync() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    ks text[];
    others int;
BEGIN
    IF TG_OP = 'DELETE' THEN
        DELETE FROM tender_bid_registry WHERE tenant_id = OLD.tenant_id AND rfp_id = OLD.rfp_id;
        RETURN OLD;
    END IF;
    ks := solicitation_keys(NEW.rfp_id);
    INSERT INTO tender_bid_registry (tenant_id, rfp_id, keys) VALUES (NEW.tenant_id, NEW.rfp_id, ks)
    ON CONFLICT (tenant_id, rfp_id) DO UPDATE SET keys = EXCLUDED.keys;
    IF cardinality(ks) > 0 THEN
        SELECT count(DISTINCT tenant_id) INTO others FROM tender_bid_registry
         WHERE keys && ks AND tenant_id <> NEW.tenant_id;
        IF others > 0 THEN
            INSERT INTO platform_audit_log (event_type, actor, tenant_id, subject, detail)
            VALUES ('overlap', 'system:registry', NEW.tenant_id, ks[1],
                    jsonb_build_object('rfp_id', NEW.rfp_id, 'other_tenants', others,
                                       'policy', 'unattended release is excluded; a person at each tenant releases'));
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_bid_state_registry ON bid_state;
CREATE TRIGGER trg_bid_state_registry AFTER INSERT OR DELETE ON bid_state
    FOR EACH ROW EXECUTE FUNCTION bid_registry_sync();

-- Is another tenant bidding on the same solicitation? Yes or no, nothing else.
CREATE OR REPLACE FUNCTION bid_overlap(p_rfp uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT app_tenant() IS NOT NULL AND EXISTS (
        SELECT 1 FROM tender_bid_registry g
         WHERE g.tenant_id <> app_tenant()
           AND g.keys && (SELECT r.keys FROM tender_bid_registry r
                           WHERE r.tenant_id = app_tenant() AND r.rfp_id = p_rfp))
$$;

-- Platform view of the overlaps (identities are the platform's to see).
CREATE OR REPLACE FUNCTION platform_overlaps()
RETURNS TABLE (solicitation_key text, tenant_ids uuid[], bids int)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY
    SELECT k.key, array_agg(DISTINCT r.tenant_id), count(*)::int
      FROM tender_bid_registry r, LATERAL unnest(r.keys) AS k(key)
     GROUP BY k.key HAVING count(DISTINCT r.tenant_id) > 1
     ORDER BY k.key;
END;
$$;
-- (backfill: bids that already exist register themselves)
INSERT INTO tender_bid_registry (tenant_id, rfp_id, keys)
SELECT b.tenant_id, b.rfp_id, solicitation_keys(b.rfp_id) FROM bid_state b
ON CONFLICT DO NOTHING;


-- ---------------------------------------------------------------------------
-- 12. the narrow cross-tenant functions (the only code that steps over a tenant boundary)
-- ---------------------------------------------------------------------------
-- Sign-in happens before any tenant is known, so these two look up exactly one person / one session by
-- the secret presented, and return only what the sign-in needs.
CREATE OR REPLACE FUNCTION auth_find_user(p_email text)
RETURNS TABLE (id uuid, tenant_id uuid, email text, password_hash text, role text, is_active boolean,
               failed_attempts int, locked_until timestamptz, tenant_status text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT u.id, u.tenant_id, u.email, u.password_hash, u.role, u.is_active, u.failed_attempts,
           u.locked_until, t.status
      FROM users u JOIN tenants t ON t.id = u.tenant_id
     WHERE lower(u.email) = lower(p_email)
$$;

CREATE OR REPLACE FUNCTION auth_find_session(p_token_hash text)
RETURNS TABLE (session_id uuid, user_id uuid, tenant_id uuid, email text, role text,
               tenant_status text, csrf_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT s.id, u.id, u.tenant_id, u.email, u.role, t.status, s.csrf_hash
      FROM sessions s JOIN users u ON u.id = s.user_id JOIN tenants t ON t.id = u.tenant_id
     WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL AND s.expires_at > now()
       AND u.is_active
$$;

-- The health check asks which migrations are applied; the application role cannot read the bookkeeping
-- table itself.
CREATE OR REPLACE FUNCTION applied_migrations() RETURNS SETOF text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT version FROM schema_migrations ORDER BY version
$$;

-- Which tenants have work a worker could take right now? (Platform work: the dispatcher.)
CREATE OR REPLACE FUNCTION tenants_with_runnable_jobs() RETURNS SETOF uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY
    SELECT DISTINCT j.tenant_id FROM jobs j JOIN tenants t ON t.id = j.tenant_id
     WHERE t.status = 'active' AND j.status = 'queued' AND j.run_after <= now();
END;
$$;

-- Which business owns the (verified) WhatsApp number a message came from? (The webhook is signed by Meta for
-- the platform; the business is the one whose number the platform verified.)
CREATE OR REPLACE FUNCTION tenant_for_whatsapp(p_number text) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT w.tenant_id FROM whatsapp_numbers w JOIN tenants t ON t.id = w.tenant_id
      JOIN tenant_channels c ON c.tenant_id = w.tenant_id AND c.kind = 'whatsapp' AND c.enabled
     WHERE w.number = p_number AND w.verified_at IS NOT NULL AND t.status = 'active'
$$;

-- A business asks for a number. It answers 'requested', 'already_yours' or 'unavailable' and never says who.
CREATE OR REPLACE FUNCTION request_whatsapp_number(p_number text, p_actor text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    mine  uuid := app_tenant();
    owner uuid;
    ver   timestamptz;
BEGIN
    IF mine IS NULL THEN
        RAISE EXCEPTION 'a business is required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    INSERT INTO whatsapp_numbers (number, tenant_id, requested_by) VALUES (p_number, mine, p_actor)
    ON CONFLICT (number) DO NOTHING;
    SELECT tenant_id, verified_at INTO owner, ver FROM whatsapp_numbers WHERE number = p_number;
    IF owner IS DISTINCT FROM mine THEN
        RETURN 'unavailable';
    END IF;
    RETURN CASE WHEN ver IS NULL THEN 'requested' ELSE 'already_yours' END;
END;
$$;

-- A business's own numbers and whether the platform has verified them.
CREATE OR REPLACE FUNCTION my_whatsapp_numbers()
RETURNS TABLE (number text, verified boolean, requested_at timestamptz, verified_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT w.number, w.verified_at IS NOT NULL, w.requested_at, w.verified_at
      FROM whatsapp_numbers w WHERE w.tenant_id = app_tenant() ORDER BY w.requested_at, w.number
$$;

-- A business gives a number up.
CREATE OR REPLACE FUNCTION release_my_whatsapp_number(p_number text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    DELETE FROM whatsapp_numbers WHERE number = p_number AND tenant_id = app_tenant();
    RETURN FOUND;
END;
$$;

-- Platform-wide spend check: says whether the platform's daily ceiling is reached, with no numbers about
-- anyone else's usage.
CREATE OR REPLACE FUNCTION platform_budget_refusal(p_since timestamptz) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    pc      platform_controls%ROWTYPE;
    toks    bigint;
    usd     numeric;
    unpriced boolean;
BEGIN
    SELECT * INTO pc FROM platform_controls WHERE singleton;
    IF NOT FOUND OR pc.kill_switch THEN
        RETURN 'the platform kill switch is engaged';
    END IF;
    SELECT coalesce(sum(input_tokens + output_tokens), 0), coalesce(sum(cost_usd), 0), coalesce(bool_or(cost_usd IS NULL), false)
      INTO toks, usd, unpriced FROM llm_usage WHERE occurred_at >= p_since;
    IF toks >= pc.daily_token_ceiling THEN
        RETURN 'the platform''s daily token ceiling is reached';
    END IF;
    IF pc.daily_spend_ceiling_usd > 0 THEN
        IF unpriced THEN
            RETURN 'a platform spend ceiling is set but some usage has no price';
        END IF;
        IF usd >= pc.daily_spend_ceiling_usd THEN
            RETURN 'the platform''s daily spend ceiling is reached';
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

-- Per-tenant usage for the platform's usage and health view (counts only, no content).
CREATE OR REPLACE FUNCTION platform_usage_by_tenant(p_since timestamptz)
RETURNS TABLE (tenant_id uuid, calls bigint, input_tokens bigint, output_tokens bigint, cost_usd numeric, unpriced boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY
    SELECT u.tenant_id, count(*), coalesce(sum(u.input_tokens), 0)::bigint,
           coalesce(sum(u.output_tokens), 0)::bigint, coalesce(sum(u.cost_usd), 0),
           coalesce(bool_or(u.cost_usd IS NULL), false)
      FROM llm_usage u WHERE u.occurred_at >= p_since GROUP BY u.tenant_id;
END;
$$;

-- Counts per tenant for the platform's health view (no content).
CREATE OR REPLACE FUNCTION platform_health_by_tenant()
RETURNS TABLE (tenant_id uuid, bids bigint, queued_jobs bigint, running_jobs bigint, failed_jobs bigint,
               open_escalations bigint, users bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY
    SELECT t.id,
           (SELECT count(*) FROM bid_state b WHERE b.tenant_id = t.id),
           (SELECT count(*) FROM jobs j WHERE j.tenant_id = t.id AND j.status = 'queued'),
           (SELECT count(*) FROM jobs j WHERE j.tenant_id = t.id AND j.status = 'running'),
           (SELECT count(*) FROM jobs j WHERE j.tenant_id = t.id AND j.status = 'failed'),
           (SELECT count(*) FROM escalations e WHERE e.tenant_id = t.id AND e.resolved_at IS NULL),
           (SELECT count(*) FROM users u WHERE u.tenant_id = t.id)
      FROM tenants t;
END;
$$;

-- Is a tenant's audit chain intact? (Says so or names the first broken link; no content.)
CREATE OR REPLACE FUNCTION platform_verify_tenant_audit(p_tenant uuid)
RETURNS TABLE (bad_seq bigint, reason text)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY SELECT * FROM audit_log_verify_chain(p_tenant);
END;
$$;

-- The old similarity helpers ran with the owner's rights, which would read every tenant's templates.
-- They now run with the caller's, so row-level security applies to them.
ALTER FUNCTION match_rfps(vector, integer) SECURITY INVOKER;
ALTER FUNCTION match_awards(vector, integer) SECURITY INVOKER;
ALTER FUNCTION match_templates(vector, integer, text) SECURITY INVOKER;
ALTER FUNCTION search_similar(vector, integer, text) SECURITY INVOKER;


-- ---------------------------------------------------------------------------
-- 13. row-level security
--     (policies left over from the Supabase prototype are removed first: they named a role that nothing
--      uses, and a permissive policy can only ever widen access)
-- ---------------------------------------------------------------------------
DO $pol$
DECLARE
    p record;
BEGIN
    FOR p IN SELECT schemaname, tablename, policyname FROM pg_policies WHERE schemaname = 'public' LOOP
        EXECUTE format('DROP POLICY %I ON %I.%I', p.policyname, p.schemaname, p.tablename);
    END LOOP;
END
$pol$;

ALTER TABLE agent_logs ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON agent_logs USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE approval_queue ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON approval_queue USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON audit_log USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE bid_attachments ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON bid_attachments USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE bid_decisions ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON bid_decisions USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE bid_feedback ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON bid_feedback USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE bid_intel ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON bid_intel USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE bid_outcomes ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON bid_outcomes USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE bid_state ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON bid_state USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE bid_steps ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON bid_steps USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE company_profile ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON company_profile USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE compliance_checklists ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON compliance_checklists USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE escalations ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON escalations USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON jobs USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE kb_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON kb_events USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE kb_facts ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON kb_facts USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE llm_usage ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON llm_usage USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE notification_deliveries ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON notification_deliveries USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON notifications USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE price_proposals ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON price_proposals USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE pricing_models ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON pricing_models USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE proposal_sections ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON proposal_sections USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE rate_card ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON rate_card USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE rfp_chunks ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON rfp_chunks USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON sessions USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE submission_packages ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON submission_packages USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE submissions ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON submissions USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE system_controls ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON system_controls USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE templates ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON templates USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE user_preferences ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON user_preferences USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON users USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE whatsapp_seen ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON whatsapp_seen USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE tenant_settings ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenant_settings USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE tenant_channels ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenant_channels USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE tenant_matches ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenant_matches USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());
ALTER TABLE support_grants ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON support_grants USING (tenant_id = app_tenant()) WITH CHECK (tenant_id = app_tenant());

ALTER TABLE rfps ENABLE ROW LEVEL SECURITY;
CREATE POLICY mixed_read ON rfps FOR SELECT USING (tenant_id IS NULL OR tenant_id = app_tenant());
CREATE POLICY mixed_insert ON rfps FOR INSERT WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_update ON rfps FOR UPDATE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform())) WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_delete ON rfps FOR DELETE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
ALTER TABLE requirements ENABLE ROW LEVEL SECURITY;
CREATE POLICY mixed_read ON requirements FOR SELECT USING (tenant_id IS NULL OR tenant_id = app_tenant());
CREATE POLICY mixed_insert ON requirements FOR INSERT WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_update ON requirements FOR UPDATE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform())) WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_delete ON requirements FOR DELETE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
ALTER TABLE requirement_extractions ENABLE ROW LEVEL SECURITY;
CREATE POLICY mixed_read ON requirement_extractions FOR SELECT USING (tenant_id IS NULL OR tenant_id = app_tenant());
CREATE POLICY mixed_insert ON requirement_extractions FOR INSERT WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_update ON requirement_extractions FOR UPDATE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform())) WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_delete ON requirement_extractions FOR DELETE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
ALTER TABLE tender_documents ENABLE ROW LEVEL SECURITY;
CREATE POLICY mixed_read ON tender_documents FOR SELECT USING (tenant_id IS NULL OR tenant_id = app_tenant());
CREATE POLICY mixed_insert ON tender_documents FOR INSERT WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_update ON tender_documents FOR UPDATE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform())) WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_delete ON tender_documents FOR DELETE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
ALTER TABLE classifications ENABLE ROW LEVEL SECURITY;
CREATE POLICY mixed_read ON classifications FOR SELECT USING (tenant_id IS NULL OR tenant_id = app_tenant());
CREATE POLICY mixed_insert ON classifications FOR INSERT WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_update ON classifications FOR UPDATE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform())) WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_delete ON classifications FOR DELETE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
ALTER TABLE tender_preparations ENABLE ROW LEVEL SECURITY;
CREATE POLICY mixed_read ON tender_preparations FOR SELECT USING (tenant_id IS NULL OR tenant_id = app_tenant());
CREATE POLICY mixed_insert ON tender_preparations FOR INSERT WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_update ON tender_preparations FOR UPDATE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform())) WITH CHECK (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));
CREATE POLICY mixed_delete ON tender_preparations FOR DELETE USING (tenant_id = app_tenant() OR (tenant_id IS NULL AND app_is_platform()));

ALTER TABLE award_line_items ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON award_line_items FOR SELECT USING (true);
CREATE POLICY shared_insert ON award_line_items FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON award_line_items FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON award_line_items FOR DELETE USING (app_is_platform());
ALTER TABLE awards ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON awards FOR SELECT USING (true);
CREATE POLICY shared_insert ON awards FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON awards FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON awards FOR DELETE USING (app_is_platform());
ALTER TABLE buyer_profiles ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON buyer_profiles FOR SELECT USING (true);
CREATE POLICY shared_insert ON buyer_profiles FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON buyer_profiles FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON buyer_profiles FOR DELETE USING (app_is_platform());
ALTER TABLE department_reference ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON department_reference FOR SELECT USING (true);
CREATE POLICY shared_insert ON department_reference FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON department_reference FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON department_reference FOR DELETE USING (app_is_platform());
ALTER TABLE feed_rejects ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON feed_rejects FOR SELECT USING (true);
CREATE POLICY shared_insert ON feed_rejects FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON feed_rejects FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON feed_rejects FOR DELETE USING (app_is_platform());
ALTER TABLE feed_runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON feed_runs FOR SELECT USING (true);
CREATE POLICY shared_insert ON feed_runs FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON feed_runs FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON feed_runs FOR DELETE USING (app_is_platform());
ALTER TABLE naics_reference ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON naics_reference FOR SELECT USING (true);
CREATE POLICY shared_insert ON naics_reference FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON naics_reference FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON naics_reference FOR DELETE USING (app_is_platform());
ALTER TABLE tender_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON tender_events FOR SELECT USING (true);
CREATE POLICY shared_insert ON tender_events FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON tender_events FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON tender_events FOR DELETE USING (app_is_platform());
ALTER TABLE tender_versions ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON tender_versions FOR SELECT USING (true);
CREATE POLICY shared_insert ON tender_versions FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON tender_versions FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON tender_versions FOR DELETE USING (app_is_platform());
ALTER TABLE vendor_intelligence ENABLE ROW LEVEL SECURITY;
CREATE POLICY shared_read ON vendor_intelligence FOR SELECT USING (true);
CREATE POLICY shared_insert ON vendor_intelligence FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY shared_update ON vendor_intelligence FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());
CREATE POLICY shared_delete ON vendor_intelligence FOR DELETE USING (app_is_platform());

-- tenants: each tenant sees its own row; the platform sees and changes them all
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenants_read ON tenants FOR SELECT USING (id = app_tenant() OR app_is_platform());
CREATE POLICY tenants_insert ON tenants FOR INSERT WITH CHECK (app_is_platform());
CREATE POLICY tenants_update ON tenants FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());

-- platform-only tables: no tenant can see them
ALTER TABLE platform_users ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_only ON platform_users USING (app_is_platform()) WITH CHECK (app_is_platform());
ALTER TABLE platform_sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_only ON platform_sessions USING (app_is_platform()) WITH CHECK (app_is_platform());
ALTER TABLE platform_audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_only ON platform_audit_log USING (app_is_platform()) WITH CHECK (app_is_platform());
ALTER TABLE tender_bid_registry ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_only ON tender_bid_registry USING (app_is_platform()) WITH CHECK (app_is_platform());
ALTER TABLE whatsapp_numbers ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_only ON whatsapp_numbers USING (app_is_platform()) WITH CHECK (app_is_platform());

-- platform controls: everyone's code reads them (they override every tenant); only the platform changes them
ALTER TABLE platform_controls ENABLE ROW LEVEL SECURITY;
CREATE POLICY platform_controls_read ON platform_controls FOR SELECT USING (true);
CREATE POLICY platform_controls_write ON platform_controls FOR UPDATE USING (app_is_platform()) WITH CHECK (app_is_platform());

-- support grants: the tenant manages its own; platform staff can read them (to know whether they may look)
CREATE POLICY platform_read ON support_grants FOR SELECT USING (app_is_platform());

-- the reference views run with the caller's rights
ALTER VIEW current_bid_decisions SET (security_invoker = true);
ALTER VIEW current_classifications SET (security_invoker = true);
ALTER VIEW current_price_proposals SET (security_invoker = true);
ALTER VIEW current_submission_packages SET (security_invoker = true);
ALTER VIEW kb_usable_facts SET (security_invoker = true);
ALTER VIEW rate_card_usable SET (security_invoker = true);


-- ---------------------------------------------------------------------------
-- 14. privileges: the application role gets exactly what it needs and no table it does not name
-- ---------------------------------------------------------------------------
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM govbid_app;

GRANT SELECT, INSERT, UPDATE, DELETE ON agent_logs, approval_queue, bid_attachments, bid_decisions, bid_feedback, bid_intel, bid_outcomes, bid_state, bid_steps, company_profile, compliance_checklists, escalations, jobs, kb_events, kb_facts, notification_deliveries, notifications, price_proposals, pricing_models, proposal_sections, rate_card, rfp_chunks, sessions, submission_packages, submissions, system_controls, templates, user_preferences, users, whatsapp_seen, tenant_settings, tenant_channels, tenant_matches, support_grants, rfps, requirements, requirement_extractions, tender_documents, classifications, tender_preparations, award_line_items, awards, buyer_profiles, department_reference, feed_rejects, feed_runs, naics_reference, tender_events, tender_versions, vendor_intelligence TO govbid_app;
GRANT SELECT, INSERT ON audit_log, llm_usage TO govbid_app;
GRANT SELECT, INSERT, UPDATE ON tenants TO govbid_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON platform_users, platform_sessions TO govbid_app;
GRANT SELECT, INSERT ON platform_audit_log TO govbid_app;
GRANT SELECT, UPDATE ON platform_controls TO govbid_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON tender_bid_registry, whatsapp_numbers TO govbid_app;
GRANT SELECT ON current_bid_decisions, current_classifications, current_price_proposals,
    current_submission_packages, kb_usable_facts, rate_card_usable, price_benchmarks TO govbid_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO govbid_app;
-- schema_migrations is deliberately not granted: the application never reads or writes it.

REVOKE EXECUTE ON FUNCTION tenants_with_runnable_jobs(), platform_overlaps(), platform_usage_by_tenant(timestamptz),
    platform_health_by_tenant(), platform_verify_tenant_audit(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION tenants_with_runnable_jobs(), platform_overlaps(), platform_usage_by_tenant(timestamptz),
    platform_health_by_tenant(), platform_verify_tenant_audit(uuid) TO govbid_app;

