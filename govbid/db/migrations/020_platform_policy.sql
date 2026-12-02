-- =============================================================================
-- Migration 020: platform policy, release permission, closing a business (Phase 10)
--
--   1. Platform-wide switches a business can never override:
--        * unattended_release_enabled  OFF: every bid is released by a person (Q95)
--        * whatsapp_enabled            OFF: businesses get email alerts only (Q98)
--        * retention_days              how long a closed business's data is kept before deletion (Q97)
--   2. A support grant lasts 72 hours at most, enforced by the database (Q106)
--   3. users.can_release: the one permission, besides being an owner, that lets a person release a bid (Q108)
--   4. A business can be closed: terminated now, deleted for good after the retention period, with a record
--      that is left behind (Q97). The deletion is a database function that refuses to run early.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. platform switches
-- ---------------------------------------------------------------------------
ALTER TABLE platform_controls
    ADD COLUMN IF NOT EXISTS unattended_release_enabled boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS whatsapp_enabled          boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS retention_days            integer NOT NULL DEFAULT 30
        CHECK (retention_days BETWEEN 1 AND 3650);

-- Is an unattended release of exactly this bid allowed right now? The platform's own switch comes first: with
-- it off (the default) no business setting can allow one. Then the tenant's settings, the platform kill switch,
-- and the overlap rule must all agree. (Replaces the function from migration 019.)
CREATE OR REPLACE FUNCTION policy_release_allowed(p_rfp uuid, p_context jsonb)
RETURNS boolean LANGUAGE plpgsql STABLE AS $$
DECLARE
    c       system_controls%ROWTYPE;
    channel text;
    val     numeric;
BEGIN
    IF NOT coalesce((SELECT pc.unattended_release_enabled FROM platform_controls pc WHERE pc.singleton), false) THEN
        RETURN false;
    END IF;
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

-- WhatsApp: a number routes to a business only while the PLATFORM has WhatsApp switched on.
CREATE OR REPLACE FUNCTION platform_whatsapp_enabled() RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT pc.whatsapp_enabled FROM platform_controls pc WHERE pc.singleton), false)
$$;

CREATE OR REPLACE FUNCTION tenant_for_whatsapp(p_number text) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT w.tenant_id FROM whatsapp_numbers w JOIN tenants t ON t.id = w.tenant_id
      JOIN tenant_channels c ON c.tenant_id = w.tenant_id AND c.kind = 'whatsapp' AND c.enabled
     WHERE w.number = p_number AND w.verified_at IS NOT NULL AND t.status = 'active'
       AND platform_whatsapp_enabled()
$$;

-- ---------------------------------------------------------------------------
-- 2. support grants: 72 hours, no more (older, longer ones are shortened to it)
-- ---------------------------------------------------------------------------
-- A grant already given for longer (019 allowed 7 days) is shortened to 72 hours: that can only take access away,
-- and it means the new rule can be checked against every row (a rule that is not checked against old rows would
-- still be enforced on every UPDATE of one, and so would stop such a grant from ever being revoked).
UPDATE support_grants SET expires_at = created_at + interval '72 hours'
 WHERE expires_at > created_at + interval '72 hours';
ALTER TABLE support_grants DROP CONSTRAINT IF EXISTS support_grants_short;
ALTER TABLE support_grants ADD CONSTRAINT support_grants_short
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '72 hours');

-- ---------------------------------------------------------------------------
-- 3. who may release a bid: an owner, or a named approver the owner gave the permission to
-- ---------------------------------------------------------------------------
ALTER TABLE users ADD COLUMN IF NOT EXISTS can_release boolean NOT NULL DEFAULT false;
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_release_needs_approver;
ALTER TABLE users ADD CONSTRAINT users_release_needs_approver
    CHECK (NOT can_release OR role IN ('owner', 'approver'));

-- ---------------------------------------------------------------------------
-- 4. closing a business
-- ---------------------------------------------------------------------------
ALTER TABLE tenants DROP CONSTRAINT IF EXISTS tenants_status_check;
ALTER TABLE tenants ADD CONSTRAINT tenants_status_check
    CHECK (status IN ('active', 'suspended', 'terminated', 'deleted'));
ALTER TABLE tenants
    ADD COLUMN IF NOT EXISTS terminated_at       timestamptz,
    ADD COLUMN IF NOT EXISTS terminated_by       text,
    ADD COLUMN IF NOT EXISTS terminated_reason   text,
    ADD COLUMN IF NOT EXISTS export_confirmed_by text,
    ADD COLUMN IF NOT EXISTS deletion_due_at     timestamptz,
    ADD COLUMN IF NOT EXISTS deleted_at          timestamptz,
    ADD COLUMN IF NOT EXISTS deletion_record     jsonb;
ALTER TABLE tenants DROP CONSTRAINT IF EXISTS tenants_closing_complete;
ALTER TABLE tenants ADD CONSTRAINT tenants_closing_complete CHECK (
    (status IN ('terminated', 'deleted')) = (terminated_at IS NOT NULL AND deletion_due_at IS NOT NULL)
    AND (status = 'deleted') = (deleted_at IS NOT NULL)
);
COMMENT ON TABLE tenants IS
    'One row per business. The row outlives the business: a deleted business keeps its id, slug and a '
    'record of what was deleted and when, and nothing else.';

