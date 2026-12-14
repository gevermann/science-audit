use crate::{ApiError, Rpc};
use axum::{Json, extract::State};
use chrono::{DateTime, Utc};
use science_audit_core::{FindingListItem, PaperSummary};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sqlx::{FromRow, PgPool, Postgres, QueryBuilder};

const ITEMS: &str = "SELECT f.id, f.paper_id, p.title AS paper_title, p.doi AS paper_doi,
    p.journal_canonical, p.venue_tier, p.field_canonical, p.year, p.citations,
    p.is_on_pubpeer, p.pubpeer_url, p.pubpeer_comment_count, p.is_retracted, p.is_novel_discovery,
    p.impact_clinical, p.impact_industry, p.impact_academic, p.impact_public,
    p.impact_score, p.impact_grade, p.impact_summary, p.impact_evidence, p.impact_graded_at,
    f.category_canonical, f.issue_type, f.conclusion_impact, f.effective_severity,
    f.effective_verdict, f.title, f.summary, f.lay_title, f.lay_summary, f.lay_what_happened,
    f.lay_why_it_matters, f.visual_proofs, f.has_visual_proof, f.created_at";
const JOIN: &str = " FROM findings f JOIN papers p ON f.paper_id = p.pmcid";
const IMPACT: &str =
    " ORDER BY (f.effective_severity = 'critical') DESC, COALESCE(p.impact_score, 0) DESC,
    CASE f.effective_severity WHEN 'high' THEN 2
    WHEN 'medium' THEN 3 WHEN 'low' THEN 4 ELSE 5 END, f.has_visual_proof DESC,
    p.is_novel_discovery DESC, CASE p.venue_tier WHEN 'flagship' THEN 1 WHEN 'leading_specialty'
    THEN 2 WHEN 'standard' THEN 3 ELSE 4 END, p.citations DESC, f.id DESC";

#[derive(Serialize, FromRow)]
struct Item {
    #[sqlx(flatten)]
    #[serde(flatten)]
    finding: FindingListItem,
    pubpeer_comment_count: Option<i32>,
}

#[derive(Serialize, FromRow)]
struct Counts {
    total_papers: i64,
    total_findings: i64,
    confirmed_critical: i64,
    confirmed_high: i64,
    confirmed_medium_low: i64,
    grade_s_a_papers: i64,
    novel_high_crit_papers: i64,
    flagship_high_crit_papers: i64,
    flagship_or_high_cite_papers: i64,
    outcome_changing_critical: i64,
    with_visual_proof_count: i64,
    pubpeer_checked_papers: i64,
    already_on_pubpeer_papers: i64,
    retracted_papers: i64,
}

#[derive(Serialize)]
pub struct Overview {
    #[serde(flatten)]
    counts: Counts,
    featured_findings: Vec<Item>,
}

pub async fn overview(State(pool): State<PgPool>) -> Rpc<Overview> {
    let counts = sqlx::query_as::<_, Counts>(include_str!("overview.sql"))
        .fetch_one(&pool)
        .await?;
    let featured_findings = sqlx::query_as(&format!(
        "{ITEMS}{JOIN}
        WHERE f.effective_verdict = 'confirmed' AND f.effective_severity = 'critical'
        AND f.issue_type <> 'legacy_cell_line'
        ORDER BY f.has_visual_proof DESC, p.impact_score DESC NULLS LAST,
            p.is_novel_discovery DESC, p.citations DESC, f.id DESC LIMIT 6"
    ))
    .fetch_all(&pool)
    .await?;
    Ok(Json(Overview {
        counts,
        featured_findings,
    }))
}

#[derive(Default, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Sort {
    #[default]
    Impact,
    RealWorldImpact,
    Citations,
    Newest,
}

#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Filters {
    page: Option<i64>,
    page_size: Option<i64>,
    q: Option<String>,
    severities: Option<Vec<String>>,
    impact_grades: Option<Vec<String>>,
    include_author_diagnostics: bool,
    only_novel: bool,
    only_with_visuals: bool,
    only_outcome_changing: bool,
    exclude_legacy_cell_lines: Option<bool>,
    venue_tiers: Vec<String>,
    fields: Vec<String>,
    journals: Vec<String>,
    issue_types: Vec<String>,
    min_citations: Option<i32>,
    sort: Sort,
}

pub fn severities(input: Option<Vec<String>>, diagnostics: bool) -> Result<Vec<String>, ApiError> {
    let allowed: &[&str] = if diagnostics {
        &["critical", "high", "medium", "low"]
    } else {
        &["critical", "high"]
    };
    let values = input.unwrap_or_else(|| allowed.iter().map(|s| s.to_string()).collect());
    if values.is_empty() || values.iter().any(|s| !allowed.contains(&s.as_str())) {
        return Err(ApiError::BadRequest("Invalid severity selection"));
    }
    Ok(values)
}

#[derive(Serialize)]
pub struct Page {
    items: Vec<Item>,
    total: i64,
    page: i64,
    page_size: i64,
    total_pages: i64,
}

