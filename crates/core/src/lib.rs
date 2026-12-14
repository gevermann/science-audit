use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum VenueTier {
    Flagship,
    LeadingSpecialty,
    Standard,
    PreprintOrOther,
}

impl VenueTier {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Flagship => "flagship",
            Self::LeadingSpecialty => "leading_specialty",
            Self::Standard => "standard",
            Self::PreprintOrOther => "preprint_or_other",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EffectiveSeverity {
    Critical,
    High,
    Medium,
    Low,
    Inconsequential,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ConclusionImpact {
    ChangesOrInvalidatesOutcome,
    UnderminesKeyFigure,
    MethodologicalConcern,
    MinorReportingError,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum IssueType {
    UnexplainedImageDuplication,
    CrossPaperImageReuse,
    VectorOrDataDuplication,
    ImpossibleStatistics,
    MiscalculationOrReporting,
    WrongTargetReagent,
    RetractedSourceDependency,
    LegacyCellLine,
    Other,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VisualProof {
    pub url: String,
    pub caption: String,
    #[serde(default)]
    pub kind: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, sqlx::FromRow)]
pub struct PaperSummary {
    pub pmcid: String,
    pub doi: Option<String>,
    pub title: String,
    pub journal_canonical: String,
    pub venue_tier: String,
    pub field_canonical: String,
    pub year: Option<i32>,
    pub citations: i32,
    pub url: Option<String>,
    pub pubpeer_url: Option<String>,
    pub pubpeer_comment_count: Option<i32>,
    pub is_on_pubpeer: Option<bool>,
    pub is_retracted: bool,
    pub has_correction: bool,
    pub has_expression_of_concern: bool,
    pub is_novel_discovery: Option<bool>,
    pub impact_clinical: Option<i16>,
    pub impact_industry: Option<i16>,
    pub impact_academic: Option<i16>,
    pub impact_public: Option<i16>,
    pub impact_score: Option<f64>,
    pub impact_grade: Option<String>,
    pub impact_summary: Option<String>,
    pub impact_evidence: Value,
    pub impact_graded_at: Option<DateTime<Utc>>,
}

#[derive(Debug, Clone, Serialize, Deserialize, sqlx::FromRow)]
pub struct FindingListItem {
    pub id: i64,
    pub paper_id: String,
    pub paper_title: String,
    pub paper_doi: Option<String>,
    pub journal_canonical: String,
    pub venue_tier: String,
    pub field_canonical: String,
    pub year: Option<i32>,
    pub citations: i32,
    pub is_on_pubpeer: Option<bool>,
    pub pubpeer_url: Option<String>,
    pub is_retracted: bool,
    pub is_novel_discovery: Option<bool>,
    pub impact_clinical: Option<i16>,
    pub impact_industry: Option<i16>,
    pub impact_academic: Option<i16>,
    pub impact_public: Option<i16>,
    pub impact_score: Option<f64>,
    pub impact_grade: Option<String>,
    pub impact_summary: Option<String>,
    pub impact_evidence: Value,
    pub impact_graded_at: Option<DateTime<Utc>>,
    pub category_canonical: String,
    pub issue_type: String,
    pub conclusion_impact: String,
    pub effective_severity: String,
    pub effective_verdict: String,
    pub title: String,
    pub summary: String,
    pub lay_title: Option<String>,
    pub lay_summary: Option<String>,
    pub lay_what_happened: Option<String>,
    pub lay_why_it_matters: Option<String>,
    pub visual_proofs: Value,
    pub has_visual_proof: Option<bool>,
    pub created_at: DateTime<Utc>,
}

/// Normalize inconsistent PubMed/Crossref journal abbreviations to canonical names.
pub fn canonicalize_journal(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return "Unknown Journal".to_string();
    }
    let lower = trimmed.to_lowercase();
    let mapped = match lower.as_str() {
        "nat commun" | "nature communications" => "Nature Communications",
        "nat med" | "nature medicine" => "Nature Medicine",
        "nat neurosci" | "nature neuroscience" => "Nature Neuroscience",
        "nat biotechnol" | "nature biotechnology" => "Nature Biotechnology",
        "nat cancer" | "nature cancer" => "Nature Cancer",
        "nat metab" | "nature metabolism" => "Nature Metabolism",
        "nat cell biol" | "nature cell biology" => "Nature Cell Biology",
        "nat immunol" | "nature immunology" => "Nature Immunology",
        "nat genet" | "nature genetics" => "Nature Genetics",
        "nat methods" | "nature methods" => "Nature Methods",
        "n engl j med" | "nejm" | "new england journal of medicine" => {
            "New England Journal of Medicine"
        }
        "lancet" | "the lancet" => "The Lancet",
        "lancet oncol" | "the lancet oncology" => "The Lancet Oncology",
        "lancet neurol" | "the lancet neurology" => "The Lancet Neurology",
        "lancet infect dis" | "the lancet infectious diseases" => "The Lancet Infectious Diseases",
        "jama" => "JAMA",
        "jama oncol" | "jama oncology" => "JAMA Oncology",
        "bmj" => "BMJ",
        "proc natl acad sci u s a" | "pnas" => "PNAS",
        "j clin invest" | "journal of clinical investigation" => {
            "Journal of Clinical Investigation"
        }
        "sci transl med" | "science translational medicine" => "Science Translational Medicine",
        "sci adv" | "science advances" => "Science Advances",
        "cell death dis" | "cell death & disease" | "cell death and disease" => {
            "Cell Death & Disease"
        }
        "plos one" => "PLOS ONE",
        "plos biol" | "plos biology" => "PLOS Biology",
        "plos med" | "plos medicine" => "PLOS Medicine",
        "sci rep" | "scientific reports" => "Scientific Reports",
        "mol cancer" | "molecular cancer" => "Molecular Cancer",
        "mol oncol" | "molecular oncology" => "Molecular Oncology",
        "j exp clin cancer res"
        | "journal of experimental & clinical cancer research"
        | "journal of experimental & clinical cancer research : cr" => {
            "Journal of Experimental & Clinical Cancer Research"
        }
        "crit care" | "critical care" => "Critical Care",
        "intensive care med" | "intensive care medicine" => "Intensive Care Medicine",
        "bmc cancer" => "BMC Cancer",
        "bmc med" | "bmc medicine" => "BMC Medicine",
        "j nanobiotechnology" | "journal of nanobiotechnology" => "Journal of Nanobiotechnology",
        "elife" => "eLife",
        "cancer cell" => "Cancer Cell",
        "cancer res" | "cancer research" => "Cancer Research",
        "clin cancer res" | "clinical cancer research" => "Clinical Cancer Research",
        "eur radiol" | "european radiology" => "European Radiology",
        "ann intern med" | "annals of internal medicine" => "Annals of Internal Medicine",
        "j clin oncol" | "journal of clinical oncology" => "Journal of Clinical Oncology",
        "blood" => "Blood",
        "circulation" => "Circulation",
        "eur heart j" | "european heart journal" => "European Heart Journal",
        _ => return trimmed.to_string(),
    };
    mapped.to_string()
}

/// Classify a canonical journal name into a prestige tier for high-impact targeting.
pub fn classify_venue_tier(journal_canonical: &str) -> VenueTier {
    match journal_canonical {
        "Nature"
        | "Science"
        | "Cell"
        | "New England Journal of Medicine"
        | "The Lancet"
        | "JAMA"
        | "BMJ"
        | "Nature Medicine"
        | "Nature Neuroscience"
        | "Nature Biotechnology"
        | "Nature Cancer"
        | "Nature Cell Biology"
        | "Nature Immunology"
        | "Nature Genetics"
        | "Nature Methods"
        | "Nature Metabolism"
        | "Cancer Cell"
        | "Cell Stem Cell"
        | "The Lancet Oncology"
        | "The Lancet Neurology"
        | "The Lancet Infectious Diseases"
        | "JAMA Oncology"
        | "Annals of Internal Medicine"
        | "Journal of Clinical Oncology"
        | "Science Translational Medicine"
        | "Journal of Clinical Investigation"
        | "Circulation"
        | "European Heart Journal"
        | "Blood" => VenueTier::Flagship,
        "Nature Communications"
        | "PNAS"
        | "Science Advances"
        | "eLife"
        | "PLOS Biology"
        | "PLOS Medicine"
        | "Cancer Research"
        | "Clinical Cancer Research"
        | "Intensive Care Medicine"
        | "Critical Care"
        | "European Radiology"
        | "Molecular Cancer"
        | "BMC Medicine"
        | "Theranostics" => VenueTier::LeadingSpecialty,
        "bioRxiv" | "medRxiv" | "arXiv" | "Unknown Journal" => VenueTier::PreprintOrOther,
        _ => VenueTier::Standard,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paper_and_finding_share_the_same_impact_fields() -> anyhow::Result<()> {
        let mut row = serde_json::json!({
            "pmcid": "PMC1", "title": "Example", "journal_canonical": "Science",
            "venue_tier": "flagship", "field_canonical": "other", "citations": 1,
            "is_retracted": false, "has_correction": false, "has_expression_of_concern": false,
            "id": 1, "paper_id": "PMC1", "paper_title": "Example", "category_canonical": "other",
            "issue_type": "other", "conclusion_impact": "unknown", "effective_severity": "high",
            "effective_verdict": "confirmed", "summary": "", "visual_proofs": [],
            "created_at": "2026-01-01T00:00:00Z"
        });
        let impact = serde_json::json!({
            "impact_clinical": 0, "impact_industry": 8, "impact_academic": 10, "impact_public": null,
            "impact_score": 80.5, "impact_grade": "A", "impact_summary": "A trial cited this paper.",
            "impact_evidence": {"nct_ids": ["NCT01234567"]}, "impact_graded_at": "2026-01-01T00:00:00Z"
        });
        row.as_object_mut()
            .unwrap()
            .extend(impact.as_object().unwrap().clone());
        let paper: PaperSummary = serde_json::from_value(row.clone())?;
        let finding: FindingListItem = serde_json::from_value(row)?;
        for item in [serde_json::to_value(paper)?, serde_json::to_value(finding)?] {
            for (field, expected) in impact.as_object().unwrap() {
                assert_eq!(item.get(field), Some(expected), "{field}");
            }
        }
        Ok(())
    }

    #[test]
    fn test_journal_canonicalization_and_tiers() {
        assert_eq!(canonicalize_journal("Nat Commun"), "Nature Communications");
        assert_eq!(
            canonicalize_journal("Cell Death Dis"),
            "Cell Death & Disease"
        );
        assert_eq!(canonicalize_journal("Lancet Oncol"), "The Lancet Oncology");
        assert_eq!(
            classify_venue_tier(&canonicalize_journal("Lancet Oncol")),
            VenueTier::Flagship
        );
        assert_eq!(
            classify_venue_tier(&canonicalize_journal("Nat Commun")),
            VenueTier::LeadingSpecialty
        );
    }
}
