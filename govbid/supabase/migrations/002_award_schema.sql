-- =============================================================================
-- Migration 002: Award Schema
-- GovBid AI — Historical contract awards, line items, buyer profiles, and
-- vendor intelligence for pricing benchmarks and competitive analysis.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. awards — Historical contract award data
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS awards (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    solicitation_number   text,
    title                 text,
    vendor_name           text,
    vendor_id             text,
    department            text,
    category              text,
    naics_code            text,
    award_value           numeric,
    award_date            date,
    contract_period_start date,
    contract_period_end   date,
    source                text CHECK (source IN ('pspc', 'canadabuys')),
    source_url            text,
    description           text,
    raw_data              jsonb,          -- original scraped data preserved verbatim
    -- NOTE: embedding and content columns added in migration 004 (pgvector)
    created_at            timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE awards IS 'Historical Canadian federal contract awards scraped from PSPC and CanadaBuys.';
COMMENT ON COLUMN awards.raw_data IS 'Original scraped JSON preserved for audit trail and re-processing.';

CREATE INDEX IF NOT EXISTS idx_awards_solicitation_number ON awards (solicitation_number);
CREATE INDEX IF NOT EXISTS idx_awards_department ON awards (department);
CREATE INDEX IF NOT EXISTS idx_awards_naics_code ON awards (naics_code);
CREATE INDEX IF NOT EXISTS idx_awards_vendor_name ON awards (vendor_name);
CREATE INDEX IF NOT EXISTS idx_awards_award_date ON awards (award_date);

ALTER TABLE awards ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 2. award_line_items — Individual line items within awards
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS award_line_items (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    award_id        uuid NOT NULL REFERENCES awards (id) ON DELETE CASCADE,
    description     text,
    labour_category text,
    unit_price      numeric,
    quantity        int,
    total_price     numeric,
    created_at      timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE award_line_items IS 'Granular line items from awards used for price benchmarking.';

CREATE INDEX IF NOT EXISTS idx_award_line_items_award_id ON award_line_items (award_id);
CREATE INDEX IF NOT EXISTS idx_award_line_items_labour_category ON award_line_items (labour_category);

ALTER TABLE award_line_items ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 3. buyer_profiles — Aggregated department buying profiles
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS buyer_profiles (
    id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    department                text NOT NULL UNIQUE,
    total_awards              int DEFAULT 0,
    total_value               numeric DEFAULT 0,
    avg_award_value           numeric,
    top_naics_codes           jsonb DEFAULT '[]'::jsonb,   -- array of top NAICS codes
    top_vendors               jsonb DEFAULT '[]'::jsonb,   -- array of top vendor names
    avg_contract_duration_days int,
    seasonal_pattern          jsonb,                        -- monthly distribution of awards
    last_updated              timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE buyer_profiles IS 'Aggregated buying behaviour per federal department, refreshed periodically.';

CREATE INDEX IF NOT EXISTS idx_buyer_profiles_department ON buyer_profiles (department);

ALTER TABLE buyer_profiles ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------
-- 4. vendor_intelligence — Aggregated vendor profiles
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS vendor_intelligence (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    vendor_name         text NOT NULL,
    vendor_id           text UNIQUE,     -- nullable unique: only set when known
    total_awards        int DEFAULT 0,
    total_value         numeric DEFAULT 0,
    win_rate            numeric,
    specializations     jsonb DEFAULT '[]'::jsonb,   -- NAICS codes / categories
    departments_served  jsonb DEFAULT '[]'::jsonb,
    avg_contract_value  numeric,
    last_award_date     date,
    last_updated        timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE vendor_intelligence IS 'Competitive intelligence: aggregated vendor win history and specializations.';

CREATE INDEX IF NOT EXISTS idx_vendor_intelligence_vendor_name ON vendor_intelligence (vendor_name);
CREATE INDEX IF NOT EXISTS idx_vendor_intelligence_vendor_id ON vendor_intelligence (vendor_id);

ALTER TABLE vendor_intelligence ENABLE ROW LEVEL SECURITY;
