-- Add pg_trgm GIN indexes to accelerate ILIKE substring search in findings.list.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS idx_papers_title_trgm
    ON papers USING GIN (title gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_papers_journal_canonical_trgm
    ON papers USING GIN (journal_canonical gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_findings_paper_id_trgm
    ON findings USING GIN (paper_id gin_trgm_ops);
