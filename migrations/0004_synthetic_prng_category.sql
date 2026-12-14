-- Add dedicated synthetic_or_prng_data issue_type for seeded PRNG streams,
-- formula/midpoint-calculated replicates, constant-offset/scaled series,
-- and algebraically reconstructed measurements.

ALTER TABLE findings
  DROP CONSTRAINT IF EXISTS findings_issue_type_check;

ALTER TABLE findings
  ADD CONSTRAINT findings_issue_type_check CHECK (
    issue_type = ANY (ARRAY[
      'unexplained_image_duplication'::text,
      'cross_paper_image_reuse'::text,
      'vector_or_data_duplication'::text,
      'synthetic_or_prng_data'::text,
      'impossible_statistics'::text,
      'miscalculation_or_reporting'::text,
      'wrong_target_reagent'::text,
      'retracted_source_dependency'::text,
      'legacy_cell_line'::text,
      'other'::text
    ])
  );

UPDATE findings
SET issue_type = 'synthetic_or_prng_data',
    updated_at = NOW()
WHERE id IN (
  35,
  51,
  52,
  53,
  774,
  776,
  835,
  838,
  869,
  965,
  1043,
  1045,
  1086,
  1391,
  3232,
  3267,
  3274
);
