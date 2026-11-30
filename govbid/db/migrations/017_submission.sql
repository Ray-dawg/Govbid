-- =============================================================================
-- Migration 017: assembly and submission (Phase 7: W13, W14)
--
--   1. submission_packages  the assembled bid, versioned and append-only. Every file is kept by the
--                           hash of its bytes; the package carries the checks it passed or failed.
--   2. bid_attachments      forms and supporting files a PERSON supplies (the system never fills in or
--                           signs a tender form), and a person's "this form does not apply" with a reason.
--   3. submissions          every attempt to send (or rehearse sending) a package. One live attempt per
--                           bid, ever, unless a person resolves it; a rehearsal never counts as a send.
--   4. guards               * a live attempt needs an approved, artifact-bound "submission" approval and
--                             neither the kill switch nor dry-run;
--                           * a bid cannot reach 'submitted' without a recorded, sent live submission;
--                           * an approval decided by a policy (not a person) is valid only while the
--                             owner's unattended-release settings allow it, checked by the database.
--
-- Forward-only, like every migration (see OPEN_QUESTIONS.md).
-- =============================================================================

ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_kind_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('advance', 'submit'));

ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_event_type_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_event_type_check CHECK (event_type IN (
    'tool_call', 'llm_call', 'decision', 'approval', 'stage_change',
    'control_change', 'auth', 'webhook', 'outbound', 'system', 'job', 'escalation',
    'ingestion', 'document', 'classification', 'knowledge', 'draft', 'pricing', 'submission'));

-- ---------------------------------------------------------------------------------------------
-- 1. packages
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS submission_packages (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    seq           bigint GENERATED ALWAYS AS IDENTITY,
    rfp_id        uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    -- digest of everything the package was built from; the same inputs never make a second version
    source_digest text NOT NULL,
    -- digest of the manifest (which lists every file with its own digest): what a person approves
    sha256        text NOT NULL,
    status        text NOT NULL CHECK (status IN ('ready', 'blocked')),
    -- {files: [{name, role, media_type, bytes, sha256, send}], checks: [...], limits: {...}, ...}
    manifest      jsonb NOT NULL,
    issues        jsonb NOT NULL DEFAULT '[]'::jsonb,
    total_bytes   bigint NOT NULL DEFAULT 0 CHECK (total_bytes >= 0),
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT submission_packages_ready_is_clean
        CHECK (status <> 'ready' OR jsonb_array_length(issues) = 0),
    CONSTRAINT submission_packages_ready_has_files
        CHECK (status <> 'ready' OR jsonb_array_length(manifest -> 'files') > 0),
    CONSTRAINT submission_packages_blocked_says_why
        CHECK (status <> 'blocked' OR jsonb_array_length(issues) > 0)
);
CREATE INDEX IF NOT EXISTS idx_submission_packages_rfp ON submission_packages (rfp_id, seq DESC);
ALTER TABLE submission_packages ENABLE ROW LEVEL SECURITY;
DROP TRIGGER IF EXISTS trg_submission_packages_immutable ON submission_packages;
CREATE TRIGGER trg_submission_packages_immutable
    BEFORE UPDATE ON submission_packages
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE OR REPLACE VIEW current_submission_packages AS
    SELECT DISTINCT ON (rfp_id) * FROM submission_packages ORDER BY rfp_id, seq DESC;

