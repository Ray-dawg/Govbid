-- =============================================================================
-- Migration 007: Postgres Functions
-- GovBid AI — pgvector similarity search functions, benchmark refresh, and
-- bid stage advancement with validation.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. match_rfps — RFP-specific similarity search
-- Called by embed_service.py via Supabase RPC: client.rpc('match_rfps', ...)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION match_rfps(
    query_embedding vector(1536),
    match_count     int DEFAULT 10
)
RETURNS TABLE (
    id          uuid,
    title       text,
    content     text,
    similarity  float
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
AS $$
BEGIN
    RETURN QUERY
    SELECT
        r.id,
        r.title,
        COALESCE(r.raw_text, r.description, '') AS content,
        1 - (r.embedding <=> query_embedding)   AS similarity
    FROM rfps r
    WHERE r.embedding IS NOT NULL
    ORDER BY r.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;

COMMENT ON FUNCTION match_rfps IS 'Cosine similarity search over RFP embeddings. Returns top-N matches.';

-- ---------------------------------------------------------------------------
-- 2. match_awards — Award-specific similarity search
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION match_awards(
    query_embedding vector(1536),
    match_count     int DEFAULT 10
)
RETURNS TABLE (
    id          uuid,
    title       text,
    content     text,
    similarity  float
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
AS $$
BEGIN
    RETURN QUERY
    SELECT
        a.id,
        a.title,
        COALESCE(a.content, a.description, '') AS content,
        1 - (a.embedding <=> query_embedding)  AS similarity
    FROM awards a
    WHERE a.embedding IS NOT NULL
    ORDER BY a.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;

COMMENT ON FUNCTION match_awards IS 'Cosine similarity search over award embeddings. Returns top-N matches.';

-- ---------------------------------------------------------------------------
-- 3. match_templates — Template search with optional category filter
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION match_templates(
    query_embedding  vector(1536),
    match_count      int DEFAULT 10,
    filter_category  text DEFAULT NULL
)
RETURNS TABLE (
    id          uuid,
    title       text,
    content     text,
    category    text,
    similarity  float
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
AS $$
BEGIN
    RETURN QUERY
    SELECT
        t.id,
        t.title,
        t.content,
        t.category,
        1 - (t.embedding <=> query_embedding) AS similarity
    FROM templates t
    WHERE t.embedding IS NOT NULL
      AND (filter_category IS NULL OR t.category = filter_category)
    ORDER BY t.embedding <=> query_embedding
    LIMIT match_count;
END;
$$;

COMMENT ON FUNCTION match_templates IS 'Cosine similarity search over template embeddings with optional category filter.';

-- ---------------------------------------------------------------------------
-- 4. search_similar — Generic similarity search across any embedding table
-- Used as a fallback by embed_service.py when table-specific functions are
-- not available. Requires the table to have id, embedding, and content columns.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION search_similar(
    query_embedding vector(1536),
    match_count     int DEFAULT 10,
    table_name      text DEFAULT 'rfps'
)
RETURNS TABLE (
    id          uuid,
    content     text,
    similarity  float
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
AS $$
BEGIN
    -- Dynamic dispatch to table-specific functions for safety
    -- (avoids SQL injection from dynamic table names)
    IF table_name = 'rfps' THEN
        RETURN QUERY
        SELECT r.id, r.content, r.similarity
        FROM match_rfps(query_embedding, match_count) r;
    ELSIF table_name = 'awards' THEN
        RETURN QUERY
        SELECT a.id, a.content, a.similarity
        FROM match_awards(query_embedding, match_count) a;
    ELSIF table_name = 'templates' THEN
        RETURN QUERY
        SELECT t.id, t.content, t.similarity
        FROM match_templates(query_embedding, match_count) t;
    ELSE
        RAISE EXCEPTION 'Unsupported table for similarity search: %', table_name;
    END IF;
END;
$$;

COMMENT ON FUNCTION search_similar IS 'Generic similarity search dispatcher. Routes to table-specific match functions.';

-- ---------------------------------------------------------------------------
-- 5. refresh_benchmarks — Refresh the price_benchmarks materialized view
-- Wrapper that can be called via Supabase RPC.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION refresh_benchmarks()
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    PERFORM refresh_price_benchmarks();
END;
$$;

COMMENT ON FUNCTION refresh_benchmarks IS 'RPC-callable wrapper to refresh the price_benchmarks materialized view.';

-- ---------------------------------------------------------------------------
-- 6. advance_stage — Validate and advance bid state through the pipeline
-- Enforces the stage ordering: discovered -> qualified -> decomposition ->
-- drafting -> review -> ready -> submitted
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION advance_stage(
    p_rfp_id    uuid,
    p_new_stage text
)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    v_current_stage text;
    v_stage_order   text[] := ARRAY[
        'discovered', 'qualified', 'decomposition',
        'drafting', 'review', 'ready', 'submitted'
    ];
    v_current_idx   int;
    v_new_idx       int;
    v_result        jsonb;
BEGIN
    -- Validate new stage is a known value
    v_new_idx := array_position(v_stage_order, p_new_stage);
    IF v_new_idx IS NULL THEN
        RETURN jsonb_build_object(
            'success', false,
            'error', format('Invalid stage: %s. Valid stages: %s', p_new_stage, array_to_string(v_stage_order, ', '))
        );
    END IF;

    -- Get current stage
    SELECT current_stage INTO v_current_stage
    FROM bid_state
    WHERE rfp_id = p_rfp_id;

    IF v_current_stage IS NULL THEN
        RETURN jsonb_build_object(
            'success', false,
            'error', format('No bid_state found for rfp_id: %s', p_rfp_id)
        );
    END IF;

    v_current_idx := array_position(v_stage_order, v_current_stage);

    -- Validate forward progression (allow skipping stages but not going backward)
    IF v_new_idx <= v_current_idx THEN
        RETURN jsonb_build_object(
            'success', false,
            'error', format('Cannot move from %s to %s (must advance forward)', v_current_stage, p_new_stage),
            'current_stage', v_current_stage,
            'requested_stage', p_new_stage
        );
    END IF;

    -- Perform the stage transition
    UPDATE bid_state
    SET current_stage   = p_new_stage,
        stage_entered_at = now(),
        updated_at       = now()
    WHERE rfp_id = p_rfp_id;

    v_result := jsonb_build_object(
        'success', true,
        'rfp_id', p_rfp_id,
        'previous_stage', v_current_stage,
        'new_stage', p_new_stage,
        'transitioned_at', now()
    );

    RETURN v_result;
END;
$$;

COMMENT ON FUNCTION advance_stage IS 'Validates and advances a bid through the pipeline stages. Prevents backward movement.';
