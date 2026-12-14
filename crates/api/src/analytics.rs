use crate::{Rpc, findings::severities};
use axum::{Json, extract::State};
use serde::{Deserialize, Serialize};
use sqlx::{FromRow, PgPool};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    severities: Option<Vec<String>>,
    exclude_legacy_cell_lines: Option<bool>,
}

#[derive(Deserialize, Serialize)]
struct Field {
    field: String,
    papers: i64,
    critical_count: i64,
    high_count: i64,
    total_citations: i64,
    novel_papers: i64,
    diagnostic_count: i64,
}
#[derive(Deserialize, Serialize)]
struct Journal {
    journal: String,
    venue_tier: String,
    papers: i64,
    critical_count: i64,
    high_count: i64,
    total_citations: i64,
}
#[derive(Deserialize, Serialize)]
struct Venue {
    venue_tier: String,
    papers: i64,
    findings: i64,
    total_citations: i64,
}
#[derive(Deserialize, Serialize)]
struct Issue {
    issue_type: String,
    findings: i64,
    papers: i64,
    with_visuals: i64,
}
#[derive(Deserialize, Serialize)]
struct Impact {
    conclusion_impact: String,
    findings: i64,
    papers: i64,
}
#[derive(Deserialize, Serialize)]
struct Bucket {
    bucket: String,
    papers: i64,
    findings: i64,
}
#[derive(Deserialize, Serialize)]
struct Year {
    year: i32,
    papers: i64,
    critical_count: i64,
    high_count: i64,
}
#[derive(Deserialize, Serialize)]
struct Novelty {
    checked_papers: i64,
    novel_papers: i64,
    on_pubpeer_papers: i64,
    retracted_papers: i64,
    unchecked_papers: i64,
}

#[derive(Deserialize, Serialize)]
struct Grade {
    grade: String,
    papers: i64,
    critical_count: i64,
    high_count: i64,
    total_citations: i64,
    avg_clinical: Option<f64>,
    avg_industry: Option<f64>,
    avg_academic: Option<f64>,
    avg_public: Option<f64>,
}

#[derive(Deserialize, Serialize)]
struct ImpactPaper {
    pmcid: String,
    title: String,
    journal_canonical: String,
    year: Option<i32>,
    citations: i32,
    impact_grade: Option<String>,
    impact_score: Option<f64>,
    impact_clinical: Option<i16>,
    impact_industry: Option<i16>,
    impact_academic: Option<i16>,
    impact_public: Option<i16>,
    impact_summary: Option<String>,
    critical_count: i64,
    high_count: i64,
    is_novel_discovery: Option<bool>,
}

#[derive(FromRow, Serialize)]
pub struct Concentration {
    #[sqlx(json)]
    by_impact_grade: Vec<Grade>,
    #[sqlx(json)]
    top_real_world_impact_papers: Vec<ImpactPaper>,
    #[sqlx(json)]
    by_field: Vec<Field>,
    #[sqlx(json)]
    by_journal: Vec<Journal>,
    #[sqlx(json)]
    by_venue_tier: Vec<Venue>,
    #[sqlx(json)]
    by_issue_type: Vec<Issue>,
    #[sqlx(json)]
    by_conclusion_impact: Vec<Impact>,
    #[sqlx(json)]
    by_citation_bucket: Vec<Bucket>,
    #[sqlx(json)]
    by_year: Vec<Year>,
    #[sqlx(json)]
    novelty_summary: Novelty,
}

impl Selection {
    fn levels(self) -> Result<Vec<String>, crate::ApiError> {
        // The explorer accepts explicit diagnostics, but opens on the headline feed.
        let explicit = self.severities.is_some();
        severities(self.severities, explicit)
    }
}

pub async fn concentration(
    State(pool): State<PgPool>,
    Json(request): Json<Selection>,
) -> Rpc<Concentration> {
    let exclude_legacy = request.exclude_legacy_cell_lines.unwrap_or(true);
    let levels = request.levels()?;
    Ok(Json(
        sqlx::query_as(include_str!("concentration.sql"))
            .bind(levels)
            .bind(exclude_legacy)
            .fetch_one(&pool)
            .await?,
    ))
}

#[derive(Deserialize, Serialize)]
struct OptionCount {
    value: String,
    count: i64,
}

#[derive(FromRow, Serialize)]
pub struct Facets {
    #[sqlx(json)]
    fields: Vec<OptionCount>,
    #[sqlx(json)]
    journals: Vec<OptionCount>,
    #[sqlx(json)]
    venue_tiers: Vec<OptionCount>,
    #[sqlx(json)]
    issue_types: Vec<OptionCount>,
}

pub async fn options(State(pool): State<PgPool>) -> Rpc<Facets> {
    Ok(Json(
        sqlx::query_as(include_str!("options.sql"))
            .fetch_one(&pool)
            .await?,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn concentration_defaults_to_headline_findings() {
        let default: Selection = serde_json::from_str("{}").unwrap();
        assert_eq!(default.levels().unwrap(), ["critical", "high"]);
        let explicit: Selection =
            serde_json::from_str(r#"{"severities":["medium","low"]}"#).unwrap();
        assert_eq!(explicit.levels().unwrap(), ["medium", "low"]);
    }
}
