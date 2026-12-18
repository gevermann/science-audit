use crate::{
    ApiError, AppState, RawJson, cache::get_or_load_swr, json_response_cached,
    ratelimit::extract_client_ip,
};
use axum::{
    Json,
    extract::{RawQuery, State},
    http::HeaderMap,
};
use bytes::Bytes;
use chrono::{DateTime, Utc};
use science_audit_core::{FindingListItem, PaperSummary};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sqlx::{FromRow, PgPool, Postgres, QueryBuilder};
use std::time::Duration;

const MAX_PAGE: i64 = 500;
const MAX_QUERY_CHARS: usize = 120;
const MAX_FILTER_ITEMS: usize = 20;

const CACHE_CORE_HEADER: &str = "public, max-age=60, s-maxage=300, stale-while-revalidate=3600";
const CACHE_LIST_HEADER: &str = "public, max-age=30, s-maxage=300, stale-while-revalidate=600";
const CACHE_SEARCH_HEADER: &str = "public, max-age=30, s-maxage=120, stale-while-revalidate=300";
const CACHE_DETAIL_HEADER: &str = "public, max-age=60, s-maxage=600, stale-while-revalidate=3600";

// Omit the large p.impact_evidence JSONB blob on list/overview/sibling rows;
// full impact_evidence is loaded on the parent paper object in findings.get / papers.get.
const ITEM_COLUMNS: &str = "f.id, f.paper_id, p.title AS paper_title, p.doi AS paper_doi,
    p.journal_canonical, p.venue_tier, p.field_canonical, p.year, p.citations,
    p.is_on_pubpeer, p.pubpeer_url, p.pubpeer_comment_count, p.is_retracted, p.is_novel_discovery,
    p.impact_clinical, p.impact_industry, p.impact_academic, p.impact_public,
    p.impact_score, p.impact_grade, p.impact_summary, '{}'::jsonb AS impact_evidence, p.impact_graded_at,
    f.category_canonical, f.issue_type, f.conclusion_impact, f.effective_severity,
    f.effective_verdict, f.title, f.summary, f.lay_title, f.lay_summary, f.lay_what_happened,
    f.lay_why_it_matters, f.visual_proofs, f.has_visual_proof, f.created_at,
    p.has_correction, p.has_expression_of_concern,
    CASE WHEN p.has_correction THEN f.evidence_json #>> '{reader_brief,correction_status}' END AS correction_status,
    CASE WHEN f.has_visual_proof THEN f.evidence_json #> '{reader_brief,image_compare}' END AS image_compare,
    f.evidence_json #> '{reader_brief,explainer_spec}' AS explainer_spec";
const JOIN: &str = " FROM findings f JOIN papers p ON f.paper_id = p.pmcid";
const PUBLIC_FINDING_FILTER: &str = "f.effective_verdict = 'confirmed' AND f.effective_severity IN ('critical', 'high') AND f.issue_type <> 'legacy_cell_line'";
// The aggregate always returns one row, regardless of how many studies are linked.
const IMPACT_JOIN: &str = "
    CROSS JOIN LATERAL (
        SELECT GREATEST(COALESCE(p.impact_score, 0), COALESCE(MAX(lp.impact_score), 0)) AS effective_impact
        FROM finding_papers fp JOIN papers lp ON lp.pmcid = fp.paper_id
        WHERE fp.finding_id = f.id
    ) AS linked";
