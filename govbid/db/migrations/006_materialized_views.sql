-- =============================================================================
-- Migration 006: Materialized Views
-- GovBid AI — Price benchmarks materialized view aggregating historical award
-- pricing by NAICS code and labour category for competitive pricing analysis.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Materialized view: price_benchmarks
-- Aggregates award line item pricing into percentiles by NAICS code and
-- labour category. Used by the pricing agent to recommend competitive rates.
-- ---------------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS price_benchmarks AS
SELECT
    a.naics_code,
    ali.labour_category,
    -- Percentile calculations for unit prices
    percentile_cont(0.25) WITHIN GROUP (ORDER BY ali.unit_price) AS p25,
    percentile_cont(0.50) WITHIN GROUP (ORDER BY ali.unit_price) AS median,
    percentile_cont(0.75) WITHIN GROUP (ORDER BY ali.unit_price) AS p75,
    avg(ali.unit_price)                                           AS mean,
    count(*)::int                                                 AS sample_count,
    now()                                                         AS last_updated
FROM award_line_items ali
JOIN awards a ON a.id = ali.award_id
WHERE ali.unit_price IS NOT NULL
  AND ali.unit_price > 0
  AND a.naics_code IS NOT NULL
  AND ali.labour_category IS NOT NULL
GROUP BY a.naics_code, ali.labour_category;

COMMENT ON MATERIALIZED VIEW price_benchmarks IS
    'Aggregated pricing percentiles per NAICS code and labour category, sourced from historical awards.';

-- Index for fast lookups by the pricing agent
CREATE UNIQUE INDEX IF NOT EXISTS idx_price_benchmarks_naics_labour
    ON price_benchmarks (naics_code, labour_category);

-- ---------------------------------------------------------------------------
-- Function to refresh the materialized view
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION refresh_price_benchmarks()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    REFRESH MATERIALIZED VIEW CONCURRENTLY price_benchmarks;
    RAISE NOTICE 'price_benchmarks materialized view refreshed at %', now();
END;
$$;

COMMENT ON FUNCTION refresh_price_benchmarks() IS
    'Refreshes the price_benchmarks materialized view concurrently (non-blocking reads).';
