"""Continuous mission-control engine for high-impact biomedical & clinical research auditing.

Tracks:
- High-impact focus areas (Alzheimer's, Oncology, Cardiology/Metabolic, Psychiatry, Pediatrics/ICU, Stem Cells)
- Adaptive yield scoring (zooms deeper into areas & labs with confirmed High/Critical findings)
- Deduplicated high-citation paper discovery via OpenAlex + NCBI ID Converter + PMC OA S3
- Author/lab contagion pivoting from confirmed High/Critical papers
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from tools.db import DEFAULT_DB_PATH, db_session, init_db, utc_now

OPENALEX_BASE = "https://api.openalex.org"
NCBI_IDCONV = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"
PMC_S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "ScienceAuditMissionControl/1.0 (mailto:audit@science.mbuffett.com)"})

DEFAULT_FOCUS_AREAS = [
    {
        "slug": "alzheimers_neurodegeneration",
        "name": "Alzheimer's & Neurodegeneration",
        "query": "Alzheimer amyloid tau dementia neurodegeneration clinical trial",
        "harm_weight": 1.5,
        "min_citations": 50,
        "from_year": 2010,
    },
    {
        "slug": "oncology_clinical_trials",
        "name": "Oncology & Immunotherapy Trials",
        "query": "cancer randomized controlled trial survival immunotherapy oncology",
        "harm_weight": 1.4,
        "min_citations": 50,
        "from_year": 2015,
    },
    {
        "slug": "cardiology_metabolic_nutrition",
        "name": "Cardiology, Diabetes & Nutrition RCTs",
        "query": "cardiovascular diabetes obesity nutrition randomized controlled trial",
        "harm_weight": 1.35,
        "min_citations": 50,
        "from_year": 2015,
    },
    {
        "slug": "psychiatry_depression_pain",
        "name": "Psychiatry, Depression & Pain Trials",
        "query": "major depressive disorder antidepressant chronic pain randomized controlled trial",
        "harm_weight": 1.3,
        "min_citations": 40,
        "from_year": 2015,
    },
    {
        "slug": "stem_cells_regenerative",
        "name": "Stem Cells & Regenerative Medicine",
        "query": "stem cell transplantation cardiac regeneration clinical trial mesenchymal",
        "harm_weight": 1.4,
        "min_citations": 40,
        "from_year": 2012,
    },
    {
        "slug": "icu_infectious_sepsis",
        "name": "ICU, Sepsis & Infectious Disease Trials",
        "query": "sepsis intensive care mortality randomized controlled trial",
        "harm_weight": 1.3,
        "min_citations": 40,
        "from_year": 2015,
    },
]


def init_mission_tables(db_path: Path = DEFAULT_DB_PATH) -> None:
    init_db(db_path)
    with db_session(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS focus_areas (
                slug TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                query TEXT NOT NULL,
                harm_weight REAL DEFAULT 1.0,
                min_citations INTEGER DEFAULT 40,
                from_year INTEGER DEFAULT 2015,
                next_page INTEGER DEFAULT 1,
                papers_discovered INTEGER DEFAULT 0,
                papers_swept INTEGER DEFAULT 0,
                scanner_hits INTEGER DEFAULT 0,
                confirmed_critical INTEGER DEFAULT 0,
                confirmed_high INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS mission_queue (
                pmcid TEXT PRIMARY KEY,
                doi TEXT,
                title TEXT,
                journal TEXT,
                year INTEGER,
                citations INTEGER DEFAULT 0,
                focus_slug TEXT,
                priority_score REAL DEFAULT 0.0,
                has_xlsx INTEGER DEFAULT 0,
                has_xml INTEGER DEFAULT 0,
                has_pdf INTEGER DEFAULT 0,
                figure_count INTEGER DEFAULT 0,
                source_reason TEXT DEFAULT 'focus_discovery',
                status TEXT DEFAULT 'queued',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_mq_status_prio ON mission_queue(status, priority_score DESC);
            """
        )
        now = utc_now()
        for fa in DEFAULT_FOCUS_AREAS:
            conn.execute(
                """
                INSERT OR IGNORE INTO focus_areas (
                    slug, name, query, harm_weight, min_citations, from_year, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (fa["slug"], fa["name"], fa["query"], fa["harm_weight"], fa["min_citations"], fa["from_year"], now),
            )


def get_seen_pmcids(db_path: Path = DEFAULT_DB_PATH) -> set[str]:
    seen: set[str] = set()
    with db_session(db_path) as conn:
        for tbl, col in [("papers", "pmcid"), ("papers", "id"), ("scanner_hits", "paper_id"), ("mission_queue", "pmcid")]:
            try:
                for row in conn.execute(f"SELECT {col} FROM {tbl} WHERE {col} IS NOT NULL"):
                    v = str(row[0]).upper()
                    if v.startswith("PMC"):
                        seen.add(v)
            except Exception:
                pass
    cache_dir = ROOT_DIR / "data" / "corpus_cache" / "bundles"
    if cache_dir.exists():
        for p in cache_dir.glob("PMC*.json*"):
            seen.add(p.name.split(".")[0].upper())
    return seen


def refresh_focus_scores(db_path: Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    init_mission_tables(db_path)
    with db_session(db_path) as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM focus_areas").fetchall()]
        # Count confirmed critical/high findings by matching paper field or mission_queue focus_slug
        total_swept = max(1, sum(r["papers_swept"] for r in rows))
        ranked = []
        for r in rows:
            n = max(1, r["papers_swept"])
            # Empirical yield weighted by Critical (3x) + High (1.5x) + Scanner Hits (0.25x)
            emp_yield = (3.0 * r["confirmed_critical"] + 1.5 * r["confirmed_high"] + 0.25 * r["scanner_hits"]) / n
            ucb = math.sqrt(2.0 * math.log(total_swept + 2.0) / n)
            score = round(r["harm_weight"] * (emp_yield * 10.0 + ucb), 4)
            r["adaptive_score"] = score
            ranked.append(r)
        ranked.sort(key=lambda x: -x["adaptive_score"])
        return ranked


def _probe_s3_assets(pmcid: str) -> dict[str, Any]:
    try:
        r = SESSION.get(PMC_S3_BASE, params={"list-type": "2", "prefix": f"{pmcid}."}, timeout=15)
        if r.status_code != 200:
            return {"has_xml": 0, "has_xlsx": 0, "has_pdf": 0, "figure_count": 0}
        root = ET.fromstring(r.text)
        ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
        keys = [c.findtext("s3:Key", "", ns) for c in root.findall("s3:Contents", ns)]
        if not keys:
            return {"has_xml": 0, "has_xlsx": 0, "has_pdf": 0, "figure_count": 0}
        versions = sorted({k.split("/")[0] for k in keys if "/" in k})
        latest = versions[-1]
        latest_keys = [k.lower() for k in keys if k.startswith(latest + "/")]
        return {
            "has_xml": int(any(k.endswith(".xml") for k in latest_keys)),
            "has_xlsx": int(any(k.endswith((".xlsx", ".xls", ".csv", ".tsv")) for k in latest_keys)),
            "has_pdf": int(any(k.endswith(".pdf") for k in latest_keys)),
            "figure_count": sum(1 for k in latest_keys if k.endswith((".jpg", ".jpeg", ".png", ".tif", ".tiff"))),
        }
    except Exception:
        return {"has_xml": 0, "has_xlsx": 0, "has_pdf": 0, "figure_count": 0}


def discover_batch(focus_slug: str | None = None, target_count: int = 40, db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    """Discover fresh high-citation open-access PMC papers for the highest-priority focus area."""
    init_mission_tables(db_path)
    ranked = refresh_focus_scores(db_path)
    area = next((a for a in ranked if a["slug"] == focus_slug), ranked[0]) if focus_slug else ranked[0]
    seen = get_seen_pmcids(db_path)

    page = area["next_page"]
    added: list[dict[str, Any]] = []
    pages_fetched = 0

    while len(added) < target_count and pages_fetched < 4:
        filters = [
            f"publication_year:>{area['from_year'] - 1}",
            f"cited_by_count:>{area['min_citations'] - 1}",
            "is_oa:true",
            "type:article",
        ]
        params = {
            "search": area["query"],
            "filter": ",".join(filters),
            "sort": "cited_by_count:desc",
            "per-page": 50,
            "page": page,
        }
        r = SESSION.get(f"{OPENALEX_BASE}/works", params=params, timeout=30)
        if r.status_code != 200:
            break
        works = r.json().get("results", [])
        if not works:
            break
        pages_fetched += 1
        page += 1

        # Map DOIs -> PMCIDs in batch
        dois = [(w.get("doi") or "").replace("https://doi.org/", "").strip() for w in works]
        dois = [d for d in dois if d]
        doi_to_pmc: dict[str, str] = {}
        if dois:
            try:
                cr = SESSION.get(NCBI_IDCONV, params={"ids": ",".join(dois[:50]), "format": "json"}, timeout=25)
                if cr.status_code == 200:
                    for rec in cr.json().get("records", []):
                        if rec.get("doi") and rec.get("pmcid"):
                            doi_to_pmc[rec["doi"].lower()] = rec["pmcid"].upper()
            except Exception:
                pass

        now = utc_now()
        with db_session(db_path) as conn:
            for w in works:
                if len(added) >= target_count:
                    break
                doi = (w.get("doi") or "").replace("https://doi.org/", "").strip()
                pmcid = doi_to_pmc.get(doi.lower()) or (w.get("ids") or {}).get("pmcid")
                if pmcid and pmcid.startswith("https://"):
                    pmcid = pmcid.rstrip("/").split("/")[-1].upper()
                if not pmcid or not pmcid.startswith("PMC") or pmcid in seen:
                    continue
                # Skip obvious reviews/guidelines by title heuristic
                title = w.get("title") or ""
                if any(k in title.lower() for k in ("systematic review", "meta-analysis", "guideline", "consensus statement", "protocol for")):
                    continue

                assets = _probe_s3_assets(pmcid)
                if not assets["has_xml"] and not assets["has_xlsx"]:
                    continue

                cites = int(w.get("cited_by_count") or 0)
                # Priority favors high citations + xlsx source data + figures + harm weight
                prio = round(
                    math.log1p(cites)
                    * area["harm_weight"]
                    * (1.0 + 1.2 * assets["has_xlsx"] + 0.3 * (assets["figure_count"] >= 3)),
                    3,
                )
                journal = ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
                year = w.get("publication_year")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO mission_queue (
                        pmcid, doi, title, journal, year, citations, focus_slug,
                        priority_score, has_xlsx, has_xml, has_pdf, figure_count,
                        source_reason, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'focus_discovery', 'queued', ?, ?)
                    """,
                    (
                        pmcid, doi, title, journal, year, cites, area["slug"], prio,
                        assets["has_xlsx"], assets["has_xml"], assets["has_pdf"], assets["figure_count"],
                        now, now,
                    ),
                )
                seen.add(pmcid)
                added.append({"pmcid": pmcid, "citations": cites, "has_xlsx": assets["has_xlsx"], "figs": assets["figure_count"], "priority": prio, "title": title[:80]})

    with db_session(db_path) as conn:
        conn.execute(
            "UPDATE focus_areas SET next_page = ?, papers_discovered = papers_discovered + ?, updated_at = ? WHERE slug = ?",
            (page, len(added), utc_now(), area["slug"]),
        )
    return {"focus_area": area["slug"], "added_count": len(added), "next_page": page, "sample": added[:10]}


