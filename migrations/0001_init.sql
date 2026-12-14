-- Science Audit v2 — Normalized PostgreSQL 16 Schema
-- Single source of truth for papers, findings, adversarial reviews, scanner hits,
-- PubPeer/retraction novelty status, visual proof overlays, and persistent feature cache.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 1. Papers (normalized venue, field, citations, and external novelty/notice status)
CREATE TABLE IF NOT EXISTS papers (
    pmcid TEXT PRIMARY KEY,
    doi TEXT,
    title TEXT NOT NULL DEFAULT '',
    authors JSONB NOT NULL DEFAULT '[]'::jsonb,
    journal_raw TEXT NOT NULL DEFAULT '',
    journal_canonical TEXT NOT NULL DEFAULT '',
    venue_tier TEXT NOT NULL DEFAULT 'standard'
        CHECK (venue_tier IN ('flagship', 'leading_specialty', 'standard', 'preprint_or_other')),
    field_canonical TEXT NOT NULL DEFAULT 'other',
    year INTEGER,
    citations INTEGER NOT NULL DEFAULT 0,
    url TEXT,
    gcs_prefix TEXT,
    -- External novelty & publication-notice tracking
    pubpeer_checked_at TIMESTAMPTZ,
    pubpeer_url TEXT,
    pubpeer_comment_count INTEGER,
    is_on_pubpeer BOOLEAN,
    is_retracted BOOLEAN NOT NULL DEFAULT FALSE,
    has_correction BOOLEAN NOT NULL DEFAULT FALSE,
    has_expression_of_concern BOOLEAN NOT NULL DEFAULT FALSE,
    notice_details JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_novel_discovery BOOLEAN GENERATED ALWAYS AS (
        COALESCE(is_on_pubpeer = FALSE, FALSE)
        AND NOT is_retracted
    ) STORED,
    status TEXT NOT NULL DEFAULT 'audited',
    notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_papers_citations ON papers (citations DESC);
CREATE INDEX IF NOT EXISTS idx_papers_journal_canonical ON papers (journal_canonical);
CREATE INDEX IF NOT EXISTS idx_papers_venue_tier ON papers (venue_tier);
CREATE INDEX IF NOT EXISTS idx_papers_field_canonical ON papers (field_canonical);
CREATE INDEX IF NOT EXISTS idx_papers_year ON papers (year DESC);
CREATE INDEX IF NOT EXISTS idx_papers_doi ON papers (doi);
CREATE INDEX IF NOT EXISTS idx_papers_novel ON papers (is_novel_discovery) WHERE is_novel_discovery = TRUE;

-- 2. Findings (with plain-English public explainers, conclusion-impact rubric, and visual proof URLs)
CREATE TABLE IF NOT EXISTS findings (
    id BIGINT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(pmcid) ON DELETE CASCADE,
    auditor_agent TEXT NOT NULL DEFAULT '',
    category_raw TEXT NOT NULL DEFAULT '',
    category_canonical TEXT NOT NULL DEFAULT 'other',
    -- Clean public classification
    issue_type TEXT NOT NULL DEFAULT 'other'
        CHECK (issue_type IN (
            'unexplained_image_duplication',
            'cross_paper_image_reuse',
            'vector_or_data_duplication',
            'impossible_statistics',
            'miscalculation_or_reporting',
            'wrong_target_reagent',
            'retracted_source_dependency',
            'legacy_cell_line',
            'other'
        )),
    conclusion_impact TEXT NOT NULL DEFAULT 'unknown'
        CHECK (conclusion_impact IN (
            'changes_or_invalidates_outcome',
            'undermines_key_figure',
            'methodological_concern',
            'minor_reporting_error',
            'unknown'
        )),
    -- Severity rubric:
    --   critical = changes/invalidates headline outcome or core smoking-gun duplication
    --   high     = serious visual/data-integrity, analytical, or reagent discrepancy
    --   medium   = notable discrepancy without reversing core conclusion
    --   low      = minor author-useful reporting/arithmetic check
    initial_severity TEXT NOT NULL DEFAULT 'medium',
    effective_severity TEXT NOT NULL DEFAULT 'medium'
        CHECK (effective_severity IN ('critical', 'high', 'medium', 'low', 'inconsequential')),
    effective_verdict TEXT NOT NULL DEFAULT 'under_review'
        CHECK (effective_verdict IN ('confirmed', 'downgraded', 'dismissed', 'under_review', 'needs_human')),
    initial_confidence DOUBLE PRECISION,
    -- Technical & plain-English descriptions
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    lay_title TEXT,
    lay_summary TEXT,
    lay_what_happened TEXT,
    lay_why_it_matters TEXT,
    -- Visual proof overlays (public GCS HTTPS URLs + captions)
    visual_proofs JSONB NOT NULL DEFAULT '[]'::jsonb,
    has_visual_proof BOOLEAN GENERATED ALWAYS AS (jsonb_array_length(visual_proofs) > 0) STORED,
    -- Reproducibility artifacts
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    verification_script TEXT,
    verification_output TEXT,
    verification_sha256 TEXT,
    -- Cross-model / VLM verification metadata
    cross_model_verified BOOLEAN NOT NULL DEFAULT FALSE,
    vlm_visual_verified BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    search_tsv TSVECTOR GENERATED ALWAYS AS (
        setweight(to_tsvector('english', COALESCE(lay_title, '') || ' ' || COALESCE(title, '')), 'A') ||
        setweight(to_tsvector('english', COALESCE(lay_summary, '') || ' ' || COALESCE(summary, '')), 'B')
    ) STORED
);

CREATE INDEX IF NOT EXISTS idx_findings_paper_id ON findings (paper_id);
CREATE INDEX IF NOT EXISTS idx_findings_verdict_sev ON findings (effective_verdict, effective_severity);
CREATE INDEX IF NOT EXISTS idx_findings_issue_type ON findings (issue_type);
CREATE INDEX IF NOT EXISTS idx_findings_conclusion_impact ON findings (conclusion_impact);
CREATE INDEX IF NOT EXISTS idx_findings_has_visual ON findings (has_visual_proof) WHERE has_visual_proof = TRUE;
CREATE INDEX IF NOT EXISTS idx_findings_search_tsv ON findings USING GIN (search_tsv);

-- 3. Independent Adversarial Reviews
CREATE TABLE IF NOT EXISTS reviews (
    id BIGINT PRIMARY KEY,
    finding_id BIGINT NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    reviewer_agent TEXT NOT NULL DEFAULT '',
    reviewer_model TEXT NOT NULL DEFAULT 'gpt-6.3-astra',
    verdict TEXT NOT NULL,
    final_severity TEXT NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    counter_checks_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reviews_finding_id ON reviews (finding_id);

-- 4. Scanner Hits Queue
CREATE TABLE IF NOT EXISTS scanner_hits (
    id BIGINT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    scanner_name TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'new',
    summary TEXT NOT NULL DEFAULT '',
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_scanner_hits_status ON scanner_hits (status, score DESC);
CREATE INDEX IF NOT EXISTS idx_scanner_hits_paper ON scanner_hits (paper_id);

-- 5. Sweep Runs
CREATE TABLE IF NOT EXISTS sweep_runs (
    id BIGINT PRIMARY KEY,
    scanner_name TEXT NOT NULL,
    papers_scanned INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Persistent Incremental Feature Cache (prevents re-parsing 72k figures / 20k PDFs every wave)
CREATE TABLE IF NOT EXISTS feature_cache (
    asset_sha256 TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    pmcid TEXT NOT NULL,
    asset_kind TEXT NOT NULL CHECK (asset_kind IN ('figure', 'pdf', 'xml', 'workbook')),
    gcs_uri TEXT,
    features_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    computed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (asset_sha256, extractor_version)
);

CREATE INDEX IF NOT EXISTS idx_feature_cache_pmcid ON feature_cache (pmcid, asset_kind);

-- 7. Detector Ideas & Benchmarks (migrated for lineage)
CREATE TABLE IF NOT EXISTS detector_ideas (
    id BIGINT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'proposed',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS detector_benchmarks (
    id BIGINT PRIMARY KEY,
    scanner_name TEXT NOT NULL,
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