const IMPACT_SCORE: &str = "(
    CASE f.effective_severity
        WHEN 'critical' THEN 65.0
        WHEN 'high' THEN 25.0
        WHEN 'medium' THEN 10.0
        WHEN 'low' THEN 4.0
        ELSE 0.0
    END
    + CASE f.issue_type
        WHEN 'synthetic_or_prng_data' THEN 16.0
        WHEN 'cross_paper_image_reuse' THEN 10.0
        WHEN 'unexplained_image_duplication' THEN 6.0
        WHEN 'vector_or_data_duplication' THEN 6.0
        WHEN 'impossible_statistics' THEN 3.0
        ELSE 0.0
    END
    + CASE f.conclusion_impact
        WHEN 'changes_or_invalidates_outcome' THEN 8.0
        WHEN 'undermines_key_figure' THEN 4.0
        ELSE 0.0
    END
    + linked.effective_impact * 0.45
    + CASE
        WHEN p.venue_tier = 'flagship'
            OR p.journal_canonical IN (
                'Nature','Science','Cell','The Lancet','NEJM','New England Journal of Medicine',
                'JAMA','BMJ','The BMJ','Nature Medicine','Nature Biotechnology','Nature Immunology',
                'Nature Methods','Nature Microbiology','Nature Aging','Nature Genetics','Nat Genet',
                'Nature Cell Biology','Nature Neuroscience','Nature Structural & Molecular Biology',
                'Nature Biomedical Engineering','Nature Nanotechnology','Cancer Cell','Cell Metabolism',
                'Immunity','Neuron','The Lancet Oncology','Lancet Oncology',
                'The Lancet Infectious Diseases','Lancet Infectious Diseases','Circulation',
                'European Heart Journal','Journal of Hepatology','Gastroenterology','Gut','Hepatology'
            ) THEN 20.0
        WHEN p.venue_tier = 'leading_specialty'
            OR p.journal_canonical IN ('Nature Communications','Nat Commun','Science Advances','PNAS','eLife')
            THEN 14.0
        ELSE 0.0
    END
    + LEAST(18.0, LN(1.0 + GREATEST(COALESCE(p.citations, 0), 0)) * 3.0)
    + CASE WHEN p.is_novel_discovery THEN 10.0 ELSE 0.0 END
    - CASE WHEN p.is_retracted THEN 15.0 ELSE 0.0 END
    + CASE WHEN f.has_visual_proof THEN 2.0 ELSE 0.0 END
    + CASE WHEN f.cross_model_verified THEN 3.0 ELSE 0.0 END
)";
const IMPACT: &str =
    " ORDER BY (f.effective_severity = 'critical') DESC, linked.effective_impact DESC,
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
    has_correction: bool,
    has_expression_of_concern: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    correction_status: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    image_compare: Option<Value>,
    // Data-driven Stage-4 explainer (web DynamicExplainerSpec), validated client-side.
    #[serde(skip_serializing_if = "Option::is_none")]
    explainer_spec: Option<Value>,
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
    confirmed_findings: i64,
    featured_findings: Vec<Item>,
}

pub async fn pipeline(State(state): State<AppState>) -> RawJson {
    let pool = state.pool.clone();
    let ttl = Duration::from_secs(45);
    let bytes = get_or_load_swr(
        &state.cache.core,
        "rpc:stats.pipeline",
        ttl,
        ttl,
        move || async move {
            let json = sqlx::query_scalar::<_, String>(include_str!("pipeline.sql"))
                .fetch_one(&pool)
                .await?;
            Ok::<Bytes, ApiError>(Bytes::from(json))
        },
    )
    .await?;
    Ok(json_response_cached(bytes, "no-store"))
}

pub async fn overview_bytes(state: &AppState) -> Result<Bytes, ApiError> {
    const KEY: &str = "rpc:stats.overview";
    let pool = state.pool.clone();
    get_or_load_swr(
        &state.cache.core,
        KEY,
        Duration::from_secs(120),
        Duration::from_secs(900),
        move || async move {
            let counts_fut =
                sqlx::query_as::<_, Counts>(include_str!("overview.sql")).fetch_one(&pool);
            let featured_sql = format!(
                "SELECT * FROM (
                    SELECT DISTINCT ON (f.paper_id)
                        {ITEM_COLUMNS}, {IMPACT_SCORE} AS _rank_score
                    {JOIN}{IMPACT_JOIN}
                    WHERE f.effective_verdict = 'confirmed'
                    AND f.effective_severity IN ('critical', 'high')
                    AND f.issue_type <> 'legacy_cell_line'
                    AND f.has_visual_proof
                    ORDER BY f.paper_id, _rank_score DESC, f.id DESC
                ) AS featured
                ORDER BY _rank_score DESC, citations DESC, id DESC LIMIT 6"
            );
            let featured_fut = sqlx::query_as::<_, Item>(&featured_sql).fetch_all(&pool);
            let (counts, featured_findings) = tokio::try_join!(counts_fut, featured_fut)?;
            Ok(Bytes::from(
                serde_json::to_vec(&Overview {
                    // The homepage and its social image share the same public total
                    // of confirmed critical findings (critical + high in DB, excluding legacy cell lines).
                    confirmed_findings: counts.confirmed_critical + counts.confirmed_high,
                    counts,
                    featured_findings,
                })
                .unwrap_or_else(|_| b"{}".to_vec()),
            ))
        },
    )
    .await
}