def pivot_author(doi_or_pmcid: str, limit: int = 20, db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    """Given a paper with High/Critical findings, pull its senior/corresponding author's other high-citation PMC papers."""
    init_mission_tables(db_path)
    seen = get_seen_pmcids(db_path)
    doi = doi_or_pmcid.replace("https://doi.org/", "").strip()
    if doi.upper().startswith("PMC"):
        r = SESSION.get(NCBI_IDCONV, params={"ids": doi.upper(), "format": "json"}, timeout=20)
        recs = r.json().get("records", []) if r.status_code == 200 else []
        doi = recs[0].get("doi", "") if recs else ""
    if not doi:
        return {"error": f"Could not resolve DOI for {doi_or_pmcid}"}

    w = SESSION.get(f"{OPENALEX_BASE}/works/https://doi.org/{quote(doi, safe='/')}", timeout=20)
    if w.status_code != 200:
        return {"error": f"OpenAlex lookup failed for {doi}"}
    work = w.json()
    authorships = work.get("authorships") or []
    if not authorships:
        return {"error": "No authorships found"}
    # Pick last (senior) author
    senior = authorships[-1].get("author") or {}
    author_id = (senior.get("id") or "").split("/")[-1]
    author_name = senior.get("display_name") or author_id
    if not author_id:
        return {"error": "Missing OpenAlex author ID"}

    r2 = SESSION.get(
        f"{OPENALEX_BASE}/works",
        params={
            "filter": f"author.id:{author_id},is_oa:true,type:article",
            "sort": "cited_by_count:desc",
            "per-page": min(50, limit * 2),
        },
        timeout=25,
    )
    works = r2.json().get("results", []) if r2.status_code == 200 else []
    dois = [(x.get("doi") or "").replace("https://doi.org/", "").strip() for x in works if x.get("doi")]
    doi_to_pmc: dict[str, str] = {}
    if dois:
        cr = SESSION.get(NCBI_IDCONV, params={"ids": ",".join(dois[:50]), "format": "json"}, timeout=25)
        if cr.status_code == 200:
            for rec in cr.json().get("records", []):
                if rec.get("doi") and rec.get("pmcid"):
                    doi_to_pmc[rec["doi"].lower()] = rec["pmcid"].upper()

    added = []
    now = utc_now()
    with db_session(db_path) as conn:
        for x in works:
            if len(added) >= limit:
                break
            d = (x.get("doi") or "").replace("https://doi.org/", "").strip()
            pmcid = doi_to_pmc.get(d.lower())
            if not pmcid or pmcid in seen:
                continue
            assets = _probe_s3_assets(pmcid)
            if not assets["has_xml"] and not assets["has_xlsx"]:
                continue
            cites = int(x.get("cited_by_count") or 0)
            prio = round(math.log1p(cites) * 2.5 * (1.0 + 1.0 * assets["has_xlsx"]), 3)
            conn.execute(
                """
                INSERT OR IGNORE INTO mission_queue (
                    pmcid, doi, title, journal, year, citations, focus_slug,
                    priority_score, has_xlsx, has_xml, has_pdf, figure_count,
                    source_reason, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'author_contagion', ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    pmcid, d, x.get("title") or "",
                    ((x.get("primary_location") or {}).get("source") or {}).get("display_name") or "",
                    x.get("publication_year"), cites, prio,
                    assets["has_xlsx"], assets["has_xml"], assets["has_pdf"], assets["figure_count"],
                    f"pivot:{author_name}({doi_or_pmcid})", now, now,
                ),
            )
            seen.add(pmcid)
            added.append({"pmcid": pmcid, "citations": cites, "has_xlsx": assets["has_xlsx"], "title": (x.get("title") or "")[:75]})
    return {"senior_author": author_name, "author_id": author_id, "added_count": len(added), "papers": added}


def main() -> None:
    p = argparse.ArgumentParser(description="Continuous High-Impact Audit Mission Control")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")
    sub.add_parser("status")

    s_disc = sub.add_parser("discover")
    s_disc.add_argument("--focus", default=None)
    s_disc.add_argument("--count", type=int, default=30)

    s_piv = sub.add_parser("pivot-author")
    s_piv.add_argument("identifier", help="PMCID or DOI of flagged paper")
    s_piv.add_argument("--limit", type=int, default=15)

    s_q = sub.add_parser("next-queue")
    s_q.add_argument("--limit", type=int, default=20)
    s_q.add_argument("--xlsx-only", action="store_true")

    args = p.parse_args()
    if args.cmd == "init":
        init_mission_tables()
        print("OK: mission_control tables initialized")
    elif args.cmd == "status":
        areas = refresh_focus_scores()
        with db_session() as conn:
            q_stats = dict(conn.execute("SELECT status, COUNT(*) FROM mission_queue GROUP BY status").fetchall())
        print(json.dumps({"focus_areas": areas, "queue_by_status": q_stats}, indent=2))
    elif args.cmd == "discover":
        print(json.dumps(discover_batch(args.focus, args.count), indent=2))
    elif args.cmd == "pivot-author":
        print(json.dumps(pivot_author(args.identifier, args.limit), indent=2))
    elif args.cmd == "next-queue":
        init_mission_tables()
        with db_session() as conn:
            sql = "SELECT * FROM mission_queue WHERE status = 'queued'"
            if args.xlsx_only:
                sql += " AND has_xlsx = 1"
            sql += " ORDER BY priority_score DESC LIMIT ?"
            rows = [dict(r) for r in conn.execute(sql, (args.limit,)).fetchall()]
        print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
