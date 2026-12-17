-- 0007: Multi-study findings (finding_papers), synced ID sequences, scanner_hits
-- leasing & queue indexes, grade_s_candidates DOI/blast-radius indexes, non-PMC
-- pmid/lower(doi) lookup on papers, and findings.source_hit_id lineage FK.
--
-- Safe to run online (autocommit) with active Spot VMs and Wave Managers.

-- 1. Multi-study linkage table (findings.paper_id remains the primary anchor).
CREATE TABLE IF NOT EXISTS finding_papers (
    finding_id BIGINT NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    paper_id   TEXT   NOT NULL REFERENCES papers(pmcid) ON DELETE CASCADE,
    role       TEXT   NOT NULL DEFAULT 'counterpart'
        CHECK (role IN ('primary', 'counterpart', 'retracted_source')),
    figure_ref TEXT   NOT NULL DEFAULT '',
    notes      TEXT   NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (finding_id, paper_id)
);

CREATE INDEX IF NOT EXISTS idx_finding_papers_paper_id
    ON finding_papers (paper_id, role);

-- Keep every finding's primary paper automatically synchronized into finding_papers.
CREATE OR REPLACE FUNCTION sync_finding_primary_paper() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.paper_id IS DISTINCT FROM NEW.paper_id THEN
        UPDATE finding_papers
        SET role = 'counterpart'
        WHERE finding_id = NEW.id AND paper_id = OLD.paper_id AND role = 'primary';
    END IF;
    INSERT INTO finding_papers (finding_id, paper_id, role)
    VALUES (NEW.id, NEW.paper_id, 'primary')
    ON CONFLICT (finding_id, paper_id) DO UPDATE SET role = 'primary';
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_findings_sync_primary_paper ON findings;
CREATE TRIGGER trg_findings_sync_primary_paper
    AFTER INSERT OR UPDATE OF paper_id ON findings
    FOR EACH ROW EXECUTE FUNCTION sync_finding_primary_paper();

-- Backfill primary rows for all existing findings.
INSERT INTO finding_papers (finding_id, paper_id, role)
SELECT id, paper_id, 'primary'
FROM findings
ON CONFLICT (finding_id, paper_id) DO NOTHING;

-- 2. Real Postgres sequences for findings.id, reviews.id, and scanner_hits.id,
--    plus lightweight triggers so legacy explicit-id writers never cause sequence drift.
CREATE SEQUENCE IF NOT EXISTS findings_id_seq OWNED BY findings.id;
CREATE SEQUENCE IF NOT EXISTS reviews_id_seq OWNED BY reviews.id;
CREATE SEQUENCE IF NOT EXISTS scanner_hits_id_seq OWNED BY scanner_hits.id;

ALTER TABLE findings ALTER COLUMN id SET DEFAULT nextval('findings_id_seq');
ALTER TABLE reviews ALTER COLUMN id SET DEFAULT nextval('reviews_id_seq');
ALTER TABLE scanner_hits ALTER COLUMN id SET DEFAULT nextval('scanner_hits_id_seq');

CREATE OR REPLACE FUNCTION bump_id_sequence() RETURNS trigger AS $$
DECLARE
    seq_name TEXT := TG_ARGV[0];
    cur_val  BIGINT;
BEGIN
    EXECUTE format('SELECT last_value FROM public.%I', seq_name) INTO cur_val;
    IF NEW.id > COALESCE(cur_val, 0) THEN
        PERFORM setval(format('public.%I', seq_name), NEW.id, true);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Sync sequences under advisory lock 99001 once so concurrent explicit writers stay ahead.
DO $$
BEGIN
    PERFORM pg_advisory_xact_lock(99001);
    PERFORM setval('findings_id_seq', COALESCE((SELECT MAX(id) FROM findings), 0) + 1, false);
    PERFORM setval('reviews_id_seq', COALESCE((SELECT MAX(id) FROM reviews), 0) + 1, false);
    PERFORM setval('scanner_hits_id_seq', COALESCE((SELECT MAX(id) FROM scanner_hits), 0) + 1, false);
END $$;

DROP TRIGGER IF EXISTS trg_findings_bump_seq ON findings;
CREATE TRIGGER trg_findings_bump_seq
    AFTER INSERT ON findings
    FOR EACH ROW EXECUTE FUNCTION bump_id_sequence('findings_id_seq');

DROP TRIGGER IF EXISTS trg_reviews_bump_seq ON reviews;
CREATE TRIGGER trg_reviews_bump_seq
    AFTER INSERT ON reviews
    FOR EACH ROW EXECUTE FUNCTION bump_id_sequence('reviews_id_seq');

DROP TRIGGER IF EXISTS trg_scanner_hits_bump_seq ON scanner_hits;
CREATE TRIGGER trg_scanner_hits_bump_seq
    AFTER INSERT ON scanner_hits
    FOR EACH ROW EXECUTE FUNCTION bump_id_sequence('scanner_hits_id_seq');

-- 3. scanner_hits leasing metadata and queue/dedup indexes.
ALTER TABLE scanner_hits ADD COLUMN IF NOT EXISTS claimed_by TEXT;
ALTER TABLE scanner_hits ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_scanner_hits_scanner_status
    ON scanner_hits (scanner_name, status, id DESC);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_scanner_hits_fingerprint
    ON scanner_hits (paper_id, scanner_name, (evidence_json->>'fingerprint'))
    WHERE evidence_json ? 'fingerprint';

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_scanner_hits_claimed_at
    ON scanner_hits (claimed_at)
    WHERE status = 'in_progress';

-- 4. grade_s_candidates lookup indexes for fast DOI dedup and blast-radius claiming.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_grade_s_candidates_lower_doi
    ON grade_s_candidates (lower(doi))
    WHERE doi IS NOT NULL AND doi <> '';

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_grade_s_candidates_blast_radius
    ON grade_s_candidates (priority_score DESC, citations DESC)
    WHERE (impact_signals ? 'blast_radius');

-- 5. First-class non-PMC lookup columns/indexes on papers.
ALTER TABLE papers ADD COLUMN IF NOT EXISTS pmid TEXT;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_papers_pmid
    ON papers (pmid)
    WHERE pmid IS NOT NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_papers_lower_doi
    ON papers (lower(doi))
    WHERE doi IS NOT NULL AND doi <> '';

-- Backfill papers.pmid for PMID* synthetic IDs and grade_s_candidates matches.
UPDATE papers p
SET pmid = COALESCE(
    CASE WHEN p.pmcid ~ '^PMID[0-9]+$' THEN substring(p.pmcid FROM 5) END,
    g.pmid
)
FROM grade_s_candidates g
WHERE p.pmid IS NULL
  AND g.pmcid = p.pmcid
  AND (p.pmcid ~ '^PMID[0-9]+$' OR (g.pmid IS NOT NULL AND g.pmid <> ''));

UPDATE papers
SET pmid = substring(pmcid FROM 5)
WHERE pmid IS NULL AND pmcid ~ '^PMID[0-9]+$';

-- 6. Direct finding -> scanner_hit lineage FK for exact per-detector yield telemetry.
ALTER TABLE findings
    ADD COLUMN IF NOT EXISTS source_hit_id BIGINT REFERENCES scanner_hits(id) ON DELETE SET NULL;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_findings_source_hit_id
    ON findings (source_hit_id)
    WHERE source_hit_id IS NOT NULL;
