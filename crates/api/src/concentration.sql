WITH selected AS (
    SELECT paper_id, effective_severity, issue_type, conclusion_impact, has_visual_proof
    FROM findings
    WHERE effective_verdict = 'confirmed' AND effective_severity = ANY($1)
        AND (NOT $2 OR issue_type <> 'legacy_cell_line')
), per_paper AS (
    SELECT paper_id, count(*) AS findings,
        count(*) FILTER (WHERE effective_severity = 'critical') AS critical_count,
        count(*) FILTER (WHERE effective_severity = 'high') AS high_count
    FROM selected GROUP BY paper_id
), affected AS (
    SELECT f.*, p.field_canonical AS field, p.journal_canonical AS journal, p.venue_tier,
        p.year, p.citations, p.is_novel_discovery, p.is_on_pubpeer, p.is_retracted
    FROM per_paper f JOIN papers p ON p.pmcid = f.paper_id
), fields AS (
    SELECT field, count(*) AS papers, sum(critical_count) AS critical_count, sum(high_count) AS high_count,
        sum(findings - critical_count - high_count) AS diagnostic_count,
        sum(citations) AS total_citations, count(*) FILTER (WHERE is_novel_discovery) AS novel_papers
    FROM affected GROUP BY field
), journals AS (
    SELECT journal, mode() WITHIN GROUP (ORDER BY venue_tier) AS venue_tier, count(*) AS papers,
        sum(critical_count) AS critical_count, sum(high_count) AS high_count, sum(citations) AS total_citations
    FROM affected GROUP BY journal ORDER BY papers DESC, total_citations DESC, journal LIMIT 20
), venues AS (
    SELECT venue_tier, count(*) AS papers, sum(findings) AS findings, sum(citations) AS total_citations
    FROM affected GROUP BY venue_tier
), issues AS (
    SELECT issue_type, count(*) AS findings, count(DISTINCT paper_id) AS papers,
        count(*) FILTER (WHERE has_visual_proof) AS with_visuals
    FROM selected GROUP BY issue_type
), impacts AS (
    SELECT conclusion_impact, count(*) AS findings, count(DISTINCT paper_id) AS papers
    FROM selected GROUP BY conclusion_impact
), buckets AS (
    SELECT bucket, count(paper_id) AS papers, coalesce(sum(findings),0) AS findings
    FROM (VALUES (1000, NULL, '1000+'), (500,1000,'500-999'), (200,500,'200-499'),
        (100,200,'100-199'), (50,100,'50-99'), (0,50,'<50')) AS b(lo, hi, bucket)
    LEFT JOIN affected ON citations >= lo AND (hi IS NULL OR citations < hi)
    GROUP BY lo, bucket ORDER BY lo DESC
), years AS (
    SELECT year, count(*) AS papers, sum(critical_count) AS critical_count, sum(high_count) AS high_count
    FROM affected WHERE year IS NOT NULL GROUP BY year
), novelty AS (
    SELECT count(*) FILTER (WHERE is_on_pubpeer IS NOT NULL) AS checked_papers,
        count(*) FILTER (WHERE is_novel_discovery) AS novel_papers,
        count(*) FILTER (WHERE is_on_pubpeer) AS on_pubpeer_papers,
        count(*) FILTER (WHERE is_retracted) AS retracted_papers,
        count(*) FILTER (WHERE is_on_pubpeer IS NULL) AS unchecked_papers
    FROM affected
)
SELECT
    to_jsonb(ARRAY(SELECT f FROM fields f ORDER BY papers DESC, field)) AS by_field,
    to_jsonb(ARRAY(SELECT j FROM journals j ORDER BY papers DESC, total_citations DESC, journal)) AS by_journal,
    to_jsonb(ARRAY(SELECT v FROM venues v ORDER BY papers DESC, venue_tier)) AS by_venue_tier,
    to_jsonb(ARRAY(SELECT i FROM issues i ORDER BY findings DESC, issue_type)) AS by_issue_type,
    to_jsonb(ARRAY(SELECT i FROM impacts i ORDER BY findings DESC, conclusion_impact)) AS by_conclusion_impact,
    to_jsonb(ARRAY(SELECT b FROM buckets b)) AS by_citation_bucket,
    to_jsonb(ARRAY(SELECT y FROM years y ORDER BY year)) AS by_year,
    (SELECT to_jsonb(n) FROM novelty n) AS novelty_summary
