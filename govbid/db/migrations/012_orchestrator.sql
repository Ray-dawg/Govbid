-- 012: Orchestrator (Phase 2, W15) - durable job queue, idempotent step ledger, escalations.
--
-- * bid_state.stage_seq   identifies one VISIT to a stage. It increases on every stage change and
--                         when a rejection returns a bid to the stage it is already in, so work
--                         recorded for an earlier visit is never mistaken for work in this one.
-- * bid_state.autodrive   the operator's opt-in for unattended stage driving. Default false: no
--                         bid is driven by the system until a human turns this on for that bid.
-- * jobs                  the durable queue. One ACTIVE job per (bid, kind) is enforced by a
--                         unique index, so enqueueing is idempotent. A worker holds a lease on the
--                         job it runs; a crashed worker's lease expires and the job is retried.
-- * bid_steps             one row per completed agent step per stage visit. A restarted run reads
--                         it and does not repeat (or re-bill) a finished step.
-- * escalations           the human queue for work the system will not continue on its own. A bid
--                         with an open escalation is never driven.

ALTER TABLE bid_state
    ADD COLUMN IF NOT EXISTS stage_seq integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS autodrive boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN bid_state.stage_seq IS
    'Increases by exactly 1 on every stage change and on an in-place rejection; keys bid_steps.';
COMMENT ON COLUMN bid_state.autodrive IS
    'Operator opt-in: the orchestrator may run this bid''s stages unattended (gates still apply).';

CREATE OR REPLACE FUNCTION trigger_bump_stage_seq()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.current_stage IS DISTINCT FROM OLD.current_stage THEN
        NEW.stage_seq := OLD.stage_seq + 1;
    ELSIF NEW.stage_seq IS DISTINCT FROM OLD.stage_seq AND NEW.stage_seq <> OLD.stage_seq + 1 THEN
        RAISE EXCEPTION 'stage_seq may only increase by one (% -> %)', OLD.stage_seq, NEW.stage_seq
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_bid_state_stage_seq ON bid_state;
CREATE TRIGGER trg_bid_state_stage_seq
    BEFORE UPDATE ON bid_state
    FOR EACH ROW EXECUTE FUNCTION trigger_bump_stage_seq();

-- ---------------------------------------------------------------------------------------------
-- jobs
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jobs (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind             text NOT NULL CHECK (kind IN ('advance')),
    rfp_id           uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    status           text NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    attempts         integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts     integer NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    run_after        timestamptz NOT NULL DEFAULT now(),
    locked_by        text,
    lease_expires_at timestamptz,
    outcome          text,
    last_error       text,
    result           jsonb,
    requested_by     text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    finished_at      timestamptz,
    updated_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT jobs_running_has_lease
        CHECK ((status = 'running') = (locked_by IS NOT NULL AND lease_expires_at IS NOT NULL)),
    CONSTRAINT jobs_finished_has_time
        CHECK ((status IN ('succeeded', 'failed', 'cancelled')) = (finished_at IS NOT NULL))
);

-- At most one active job per bid and kind: enqueueing twice is one job.
CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_one_active
    ON jobs (rfp_id, kind) WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS idx_jobs_claim ON jobs (run_after) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS idx_jobs_lease ON jobs (lease_expires_at) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS idx_jobs_rfp ON jobs (rfp_id, created_at DESC);

ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------------------------
-- bid_steps: the idempotency ledger
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bid_steps (
    rfp_id      uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    stage_seq   integer NOT NULL,
    stage       text NOT NULL,
    agent_name  text NOT NULL,
    result      jsonb NOT NULL,
    tokens_used integer NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (rfp_id, stage_seq, agent_name)
);

ALTER TABLE bid_steps ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------------------------
-- escalations: work the system will not continue by itself
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS escalations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id      uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    kind        text NOT NULL,
    reason      text NOT NULL,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    raised_by   text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    resolved_by text,
    resolution  text,
    CONSTRAINT escalations_resolution_complete
        CHECK ((resolved_at IS NULL) = (resolved_by IS NULL))
);

-- One OPEN escalation per bid and kind: raising the same problem twice is one item.
CREATE UNIQUE INDEX IF NOT EXISTS uq_escalations_one_open
    ON escalations (rfp_id, kind) WHERE resolved_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_escalations_open ON escalations (created_at) WHERE resolved_at IS NULL;

ALTER TABLE escalations ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------------------------
-- audit_log: job lifecycle and escalations are audited events
-- ---------------------------------------------------------------------------------------------
ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_event_type_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_event_type_check CHECK (event_type IN (
    'tool_call', 'llm_call', 'decision', 'approval', 'stage_change',
    'control_change', 'auth', 'webhook', 'outbound', 'system', 'job', 'escalation'));
