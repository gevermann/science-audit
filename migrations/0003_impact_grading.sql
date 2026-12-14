-- Migration 0003: 4-Axis Real-World Downstream Impact Grading for Papers
-- Axes (0-10 each):
--   1. impact_clinical  : Clinical guidelines, diagnostic standards, patient-care decisions
--   2. impact_industry  : Pharma/biotech R&D, human clinical trials (NCT), patents, capital deployed
--   3. impact_academic  : Citation velocity, flagship venue, subfield direction, follow-up grants/reviews
--   4. impact_public    : Media coverage, pop-science books, Wikipedia, policy, public perception

ALTER TABLE papers
    ADD COLUMN IF NOT EXISTS impact_clinical SMALLINT CHECK (impact_clinical BETWEEN 0 AND 10),
    ADD COLUMN IF NOT EXISTS impact_industry SMALLINT CHECK (impact_industry BETWEEN 0 AND 10),
    ADD COLUMN IF NOT EXISTS impact_academic SMALLINT CHECK (impact_academic BETWEEN 0 AND 10),
    ADD COLUMN IF NOT EXISTS impact_public SMALLINT CHECK (impact_public BETWEEN 0 AND 10),
    ADD COLUMN IF NOT EXISTS impact_score DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS impact_grade TEXT CHECK (impact_grade IN ('S', 'A', 'B', 'C', 'D')),
    ADD COLUMN IF NOT EXISTS impact_summary TEXT,
    ADD COLUMN IF NOT EXISTS impact_evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS impact_graded_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_papers_impact_score ON papers (impact_score DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_papers_impact_grade ON papers (impact_grade);
