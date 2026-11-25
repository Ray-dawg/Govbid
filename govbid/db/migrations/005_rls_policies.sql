-- =============================================================================
-- Migration 005: Row Level Security Policies
-- GovBid AI — RLS policies for all tables. Service role bypasses RLS by default
-- in Supabase. These policies grant authenticated users appropriate access.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Helper: Ensure RLS is enabled on all tables (idempotent)
-- ---------------------------------------------------------------------------
ALTER TABLE rfps ENABLE ROW LEVEL SECURITY;
ALTER TABLE requirements ENABLE ROW LEVEL SECURITY;
ALTER TABLE proposal_sections ENABLE ROW LEVEL SECURITY;
ALTER TABLE pricing_models ENABLE ROW LEVEL SECURITY;
ALTER TABLE compliance_checklists ENABLE ROW LEVEL SECURITY;
ALTER TABLE bid_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE awards ENABLE ROW LEVEL SECURITY;
ALTER TABLE award_line_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE buyer_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_intelligence ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE approval_queue ENABLE ROW LEVEL SECURITY;
ALTER TABLE templates ENABLE ROW LEVEL SECURITY;
ALTER TABLE company_profile ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- READ policies: all authenticated users can read all tables
-- ---------------------------------------------------------------------------

-- Core schema
DROP POLICY IF EXISTS "Authenticated users can read rfps" ON rfps;
CREATE POLICY "Authenticated users can read rfps"
    ON rfps FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read requirements" ON requirements;
CREATE POLICY "Authenticated users can read requirements"
    ON requirements FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read proposal_sections" ON proposal_sections;
CREATE POLICY "Authenticated users can read proposal_sections"
    ON proposal_sections FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read pricing_models" ON pricing_models;
CREATE POLICY "Authenticated users can read pricing_models"
    ON pricing_models FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read compliance_checklists" ON compliance_checklists;
CREATE POLICY "Authenticated users can read compliance_checklists"
    ON compliance_checklists FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read bid_state" ON bid_state;
CREATE POLICY "Authenticated users can read bid_state"
    ON bid_state FOR SELECT TO authenticated
    USING (true);

-- Award schema
DROP POLICY IF EXISTS "Authenticated users can read awards" ON awards;
CREATE POLICY "Authenticated users can read awards"
    ON awards FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read award_line_items" ON award_line_items;
CREATE POLICY "Authenticated users can read award_line_items"
    ON award_line_items FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read buyer_profiles" ON buyer_profiles;
CREATE POLICY "Authenticated users can read buyer_profiles"
    ON buyer_profiles FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read vendor_intelligence" ON vendor_intelligence;
CREATE POLICY "Authenticated users can read vendor_intelligence"
    ON vendor_intelligence FOR SELECT TO authenticated
    USING (true);

-- System schema
DROP POLICY IF EXISTS "Authenticated users can read agent_logs" ON agent_logs;
CREATE POLICY "Authenticated users can read agent_logs"
    ON agent_logs FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read approval_queue" ON approval_queue;
CREATE POLICY "Authenticated users can read approval_queue"
    ON approval_queue FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read templates" ON templates;
CREATE POLICY "Authenticated users can read templates"
    ON templates FOR SELECT TO authenticated
    USING (true);

DROP POLICY IF EXISTS "Authenticated users can read company_profile" ON company_profile;
CREATE POLICY "Authenticated users can read company_profile"
    ON company_profile FOR SELECT TO authenticated
    USING (true);

-- ---------------------------------------------------------------------------
-- WRITE policies: authenticated users can insert/update most tables
-- Agent logs are insert-only (no updates/deletes by users — immutable audit trail)
-- Awards and benchmarks are managed by service role (scrapers) only
-- ---------------------------------------------------------------------------

-- Core schema — full write access for authenticated users
DROP POLICY IF EXISTS "Authenticated users can insert rfps" ON rfps;
CREATE POLICY "Authenticated users can insert rfps"
    ON rfps FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update rfps" ON rfps;
CREATE POLICY "Authenticated users can update rfps"
    ON rfps FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can insert requirements" ON requirements;
CREATE POLICY "Authenticated users can insert requirements"
    ON requirements FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update requirements" ON requirements;
CREATE POLICY "Authenticated users can update requirements"
    ON requirements FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can insert proposal_sections" ON proposal_sections;
CREATE POLICY "Authenticated users can insert proposal_sections"
    ON proposal_sections FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update proposal_sections" ON proposal_sections;
CREATE POLICY "Authenticated users can update proposal_sections"
    ON proposal_sections FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can insert pricing_models" ON pricing_models;
CREATE POLICY "Authenticated users can insert pricing_models"
    ON pricing_models FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update pricing_models" ON pricing_models;
CREATE POLICY "Authenticated users can update pricing_models"
    ON pricing_models FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can insert compliance_checklists" ON compliance_checklists;
CREATE POLICY "Authenticated users can insert compliance_checklists"
    ON compliance_checklists FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update compliance_checklists" ON compliance_checklists;
CREATE POLICY "Authenticated users can update compliance_checklists"
    ON compliance_checklists FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can insert bid_state" ON bid_state;
CREATE POLICY "Authenticated users can insert bid_state"
    ON bid_state FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update bid_state" ON bid_state;
CREATE POLICY "Authenticated users can update bid_state"
    ON bid_state FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

-- Award schema — read-only for authenticated users; writes via service role only
-- (No INSERT/UPDATE policies for awards, award_line_items — service role bypasses RLS)

-- Buyer/vendor profiles — read-only for authenticated users; refreshed by service role
-- (No INSERT/UPDATE policies — service role bypasses RLS)

-- Approval queue — authenticated users can update (approve/reject) but not insert
-- (agents insert via service role)
DROP POLICY IF EXISTS "Authenticated users can update approval_queue" ON approval_queue;
CREATE POLICY "Authenticated users can update approval_queue"
    ON approval_queue FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

-- Agent logs — insert only for authenticated users (immutable audit trail)
DROP POLICY IF EXISTS "Authenticated users can insert agent_logs" ON agent_logs;
CREATE POLICY "Authenticated users can insert agent_logs"
    ON agent_logs FOR INSERT TO authenticated
    WITH CHECK (true);

-- Templates — full write access
DROP POLICY IF EXISTS "Authenticated users can insert templates" ON templates;
CREATE POLICY "Authenticated users can insert templates"
    ON templates FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update templates" ON templates;
CREATE POLICY "Authenticated users can update templates"
    ON templates FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);

-- Company profile — full write access
DROP POLICY IF EXISTS "Authenticated users can insert company_profile" ON company_profile;
CREATE POLICY "Authenticated users can insert company_profile"
    ON company_profile FOR INSERT TO authenticated
    WITH CHECK (true);

DROP POLICY IF EXISTS "Authenticated users can update company_profile" ON company_profile;
CREATE POLICY "Authenticated users can update company_profile"
    ON company_profile FOR UPDATE TO authenticated
    USING (true) WITH CHECK (true);