pub async fn overview(State(state): State<AppState>) -> RawJson {
    Ok(json_response_cached(
        overview_bytes(&state).await?,
        CACHE_CORE_HEADER,
    ))
}

#[derive(Default, Deserialize, Serialize, Clone, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Sort {
    #[default]
    Impact,
    RealWorldImpact,
    Citations,
    Newest,
}

#[derive(Default, Deserialize, Serialize)]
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

pub fn severities(input: Option<Vec<String>>, _diagnostics: bool) -> Result<Vec<String>, ApiError> {
    let allowed: &[&str] = &["critical", "high"];
    let mut values = input.unwrap_or_else(|| allowed.iter().map(|s| s.to_string()).collect());
    if values.is_empty() || values.iter().any(|s| !allowed.contains(&s.as_str())) {
        return Err(ApiError::BadRequest("Invalid severity selection"));
    }
    values.sort();
    values.dedup();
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

fn normalize_vec(v: &mut Vec<String>) {
    v.retain(|s| !s.trim().is_empty());
    v.sort();
    v.dedup();
    v.truncate(MAX_FILTER_ITEMS);
}

fn parse_bool(raw: &str) -> Result<bool, ApiError> {
    match raw {
        "1" | "true" | "TRUE" | "True" => Ok(true),
        "0" | "false" | "FALSE" | "False" => Ok(false),
        _ => Err(ApiError::BadRequest("Invalid boolean parameter")),
    }
}

impl Filters {
    fn normalize(&mut self) {
        if let Some(q) = self.q.take() {
            let trimmed: String = q.trim().chars().take(MAX_QUERY_CHARS).collect();
            if !trimmed.is_empty() {
                self.q = Some(trimmed);
            }
        }
        if let Some(grades) = self.impact_grades.as_mut() {
            normalize_vec(grades);
            if grades.is_empty() {
                self.impact_grades = None;
            }
        }
        normalize_vec(&mut self.venue_tiers);
        normalize_vec(&mut self.fields);
        normalize_vec(&mut self.journals);
        normalize_vec(&mut self.issue_types);
    }

    fn has_search(&self) -> bool {
        self.q.as_deref().is_some_and(|q| !q.trim().is_empty())
    }

    fn is_default(&self, levels: &[String], page: i64, page_size: i64) -> bool {
        page == 1
            && page_size == 20
            && levels == ["critical", "high"]
            && !self.include_author_diagnostics
            && !self.only_novel
            && !self.only_with_visuals
            && !self.only_outcome_changing
            && self.exclude_legacy_cell_lines.unwrap_or(true)
            && self.q.is_none()
            && self.impact_grades.is_none()
            && self.venue_tiers.is_empty()
            && self.fields.is_empty()
            && self.journals.is_empty()
            && self.issue_types.is_empty()
            && self.min_citations.is_none()
            && self.sort == Sort::Impact
    }

    pub fn from_raw_query(raw: Option<&str>) -> Result<Self, ApiError> {
        let mut f = Filters::default();
        let Some(raw) = raw else {
            return Ok(f);
        };
        let mut severities_acc: Vec<String> = Vec::new();
        let mut grades_acc: Vec<String> = Vec::new();
        for (k, v) in form_urlencoded::parse(raw.as_bytes()) {
            let v_str = v.into_owned();
            if v_str.is_empty() {
                continue;
            }
            match k.as_ref() {
                "page" => {
                    f.page = Some(
                        v_str
                            .parse::<i64>()
                            .map_err(|_| ApiError::BadRequest("Invalid page"))?,
                    );
                }
                "page_size" => {
                    f.page_size = Some(
                        v_str
                            .parse::<i64>()
                            .map_err(|_| ApiError::BadRequest("Invalid page_size"))?,
                    );
                }
                "q" => f.q = Some(v_str),
                "sort" => {
                    f.sort = match v_str.as_str() {
                        "impact" => Sort::Impact,
                        "real_world_impact" => Sort::RealWorldImpact,
                        "citations" => Sort::Citations,
                        "newest" => Sort::Newest,
                        _ => return Err(ApiError::BadRequest("Invalid sort")),
                    };
                }
                "include_author_diagnostics" => f.include_author_diagnostics = parse_bool(&v_str)?,
                "only_novel" => f.only_novel = parse_bool(&v_str)?,
                "only_with_visuals" => f.only_with_visuals = parse_bool(&v_str)?,
                "only_outcome_changing" => f.only_outcome_changing = parse_bool(&v_str)?,
                "exclude_legacy_cell_lines" => {
                    f.exclude_legacy_cell_lines = Some(parse_bool(&v_str)?)
                }
                "min_citations" => {
                    f.min_citations = Some(
                        v_str
                            .parse::<i32>()
                            .map_err(|_| ApiError::BadRequest("Invalid min_citations"))?,
                    );
                }
                "severities" => severities_acc.push(v_str),
                "impact_grades" => grades_acc.push(v_str),
                "venue_tiers" => f.venue_tiers.push(v_str),
                "fields" => f.fields.push(v_str),
                "journals" => f.journals.push(v_str),
                "issue_types" => f.issue_types.push(v_str),
                _ => return Err(ApiError::BadRequest("Unknown filter parameter")),
            }
        }
        if !severities_acc.is_empty() {
            f.severities = Some(severities_acc);
        }
        if !grades_acc.is_empty() {
            f.impact_grades = Some(grades_acc);
        }
        Ok(f)
    }

    fn pagination(&self) -> (i64, i64, i64) {
        let page = self.page.unwrap_or(1).clamp(1, MAX_PAGE);
        let size = self.page_size.unwrap_or(20).clamp(1, 100);
        (page, size, (page - 1).saturating_mul(size))
    }

    fn query<'a>(&'a self, select: &str, levels: &'a [String]) -> QueryBuilder<'a, Postgres> {
        let mut query = QueryBuilder::new(select.to_owned());
        query
            .push(" WHERE f.effective_verdict = 'confirmed' AND f.effective_severity = ANY(")
            .push_bind(levels)
            .push(")");
        query.push(" AND f.issue_type <> 'legacy_cell_line'");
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
            // Primary studies participate in this search via the synced primary link too.
            query
                .push(" OR p.journal_canonical ILIKE ")
                .push_bind(format!("%{literal}%"))
                .push(
                    " ESCAPE '!' OR EXISTS (SELECT 1 FROM finding_papers fp
                    JOIN papers lp ON lp.pmcid = fp.paper_id
                    WHERE fp.finding_id = f.id AND (",
                );
            let mut matches = query.separated(" OR ");
            for col in ["fp.paper_id", "lp.title", "lp.doi"] {
                matches
                    .push(col)
                    .push_unseparated(" ILIKE ")
                    .push_bind_unseparated(format!("%{literal}%"))
                    .push_unseparated(" ESCAPE '!'");
            }
            query.push(")))");
        }
        query
    }

    fn list_query<'a>(
        &'a self,
        levels: &'a [String],
        page_size: i64,
        offset: i64,
    ) -> QueryBuilder<'a, Postgres> {
        let inner_select = format!(
            "SELECT * FROM (SELECT DISTINCT ON (f.paper_id) \
            {ITEM_COLUMNS}, linked.effective_impact, {IMPACT_SCORE} AS _rank_score{JOIN}{IMPACT_JOIN}"
        );
        let mut query = self.query(&inner_select, levels);
        match self.sort {
            Sort::Newest => {
                query.push(" ORDER BY f.paper_id, f.created_at DESC, f.id DESC");
            }
            _ => {
                query.push(" ORDER BY f.paper_id, _rank_score DESC, f.id DESC");
            }
        }
        let outer_order = match self.sort {
            Sort::Impact => " ORDER BY _rank_score DESC, citations DESC, id DESC",
            Sort::RealWorldImpact => {
                " ORDER BY effective_impact DESC, _rank_score DESC, citations DESC, id DESC"
            }
            Sort::Citations => " ORDER BY citations DESC, _rank_score DESC, id DESC",
            Sort::Newest => " ORDER BY created_at DESC, id DESC",
        };
        query
            .push(") AS deduped")
            .push(outer_order)
            .push(" LIMIT ")
            .push_bind(page_size)
            .push(" OFFSET ")
            .push_bind(offset);
        query
    }
}

