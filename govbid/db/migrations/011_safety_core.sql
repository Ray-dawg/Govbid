-- =============================================================================
-- Migration 011: safety core (Phase 1)
--
--   1. audit_log        append-only, hash-chained record of every tool call, decision and
--                       approval (UPDATE / DELETE / TRUNCATE are refused by trigger)
--   2. system_controls  kill switch, global dry-run, unattended value cap, budgets
--   3. llm_usage        append-only token / spend ledger (budgets are enforced from it)
--   4. users, sessions  authentication (single operator, one admin role)
--   5. approval binding approvals are bound to the exact artifact version they authorise
--   6. bid_feedback     rejection feedback attached to the bid it sends back
--   7. stage guard      the database itself refuses to skip a stage, to pass a gate without
--                       an approval, or to reach 'submitted' without an approved submission
--   8. whatsapp_seen    replay protection for the webhook
--
-- Forward-only, like every migration (see OPEN_QUESTIONS.md).
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 0. Shared guard: refuse any mutation of an append-only table
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION forbid_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION '% is append-only: % is not permitted', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

-- ---------------------------------------------------------------------------
-- 1. audit_log
--    seq is assigned by the BEFORE INSERT trigger under an advisory lock, so the hash chain
--    is strictly ordered even with concurrent writers.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    seq         bigint PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    event_type  text NOT NULL CHECK (event_type IN (
                    'tool_call', 'llm_call', 'decision', 'approval', 'stage_change',
                    'control_change', 'auth', 'webhook', 'outbound', 'system')),
    actor       text NOT NULL,
    rfp_id      uuid,          -- deliberately no FK: the audit trail must outlive the bid
    subject     text,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    prev_hash   text NOT NULL,
    row_hash    text NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_log_rfp ON audit_log (rfp_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_audit_log_type ON audit_log (event_type, seq DESC);
CREATE INDEX IF NOT EXISTS idx_audit_log_occurred ON audit_log (occurred_at DESC);
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;

COMMENT ON TABLE audit_log IS
    'Append-only, hash-chained audit trail. Verify with SELECT * FROM audit_log_verify().';

CREATE OR REPLACE FUNCTION audit_log_compute_hash(
    p_seq bigint, p_at timestamptz, p_type text, p_actor text, p_rfp uuid,
    p_subject text, p_detail jsonb, p_prev text)
RETURNS text
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT encode(sha256(convert_to(
        p_seq::text || '|' ||
        to_char(p_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') || '|' ||
        p_type || '|' || p_actor || '|' || coalesce(p_rfp::text, '') || '|' ||
        coalesce(p_subject, '') || '|' || p_detail::text || '|' || p_prev,
        'UTF8')), 'hex');
$$;

CREATE OR REPLACE FUNCTION audit_log_before_insert()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    last_seq  bigint;
    last_hash text;
BEGIN
    PERFORM pg_advisory_xact_lock(7305001);
    SELECT seq, row_hash INTO last_seq, last_hash
      FROM audit_log ORDER BY seq DESC LIMIT 1;
    NEW.seq := coalesce(last_seq, 0) + 1;
    NEW.prev_hash := coalesce(last_hash, repeat('0', 64));
    NEW.row_hash := audit_log_compute_hash(
        NEW.seq, NEW.occurred_at, NEW.event_type, NEW.actor, NEW.rfp_id,
        NEW.subject, NEW.detail, NEW.prev_hash);
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_log_chain ON audit_log;
CREATE TRIGGER trg_audit_log_chain
    BEFORE INSERT ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_before_insert();

DROP TRIGGER IF EXISTS trg_audit_log_immutable ON audit_log;
CREATE TRIGGER trg_audit_log_immutable
    BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

DROP TRIGGER IF EXISTS trg_audit_log_no_truncate ON audit_log;
CREATE TRIGGER trg_audit_log_no_truncate
    BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

-- Returns zero rows when the chain is intact, otherwise the first broken link.
CREATE OR REPLACE FUNCTION audit_log_verify()
RETURNS TABLE (bad_seq bigint, reason text)
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    r        record;
    expected text := repeat('0', 64);
    n        bigint := 0;
BEGIN
    FOR r IN SELECT * FROM audit_log ORDER BY seq LOOP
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

-- agent_logs is also an audit surface: freeze it. Its FK to rfps (ON DELETE SET NULL) would make
-- deleting a bid UPDATE audit rows, which the freeze forbids; like audit_log it must outlive the
-- bid, so the reference becomes a plain column.
ALTER TABLE agent_logs DROP CONSTRAINT IF EXISTS agent_logs_rfp_id_fkey;
DROP TRIGGER IF EXISTS trg_agent_logs_immutable ON agent_logs;
CREATE TRIGGER trg_agent_logs_immutable
    BEFORE UPDATE OR DELETE ON agent_logs
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------------
-- 2. system_controls (exactly one row; agents have no tool that can reach it)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS system_controls (
    singleton               boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    kill_switch             boolean NOT NULL DEFAULT false,
    -- Fail closed: dry-run is ON until an operator turns it off.
    dry_run                 boolean NOT NULL DEFAULT true,
    -- Bid value (CAD) at or below which an UNATTENDED action is allowed. 0 = none (owner default).
    unattended_value_cap    numeric NOT NULL DEFAULT 0 CHECK (unattended_value_cap >= 0),
    -- Submission channels permitted to act without a human releasing them. Owner default: none.
    autonomous_channels     text[] NOT NULL DEFAULT '{}',
    -- Budgets. 0 means "nothing may be spent": an operator must set a budget before agents run.
    daily_token_budget      bigint  NOT NULL DEFAULT 0 CHECK (daily_token_budget >= 0),
    per_bid_token_budget    bigint  NOT NULL DEFAULT 0 CHECK (per_bid_token_budget >= 0),
    daily_spend_budget_usd  numeric NOT NULL DEFAULT 0 CHECK (daily_spend_budget_usd >= 0),
    per_bid_spend_budget_usd numeric NOT NULL DEFAULT 0 CHECK (per_bid_spend_budget_usd >= 0),
    updated_at              timestamptz NOT NULL DEFAULT now(),
    updated_by              text
);
INSERT INTO system_controls (singleton) VALUES (true) ON CONFLICT DO NOTHING;
ALTER TABLE system_controls ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION system_controls_guard()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'system_controls cannot be deleted' USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- every change is recorded in the append-only audit log, by the database itself
    INSERT INTO audit_log (event_type, actor, subject, detail)
    VALUES ('control_change', coalesce(NEW.updated_by, 'unknown'), 'system_controls',
            jsonb_build_object('old', to_jsonb(OLD) - 'updated_at', 'new', to_jsonb(NEW) - 'updated_at'));
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_system_controls_guard ON system_controls;
CREATE TRIGGER trg_system_controls_guard
    BEFORE UPDATE ON system_controls
    FOR EACH ROW EXECUTE FUNCTION system_controls_guard();

DROP TRIGGER IF EXISTS trg_system_controls_no_delete ON system_controls;
CREATE TRIGGER trg_system_controls_no_delete
    BEFORE DELETE ON system_controls
    FOR EACH ROW EXECUTE FUNCTION system_controls_guard();

-- ---------------------------------------------------------------------------
-- 3. llm_usage: one row per model call
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS llm_usage (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    occurred_at   timestamptz NOT NULL DEFAULT now(),
    rfp_id        uuid,
    agent_name    text NOT NULL,
    model         text NOT NULL,
    input_tokens  int NOT NULL CHECK (input_tokens >= 0),
    output_tokens int NOT NULL CHECK (output_tokens >= 0),
    cost_usd      numeric            -- NULL when per-token prices are not configured
);
CREATE INDEX IF NOT EXISTS idx_llm_usage_day ON llm_usage (occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_llm_usage_rfp ON llm_usage (rfp_id);
ALTER TABLE llm_usage ENABLE ROW LEVEL SECURITY;

DROP TRIGGER IF EXISTS trg_llm_usage_immutable ON llm_usage;
CREATE TRIGGER trg_llm_usage_immutable
    BEFORE UPDATE OR DELETE ON llm_usage
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------------
-- 4. users and sessions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email           text NOT NULL,
    password_hash   text NOT NULL,
    role            text NOT NULL DEFAULT 'admin' CHECK (role IN ('admin')),
    is_active       boolean NOT NULL DEFAULT true,
    failed_attempts int NOT NULL DEFAULT 0,
    locked_until    timestamptz,
    last_login_at   timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email ON users ((lower(email)));
ALTER TABLE users ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS sessions (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash   text NOT NULL UNIQUE,   -- sha256 of the bearer token; the token is never stored
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    revoked_at   timestamptz,
    last_seen_at timestamptz,
    client_ip    text
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id);
ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 5. approvals are bound to the exact artifact version they authorise
-- ---------------------------------------------------------------------------
ALTER TABLE approval_queue
    ADD COLUMN IF NOT EXISTS artifact_hash text,
    ADD COLUMN IF NOT EXISTS decided_artifact_hash text;

COMMENT ON COLUMN approval_queue.artifact_hash IS
    'sha256 of the artifact (draft / checklist / package) at the moment approval was requested.';
COMMENT ON COLUMN approval_queue.decided_artifact_hash IS
    'The hash the human saw and approved. Must equal artifact_hash, and the live artifact must still equal it when the approval is applied.';

-- ---------------------------------------------------------------------------
-- 6. rejection feedback
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bid_feedback (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id      uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    approval_id uuid REFERENCES approval_queue (id) ON DELETE SET NULL,
    gate        text NOT NULL,
    from_stage  text NOT NULL,
    to_stage    text NOT NULL,
    feedback    text NOT NULL,
    given_by    text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    consumed_at timestamptz
);
CREATE INDEX IF NOT EXISTS idx_bid_feedback_rfp ON bid_feedback (rfp_id, created_at DESC);
ALTER TABLE bid_feedback ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 7. stage guard on bid_state
--    * a bid can only move forward ONE stage at a time (no skipping)
--    * moving forward OUT of a gated stage requires an approved, not-yet-applied approval
--      for exactly that transition (so 'ready' -> 'submitted' needs an approved 'submission')
--    * 'submitted' is terminal
--    * a bid cannot be created directly in a later stage
--    Backward moves (a rejection returning the bid) are allowed.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION stage_index(p_stage text)
RETURNS int
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT CASE p_stage
        WHEN 'discovered' THEN 1 WHEN 'qualified' THEN 2 WHEN 'decomposition' THEN 3
        WHEN 'drafting' THEN 4 WHEN 'review' THEN 5 WHEN 'ready' THEN 6 WHEN 'submitted' THEN 7
    END;
$$;

CREATE OR REPLACE FUNCTION trigger_guard_stage()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    gate text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.current_stage <> 'discovered' THEN
            RAISE EXCEPTION 'a bid must be created in stage discovered, not %', NEW.current_stage
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF NEW.current_stage IS NOT DISTINCT FROM OLD.current_stage THEN
        RETURN NEW;
    END IF;

    IF OLD.current_stage = 'submitted' THEN
        RAISE EXCEPTION 'a submitted bid cannot change stage' USING ERRCODE = 'check_violation';
    END IF;

    IF stage_index(NEW.current_stage) > stage_index(OLD.current_stage) THEN
        IF stage_index(NEW.current_stage) <> stage_index(OLD.current_stage) + 1 THEN
            RAISE EXCEPTION 'cannot skip stages: % -> %', OLD.current_stage, NEW.current_stage
                USING ERRCODE = 'check_violation';
        END IF;

        gate := CASE OLD.current_stage
            WHEN 'discovered' THEN 'qualification'
            WHEN 'drafting'   THEN 'compliance'
            WHEN 'review'     THEN 'review'
            WHEN 'ready'      THEN 'submission'
        END;

        IF gate IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM approval_queue a
             WHERE a.rfp_id = NEW.rfp_id
               AND a.checkpoint_type = gate
               AND a.status = 'approved'
               AND a.applied_at IS NULL
               AND a.decided_by IS NOT NULL
               AND a.stage_from = OLD.current_stage
               AND a.stage_to = NEW.current_stage
               AND a.artifact_hash IS NOT NULL
               AND a.decided_artifact_hash = a.artifact_hash
        ) THEN
            RAISE EXCEPTION 'moving % -> % requires an approved "%" gate bound to its artifact',
                OLD.current_stage, NEW.current_stage, gate
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_bid_state_guard_stage ON bid_state;
CREATE TRIGGER trg_bid_state_guard_stage
    BEFORE INSERT OR UPDATE ON bid_state
    FOR EACH ROW EXECUTE FUNCTION trigger_guard_stage();

-- The 007 helper advance_stage() could jump several stages with no approval. Stage movement
-- now goes only through gates; the function is removed so it cannot be called by mistake.
DROP FUNCTION IF EXISTS advance_stage(uuid, text);

-- The stage-change and approval triggers from 008 also write to the append-only audit log, so
-- the audit exists even if application code is bypassed.
CREATE OR REPLACE FUNCTION trigger_log_stage_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    IF OLD.current_stage IS DISTINCT FROM NEW.current_stage THEN
        INSERT INTO agent_logs (agent_name, rfp_id, action, status, input_summary, output_summary)
        VALUES ('system:stage_trigger', NEW.rfp_id, 'stage_change', 'completed',
                format('Stage changed from %s to %s', OLD.current_stage, NEW.current_stage),
                format('{"previous_stage": "%s", "new_stage": "%s", "rfp_id": "%s"}',
                       OLD.current_stage, NEW.current_stage, NEW.rfp_id));
        INSERT INTO audit_log (event_type, actor, rfp_id, subject, detail)
        VALUES ('stage_change', 'system:db', NEW.rfp_id, 'bid_state',
                jsonb_build_object('from', OLD.current_stage, 'to', NEW.current_stage));
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION trigger_log_approval_decision()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    IF OLD.status = 'pending' AND NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO agent_logs (agent_name, rfp_id, action, status, input_summary, output_summary)
        VALUES (COALESCE(NEW.decided_by, 'system:approval_trigger'), NEW.rfp_id,
                'approval_decision', 'completed',
                format('Approval %s: %s (checkpoint: %s)', NEW.status, NEW.rfp_id, NEW.checkpoint_type),
                format('{"approval_id": "%s", "decision": "%s", "checkpoint_type": "%s", "decided_by": "%s"}',
                       NEW.id, NEW.status, NEW.checkpoint_type, COALESCE(NEW.decided_by, 'unknown')));
        INSERT INTO audit_log (event_type, actor, rfp_id, subject, detail)
        VALUES ('approval', coalesce(NEW.decided_by, 'unknown'), NEW.rfp_id, NEW.id::text,
                jsonb_build_object('decision', NEW.status, 'gate', NEW.checkpoint_type,
                                   'stage_from', NEW.stage_from, 'stage_to', NEW.stage_to,
                                   'artifact_hash', NEW.artifact_hash,
                                   'decided_artifact_hash', NEW.decided_artifact_hash,
                                   'notes', NEW.reviewer_notes));
    END IF;
    RETURN NEW;
END;
$$;

-- A decided approval is final: its decision cannot be edited or re-opened.
CREATE OR REPLACE FUNCTION trigger_approval_immutable_decision()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.status <> 'pending' AND (
           NEW.status IS DISTINCT FROM OLD.status
        OR NEW.decided_by IS DISTINCT FROM OLD.decided_by
        OR NEW.decided_at IS DISTINCT FROM OLD.decided_at
        OR NEW.artifact_hash IS DISTINCT FROM OLD.artifact_hash
        OR NEW.decided_artifact_hash IS DISTINCT FROM OLD.decided_artifact_hash
        OR NEW.stage_from IS DISTINCT FROM OLD.stage_from
        OR NEW.stage_to IS DISTINCT FROM OLD.stage_to) THEN
        RAISE EXCEPTION 'a decided approval cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.applied_at IS NOT NULL AND NEW.applied_at IS DISTINCT FROM OLD.applied_at THEN
        RAISE EXCEPTION 'an applied approval cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_approval_queue_immutable_decision ON approval_queue;
CREATE TRIGGER trg_approval_queue_immutable_decision
    BEFORE UPDATE ON approval_queue
    FOR EACH ROW EXECUTE FUNCTION trigger_approval_immutable_decision();

-- ---------------------------------------------------------------------------
-- 8. WhatsApp replay protection
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS whatsapp_seen (
    message_id text PRIMARY KEY,
    seen_at    timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE whatsapp_seen ENABLE ROW LEVEL SECURITY;
