-- Apply in one transaction (psql --single-transaction) to hold the lock through DDL.
SELECT pg_advisory_xact_lock(99001);

CREATE TABLE IF NOT EXISTS grade_s_candidates (
    pmcid TEXT PRIMARY KEY,
    pmid TEXT,
    doi TEXT,
    title TEXT NOT NULL DEFAULT '',
    journal TEXT NOT NULL DEFAULT '',
    year INT,
    citations INT NOT NULL DEFAULT 0,
    corpus_source TEXT NOT NULL, -- 'pmc_oa', 'nih_author_manuscript', 'europe_pmc_ft'
    s3_bucket TEXT,
    s3_key TEXT,
    ftp_path TEXT,
    source_urls JSONB NOT NULL DEFAULT '{}'::jsonb,
    fda_clearances JSONB NOT NULL DEFAULT '[]'::jsonb,
    citing_ncts JSONB NOT NULL DEFAULT '[]'::jsonb,
    guideline_pmids JSONB NOT NULL DEFAULT '[]'::jsonb,
    wikipedia_articles JSONB NOT NULL DEFAULT '[]'::jsonb,
    has_source_data BOOLEAN NOT NULL DEFAULT false,
    predicted_grade TEXT NOT NULL DEFAULT 'A',
    priority_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    impact_signals JSONB NOT NULL DEFAULT '{}'::jsonb,
    scan_status TEXT NOT NULL DEFAULT 'pending' CHECK (scan_status IN ('pending', 'claimed', 'scanned_clean', 'flagged', 'failed', 'skipped_audited')),
    batch_job_id TEXT,
    claimed_at TIMESTAMPTZ,
    scanned_at TIMESTAMPTZ,
    findings_proposed INT NOT NULL DEFAULT 0,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_grade_s_candidates_queue
    ON grade_s_candidates (scan_status, priority_score DESC, citations DESC);

CREATE INDEX IF NOT EXISTS idx_grade_s_candidates_grade
    ON grade_s_candidates (predicted_grade, scan_status);

CREATE INDEX IF NOT EXISTS idx_grade_s_candidates_source
    ON grade_s_candidates (corpus_source, scan_status);
