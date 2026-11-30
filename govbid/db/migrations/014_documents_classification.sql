-- =============================================================================
-- Migration 014: tender documents and submission-method classification (Phase 4, W6 + W7)
--
--   tender_documents     every attachment of a tender, and every member of an archive, with what
--                        happened to it (parsed / blocked / failed / unsupported) and why
--   tender_preparations  one row per tender: has the current version been downloaded, parsed and
--                        classified, and are the documents complete
--   classifications      append-only: how a tender is submitted (DIRECT / ARIBA / CONNECT_BRU /
--                        OTHER / UNKNOWN), by rules, model or a human, with the rationale and the
--                        verbatim evidence. The database itself refuses a non-DIRECT class that is
--                        marked eligible for the autonomous path.
-- =============================================================================

-- ---------------------------------------------------------------------------------------------
-- tender_documents
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tender_documents (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    rfp_id        uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    -- an archive member points at the archive it came out of
    parent_id     uuid REFERENCES tender_documents (id) ON DELETE CASCADE,
    origin        text NOT NULL DEFAULT 'feed'
                  CHECK (origin IN ('feed', 'archive', 'upload')),
    source_url    text NOT NULL,          -- the listed URL; 'upload:<sha256>' for a manual upload
    name          text NOT NULL,          -- file name, or the member's path inside its archive
    status        text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'parsed', 'blocked', 'failed', 'unsupported',
                                    'external')),
    reason        text,                   -- why it is not parsed (a human reads this)
    host          text,
    http_status   int,
    content_type  text,                   -- what the server said
    detected_type text,                   -- what the bytes are: pdf, docx, xlsx, zip, html, txt ...
    size_bytes    bigint,
    sha256        text,
    storage_key   text,                   -- where the original is kept (content-addressed)
    page_count    int,
    text_chars    int,
    parse_method  text,                   -- pdf_text, pdf_ocr, pdf_mixed, docx, xlsx, html, text
    ocr_pages     int NOT NULL DEFAULT 0,
    language      text CHECK (language IS NULL OR language IN ('en', 'fr', 'bilingual', 'unknown')),
    text          text,
    resolved_by   uuid REFERENCES tender_documents (id),  -- an upload that stands in for this one
    attempts      int NOT NULL DEFAULT 0,
    fetched_at    timestamptz,
    parsed_at     timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    -- "parsed" means a real file with real text, or an archive that was opened.
    CONSTRAINT tender_documents_parsed_has_content CHECK (
        status <> 'parsed' OR (sha256 IS NOT NULL AND storage_key IS NOT NULL)
    ),
    CONSTRAINT tender_documents_member_has_parent CHECK (
        (origin = 'archive') = (parent_id IS NOT NULL)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_tender_documents_listed
    ON tender_documents (rfp_id, source_url) WHERE parent_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_tender_documents_member
    ON tender_documents (parent_id, name) WHERE parent_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tender_documents_rfp ON tender_documents (rfp_id, status);
CREATE INDEX IF NOT EXISTS idx_tender_documents_sha ON tender_documents (sha256)
    WHERE sha256 IS NOT NULL;
ALTER TABLE tender_documents ENABLE ROW LEVEL SECURITY;

COMMENT ON TABLE tender_documents IS
    'Every attachment of a tender and every archive member. Tender text is untrusted input.';

-- ---------------------------------------------------------------------------------------------
-- classifications: how is this tender submitted. Append-only; the newest row is the current one.
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS classifications (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    seq                 bigint GENERATED ALWAYS AS IDENTITY,
    rfp_id              uuid NOT NULL REFERENCES rfps (id) ON DELETE CASCADE,
    -- the version of the tender this was decided on; an amendment makes it stale
    content_hash        text,
    -- digest of the documents it was decided on; new or changed documents make it stale
    docs_digest         text NOT NULL,
    label               text NOT NULL
                        CHECK (label IN ('DIRECT', 'ARIBA', 'CONNECT_BRU', 'OTHER', 'UNKNOWN')),
    method              text NOT NULL CHECK (method IN ('rules', 'llm', 'human')),
    rules_version       text,
    rationale           text NOT NULL,
    evidence            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{label, rule, source, quote, ...}]
    conflicts           jsonb NOT NULL DEFAULT '[]'::jsonb,
    -- why this tender is not (or is) open to the autonomous path; empty only when eligible
    blockers            jsonb NOT NULL DEFAULT '[]'::jsonb,
    documents_complete  boolean NOT NULL,
    language            text,
    -- True only for DIRECT, with every document read, in English. Everything else is a human's.
    autonomous_eligible boolean NOT NULL DEFAULT false,
    decided_by          text NOT NULL,
    created_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT classifications_only_direct_is_eligible
        CHECK (NOT autonomous_eligible OR label = 'DIRECT'),
    CONSTRAINT classifications_eligible_needs_documents
        CHECK (NOT autonomous_eligible OR documents_complete),
    CONSTRAINT classifications_eligible_has_no_blockers
        CHECK (NOT autonomous_eligible OR jsonb_array_length(blockers) = 0),
    CONSTRAINT classifications_a_class_needs_evidence
        CHECK (label = 'UNKNOWN' OR jsonb_array_length(evidence) > 0),
    CONSTRAINT classifications_human_has_a_reason
        CHECK (method <> 'human' OR length(btrim(rationale)) > 0)
);
CREATE INDEX IF NOT EXISTS idx_classifications_rfp ON classifications (rfp_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_classifications_label ON classifications (label);
ALTER TABLE classifications ENABLE ROW LEVEL SECURITY;

DROP TRIGGER IF EXISTS trg_classifications_immutable ON classifications;
CREATE TRIGGER trg_classifications_immutable
    BEFORE UPDATE ON classifications
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

-- The current classification of each tender.
CREATE OR REPLACE VIEW current_classifications AS
    SELECT DISTINCT ON (rfp_id) *
      FROM classifications
     ORDER BY rfp_id, seq DESC;

-- ---------------------------------------------------------------------------------------------
-- tender_preparations: where is each tender in "download, parse, classify"
-- ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tender_preparations (
    rfp_id             uuid PRIMARY KEY REFERENCES rfps (id) ON DELETE CASCADE,
    content_hash       text,                -- the tender version last prepared
    status             text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'running', 'done', 'failed')),
    documents_total    int NOT NULL DEFAULT 0,
    documents_parsed   int NOT NULL DEFAULT 0,
    documents_complete boolean NOT NULL DEFAULT false,
    documents_note     text,
    language           text,
    classification_id  uuid REFERENCES classifications (id),
    attempts           int NOT NULL DEFAULT 0,
    last_error         text,
    started_at         timestamptz,
    finished_at        timestamptz,
    updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tender_preparations_status ON tender_preparations (status);
