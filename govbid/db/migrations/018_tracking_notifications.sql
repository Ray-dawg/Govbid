-- =============================================================================
-- Migration 018: deadlines, notifications and post-submission tracking (Phase 8, W18)
--
--   * notifications            an inbox: everything the system wants a person to know. Content never
--                              changes after it is written; only "read" is set, once.
--   * notification_deliveries  one row per (notification, outside channel). A row records an attempt
--                              BEFORE it is made; a send whose outcome is unknown is never retried.
--   * bid_outcomes             what happened to a bid AFTER it was submitted: append-only. The system
--                              never records a win or a loss itself; only a person does.
--   * bid_intel                advisory intelligence from the AwardIntelAgent. Nothing reads it back
--                              into drafting, pricing or a bid / no-bid decision.
--
-- Forward-only, like every migration (see OPEN_QUESTIONS.md).
-- =============================================================================

ALTER TABLE jobs DROP CONSTRAINT IF EXISTS jobs_kind_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('advance', 'submit', 'intel'));

-- ---------------------------------------------------------------------------------------------
-- 1. notifications
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notifications (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    -- One notification per event: the sweep may see the same event any number of times.
    dedupe_key  text NOT NULL UNIQUE CHECK (length(btrim(dedupe_key)) > 0),
    kind        text NOT NULL CHECK (kind IN (
                    'deadline', 'escalation', 'approval', 'tender_change', 'submission',
                    'acknowledgement', 'outcome', 'award_notice', 'followup', 'intel', 'test')),
    severity    text NOT NULL CHECK (severity IN ('info', 'attention', 'urgent')),
    rfp_id      uuid REFERENCES rfps (id) ON DELETE CASCADE,
    title       text NOT NULL CHECK (length(btrim(title)) > 0),
    body        text NOT NULL,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    read_at     timestamptz,
    read_by     text,
    CONSTRAINT notifications_read_has_a_reader CHECK ((read_at IS NULL) = (read_by IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications (created_at DESC) WHERE read_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_notifications_rfp ON notifications (rfp_id, created_at DESC);
ALTER TABLE notifications ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION notifications_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.id, NEW.dedupe_key, NEW.kind, NEW.severity, NEW.rfp_id, NEW.title, NEW.body, NEW.detail,
        NEW.created_at)
       IS DISTINCT FROM
       (OLD.id, OLD.dedupe_key, OLD.kind, OLD.severity, OLD.rfp_id, OLD.title, OLD.body, OLD.detail,
        OLD.created_at) THEN
        RAISE EXCEPTION 'a notification is never rewritten; only read_at may be set'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.read_at IS NOT NULL
       AND (NEW.read_at IS DISTINCT FROM OLD.read_at OR NEW.read_by IS DISTINCT FROM OLD.read_by) THEN
        RAISE EXCEPTION 'a notification is read once' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_notifications_guard ON notifications;
CREATE TRIGGER trg_notifications_guard
    BEFORE UPDATE ON notifications
    FOR EACH ROW EXECUTE FUNCTION notifications_guard();

-- ---------------------------------------------------------------------------------------------
-- 2. notification_deliveries
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notification_deliveries (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    notification_id  uuid NOT NULL REFERENCES notifications (id) ON DELETE CASCADE,
    channel          text NOT NULL CHECK (channel IN ('email', 'whatsapp')),
    -- pending      waiting for its turn (or for dry-run / the kill switch to be lifted)
    -- sending      an attempt was recorded and the message is being handed over
    -- sent         the channel accepted it (a mail server or Meta; not proof anyone read it)
    -- would_send   dry-run: the message that WOULD have gone, kept as evidence; nothing was sent
    -- failed       definitely not sent (refused before accepting); may be tried again, then gives up
    -- unknown      the connection failed mid-send: it may have arrived, so it is never retried
    -- suppressed   not sent on purpose (daily cap, no recipient, recipient not allowed)
    status           text NOT NULL DEFAULT 'pending' CHECK (status IN (
                         'pending', 'sending', 'sent', 'would_send', 'failed', 'unknown', 'suppressed')),
    attempts         integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    not_before       timestamptz NOT NULL DEFAULT now(),
    destination      text,            -- masked: enough to recognise, not enough to misuse
    error            text,
    receipt          jsonb,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    CONSTRAINT notification_deliveries_one_per_channel UNIQUE (notification_id, channel),
    CONSTRAINT notification_deliveries_sent_has_a_receipt
        CHECK (status <> 'sent' OR (receipt IS NOT NULL AND finished_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_notification_deliveries_due
    ON notification_deliveries (not_before) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_notification_deliveries_recent
    ON notification_deliveries (channel, finished_at) WHERE status IN ('sent', 'sending', 'unknown');
ALTER TABLE notification_deliveries ENABLE ROW LEVEL SECURITY;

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
        IF EXISTS (SELECT 1 FROM system_controls WHERE singleton AND (kill_switch OR dry_run))
           OR NOT EXISTS (SELECT 1 FROM system_controls WHERE singleton) THEN
            RAISE EXCEPTION 'nothing is sent while the kill switch or dry-run is on'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    NEW.updated_at := now();
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_notification_deliveries_guard ON notification_deliveries;
CREATE TRIGGER trg_notification_deliveries_guard
    BEFORE INSERT OR UPDATE OR DELETE ON notification_deliveries
    FOR EACH ROW EXECUTE FUNCTION notification_deliveries_guard();

-- ---------------------------------------------------------------------------------------------
-- 3. bid_outcomes
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bid_outcomes (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id       uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    kind         text NOT NULL CHECK (kind IN (
                     'acknowledged', 'clarification_requested', 'shortlisted', 'won', 'lost',
                     'buyer_cancelled', 'withdrawn', 'award_notice_found', 'note')),
    -- operator    a person said so
    -- feed        the CanadaBuys feed said the tender was cancelled
    -- award_notice a published award notice names this solicitation (a lead, not a verdict)
    source       text NOT NULL CHECK (source IN ('operator', 'feed', 'award_notice')),
    recorded_by  text NOT NULL CHECK (length(btrim(recorded_by)) > 0),
    reference    text,
    note         text,
    detail       jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at  timestamptz NOT NULL DEFAULT now(),
    created_at   timestamptz NOT NULL DEFAULT now(),
    -- a system-recorded fact is recorded once
    dedupe_key   text UNIQUE,
    -- Only a person decides that a bid was won or lost, or that the buyer acknowledged it.
    CONSTRAINT bid_outcomes_a_person_decides CHECK (
        kind NOT IN ('won', 'lost', 'acknowledged', 'clarification_requested', 'shortlisted',
                     'withdrawn', 'note') OR source = 'operator'),
    CONSTRAINT bid_outcomes_award_notice_is_a_lead CHECK (
        (kind = 'award_notice_found') = (source = 'award_notice')),
    CONSTRAINT bid_outcomes_feed_only_reports_cancellation CHECK (
        source <> 'feed' OR kind = 'buyer_cancelled'),
    CONSTRAINT bid_outcomes_system_facts_are_deduplicated CHECK (
        source = 'operator' OR dedupe_key IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_bid_outcomes_rfp ON bid_outcomes (rfp_id, occurred_at, created_at);
ALTER TABLE bid_outcomes ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION bid_outcomes_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    st text;
BEGIN
    SELECT current_stage INTO st FROM bid_state WHERE rfp_id = NEW.rfp_id;
    IF st IS DISTINCT FROM 'submitted' THEN
        RAISE EXCEPTION 'an outcome can only be recorded for a bid that was submitted (this one is at %)',
            COALESCE(st, 'no stage') USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.occurred_at > now() + interval '5 minutes' THEN
        RAISE EXCEPTION 'an outcome cannot be dated in the future' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_bid_outcomes_guard ON bid_outcomes;
CREATE TRIGGER trg_bid_outcomes_guard
    BEFORE INSERT ON bid_outcomes
    FOR EACH ROW EXECUTE FUNCTION bid_outcomes_guard();

DROP TRIGGER IF EXISTS trg_bid_outcomes_immutable ON bid_outcomes;
CREATE TRIGGER trg_bid_outcomes_immutable
    BEFORE UPDATE OR DELETE ON bid_outcomes
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------------------------------
-- 4. bid_intel (advisory)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bid_intel (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id        uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    package       jsonb NOT NULL,
    model         text NOT NULL,
    tokens_used   integer NOT NULL DEFAULT 0 CHECK (tokens_used >= 0),
    requested_by  text NOT NULL CHECK (length(btrim(requested_by)) > 0),
    created_at    timestamptz NOT NULL DEFAULT now(),
    -- A reminder in the schema itself: this is a reading aid for a person, never an input.
    advisory      boolean NOT NULL DEFAULT true CHECK (advisory)
);
CREATE INDEX IF NOT EXISTS idx_bid_intel_rfp ON bid_intel (rfp_id, created_at DESC);
ALTER TABLE bid_intel ENABLE ROW LEVEL SECURITY;

DROP TRIGGER IF EXISTS trg_bid_intel_immutable ON bid_intel;
CREATE TRIGGER trg_bid_intel_immutable
    BEFORE UPDATE ON bid_intel
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- ---------------------------------------------------------------------------------------------
-- 5. Finding the award notice for a submitted bid: solicitation numbers are written with different
--    spacing, punctuation and case in different places, so they are compared in a normalized form.
--    The index keeps that comparison from reading the whole awards table on every pass.
-- ---------------------------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_awards_solicitation_normalized
    ON awards ((regexp_replace(upper(solicitation_number), '[^A-Z0-9]', '', 'g')))
    WHERE solicitation_number IS NOT NULL;