async fn execute_list_query(
    pool: &PgPool,
    filters: &Filters,
    levels: &[String],
    page: i64,
    page_size: i64,
    offset: i64,
) -> Result<Bytes, ApiError> {
    let mut count_q = filters.query(&format!("SELECT count(DISTINCT f.paper_id){JOIN}"), levels);
    let mut items_q = filters.list_query(levels, page_size, offset);
    let (total, items): (i64, Vec<Item>) = tokio::try_join!(
        count_q.build_query_scalar().fetch_one(pool),
        items_q.build_query_as().fetch_all(pool),
    )?;
    Ok(Bytes::from(
        serde_json::to_vec(&Page {
            items,
            total,
            page,
            page_size,
            total_pages: total / page_size + i64::from(total % page_size != 0),
        })
        .unwrap_or_else(|_| b"{}".to_vec()),
    ))
}

pub async fn list_bytes(
    state: &AppState,
    mut filters: Filters,
    client_ip: Option<&str>,
) -> Result<Bytes, ApiError> {
    filters.normalize();
    let levels = severities(
        filters.severities.take(),
        filters.include_author_diagnostics,
    )?;
    let (page, page_size, offset) = filters.pagination();

    if filters.is_default(&levels, page, page_size) {
        const DEFAULT_KEY: &str = "rpc:findings.list:default";
        let pool = state.pool.clone();
        return get_or_load_swr(
            &state.cache.core,
            DEFAULT_KEY,
            Duration::from_secs(60),
            Duration::from_secs(900),
            move || async move {
                execute_list_query(&pool, &filters, &levels, page, page_size, offset).await
            },
        )
        .await;
    }

    let q_lower = filters
        .q
        .as_deref()
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();
    let mut key_filters = Filters {
        q: if q_lower.is_empty() {
            None
        } else {
            Some(q_lower)
        },
        ..filters
    };
    let cache_key = format!(
        "rpc:findings.list:v3:{}:{}:{}:{}:{}",
        page,
        page_size,
        levels.join(","),
        serde_json::to_string(&key_filters).unwrap_or_default(),
        key_filters.exclude_legacy_cell_lines.unwrap_or(true)
    );
    // Restore original case only if needed (ILIKE and tsquery are case-insensitive anyway).
    if let Some(hit) = state.cache.queries.get(&cache_key) {
        return Ok(hit);
    }

    // Protect Cloud SQL against single-IP cache-busting search floods.
    if key_filters.has_search() {
        if let Some(ip) = client_ip {
            if let Err(retry) = state.expensive_limiter.check(ip, 1.0) {
                return Err(ApiError::RateLimited(retry));
            }
        }
    }

    let pool = state.pool.clone();
    let ttl = if key_filters.has_search() {
        Duration::from_secs(120)
    } else {
        Duration::from_secs(90)
    };
    key_filters.page = Some(page);
    key_filters.page_size = Some(page_size);
    state
        .cache
        .queries
        .get_or_try_load(&cache_key, ttl, ttl, move || async move {
            execute_list_query(&pool, &key_filters, &levels, page, page_size, offset).await
        })
        .await
}

