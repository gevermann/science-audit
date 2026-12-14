//! Candidate generators for review. A match alone does not establish misconduct.
pub mod image_forensics;
pub mod pdf_vector;
pub mod reagent_gencode;
pub mod stats_closure;

use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Tier {
    Low,
    Medium,
    High,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Finding {
    pub rule: String,
    pub tier: Tier,
    pub evidence: Value,
}
impl Finding {
    pub fn new(rule: &str, tier: Tier, evidence: Value) -> Self {
        Self {
            rule: rule.into(),
            tier,
            evidence,
        }
    }
}
#[cfg(test)]
pub(crate) fn fixture(name: &str) -> std::path::PathBuf {
    std::env::var_os("SCIENCE_AUDIT_PAPERS")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| {
            "/home/marcus/.t3/scratch/2026-12-13-i-m-seeing-more-and-eab710a8/data/papers".into()
        })
        .join(name)
}
