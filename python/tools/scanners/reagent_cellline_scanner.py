"""Audit *published attribution* against a curated subset of Cellosaurus.

.venv/bin/python -B -m tools.scanners.reagent_cellline_scanner scan
Inspect candidates.json and record specific source witnesses before publish.
No stock identity, research intent or experimental validity is inferred.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from lxml import etree

from tools import db

DATA = db.ROOT_DIR / "data"
OUT = DATA / "sweeps/reagent_cellline"
NAME = "reagent_cellline_w2"
DASH = str.maketrans("‐‑‒–—−﹣－", "--------")


def read(name):
    return json.loads((OUT / name).read_bytes())


def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


# Name variants are intentionally narrower than the full synonym list.
# Entries under "concern" are triage only. Eca-109 varies by stock.
GASTRIC = r"gastric|stomach|GC"
LIVER = r"hepatic|hepatocytes?|hepatocellular|hepatoma|liver|HCC"
RULES = {
    "BGC-823": (r"BGC[ -]?823", GASTRIC),
    "SGC-7901": (r"SGC[ -]?7901", GASTRIC),
    "MGC-803": (r"MGC[ -]?803|MGC80-3", GASTRIC),
    "SMMC-7721": (r"SMMC[ -]?7721", LIVER),
    "BEL-7402": (r"BEL[ -]?7402", LIVER),
    "QGY-7701": (r"QGY[ -]?7701", LIVER),
    "L-02": (r"L[ -]?[O0]2|HL[ -]?7702", LIVER),
    "Chang Liver": (r"Chang Liver", LIVER),
    "Intestine 407": (r"(?:INT|Intestine)[ -]?407", r"intestinal|intestine|jejunum|ileum"),
    "KB": (r"(?-i:KB)(?= (?:cell|line)|\))", r"oral|mouth|nasopharyngeal"),
    "HEp-2": (r"HEp[ -]?2", r"laryngeal|larynx"),
    "WISH": (r"(?-i:WISH)(?= (?:cell|line)|\))", r"amnion|amniotic"),
    "MDA-MB-435": (r"MDA[ .-]?(?:MB[ .-]?)?435", r"breast|mammary"),
    "Eca-109": (r"ECA?[ -]?109", r"esophageal|oesophageal|ESCC"),
    "U-87MG ATCC": (r"U[ -]?87(?:[ -]?MG)?", r"ATCC|HTB-14"),
    "PC-3": (r"PC[ .-]?3", r"female|woman"),
    "LNCaP": (r"LN-?CAP", r"female|woman"),
}
REGISTRY = {lines[0][5:]: lines for lines in read("registry.json")["records"]}
KEYS = list(RULES)
NAMES = re.compile(
    r"(?<![\w-])(?:"
    + "|".join(f"(?P<n{i}>{pat})" for i, (pat, _) in enumerate(RULES.values()))
    + r")(?![\w-])",
    re.IGNORECASE,
)
TISSUE = {k: re.compile(r"\b(?:" + v + r")\b", re.IGNORECASE) for k, (_, v) in RULES.items()}
CAVEAT = re.compile(
    r"\b(?:HeLa|misidentifi\w*|cross[ -]?contamin\w*|ICLAC|hybrid origin|M14)\b", re.IGNORECASE
)
AUTH = re.compile(r"\b(?:STR(?:s)?|short tandem repeat\w*)\b", re.IGNORECASE)
CELL = re.compile(r"\b(?:cells?|lines?|hepatocytes?)\b", re.IGNORECASE)
DONOR = re.compile(
    r"\b(?:derived|established|isolated|originated) from (?:a |an )?(?:\d+[ -]year[ -]old )?(?:female (?:patient|donor)|woman)\b",
    re.IGNORECASE,
)


def reason(name, sentence):
    if CAVEAT.search(sentence) or not TISSUE[name].search(sentence):
        return
    if re.search(
        r"\b(?:not|never|excluded|previously|reported by|originally thought)\b", sentence, re.IGNORECASE
    ):
        return
    if name in {"PC-3", "LNCaP"}:
        if DONOR.search(sentence):
            return "donor metadata"
    elif name == "U-87MG ATCC":
        if re.search(r"\b(?:original|Uppsala|1968)\b", sentence, re.IGNORECASE):
            return "historical provenance"
    elif CELL.search(sentence):
        if name == "Eca-109":
            return "stock-dependent concern"
        if name == "MGC-803":
            return "possible hybrid concern"
        return "tissue attribution"


def context(sentence, match):
    return sentence[max(0, match.start() - 165) : match.end() + 165]


def inspect(raw):
    root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    body = root.find("{*}body")
    if body is None:
        return "no body", {}
    if root.get("article-type") != "research-article":
        return "other publication type", {}
    if root.xpath('.//*[contains(@related-article-type,"retract")]'):
        return "retraction link", {}
    candidates = defaultdict(list)
    auth = []
    for el in body.iter("{*}p", "{*}tr"):
        if any(etree.QName(a).localname in {"ref-list", "tr", "p"} for a in el.iterancestors()):
            continue
        if etree.QName(el).localname == "tr":
            text = " ".join("".join(c.itertext()) for c in el)
        else:
            text = "".join(el.itertext())
        if not (NAMES.search(text.translate(DASH)) or AUTH.search(text)):
            continue
        block = " ".join(text.split())
        for original in re.split(r"(?<=[.!?])\s+", block):
            sentence = original.translate(DASH)
            if (auth_match := AUTH.search(sentence)) and re.search(
                r"authenticat|profil|identif|verifi", sentence, re.IGNORECASE
            ):
                auth.append(context(original, auth_match))
            for match in NAMES.finditer(sentence):
                name = KEYS[int(match.lastgroup[1:])]
                excerpt = context(original, match)
                label = reason(name, excerpt.translate(DASH))
                if label and len(candidates[name]) < 5:
                    candidates[name].append(
                        {"kind": label, "quote": excerpt, "xpath": el.getroottree().getpath(el)}
                    )
    return "screened", {
        k: {
            "witnesses": v,
            "str_context": auth[:2],
            "registry_url": "https://www.cellosaurus.org/" + REGISTRY[k][1][5:],
            "registry": REGISTRY[k],
        }
        for k, v in candidates.items()
    }


def cached(path):
    b = json.loads(gzip.decompress(path.read_bytes()))
    extra = OUT / "backfill" / (b["pmcid"] + ".xml.gz")
    return dict(
        group="cache",
        xml_path=b.get("xml_path") or str(extra.relative_to(DATA)),
        **{k: b.get(k) for k in ("pmcid", "doi", "year", "title", "journal")},
    )


def scan_one(item):
    paper = cached(item) if isinstance(item, Path) else item
    path = DATA / paper["xml_path"]
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    digest = sha256(raw).hexdigest()
    if digest != paper.get("sha256", digest):
        raise ValueError(path)
    status, hits = inspect(raw)
    if not 2018 <= (paper.get("year") or 0) <= 2026:
        status, hits = "outside year range", {}
    return dict(paper, sha256=digest, eligibility=status), hits


def scan():
    inputs = sorted((DATA / "corpus_cache/bundles").glob("*.json.gz")) + read("fresh.json")
    start, timer = db.utc_now(), perf_counter()
    papers, candidates = {}, []
    with ProcessPoolExecutor(4) as pool:
        for paper, hits in pool.map(scan_one, inputs, chunksize=10):
            pid = paper["pmcid"]
            if pid in papers:
                raise ValueError(f"Repeated PMCID {pid}")
            papers[pid] = paper
            candidates.extend(dict(pmcid=pid, line=k, **v) for k, v in hits.items())
    metrics = {
        "started_at": start,
        "finished_at": db.utc_now(),
        "duration_sec": perf_counter() - timer,
        "papers": len(papers),
        "groups": Counter(p["group"] for p in papers.values()),
        "eligibility": Counter(p["eligibility"] for p in papers.values()),
        "candidate_pairs": len(candidates),
        "candidate_papers": len({x["pmcid"] for x in candidates}),
        "candidate_lines": Counter(x["line"] for x in candidates),
    }
    save("papers.json", papers)
    save("candidates.json", candidates)
    save("metrics.json", metrics)
    print(metrics)


def reviewed_hits(papers, candidates):
    checked = read("crosscheck.json")["records"]
    index = {c["pmcid"] + " " + c["line"]: c for c in candidates}
    for key, decision in read("reviewed.json").items():
        c = index[key]
        pid, line = c["pmcid"], c["line"]
        paper = papers[pid]
        w = decision["witness"]
        if (
            decision["sha256"] != paper["sha256"]
            or w not in c["witnesses"]
            or w["kind"] != "tissue attribution"
            or c["registry"] != REGISTRY[line]
        ):
            raise ValueError(f"Stale or ineligible review for {key}")
        current, matches = scan_one(paper)
        if dict(pmcid=pid, line=line, **matches[line]) != c or current["eligibility"] != "screened":
            raise ValueError(f"Source has changed for {key}")
        if paper["group"] == "cache":
            paper = dict(paper, citations=checked[pid]["citedByCount"])
        origin = next(s.split(" ! ")[1] for s in c["registry"] if s.startswith("HI   "))
        label = decision["label"]
        summary = (
            f"The paper labels {line} as a {label} line. Cellosaurus records a {origin} derivative. "
            + decision["note"]
            + " This concerns the published attribution only."
        ).replace("  ", " ")
        evidence = dict(
            paper,
            line=line,
            witness=w,
            registry=c["registry"],
            registry_url=c["registry_url"],
            article_url=f"https://pmc.ncbi.nlm.nih.gov/articles/{pid}/",
            str_context=c["str_context"],
            review_note=decision["note"],
            limits="STR language alone cannot resolve tissue origin. Stock identity and intent are unknown.",
        )
        yield paper, summary, evidence


def publish():
    papers, candidates, m = read("papers.json"), read("candidates.json"), read("metrics.json")
    hits = list(reviewed_hits(papers, candidates))
    if len(papers) != m["papers"] or len(candidates) != m["candidate_pairs"]:
        raise ValueError("Inconsistent run artifacts")
    total = len(papers)
    m.update(
        verified_pairs=len(hits),
        verified_papers=len({p["pmcid"] for p, _, _ in hits}),
        verified_by_group=Counter(p["group"] for p, _, _ in hits),
        high_citation_papers=len({p["pmcid"] for p, _, _ in hits if p["citations"] >= 50}),
        str_papers=sorted({p["pmcid"] for p, _, v in hits if v["str_context"]}),
        artifacts=str(OUT.relative_to(db.ROOT_DIR)),
    )
    description = (
        "Cellosaurus tissue attribution review. All cache records plus 100 fresh PMC papers. "
        "Oncology enriched for named lines. Hits count PMCID and line pairs. "
        "Timing includes local parsing and screening only."
    )
    now = db.utc_now()
    with db.db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM sweep_runs WHERE scanner_name=? AND started_at=?", (NAME, m["started_at"])
        ).fetchone():
            raise ValueError("This sweep was already published")
        sweep = conn.execute(
            """INSERT INTO sweep_runs
            (scanner_name,corpus_description,papers_scanned,items_scanned,raw_hits,high_precision_hits,
             duration_sec,status,metrics_json,started_at,finished_at)
            VALUES(?,?,?,?,?,?,?,'completed',?,?,?)""",
            (
                NAME,
                description,
                total,
                m["eligibility"]["screened"],
                len(candidates),
                len(hits),
                m["duration_sec"],
                json.dumps(m),
                m["started_at"],
                m["finished_at"],
            ),
        ).lastrowid
        for p, summary, evidence in hits:
            conn.execute(
                """INSERT INTO scanner_hits
                (sweep_id,scanner_name,detector_type,paper_id,doi,title,journal,year,summary,evidence_json,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sweep,
                    NAME,
                    "cell_line_attribution",
                    p["pmcid"],
                    p["doi"],
                    p["title"],
                    p["journal"],
                    p["year"],
                    summary,
                    json.dumps(evidence, ensure_ascii=False),
                    now,
                ),
            )
        conn.execute(
            """INSERT INTO detector_benchmarks
            (detector_name,stage,papers_evaluated,items_evaluated,total_seconds,ms_per_paper,raw_hits,
             verified_hits,hit_rate_pct,aux_dependencies_json,notes,recorded_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                NAME,
                "xml_sweep",
                total,
                m["eligibility"]["screened"],
                m["duration_sec"],
                1000 * m["duration_sec"] / total,
                len(candidates),
                len(hits),
                100 * m["verified_papers"] / total,
                json.dumps(["JATS", "Cellosaurus"]),
                description
                + " Rate uses distinct papers with reviewed attributions divided by total input.",
                now,
            ),
        )
    save("receipt.json", dict(sweep_id=sweep, **m))
    print(sweep, m)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("scan", "publish"))
    args = parser.parse_args()
    {"scan": scan, "publish": publish}[args.action]()