pub async fn default_list_bytes(state: &AppState) -> Result<Bytes, ApiError> {
    list_bytes(state, Filters::default(), None).await
}

pub async fn list(
    State(state): State<AppState>,
    headers: HeaderMap,
    Json(filters): Json<Filters>,
) -> RawJson {
    let ip = extract_client_ip(&headers, state.trusted_proxy_hops);
    let is_search = filters.has_search();
    let bytes = list_bytes(&state, filters, Some(&ip)).await?;
    Ok(json_response_cached(
        bytes,
        if is_search {
            CACHE_SEARCH_HEADER
        } else {
            CACHE_LIST_HEADER
        },
    ))
}

pub async fn list_get(
    State(state): State<AppState>,
    headers: HeaderMap,
    RawQuery(raw): RawQuery,
) -> RawJson {
    let filters = Filters::from_raw_query(raw.as_deref())?;
    let ip = extract_client_ip(&headers, state.trusted_proxy_hops);
    let is_search = filters.has_search();
    let bytes = list_bytes(&state, filters, Some(&ip)).await?;
    Ok(json_response_cached(
        bytes,
        if is_search {
            CACHE_SEARCH_HEADER
        } else {
            CACHE_LIST_HEADER
        },
    ))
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
struct LinkedPaper {
    #[serde(flatten)]
    #[sqlx(flatten)]
    summary: PaperSummary,
    authors: Value,
    notice_details: Value,
    role: String,
    figure_ref: String,
    #[sqlx(rename = "link_notes")]
    notes: String,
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
    linked_papers: Vec<LinkedPaper>,
    reviews: Vec<Review>,
    sibling_findings: Vec<Item>,
}

pub fn is_valid_pmcid(pmcid: &str) -> bool {
    !pmcid.is_empty()
        && pmcid.len() <= 32
        && pmcid
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_' || b == b'.')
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
        "SELECT {ITEM_COLUMNS}{JOIN}{IMPACT_JOIN}
         WHERE EXISTS (SELECT 1 FROM finding_papers fp
                       WHERE fp.finding_id = f.id AND fp.paper_id = $1)
           AND f.id IS DISTINCT FROM $2
           AND {PUBLIC_FINDING_FILTER}{IMPACT}"
    ))
    .bind(pmcid)
    .bind(except)
    .fetch_all(pool)
    .await
}

