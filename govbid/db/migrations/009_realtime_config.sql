-- =============================================================================
-- Migration 009: Realtime publication (idempotent, valid on plain PostgreSQL)
-- The original used `ALTER PUBLICATION ... DROP TABLE IF EXISTS`, which is not valid
-- PostgreSQL. Add each table only if it is not already published.
-- =============================================================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime') THEN
        CREATE PUBLICATION supabase_realtime;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_publication_tables
                   WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'bid_state') THEN
        ALTER PUBLICATION supabase_realtime ADD TABLE bid_state;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_publication_tables
                   WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'approval_queue') THEN
        ALTER PUBLICATION supabase_realtime ADD TABLE approval_queue;
    END IF;
END
$$;

ALTER TABLE bid_state REPLICA IDENTITY FULL;
ALTER TABLE approval_queue REPLICA IDENTITY FULL;