-- ---------------------------------------------------------------------------------------------
-- 2. attachments a person supplies
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bid_attachments (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id         uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    requirement_id uuid REFERENCES requirements (id) ON DELETE SET NULL,
    kind           text NOT NULL CHECK (kind IN ('form', 'supporting', 'not_applicable')),
    name           text NOT NULL CHECK (length(btrim(name)) > 0),
    filename       text,
    media_type     text,
    sha256         text,
    storage_key    text,
    bytes          bigint CHECK (bytes IS NULL OR bytes > 0),
    note           text,
    uploaded_by    text NOT NULL,
    active         boolean NOT NULL DEFAULT true,
    created_at     timestamptz NOT NULL DEFAULT now(),
    deactivated_by text,
    deactivated_at timestamptz,
    CONSTRAINT bid_attachments_a_file_has_a_body
        CHECK (kind = 'not_applicable'
               OR (filename IS NOT NULL AND media_type IS NOT NULL AND sha256 IS NOT NULL
                   AND storage_key IS NOT NULL AND bytes IS NOT NULL)),
    -- "this form does not apply" is a person's statement about one requirement, with a reason
    CONSTRAINT bid_attachments_a_waiver_says_why
        CHECK (kind <> 'not_applicable'
               OR (requirement_id IS NOT NULL AND note IS NOT NULL AND length(btrim(note)) > 0))
);
CREATE INDEX IF NOT EXISTS idx_bid_attachments_rfp ON bid_attachments (rfp_id) WHERE active;
ALTER TABLE bid_attachments ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION bid_attachments_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'bid_attachments is append-only: deactivate an attachment instead'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (NEW.rfp_id, NEW.requirement_id, NEW.kind, NEW.name, NEW.filename, NEW.media_type, NEW.sha256,
        NEW.storage_key, NEW.bytes, NEW.note, NEW.uploaded_by, NEW.created_at)
       IS DISTINCT FROM
       (OLD.rfp_id, OLD.requirement_id, OLD.kind, OLD.name, OLD.filename, OLD.media_type, OLD.sha256,
        OLD.storage_key, OLD.bytes, OLD.note, OLD.uploaded_by, OLD.created_at) THEN
        RAISE EXCEPTION 'an attachment cannot be edited, only deactivated'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.active = false AND NEW.active = true THEN
        RAISE EXCEPTION 'a deactivated attachment cannot be reactivated: upload it again'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_bid_attachments_guard ON bid_attachments;
CREATE TRIGGER trg_bid_attachments_guard
    BEFORE UPDATE OR DELETE ON bid_attachments
    FOR EACH ROW EXECUTE FUNCTION bid_attachments_guard();

-- ---------------------------------------------------------------------------------------------
-- The owner's unattended-release limits as ONE function, so the approval guard and the submission
-- guard (below) can never disagree: kill switch off, dry-run off, the channel listed, a cap above
-- zero, the bid's value known and within it, the bid opted in and eligible for the autonomous path.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION policy_release_allowed(p_rfp uuid, p_context jsonb)
RETURNS boolean LANGUAGE plpgsql STABLE AS $$
DECLARE
    c       system_controls%ROWTYPE;
    channel text;
    val     numeric;
BEGIN
    SELECT * INTO c FROM system_controls WHERE singleton;
    IF NOT FOUND OR c.kill_switch OR c.dry_run OR c.unattended_value_cap <= 0 THEN
        RETURN false;
    END IF;
    channel := p_context -> 'submission' ->> 'channel';
    val := nullif(p_context -> 'submission' ->> 'bid_value', '')::numeric;
    RETURN channel IS NOT NULL
       AND channel = ANY (c.autonomous_channels)
       AND val IS NOT NULL AND val <= c.unattended_value_cap
       AND EXISTS (SELECT 1 FROM bid_state b WHERE b.rfp_id = p_rfp AND b.autodrive)
       AND EXISTS (SELECT 1 FROM current_classifications k
                    WHERE k.rfp_id = p_rfp AND k.autonomous_eligible);
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- 3. submissions: one row per attempt (or rehearsal)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS submissions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id        uuid NOT NULL REFERENCES rfps (id) ON DELETE RESTRICT,
    package_id    uuid NOT NULL REFERENCES submission_packages (id) ON DELETE RESTRICT,
    approval_id   uuid NOT NULL REFERENCES approval_queue (id) ON DELETE RESTRICT,
    -- 'email' sends to the one address the tender names; 'manual' hands the package to a person who
    -- submits it themselves (Ariba, Connect, any portal, post): the system never signs in anywhere.
    channel       text NOT NULL CHECK (channel IN ('email', 'manual')),
    mode          text NOT NULL CHECK (mode IN ('dry_run', 'live')),
    status        text NOT NULL CHECK (status IN
                  ('sending', 'awaiting_confirmation', 'sent', 'rehearsed', 'failed', 'unknown')),
    destination   text,
    -- who released it: a person, or the owner's unattended-release policy
    authorisation text NOT NULL CHECK (authorisation IN ('human', 'policy')),
    authorised_by text NOT NULL CHECK (length(btrim(authorised_by)) > 0),
    receipt       jsonb,
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz,
    resolved_by   text,
    CONSTRAINT submissions_one_attempt_per_approval UNIQUE (approval_id),
    CONSTRAINT submissions_a_rehearsal_is_never_a_send
        CHECK ((mode = 'dry_run') = (status = 'rehearsed') OR (mode = 'dry_run' AND status = 'failed')),
    CONSTRAINT submissions_sent_has_a_receipt
        CHECK (status <> 'sent' OR (mode = 'live' AND receipt IS NOT NULL AND finished_at IS NOT NULL)),
    CONSTRAINT submissions_only_a_person_hands_off
        CHECK (channel <> 'manual' OR authorisation = 'human'),
    CONSTRAINT submissions_policy_is_named
        CHECK ((authorisation = 'policy') = (authorised_by LIKE 'policy:%')),
    CONSTRAINT submissions_email_has_one_destination
        CHECK (channel <> 'email' OR (destination IS NOT NULL AND destination !~ '[\s,;<>]'))
);
CREATE INDEX IF NOT EXISTS idx_submissions_rfp ON submissions (rfp_id, created_at DESC);
-- A bid is sent at most once. An attempt whose outcome is not known keeps the slot until a person
-- says what happened, so nothing is ever sent twice by retrying.
CREATE UNIQUE INDEX IF NOT EXISTS uq_submissions_one_live
    ON submissions (rfp_id)
    WHERE mode = 'live' AND status IN ('sending', 'awaiting_confirmation', 'sent', 'unknown');