pub async fn detail_bytes(state: &AppState, id: i64) -> Result<Bytes, ApiError> {
    if id <= 0 {
        return Err(ApiError::Database(sqlx::Error::RowNotFound));
    }
    let cache_key = format!("rpc:findings.get:{id}");
    if state.cache.negative.contains(&cache_key) {
        return Err(ApiError::Database(sqlx::Error::RowNotFound));
    }
    let pool = state.pool.clone();
    let neg = state.cache.negative.clone();
    let neg_key = cache_key.clone();
    state
        .cache
        .entities
        .get_or_try_load(
            &cache_key,
            Duration::from_secs(180),
            Duration::from_secs(600),
            move || async move {
                let finding_res: Result<Finding, sqlx::Error> = sqlx::query_as(&format!(
                    "SELECT {ITEM_COLUMNS}, f.auditor_agent, f.category_raw, f.initial_severity,
                    f.initial_confidence, f.evidence_json, f.verification_script, f.verification_output,
                    f.verification_sha256, f.cross_model_verified, f.vlm_visual_verified, f.updated_at{JOIN}
                    WHERE f.id = $1 AND {PUBLIC_FINDING_FILTER}"
                ))
                .bind(id)
                .fetch_one(&pool)
                .await;
                let finding = match finding_res {
                    Ok(f) => f,
                    Err(sqlx::Error::RowNotFound) => {
                        neg.insert(neg_key, Duration::from_secs(60));
                        return Err(ApiError::Database(sqlx::Error::RowNotFound));
                    }
                    Err(e) => return Err(ApiError::Database(e)),
                };
                let pmcid = finding.item.finding.paper_id.clone();
                let (paper, linked_papers, sibling_findings, reviews) = tokio::try_join!(
                    parent(&pool, &pmcid),
                    sqlx::query_as::<_, LinkedPaper>(
                        "SELECT p.*, fp.role, fp.figure_ref, fp.notes AS link_notes
                         FROM finding_papers fp JOIN papers p ON p.pmcid = fp.paper_id
                         WHERE fp.finding_id = $1
                         ORDER BY (fp.role = 'primary') DESC, p.impact_score DESC NULLS LAST,
                                  p.year DESC NULLS LAST, fp.paper_id"
                    )
                    .bind(id)
                    .fetch_all(&pool),
                    related(&pool, &pmcid, Some(id)),
                    sqlx::query_as::<_, Review>(
                        "SELECT * FROM reviews WHERE finding_id = $1 ORDER BY created_at, id"
                    )
                    .bind(id)
                    .fetch_all(&pool),
                )?;
                Ok(Bytes::from(
                    serde_json::to_vec(&Detail {
                        finding,
                        paper,
                        linked_papers,
                        reviews,
                        sibling_findings,
                    })
                    .unwrap_or_else(|_| b"{}".to_vec()),
                ))
            },
        )
        .await
}