ALTER TABLE tender_preparations ENABLE ROW LEVEL SECURITY;

-- ---------------------------------------------------------------------------------------------
-- audit_log: documents and classification are audited event types
-- ---------------------------------------------------------------------------------------------
ALTER TABLE audit_log DROP CONSTRAINT IF EXISTS audit_log_event_type_check;
ALTER TABLE audit_log ADD CONSTRAINT audit_log_event_type_check CHECK (event_type IN (
    'tool_call', 'llm_call', 'decision', 'approval', 'stage_change',
    'control_change', 'auth', 'webhook', 'outbound', 'system', 'job', 'escalation',
    'ingestion', 'document', 'classification'));

-- ---------------------------------------------------------------------------------------------
-- The autonomous path is closed unless the tender is classified DIRECT and eligible.
-- Turning autodrive on for any other bid is refused by the database itself, whoever asks.
-- (The driver checks the same thing again every time it looks for work, so a classification that
-- goes stale after an amendment stops the bid even though autodrive was on.)
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION require_eligible_for_autodrive() RETURNS trigger AS $$
BEGIN
    IF NEW.autodrive AND NOT EXISTS (
        SELECT 1
          FROM current_classifications c
          JOIN rfps r ON r.id = c.rfp_id
         WHERE c.rfp_id = NEW.rfp_id
           AND c.autonomous_eligible
           AND c.content_hash IS NOT DISTINCT FROM r.content_hash
    ) THEN
        RAISE EXCEPTION 'autodrive needs a current classification of DIRECT with every document read (bid %)', NEW.rfp_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_autodrive_needs_eligibility ON bid_state;
CREATE TRIGGER trg_autodrive_needs_eligibility
    BEFORE INSERT OR UPDATE OF autodrive ON bid_state
    FOR EACH ROW WHEN (NEW.autodrive)
    EXECUTE FUNCTION require_eligible_for_autodrive();