ALTER TABLE submissions ENABLE ROW LEVEL SECURITY;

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
            SELECT * INTO c FROM system_controls WHERE singleton;
            IF NOT FOUND OR c.kill_switch OR c.dry_run THEN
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
DROP TRIGGER IF EXISTS trg_submissions_guard ON submissions;
CREATE TRIGGER trg_submissions_guard
    BEFORE INSERT OR UPDATE OR DELETE ON submissions
    FOR EACH ROW EXECUTE FUNCTION submissions_guard();

-- ---------------------------------------------------------------------------------------------
-- 4. 'submitted' means a live submission was actually sent
--    (011's guard, plus: the approved "submission" gate alone is no longer enough)
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION trigger_guard_stage()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    gate text;
    approved_id uuid;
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

        IF gate IS NOT NULL THEN
            SELECT a.id INTO approved_id FROM approval_queue a
             WHERE a.rfp_id = NEW.rfp_id
               AND a.checkpoint_type = gate
               AND a.status = 'approved'
               AND a.applied_at IS NULL
               AND a.decided_by IS NOT NULL
               AND a.stage_from = OLD.current_stage
               AND a.stage_to = NEW.current_stage
               AND a.artifact_hash IS NOT NULL
               AND a.decided_artifact_hash = a.artifact_hash
             ORDER BY EXISTS (SELECT 1 FROM submissions s WHERE s.approval_id = a.id
                                 AND s.mode = 'live' AND s.status = 'sent') DESC, a.decided_at
             LIMIT 1;
            IF approved_id IS NULL THEN
                RAISE EXCEPTION 'moving % -> % requires an approved "%" gate bound to its artifact',
                    OLD.current_stage, NEW.current_stage, gate
                    USING ERRCODE = 'check_violation';
            END IF;
            -- an approval is permission to send; 'submitted' is the fact that it was sent
            IF gate = 'submission' AND NOT EXISTS (
                SELECT 1 FROM submissions s
                 WHERE s.rfp_id = NEW.rfp_id AND s.approval_id = approved_id
                   AND s.mode = 'live' AND s.status = 'sent'
            ) THEN
                RAISE EXCEPTION 'a bid is submitted only when a live submission was sent for it'
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

-- ---------------------------------------------------------------------------------------------
-- 5. an approval decided by a POLICY rather than a person
--    Valid only while the owner's settings allow an unattended release of exactly this bid:
--    kill switch off, dry-run off, the channel listed, the cap above zero, the bid's value known
--    and within it, the bid opted in to unattended driving and eligible for the autonomous path.
--    The application checks the same things; this is the check nothing can skip.
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION trigger_policy_release_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.checkpoint_type <> 'submission' OR NEW.status <> 'approved'
       OR NEW.decided_by IS NULL OR NEW.decided_by NOT LIKE 'policy:%' THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'approved' THEN
        RETURN NEW;
    END IF;
    IF NOT policy_release_allowed(NEW.rfp_id, NEW.context) THEN
        RAISE EXCEPTION 'a policy may release a submission only inside the owner''s unattended limits'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_policy_release_guard ON approval_queue;
CREATE TRIGGER trg_policy_release_guard
    BEFORE INSERT OR UPDATE ON approval_queue
    FOR EACH ROW EXECUTE FUNCTION trigger_policy_release_guard();