-- The one way a business's data leaves the database for good. It runs only for a TERMINATED business whose
-- retention period has ended, only in platform scope, removes every row that carries the tenant's id (found
-- from the catalogue, so a table added later is covered without anyone remembering to list it), checks that
-- none is left, and writes what it did to the platform's own audit trail. All or nothing: any failure leaves
-- the business exactly as it was.
CREATE OR REPLACE FUNCTION purge_tenant(p_tenant uuid, p_actor text, p_files jsonb DEFAULT '{}'::jsonb)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    t         tenants%ROWTYPE;
    tbls      text[];
    remaining text[];
    r         text;
    guarded   text;
    n         bigint;
    counts    jsonb := '{}'::jsonb;
    tip       text;
    progressed boolean;
    left_over bigint;
    record_   jsonb;
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT * INTO t FROM tenants WHERE id = p_tenant FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no such business' USING ERRCODE = 'no_data_found';
    END IF;
    IF t.status <> 'terminated' THEN
        RAISE EXCEPTION 'only a terminated business can be deleted (this one is %)', t.status
            USING ERRCODE = 'check_violation';
    END IF;
    IF t.deletion_due_at > now() THEN
        RAISE EXCEPTION 'the retention period has not ended: deletion is due %', t.deletion_due_at
            USING ERRCODE = 'check_violation';
    END IF;

    SELECT row_hash INTO tip FROM audit_log WHERE tenant_id = p_tenant ORDER BY seq DESC LIMIT 1;

    -- every table that carries a tenant_id, except the business's own row and the platform's trail about it
    SELECT array_agg(c.relname::text ORDER BY c.relname) INTO tbls
      FROM pg_class c
      JOIN pg_namespace ns ON ns.oid = c.relnamespace AND ns.nspname = 'public'
      JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id' AND NOT a.attisdropped
     WHERE c.relkind = 'r' AND c.relname NOT IN ('tenants', 'platform_audit_log');

    -- the append-only guards exist to stop the application rewriting history; this function is the
    -- retention policy, so for the length of this one transaction they are set aside on the tables that have one
    FOR guarded IN
        SELECT DISTINCT c.relname::text
          FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid
         WHERE NOT g.tgisinternal AND (g.tgtype & 8) <> 0 AND c.relname::text = ANY (tbls)
         ORDER BY c.relname::text  -- always the same order, so two of these cannot wait on each other
    LOOP
        EXECUTE format('ALTER TABLE %I DISABLE TRIGGER USER', guarded);
    END LOOP;

    -- children before parents: a table goes only when no other remaining table points at it
    remaining := tbls;
    WHILE cardinality(remaining) > 0 LOOP
        progressed := false;
        FOREACH r IN ARRAY remaining LOOP
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint k JOIN pg_class ch ON ch.oid = k.conrelid
                 WHERE k.contype = 'f' AND k.confrelid = ('public.' || quote_ident(r))::regclass
                   AND k.conrelid <> k.confrelid AND ch.relname::text = ANY (remaining)
            ) THEN
                EXECUTE format('DELETE FROM %I WHERE tenant_id = $1', r) USING p_tenant;
                GET DIAGNOSTICS n = ROW_COUNT;
                IF n > 0 THEN
                    counts := counts || jsonb_build_object(r, n);
                END IF;
                remaining := array_remove(remaining, r);
                progressed := true;
            END IF;
        END LOOP;
        IF NOT progressed THEN
            RAISE EXCEPTION 'cannot order the deletion of %', remaining USING ERRCODE = 'data_exception';
        END IF;
    END LOOP;

    -- prove it: nothing of this business is left anywhere
    FOREACH r IN ARRAY tbls LOOP
        EXECUTE format('SELECT count(*) FROM %I WHERE tenant_id = $1', r) INTO left_over USING p_tenant;
        IF left_over > 0 THEN
            RAISE EXCEPTION '% row(s) of % are still there after the deletion', left_over, r
                USING ERRCODE = 'data_exception';
        END IF;
    END LOOP;

    FOR guarded IN
        SELECT DISTINCT c.relname::text
          FROM pg_trigger g JOIN pg_class c ON c.oid = g.tgrelid
         WHERE NOT g.tgisinternal AND (g.tgtype & 8) <> 0 AND c.relname::text = ANY (tbls)
         ORDER BY c.relname::text
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE TRIGGER USER', guarded);
    END LOOP;

    record_ := jsonb_build_object(
        'deleted_at', now(), 'deleted_by', p_actor, 'rows', counts, 'files', p_files,
        'audit_chain_tip', tip, 'retention_days_at_termination',
        round(extract(epoch FROM (t.deletion_due_at - t.terminated_at)) / 86400));
    UPDATE tenants SET status = 'deleted', deleted_at = now(), deletion_record = record_
     WHERE id = p_tenant;
    INSERT INTO platform_audit_log (event_type, actor, tenant_id, subject, detail)
    VALUES ('tenant', p_actor, p_tenant, 'tenant_deleted', record_);
    RETURN record_;
