-- =============================================================================
-- Migration 009: Realtime Configuration
-- GovBid AI — Enable Supabase Realtime on bid_state and approval_queue tables
-- so the frontend dashboard receives live updates when bids advance through
-- the pipeline or approvals are decided.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Supabase Realtime uses PostgreSQL publications to stream changes.
-- The default 'supabase_realtime' publication is created by Supabase
-- automatically. We add our tables to it.
-- ---------------------------------------------------------------------------

-- Drop and recreate the publication to ensure clean state.
-- Supabase creates 'supabase_realtime' by default; we alter it to include
-- our tables. Using ALTER is idempotent-safe with DROP IF EXISTS fallback.

-- First, remove tables if they were previously added (idempotent)
ALTER PUBLICATION supabase_realtime DROP TABLE IF EXISTS bid_state;
ALTER PUBLICATION supabase_realtime DROP TABLE IF EXISTS approval_queue;

-- Add bid_state to realtime publication
-- Frontend receives live updates when bids move through pipeline stages
ALTER PUBLICATION supabase_realtime ADD TABLE bid_state;

-- Add approval_queue to realtime publication
-- Frontend receives live updates when approvals are submitted or decided
ALTER PUBLICATION supabase_realtime ADD TABLE approval_queue;

-- ---------------------------------------------------------------------------
-- Enable replica identity FULL on realtime tables so that UPDATE and DELETE
-- events include the full row (not just the primary key).
-- This is required for Supabase Realtime to send complete payloads.
-- ---------------------------------------------------------------------------
ALTER TABLE bid_state REPLICA IDENTITY FULL;
ALTER TABLE approval_queue REPLICA IDENTITY FULL;

COMMENT ON TABLE bid_state IS 'Tracks each RFP through the 7-stage bid pipeline. Realtime-enabled for live dashboard updates.';
COMMENT ON TABLE approval_queue IS 'HITL approval checkpoints. Realtime-enabled for live notification of pending approvals.';
