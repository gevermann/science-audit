//! Audit printed labels against a frozen human transcript release. Scan the
//! FASTA once for the whole batch. A missing or ambiguous hit is inconclusive.
use crate::{Finding, Tier, stats_closure::Article};
use aho_corasick::AhoCorasick;
use anyhow::{Result, ensure};
use flate2::read::MultiGzDecoder;
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    collections::{BTreeSet, HashMap, HashSet},
    io::{BufRead, BufReader, Read},
    sync::LazyLock,
};

static WORD: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?i)[ACGTU]{17,80}").unwrap());
static CONTROL: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)\b(?:(?:si|sh)(?:rna)?[- ]?)?(?:nc|scrambl(?:e|ed)|negative control|non[- ]?targeting)\b").unwrap()
});
static TAG: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?i:\b(?:si|sh)(?:rna|[-#]))|\b(?:si|sh)[A-Z]{2}").unwrap());
static SYMBOL: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\b(?:sh|si)?[A-Z][A-Z0-9]{1,14}(?:-[A-Z0-9]+)?\b").unwrap());
static LOOP: LazyLock<Regex> = LazyLock::new(|| Regex::new("CTCGAG|TTCAAGAGA|TCAAGAG").unwrap());

#[derive(Debug, Serialize, Deserialize, Clone, PartialEq, Eq)]
pub enum Kind {
    PrimerPair,
    Knockdown,
    NegativeControl,
}
#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct Claim {
    pub kind: Kind,
    pub label: String,
    pub words: Vec<String>,
}
fn rc(s: &str) -> String {
    s.bytes()
        .rev()
        .map(|b| match b {
            b'A' => 'T',
            b'T' => 'A',
            b'G' => 'C',
            _ => 'G',
        })
        .collect()
}
fn stem(s: &str) -> Option<String> {
    let mut candidates = BTreeSet::new();
    for m in LOOP.find_iter(s) {
        for n in 19..=23 {
            if m.start() < n || m.end() + n > s.len() {
                continue;
            }
            let start = m.start() - n;
            let arm = &s[start..m.start()];
            let tail = &s[m.end() + n..];
            if matches!(&s[..start], "" | "CCGG" | "GATCC" | "TCGAG")
                && s[m.end()..m.end() + n] == rc(arm)
                && (tail.is_empty() || (tail.starts_with("TTT") && tail.len() <= 12))
            {
                candidates.insert(arm.to_owned());
            }
        }
    }
    (candidates.len() == 1).then(|| candidates.pop_first().unwrap())
}
fn group(s: &str, table: bool) -> Option<Claim> {
    let mut matches = WORD.find_iter(s);
    let first = matches.next()?;
    let label = &s[..first.start()];
    let control = CONTROL.is_match(label);
    let duplex = TAG.is_match(label) || control;
    let normalize = |m: regex::Match| m.as_str().to_ascii_uppercase().replace('U', "T");
    let mut seq = normalize(first);
    let (kind, words) = if duplex {
        if seq.len() > 40 {
            seq = stem(&seq)?
        } else if seq.len() == 21
            && seq.ends_with("TT")
            && label.to_ascii_lowercase().contains("si")
        {
            seq.truncate(19)
        }
        if !(17..=30).contains(&seq.len()) {
            return None;
        }
        (
            if control {
                Kind::NegativeControl
            } else {
                Kind::Knockdown
            },
            vec![seq],
        )
    } else {
        let second = matches.next()?;
        if matches.next().is_some()
            || (!table
                && !["primer", "forward", "fw:"]
                    .iter()
                    .any(|k| label.to_lowercase().contains(k)))
        {
            return None;
        }
        (Kind::PrimerPair, vec![seq, normalize(second)])
    };
    let label = if control {
        "control".into()
    } else {
        let names = SYMBOL
            .find_iter(label)
            .map(|m| {
                m.as_str()
                    .trim_start_matches("sh")
                    .trim_start_matches("si")
                    .trim_end_matches("-F")
                    .trim_end_matches("-R")
            })
            .filter(|&s| {
                !matches!(
                    s,
                    "RNA"
                        | "DNA"
                        | "PCR"
                        | "RT-PCR"
                        | "QPCR"
                        | "FP"
                        | "RP"
                        | "FW"
                        | "RV"
                        | "NC"
                        | "MRNA"
                        | "CDNA"
                )
            });
        names.last()?.to_owned()
    };
    Some(Claim { kind, label, words })
}
pub fn extract(article: &Article) -> Vec<Claim> {
    let mut claims = vec![];
    for table in &article.tables {
        let mut pending = None;
        for row in table {
            let s = row.join(" ");
            if let Some(c) = group(&s, true) {
                claims.push(c);
                pending = None;
                continue;
            }
            if WORD.find_iter(&s).count() == 1 {
                let lower = s.to_lowercase();
                if lower.contains("forward") || lower.contains("-f ") {
                    pending = Some(s)
                } else if let Some(f) = pending.take()
                    && (lower.contains("reverse") || lower.contains("-r "))
                    && let Some(c) = group(&format!("{f} {s}"), true)
                {
                    claims.push(c)
                }
            } else {
                pending = None
            }
        }
    }
    claims.extend(
        article
            .paragraphs
            .iter()
            .flat_map(|p| p.split(';'))
            .filter_map(|s| group(s, false)),
    );
    claims
}
#[derive(Default)]
struct Evidence {
    genes: BTreeSet<String>,
    claimed_hit: bool,
}
#[derive(Clone, Copy)]
struct Site {
    start: usize,
    end: usize,
    reverse: bool,
}
fn product(a: Site, b: Site) -> bool {
    let (left, right) = if a.reverse { (b, a) } else { (a, b) };
    !left.reverse
        && right.reverse
        && left.end <= right.start
        && (50..=600).contains(&(right.end - left.start))
}

pub fn audit(claims: &[Claim], input: impl Read) -> Result<Vec<(usize, Finding)>> {
    if claims.is_empty() {
        return Ok(vec![]);
    }
    let mut patterns = vec![];
    let mut owners = vec![];
    for (i, c) in claims.iter().enumerate() {
        ensure!(
            c.words.len() == if c.kind == Kind::PrimerPair { 2 } else { 1 },
            "invalid claim"
        );
        for (j, s) in c.words.iter().enumerate() {
            ensure!(
                !s.is_empty() && s.bytes().all(|x| b"ACGT".contains(&x)),
                "invalid sequence"
            );
            patterns.extend([s.clone(), rc(s)]);
            owners.extend([(i, j, false), (i, j, true)]);
        }
    }
    let ac = AhoCorasick::new(&patterns)?;
    let mut evidence: Vec<_> = claims.iter().map(|_| Evidence::default()).collect();
    let mut known = HashSet::new();
    let mut raw = BufReader::new(input);
    let mut reader: Box<dyn BufRead> = if raw.fill_buf()?.starts_with(&[31, 139]) {
        Box::new(BufReader::new(MultiGzDecoder::new(raw)))
    } else {
        Box::new(raw)
    };
    let mut line = String::new();
    let mut seq = Vec::new();
    let mut gene = String::new();
    let mut sites: HashMap<usize, [Vec<Site>; 2]> = HashMap::new();
    loop {
        line.clear();
        let eof = reader.read_line(&mut line)? == 0;
        if eof || line.starts_with('>') {
            if !gene.is_empty() {
                for m in ac.find_overlapping_iter(&seq) {
                    let (i, j, reverse) = owners[m.pattern().as_usize()];
                    let e = &mut evidence[i];
                    e.claimed_hit |= claims[i].label == gene;
                    if claims[i].kind == Kind::PrimerPair {
                        sites.entry(i).or_default()[j].push(Site {
                            start: m.start(),
                            end: m.end(),
                            reverse,
                        })
                    } else if e.genes.len() < 2 {
                        e.genes.insert(gene.clone());
                    }
                }
                for (i, [left, right]) in sites.drain() {
                    if evidence[i].genes.len() < 2
                        && left.iter().any(|&l| right.iter().any(|&r| product(l, r)))
                    {
                        evidence[i].genes.insert(gene.clone());
                    }
                }
                seq.clear();
            }
            if eof {
                break;
            }
            gene = line
                .trim()
                .split('|')
                .nth(5)
                .filter(|s| !s.is_empty())
                .ok_or_else(|| anyhow::anyhow!("expected GENCODE transcript FASTA headers"))?
                .to_uppercase();
            known.insert(gene.clone());
        } else {
            seq.extend(line.trim().bytes().map(|c| c.to_ascii_uppercase()))
        }
    }
    ensure!(!known.is_empty(), "empty GENCODE reference");
    let mut result = vec![];
    for (i, (c, e)) in claims.iter().zip(evidence).enumerate() {
        if e.genes.len() != 1
            || e.claimed_hit
            || (c.kind != Kind::NegativeControl && !known.contains(&c.label))
        {
            continue;
        }
        let rule = match c.kind {
            Kind::PrimerPair => "wrong_gene_primers",
            Kind::Knockdown => "wrong_gene_knockdown",
            Kind::NegativeControl => "gene_targeting_control",
        };
        result.push((i,Finding::new(rule,Tier::High,json!({"claimed":c.label,"matched_gene":e.genes.first(),"reference":"GENCODE human v47","claim_index":i}))))
    }
    Ok(result)
}
#[cfg(test)]
mod tests {
    use super::*;
    const A: &str = "ACTGGACTTAACGTACGAT";
    const B: &str = "AGCAAAGGCTATGGCACGT";
    fn claims(s: &str) -> Vec<Claim> {
        extract(
            &crate::stats_closure::parse(
                format!("<table><tr><td>{s}</td></tr></table>").as_bytes(),
            )
            .unwrap(),
        )
    }
    fn reference(gap: usize) -> String {
        format!(
            ">tx|id|||tx|ALPHA|\n{}\n>ty|id|||ty|BETA|\n{A}{}{rev}\n",
            "C".repeat(90),
            "G".repeat(gap),
            rev = rc(B)
        )
    }
    #[test]
    fn pairs() {
        let a = claims(&format!("ALPHA {A} {B}"));
        assert_eq!(audit(&a, reference(40).as_bytes()).unwrap().len(), 1);
        for n in [5, 600] {
            assert!(audit(&a, reference(n).as_bytes()).unwrap().is_empty())
        }
        assert!(
            audit(&claims(&format!("BETA {A} {B}")), reference(40).as_bytes())
                .unwrap()
                .is_empty()
        )
    }
    #[test]
    fn controls_and_hairpins() {
        for k in ["NC", "scrambled", "sh-NC", "si-ALPHA", "shRNA ALPHA"] {
            let c = claims(&format!("{k} {A}CTCGAG{}TTTT", rc(A)));
            assert_eq!(audit(&c, reference(20).as_bytes()).unwrap().len(), 1)
        }
        assert!(claims(&format!("sh-NC {A}CTCGAG{B}")).is_empty());
        let c = claims(&format!("si-ALPHA {}", rc(A)));
        assert_eq!(audit(&c, reference(30).as_bytes()).unwrap().len(), 1);
        assert!(
            audit(
                &c,
                format!("{}>tx|id|||t|GAMMA|\n{A}", reference(30)).as_bytes()
            )
            .unwrap()
            .is_empty()
        )
    }
    #[test]
    fn real_xml() {
        let p = crate::fixture("PMC8186082/PMC8186082.1.xml");
        if p.exists() {
            let a = crate::stats_closure::parse(&std::fs::read(p).unwrap()).unwrap();
            assert!(
                extract(&a)
                    .iter()
                    .any(|c| c.label == "ATF3" && c.kind == Kind::PrimerPair)
            )
        }
    }
}