END;
$$;
REVOKE ALL ON FUNCTION purge_tenant(uuid, text, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION purge_tenant(uuid, text, jsonb) TO govbid_app;

-- Which closed businesses are due for deletion? (Platform work: the daily sweep.)
CREATE OR REPLACE FUNCTION tenants_due_for_deletion() RETURNS SETOF uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY SELECT id FROM tenants WHERE status = 'terminated' AND deletion_due_at <= now();
END;
$$;
REVOKE ALL ON FUNCTION tenants_due_for_deletion() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION tenants_due_for_deletion() TO govbid_app;

-- ---------------------------------------------------------------------------
-- 5. usage metering for billing: counts and sums per business, never content
-- ---------------------------------------------------------------------------
-- Model usage per business and model over [p_from, p_to). A call with no price is counted as unpriced, never as
-- free: the report says how many there were so nobody bills a number that is missing part of itself.
CREATE OR REPLACE FUNCTION platform_metering_llm(p_from timestamptz, p_to timestamptz)
RETURNS TABLE (tenant_id uuid, model text, calls bigint, input_tokens bigint, output_tokens bigint,
               cost_usd numeric, unpriced_calls bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY
    SELECT u.tenant_id, u.model, count(*), coalesce(sum(u.input_tokens), 0)::bigint,
           coalesce(sum(u.output_tokens), 0)::bigint, coalesce(sum(u.cost_usd), 0),
           count(*) FILTER (WHERE u.cost_usd IS NULL)
      FROM llm_usage u WHERE u.occurred_at >= p_from AND u.occurred_at < p_to
     GROUP BY u.tenant_id, u.model ORDER BY u.tenant_id, u.model;
END;
$$;

-- What a business did in the period: bids started, packages built, submissions (real and rehearsed), documents
-- uploaded, jobs run, and how many people it has. Counts only.
CREATE OR REPLACE FUNCTION platform_metering_activity(p_from timestamptz, p_to timestamptz)
RETURNS TABLE (tenant_id uuid, bids_started bigint, packages_built bigint, submissions_sent bigint,
               submissions_rehearsed bigint, documents_uploaded bigint, jobs_finished bigint,
               active_users bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN QUERY
    SELECT t.id,
           (SELECT count(*) FROM bid_state b WHERE b.tenant_id = t.id AND b.created_at >= p_from AND b.created_at < p_to),
           (SELECT count(*) FROM submission_packages p WHERE p.tenant_id = t.id AND p.created_at >= p_from AND p.created_at < p_to),
           (SELECT count(*) FROM submissions s WHERE s.tenant_id = t.id AND s.mode = 'live' AND s.status = 'sent'
               AND s.created_at >= p_from AND s.created_at < p_to),
           (SELECT count(*) FROM submissions s WHERE s.tenant_id = t.id AND s.status = 'rehearsed'
               AND s.created_at >= p_from AND s.created_at < p_to),
           (SELECT count(*) FROM tender_documents d WHERE d.tenant_id = t.id AND d.origin = 'upload'
               AND d.created_at >= p_from AND d.created_at < p_to),
           (SELECT count(*) FROM jobs j WHERE j.tenant_id = t.id AND j.finished_at >= p_from AND j.finished_at < p_to),
           (SELECT count(*) FROM users u WHERE u.tenant_id = t.id AND u.is_active)
      FROM tenants t WHERE t.status <> 'deleted' ORDER BY t.id;
END;
$$;
REVOKE ALL ON FUNCTION platform_metering_llm(timestamptz, timestamptz),
                       platform_metering_activity(timestamptz, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform_metering_llm(timestamptz, timestamptz),
                          platform_metering_activity(timestamptz, timestamptz) TO govbid_app;

-- How long has the oldest runnable job waited? It grows when no worker is taking jobs. (A number, no content.)
CREATE OR REPLACE FUNCTION platform_oldest_queued_job_seconds() RETURNS double precision
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
    IF NOT app_is_platform() THEN
        RAISE EXCEPTION 'platform scope required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN (SELECT extract(epoch FROM now() - min(j.run_after))::double precision
              FROM jobs j JOIN tenants t ON t.id = j.tenant_id
             WHERE j.status = 'queued' AND j.run_after <= now() AND t.status = 'active');
END;
$$;
REVOKE ALL ON FUNCTION platform_oldest_queued_job_seconds() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION platform_oldest_queued_job_seconds() TO govbid_app;

-- ---------------------------------------------------------------------------
-- 6. one section per number per bid: two first-time saves at once cannot both insert it
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM proposal_sections WHERE section_number IS NOT NULL
                GROUP BY tenant_id, rfp_id, section_number HAVING count(*) > 1) THEN
        RAISE NOTICE 'proposal_sections already holds two sections with one number for one bid: the unique index was not created';
    ELSE
        CREATE UNIQUE INDEX IF NOT EXISTS uq_proposal_sections_number
            ON proposal_sections (tenant_id, rfp_id, section_number) WHERE section_number IS NOT NULL;
    END IF;
END
$$;
