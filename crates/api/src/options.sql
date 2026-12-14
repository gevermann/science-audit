WITH facets AS (
    SELECT p.field_canonical, p.journal_canonical, p.venue_tier, f.issue_type
    FROM findings f JOIN papers p ON p.pmcid = f.paper_id
    WHERE f.effective_verdict = 'confirmed' AND f.effective_severity <> 'inconsequential'
)
SELECT
    to_jsonb(ARRAY(SELECT jsonb_build_object('value', field_canonical, 'count', count(*))
        FROM facets GROUP BY field_canonical ORDER BY count(*) DESC, field_canonical)) AS fields,
    to_jsonb(ARRAY(SELECT jsonb_build_object('value', journal_canonical, 'count', count(*))
        FROM facets GROUP BY journal_canonical ORDER BY count(*) DESC, journal_canonical LIMIT 40)) AS journals,
    to_jsonb(ARRAY(SELECT jsonb_build_object('value', venue_tier, 'count', count(*))
        FROM facets GROUP BY venue_tier ORDER BY count(*) DESC, venue_tier)) AS venue_tiers,
    to_jsonb(ARRAY(SELECT jsonb_build_object('value', issue_type, 'count', count(*))
        FROM facets GROUP BY issue_type ORDER BY count(*) DESC, issue_type)) AS issue_types