impl Filters {
    fn pagination(&self) -> (i64, i64, i64) {
        let page = self.page.unwrap_or(1).max(1);
        let size = self.page_size.unwrap_or(20).clamp(1, 100);
        (page, size, (page - 1).saturating_mul(size))
    }

    fn query<'a>(&'a self, select: &str, levels: &'a [String]) -> QueryBuilder<'a, Postgres> {
        let mut query = QueryBuilder::new(select.to_owned());
        query
            .push(JOIN)
            .push(" WHERE f.effective_verdict = 'confirmed' AND f.effective_severity = ANY(")
            .push_bind(levels)
            .push(")");
        if self.exclude_legacy_cell_lines.unwrap_or(true) {
            query.push(" AND f.issue_type <> 'legacy_cell_line'");
        }
        if self.only_novel {
            query.push(" AND p.is_novel_discovery");
        }
        if self.only_with_visuals {
            query.push(" AND f.has_visual_proof");
        }
        if self.only_outcome_changing {
            query.push(" AND f.conclusion_impact = 'changes_or_invalidates_outcome'");
        }
        if let Some(n) = self.min_citations {
            query.push(" AND p.citations >= ").push_bind(n);
        }
        for (column, values) in [
            (
                "p.impact_grade",
                self.impact_grades.as_deref().unwrap_or_default(),
            ),
            ("p.venue_tier", &self.venue_tiers),
            ("p.field_canonical", &self.fields),
            ("p.journal_canonical", &self.journals),
            ("f.issue_type", &self.issue_types),
        ] {
            if !values.is_empty() {
                query
                    .push(" AND ")
                    .push(column)
                    .push(" = ANY(")
                    .push_bind(values)
                    .push(")");
            }
        }
        let q = self.q.as_deref().unwrap_or_default().trim();
        if !q.is_empty() {
            let literal = q.replace('!', "!!").replace('%', "!%").replace('_', "!_");
            query
                .push(" AND (f.search_tsv @@ websearch_to_tsquery('english', ")
                .push_bind(q)
                .push(")");
            for col in ["f.paper_id", "p.title", "p.journal_canonical"] {
                query
                    .push(" OR ")
                    .push(col)
                    .push(" ILIKE ")
                    .push_bind(format!("%{literal}%"))
                    .push(" ESCAPE '!'");
            }
            query.push(")");
        }
        query
    }
}

pub async fn list(State(pool): State<PgPool>, Json(mut filters): Json<Filters>) -> Rpc<Page> {
    let levels = severities(
        filters.severities.take(),
        filters.include_author_diagnostics,
    )?;
    let (page, page_size, offset) = filters.pagination();
    let total: i64 = filters
        .query("SELECT count(*)", &levels)
        .build_query_scalar()
        .fetch_one(&pool)
        .await?;
    let order = match filters.sort {
        Sort::Impact => IMPACT,
        Sort::RealWorldImpact => {
            " ORDER BY p.impact_score DESC NULLS LAST, p.citations DESC, f.id DESC"
        }
        Sort::Citations => " ORDER BY p.citations DESC, f.id DESC",
        Sort::Newest => " ORDER BY f.created_at DESC, f.id DESC",
    };
    let items = filters
        .query(ITEMS, &levels)
        .push(order)
        .push(" LIMIT ")
        .push_bind(page_size)
        .push(" OFFSET ")
        .push_bind(offset)
        .build_query_as()
        .fetch_all(&pool)
        .await?;
    Ok(Json(Page {
        items,
        total,
        page,
        page_size,
        total_pages: total / page_size + i64::from(total % page_size != 0),
    }))
}

#[derive(Serialize, FromRow)]
struct Paper {
    #[serde(flatten)]
    #[sqlx(flatten)]
    summary: PaperSummary,
    authors: Value,
    journal_raw: String,
    gcs_prefix: Option<String>,
    pubpeer_checked_at: Option<DateTime<Utc>>,
    notice_details: Value,
    status: String,
    notes: Option<String>,
    created_at: DateTime<Utc>,
    updated_at: DateTime<Utc>,
}

#[derive(Serialize, FromRow)]
struct Finding {
    #[serde(flatten)]
    #[sqlx(flatten)]
    item: Item,
    auditor_agent: String,
    category_raw: String,
    initial_severity: String,
    initial_confidence: Option<f64>,
    evidence_json: Value,
    verification_script: Option<String>,
    verification_output: Option<String>,
    verification_sha256: Option<String>,
    cross_model_verified: bool,
    vlm_visual_verified: bool,
    updated_at: DateTime<Utc>,
}

#[derive(Serialize, FromRow)]
struct Review {
    id: i64,
    finding_id: i64,
    reviewer_agent: String,
    reviewer_model: String,
    verdict: String,
    final_severity: String,
    rationale: String,
    counter_checks_json: Value,
    created_at: DateTime<Utc>,
}

#[derive(Deserialize)]
pub struct FindingId {
    id: i64,
}
#[derive(Deserialize)]
pub struct PaperId {
    pmcid: String,
}