pub async fn detail(
    State(state): State<AppState>,
    Json(FindingId { id }): Json<FindingId>,
) -> RawJson {
    Ok(json_response_cached(
        detail_bytes(&state, id).await?,
        CACHE_DETAIL_HEADER,
    ))
}

pub async fn detail_get(State(state): State<AppState>, RawQuery(raw): RawQuery) -> RawJson {
    let mut id: Option<i64> = None;
    if let Some(raw) = raw {
        for (k, v) in form_urlencoded::parse(raw.as_bytes()) {
            if k == "id" {
                id = Some(
                    v.parse::<i64>()
                        .map_err(|_| ApiError::BadRequest("Invalid id"))?,
                );
            }
        }
    }
    let id = id.ok_or(ApiError::BadRequest("Missing id"))?;
    Ok(json_response_cached(
        detail_bytes(&state, id).await?,
        CACHE_DETAIL_HEADER,
    ))
}

#[derive(Serialize)]
pub struct Dossier {
    paper: Paper,
    headline_findings: Vec<Item>,
    author_diagnostics: Vec<Item>,
    inconsequential_findings: Vec<Item>,
}

pub async fn paper_bytes(state: &AppState, pmcid: &str) -> Result<Bytes, ApiError> {
    if !is_valid_pmcid(pmcid) {
        return Err(ApiError::Database(sqlx::Error::RowNotFound));
    }
    let cache_key = format!("rpc:papers.get:{pmcid}");
    if state.cache.negative.contains(&cache_key) {
        return Err(ApiError::Database(sqlx::Error::RowNotFound));
    }
    let pool = state.pool.clone();
    let neg = state.cache.negative.clone();
    let neg_key = cache_key.clone();
    let pmcid_owned = pmcid.to_owned();
    state
        .cache
        .entities
        .get_or_try_load(
            &cache_key,
            Duration::from_secs(180),
            Duration::from_secs(600),
            move || async move {
                let res = tokio::try_join!(
                    parent(&pool, &pmcid_owned),
                    related(&pool, &pmcid_owned, None),
                );
                let (paper, all_related) = match res {
                    Ok((paper, all_related)) if !all_related.is_empty() => (paper, all_related),
                    Ok(_) | Err(sqlx::Error::RowNotFound) => {
                        neg.insert(neg_key, Duration::from_secs(60));
                        return Err(ApiError::Database(sqlx::Error::RowNotFound));
                    }
                    Err(e) => return Err(ApiError::Database(e)),
                };
                let (headline_findings, remaining): (Vec<_>, Vec<_>) = all_related
                    .into_iter()
                    .partition(|i| {
                        matches!(i.finding.effective_severity.as_str(), "critical" | "high")
                    });
                let (author_diagnostics, inconsequential_findings) = remaining
                    .into_iter()
                    .partition(|i| {
                        matches!(i.finding.effective_severity.as_str(), "medium" | "low")
                    });
                Ok(Bytes::from(
                    serde_json::to_vec(&Dossier {
                        paper,
                        headline_findings,
                        author_diagnostics,
                        inconsequential_findings,
                    })
                    .unwrap_or_else(|_| b"{}".to_vec()),
                ))
            },
        )
        .await
}

pub async fn paper(
    State(state): State<AppState>,
    Json(PaperId { pmcid }): Json<PaperId>,
) -> RawJson {
    Ok(json_response_cached(
        paper_bytes(&state, &pmcid).await?,
        CACHE_DETAIL_HEADER,
    ))
}

