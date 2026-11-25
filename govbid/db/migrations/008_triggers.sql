-- =============================================================================
-- Migration 008: Triggers
-- GovBid AI — Automatic updated_at timestamps, stage change audit logging,
-- and approval status change logging.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. Generic updated_at trigger function
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION trigger_set_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

COMMENT ON FUNCTION trigger_set_updated_at() IS 'Generic trigger function: sets updated_at to now() on every UPDATE.';

-- ---------------------------------------------------------------------------
-- Apply updated_at trigger to all tables with an updated_at column
-- ---------------------------------------------------------------------------

-- rfps
DROP TRIGGER IF EXISTS trg_rfps_updated_at ON rfps;
CREATE TRIGGER trg_rfps_updated_at
    BEFORE UPDATE ON rfps
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_updated_at();

-- proposal_sections
DROP TRIGGER IF EXISTS trg_proposal_sections_updated_at ON proposal_sections;
CREATE TRIGGER trg_proposal_sections_updated_at
    BEFORE UPDATE ON proposal_sections
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_updated_at();

-- bid_state
DROP TRIGGER IF EXISTS trg_bid_state_updated_at ON bid_state;
CREATE TRIGGER trg_bid_state_updated_at
    BEFORE UPDATE ON bid_state
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_updated_at();

-- templates
DROP TRIGGER IF EXISTS trg_templates_updated_at ON templates;
CREATE TRIGGER trg_templates_updated_at
    BEFORE UPDATE ON templates
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_updated_at();

-- company_profile
DROP TRIGGER IF EXISTS trg_company_profile_updated_at ON company_profile;
CREATE TRIGGER trg_company_profile_updated_at
    BEFORE UPDATE ON company_profile
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_updated_at();

-- buyer_profiles (uses last_updated, but we handle via trigger_set_updated_at
-- by aliasing — or we create a dedicated function)
CREATE OR REPLACE FUNCTION trigger_set_last_updated()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.last_updated = now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_buyer_profiles_last_updated ON buyer_profiles;
CREATE TRIGGER trg_buyer_profiles_last_updated
    BEFORE UPDATE ON buyer_profiles
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_last_updated();

-- vendor_intelligence (also uses last_updated)
DROP TRIGGER IF EXISTS trg_vendor_intelligence_last_updated ON vendor_intelligence;
CREATE TRIGGER trg_vendor_intelligence_last_updated
    BEFORE UPDATE ON vendor_intelligence
    FOR EACH ROW
    EXECUTE FUNCTION trigger_set_last_updated();

-- ---------------------------------------------------------------------------
-- 2. Stage change audit trigger on bid_state
-- Logs to agent_logs whenever current_stage changes
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION trigger_log_stage_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    -- Only log when the stage actually changes
    IF OLD.current_stage IS DISTINCT FROM NEW.current_stage THEN
        INSERT INTO agent_logs (
            agent_name,
            rfp_id,
            action,
            status,
            input_summary,
            output_summary
        ) VALUES (
            'system:stage_trigger',
            NEW.rfp_id,
            'stage_change',
            'completed',
            format('Stage changed from %s to %s', OLD.current_stage, NEW.current_stage),
            format('{"previous_stage": "%s", "new_stage": "%s", "rfp_id": "%s"}',
                   OLD.current_stage, NEW.current_stage, NEW.rfp_id)
        );
    END IF;

    RETURN NEW;
END;
$$;

COMMENT ON FUNCTION trigger_log_stage_change() IS 'Audit trigger: logs stage transitions in bid_state to agent_logs.';

DROP TRIGGER IF EXISTS trg_bid_state_stage_change ON bid_state;
CREATE TRIGGER trg_bid_state_stage_change
    AFTER UPDATE ON bid_state
    FOR EACH ROW
    EXECUTE FUNCTION trigger_log_stage_change();

-- ---------------------------------------------------------------------------
-- 3. Approval status change trigger on approval_queue
-- Logs when status changes from 'pending' to approved/rejected
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION trigger_log_approval_decision()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    -- Only log when status changes from pending
    IF OLD.status = 'pending' AND NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO agent_logs (
            agent_name,
            rfp_id,
            action,
            status,
            input_summary,
            output_summary
        ) VALUES (
            COALESCE(NEW.decided_by, 'system:approval_trigger'),
            NEW.rfp_id,
            'approval_decision',
            'completed',
            format('Approval %s: %s (checkpoint: %s)', NEW.status, NEW.rfp_id, NEW.checkpoint_type),
            format('{"approval_id": "%s", "decision": "%s", "checkpoint_type": "%s", "decided_by": "%s"}',
                   NEW.id, NEW.status, NEW.checkpoint_type, COALESCE(NEW.decided_by, 'unknown'))
        );
    END IF;

    RETURN NEW;
END;
$$;

COMMENT ON FUNCTION trigger_log_approval_decision() IS 'Audit trigger: logs approval decisions (pending -> approved/rejected) to agent_logs.';

DROP TRIGGER IF EXISTS trg_approval_queue_decision ON approval_queue;
CREATE TRIGGER trg_approval_queue_decision
    AFTER UPDATE ON approval_queue
    FOR EACH ROW
    EXECUTE FUNCTION trigger_log_approval_decision();