#[derive(Serialize)]
pub struct Detail {
    finding: Finding,
    paper: Paper,
    reviews: Vec<Review>,
    sibling_findings: Vec<Item>,
}

async fn parent(pool: &PgPool, pmcid: &str) -> Result<Paper, sqlx::Error> {
    sqlx::query_as("SELECT * FROM papers WHERE pmcid = $1")
        .bind(pmcid)
        .fetch_one(pool)
        .await
}

async fn related(
    pool: &PgPool,
    pmcid: &str,
    except: Option<i64>,
) -> Result<Vec<Item>, sqlx::Error> {
    sqlx::query_as(&format!(
        "{ITEMS}{JOIN} WHERE f.paper_id = $1 AND f.id IS DISTINCT FROM $2{IMPACT}"
    ))
    .bind(pmcid)
    .bind(except)
    .fetch_all(pool)
    .await
}

pub async fn detail(
    State(pool): State<PgPool>,
    Json(FindingId { id }): Json<FindingId>,
) -> Rpc<Detail> {
    let finding: Finding = sqlx::query_as(&format!("{ITEMS}, f.auditor_agent, f.category_raw, f.initial_severity,
        f.initial_confidence, f.evidence_json, f.verification_script, f.verification_output,
        f.verification_sha256, f.cross_model_verified, f.vlm_visual_verified, f.updated_at{JOIN} WHERE f.id = $1"))
        .bind(id).fetch_one(&pool).await?;
    let pmcid = &finding.item.finding.paper_id;
    let paper = parent(&pool, pmcid).await?;
    let sibling_findings = related(&pool, pmcid, Some(id)).await?;
    let reviews =
        sqlx::query_as("SELECT * FROM reviews WHERE finding_id = $1 ORDER BY created_at, id")
            .bind(id)
            .fetch_all(&pool)
            .await?;
    Ok(Json(Detail {
        finding,
        paper,
        reviews,
        sibling_findings,
    }))
}

#[derive(Serialize)]
pub struct Dossier {
    paper: Paper,
    headline_findings: Vec<Item>,
    author_diagnostics: Vec<Item>,
    inconsequential_findings: Vec<Item>,
}

pub async fn paper(
    State(pool): State<PgPool>,
    Json(PaperId { pmcid }): Json<PaperId>,
) -> Rpc<Dossier> {
    let paper = parent(&pool, &pmcid).await?;
    let (headline_findings, remaining): (Vec<_>, Vec<_>) = related(&pool, &pmcid, None)
        .await?
        .into_iter()
        .partition(|i| matches!(i.finding.effective_severity.as_str(), "critical" | "high"));
    let (author_diagnostics, inconsequential_findings) = remaining
        .into_iter()
        .partition(|i| matches!(i.finding.effective_severity.as_str(), "medium" | "low"));
    Ok(Json(Dossier {
        paper,
        headline_findings,
        author_diagnostics,
        inconsequential_findings,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn page_limits_and_defaults() {
        let request: Filters = serde_json::from_str("{}").unwrap();
        assert_eq!(request.pagination(), (1, 20, 0));
        assert_eq!(severities(None, false).unwrap(), ["critical", "high"]);
        assert!(severities(Some(vec!["low".into()]), false).is_err());
        let request: Filters = serde_json::from_value(json!({"page":3,"page_size":500})).unwrap();
        assert_eq!(request.pagination(), (3, 100, 200));
        let response = Page {
            items: vec![],
            total: 0,
            page: 1,
            page_size: 20,
            total_pages: 0,
        };
        assert_eq!(
            serde_json::to_value(response).unwrap(),
            json!({"items":[],"total":0,"page":1,"page_size":20,"total_pages":0})
        );
    }

    #[test]
    fn grade_filter_applies_to_both_queries() {
        let filters: Filters =
            serde_json::from_value(json!({"impact_grades":["S","A"], "sort":"real_world_impact"}))
                .unwrap();
        assert!(matches!(filters.sort, Sort::RealWorldImpact));
        let levels = severities(None, false).unwrap();
        for select in ["SELECT count(*)", ITEMS] {
            assert!(
                filters
                    .query(select, &levels)
                    .sql()
                    .contains("p.impact_grade = ANY($2)")
            );
            assert!(
                !Filters::default()
                    .query(select, &levels)
                    .sql()
                    .contains("p.impact_grade = ANY")
            );
        }
    }

    #[test]
    fn untrusted_values_are_bound() {
        let filters: Filters = serde_json::from_value(
            json!({"q":"';DROP TABLE papers","journals":["unsafe"], "only_novel":true}),
        )
        .unwrap();
        let levels = severities(None, false).unwrap();
        let query = filters.query(ITEMS, &levels);
        let sql = query.sql();
        assert!(
            sql.contains("search_tsv")
                && sql.contains("legacy_cell_line")
                && sql.contains("AND p.is_novel_discovery")
        );
        assert!(!sql.contains("DROP") && !sql.contains("unsafe"));
    }
}