pub async fn paper_get(State(state): State<AppState>, RawQuery(raw): RawQuery) -> RawJson {
    let mut pmcid: Option<String> = None;
    if let Some(raw) = raw {
        for (k, v) in form_urlencoded::parse(raw.as_bytes()) {
            if k == "pmcid" {
                pmcid = Some(v.into_owned());
            }
        }
    }
    let pmcid = pmcid
        .filter(|s| !s.is_empty())
        .ok_or(ApiError::BadRequest("Missing pmcid"))?;
    Ok(json_response_cached(
        paper_bytes(&state, &pmcid).await?,
        CACHE_DETAIL_HEADER,
    ))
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
        assert!(severities(Some(vec!["medium".into()]), true).is_err());
        assert!(severities(Some(vec!["low".into()]), true).is_err());
        assert!(PUBLIC_FINDING_FILTER.contains("effective_verdict = 'confirmed'"));
        assert!(PUBLIC_FINDING_FILTER.contains("effective_severity IN ('critical', 'high')"));
        assert!(PUBLIC_FINDING_FILTER.contains("issue_type <> 'legacy_cell_line'"));
        let request: Filters =
            serde_json::from_value(json!({"page":3,"page_size":500})).unwrap();
        assert_eq!(request.pagination(), (3, 100, 200));
        let deep: Filters = serde_json::from_value(json!({"page":999999})).unwrap();
        assert_eq!(deep.pagination().0, MAX_PAGE);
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
    fn parses_get_query_parameters_including_commas() {
        let f = Filters::from_raw_query(Some(
            "page=2&sort=citations&impact_grades=S&impact_grades=A&journals=Nature%2C+Medicine&only_with_visuals=1&q=myeloma",
        ))
        .unwrap();
        assert_eq!(f.page, Some(2));
        assert!(matches!(f.sort, Sort::Citations));
        assert_eq!(f.impact_grades.unwrap(), vec!["S", "A"]);
        assert_eq!(f.journals, vec!["Nature, Medicine"]);
        assert!(f.only_with_visuals);
        assert_eq!(f.q.as_deref(), Some("myeloma"));
    }

    #[test]
    fn grade_filter_applies_to_both_queries() {
        let filters: Filters =
            serde_json::from_value(json!({"impact_grades":["S","A"], "sort":"real_world_impact"}))
                .unwrap();
        assert!(matches!(filters.sort, Sort::RealWorldImpact));
        let levels = severities(None, false).unwrap();
        for select in ["SELECT count(*)", "SELECT f.id"] {
            let select = format!("{select}{JOIN}");
            assert!(
                filters
                    .query(&select, &levels)
                    .sql()
                    .contains("p.impact_grade = ANY($2)")
            );
            assert!(
                !Filters::default()
                    .query(&select, &levels)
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
        let query = filters.query(&format!("SELECT f.id{JOIN}"), &levels);
        let sql = query.sql();
        assert!(
            sql.contains("search_tsv")
                && sql.contains("legacy_cell_line")
                && sql.contains("AND p.is_novel_discovery")
        );
        assert!(sql.contains("EXISTS (SELECT 1 FROM finding_papers"));
        assert!(sql.contains("lp.doi ILIKE"));
        assert!(!sql.contains("DROP") && !sql.contains("unsafe"));
    }

    #[test]
    fn list_deduplicates_one_finding_per_paper_and_ranks_by_composite_score() {
        let filters = Filters::default();
        let levels = severities(None, false).unwrap();
        let count_sql = filters.query(&format!("SELECT count(DISTINCT f.paper_id){JOIN}"), &levels);
        assert!(count_sql.sql().contains("count(DISTINCT f.paper_id)"));
        let list_sql = filters.list_query(&levels, 20, 0);
        let sql = list_sql.sql();
        assert!(sql.contains("SELECT DISTINCT ON (f.paper_id)"));
        assert!(sql.contains("MAX(lp.impact_score)"));
        assert!(sql.contains("linked.effective_impact * 0.45"));
        assert!(sql.contains("changes_or_invalidates_outcome"));
        assert!(sql.contains("synthetic_or_prng_data"));
        assert!(sql.contains("ORDER BY _rank_score DESC, citations DESC, id DESC"));
    }
}
