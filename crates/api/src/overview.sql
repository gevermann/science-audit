WITH confirmed AS (
    SELECT paper_id, effective_severity, has_visual_proof, conclusion_impact,
        effective_severity IN ('critical','high') AS headline
    FROM findings WHERE effective_verdict = 'confirmed' AND issue_type <> 'legacy_cell_line'
)
SELECT
    (SELECT count(*) FROM papers) AS total_papers,
    (SELECT count(*) FROM findings) AS total_findings,
    count(*) FILTER (WHERE effective_severity = 'critical') AS confirmed_critical,
    count(*) FILTER (WHERE effective_severity = 'high') AS confirmed_high,
    count(*) FILTER (WHERE effective_severity IN ('medium','low')) AS confirmed_medium_low,
    count(DISTINCT paper_id) FILTER (WHERE headline AND impact_grade IN ('S', 'A')) AS grade_s_a_papers,
    count(DISTINCT paper_id) FILTER (WHERE headline AND is_novel_discovery) AS novel_high_crit_papers,
    count(DISTINCT paper_id) FILTER (WHERE headline AND venue_tier = 'flagship') AS flagship_high_crit_papers,
    count(DISTINCT paper_id) FILTER (WHERE headline AND (venue_tier = 'flagship' OR citations >= 200))
        AS flagship_or_high_cite_papers,
    count(*) FILTER (WHERE effective_severity = 'critical' AND conclusion_impact = 'changes_or_invalidates_outcome')
        AS outcome_changing_critical,
    count(*) FILTER (WHERE has_visual_proof) AS with_visual_proof_count,
    (SELECT count(*) FROM papers WHERE is_on_pubpeer IS NOT NULL) AS pubpeer_checked_papers,
    (SELECT count(*) FROM papers WHERE is_on_pubpeer) AS already_on_pubpeer_papers,
    (SELECT count(*) FROM papers WHERE is_retracted) AS retracted_papers
FROM confirmed JOIN papers ON paper_id = pmcid
