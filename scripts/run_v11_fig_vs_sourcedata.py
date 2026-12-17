#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "numpy>=2,<3", "scipy>=1.14,<2", "openpyxl>=3.1,<4",
#   "PyMuPDF>=1.24,<2", "psycopg[binary]>=3.2,<4", "requests>=2.32,<3",
#   "defusedxml>=0.7", "lxml>=5",
# ]
# ///
"""CLI runner for Pillar 1 (batch_v11): Source-Data-vs-Published-Figure & P-Value Contradiction Detector.

Can scan either:
  1. A local directory (--local-dir /path/to/paper_files) containing PDF + Source Data .xlsx + optional JATS XML.
  2. High-citation Grade-S/A papers pulled from Postgres + PMC S3 (--limit 40 --min-citations 50 --insert-hits).

Temporary downloads are stored ONLY under ~/.cache/v11_fig_vs_sd/ and cleaned up after each paper.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from batch_scanner.detectors import figure_vs_sourcedata as fvs
from batch_scanner.fetch import Package
from scripts.audit_db import connect

CACHE_ROOT = Path.home() / ".cache" / "v11_fig_vs_sd"
ADVISORY_LOCK_KEY = 99001


def _has_figure_like_xlsx(directory: Path) -> bool:
    """Quick check whether any .xlsx in directory looks like Source Data for figures."""
    import warnings
    import openpyxl

    for xf in directory.iterdir():
        if not xf.is_file() or xf.suffix.lower() != ".xlsx":
            continue
        if xf.stat().st_size > 25 * 1024 * 1024:
            continue
        if re.search(r"source|fig", xf.name, re.IGNORECASE):
            return True
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                wb = openpyxl.load_workbook(str(xf), data_only=True, read_only=True)
                sheets = wb.sheetnames
                wb.close()
            if any(fvs.parse_panel_id(s) is not None for s in sheets):
                return True
        except Exception:
            continue
    return False


def _enrich_missing_source_data(pkg: Package, paper: dict[str, Any], paper_dir: Path) -> int:
    """If PMC S3 only had non-Source-Data supplementary tables, also check publisher Source Data links."""
    doi = (paper.get("doi") or "").strip().lower()
    if not (doi.startswith("10.1038/") or doi.startswith("10.7554/elife.")):
        return 0
    if _has_figure_like_xlsx(paper_dir):
        return 0
    existing = {
        re.sub(r"^\d+-", "", p.name).lower()
        for p in paper_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".xlsx", ".xls", ".csv", ".tsv"}
    }
    try:
        urls = pkg._discover_publisher_book_urls(paper, include_xml=True)
        # Prioritize URLs with .xlsx
        xlsx_urls = [u for u in urls if u.lower().split("?")[0].endswith((".xlsx", ".zip"))]
        if not xlsx_urls:
            return 0
        downloaded = pkg.fetch_tables(xlsx_urls[:8], existing)
        return len(downloaded)
    except Exception:
        return 0


def query_candidate_papers(
    conn,
    *,
    min_citations: int = 50,
    grades: tuple[str, ...] = ("S", "A"),
    fetch_cap: int = 160,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Select high-citation Grade-S/A PMC OA papers most likely to carry vector PDFs + Source Data .xlsx."""
    sql = """
        SELECT pmcid, doi, journal, year, citations, predicted_grade,
               corpus_source, s3_key, ftp_path, impact_signals, title
        FROM grade_s_candidates
        WHERE predicted_grade = ANY(%s)
          AND citations >= %s
          AND corpus_source = 'pmc_oa'
          AND pmcid LIKE 'PMC%%'
          AND (
              (year >= 2019 AND (doi LIKE '10.1038/%%' OR doi LIKE '10.7554/elife.%%'))
              OR has_source_data = TRUE
          )
        ORDER BY
          CASE
            WHEN doi LIKE '10.1038/s41467-%%' THEN 0
            WHEN doi LIKE '10.1038/s41586-%%' THEN 1
            WHEN doi LIKE '10.1038/s41591-%%' OR doi LIKE '10.1038/s41556-%%'
              OR doi LIKE '10.1038/s41590-%%' OR doi LIKE '10.1038/s41587-%%'
              OR doi LIKE '10.1038/s41593-%%' OR doi LIKE '10.1038/s41422-%%'
              OR doi LIKE '10.1038/s41588-%%' OR doi LIKE '10.1038/s41589-%%'
              OR doi LIKE '10.1038/s42255-%%' THEN 2
            WHEN doi LIKE '10.7554/elife.%%' THEN 3
            ELSE 4
          END ASC,
          citations DESC,
          pmcid ASC
        LIMIT %s OFFSET %s
    """
    return list(conn.execute(sql, (list(grades), int(min_citations), int(fetch_cap), int(offset))).fetchall())


def collapse_hits_by_rule(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse multiple panel hits for the same rule on one paper into one primary lead with examples."""
    by_rule: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for h in hits:
        by_rule[h["rule"]].append(h)

    collapsed: list[dict[str, Any]] = []
    for rule, group in by_rule.items():
        group.sort(key=lambda x: (-float(x.get("score", 0.0)), x.get("panel", "")))
        primary = dict(group[0])
        if len(group) > 1:
            primary["panel_hit_count"] = len(group)
            primary["other_panels"] = group[1:5]
        collapsed.append(primary)
    collapsed.sort(key=lambda x: (-float(x.get("score", 0.0)), x["rule"]))
    return collapsed


def insert_hits_atomic(
    conn,
    paper_id: str,
    hits: list[dict[str, Any]],
    *,
    paper_meta: dict[str, Any] | None = None,
) -> list[int]:
    """Atomically insert deduplicated batch_v11 hits into scanner_hits under advisory lock 99001."""
    if not hits:
        return []
    collapsed = collapse_hits_by_rule(hits)
    inserted_ids: list[int] = []
    meta = paper_meta or {}

    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK_KEY,))
        next_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS id FROM scanner_hits").fetchone()["id"]

        for hit in collapsed:
            scanner_name = f"batch_v11/{hit['rule']}"
            exists = conn.execute(
                "SELECT id FROM scanner_hits WHERE paper_id = %s AND scanner_name = %s",
                (paper_id, scanner_name),
            ).fetchone()
            if exists:
                continue

            fingerprint = hashlib.sha256(
                json.dumps(hit, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
            evidence = dict(
                hit,
                fingerprint=fingerprint,
                doi=meta.get("doi"),
                journal=meta.get("journal"),
                year=meta.get("year"),
                citations=meta.get("citations"),
                grade=meta.get("predicted_grade"),
            )
            summary = str(hit.get("summary") or f"Review {hit['rule'].replace('_', ' ')}")[:480]
            conn.execute(
                """INSERT INTO scanner_hits (id, paper_id, scanner_name, score, status, summary, evidence_json)
                   VALUES (%s, %s, %s, %s, 'new', %s, %s)""",
                (
                    next_id,
                    paper_id,
                    scanner_name,
                    float(hit.get("score", 0.90)),
                    summary,
                    Jsonb(evidence),
                ),
            )
            inserted_ids.append(int(next_id))
            next_id += 1

    return inserted_ids


def scan_remote_paper(
    paper: dict[str, Any],
    cache_root: Path = CACHE_ROOT,
) -> dict[str, Any]:
    """Fetch one paper from PMC S3 (+ optional publisher Source Data), scan, and clean up scratch dir."""
    pmcid = paper["pmcid"]
    cache_root.mkdir(parents=True, exist_ok=True)
    paper_dir = cache_root / f"run_{os.getpid()}_{pmcid}"
    if paper_dir.exists():
        shutil.rmtree(paper_dir, ignore_errors=True)
    paper_dir.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "pmcid": pmcid,
        "doi": paper.get("doi"),
        "journal": paper.get("journal"),
        "year": paper.get("year"),
        "citations": paper.get("citations"),
        "grade": paper.get("predicted_grade"),
        "status": "skipped",
        "pdfs": 0,
        "xlsxs": 0,
        "xmls": 0,
        "hits": [],
        "error": None,
    }
    try:
        pkg = Package(paper_dir)
        # Prefer S3 / FTP / Europe PMC without slow publisher scraping first, then enrich if needed
        src = pkg.fetch(paper, xml_only=False, fetch_publisher_books=False)
        pdfs = sorted(p for p in paper_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
        xlsxs = sorted(p for p in paper_dir.iterdir() if p.is_file() and p.suffix.lower() == ".xlsx")
        if pdfs and not _has_figure_like_xlsx(paper_dir):
            # Re-open a fresh Package session for publisher Source Data enrichment
            enrich_pkg = Package(paper_dir)
            try:
                _enrich_missing_source_data(enrich_pkg, paper, paper_dir)
            finally:
                enrich_pkg.session.close()
            xlsxs = sorted(p for p in paper_dir.iterdir() if p.is_file() and p.suffix.lower() == ".xlsx")

        xmls = sorted(
            p for p in paper_dir.iterdir() if p.is_file() and p.suffix.lower() in {".xml", ".nxml"}
        )
        result["fetch_source"] = src
        result["pdfs"] = len(pdfs)
        result["xlsxs"] = len(xlsxs)
        result["xmls"] = len(xmls)

        if not pdfs or not xlsxs:
            result["status"] = "no_pdf_or_xlsx"
            return result

        # Prefer main article PDF first, plus smaller supplementary PDFs (exclude > 25MB raster PDFs)
        usable_pdfs = sorted(
            (p for p in pdfs if p.stat().st_size <= 25 * 1024 * 1024),
            key=lambda p: (0 if "PMC" in p.name.upper() else 1, p.stat().st_size),
        )
        usable_xlsxs = [p for p in xlsxs if p.stat().st_size <= 25 * 1024 * 1024]
        hits = fvs.scan_paper(usable_pdfs, usable_xlsxs, xmls)
        result["hits"] = hits
        result["status"] = "flagged" if hits else "clean"
        return result
    except Exception as exc:
        result["status"] = "error"
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    finally:
        shutil.rmtree(paper_dir, ignore_errors=True)


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run batch_v11 Source-Data-vs-Published-Figure contradiction detector."
    )
    parser.add_argument("--local-dir", type=Path, default=None, help="Scan a local directory of PDF + .xlsx + .xml")
    parser.add_argument("--paper-id", type=str, default=None, help="Optional paper_id when using --local-dir with --insert-hits")
    parser.add_argument("--limit", type=int, default=40, help="Target number of PDF+.xlsx papers to scan (live mode)")
    parser.add_argument("--min-citations", type=int, default=50, help="Minimum citations filter (live mode)")
    parser.add_argument("--grades", type=str, default="S,A", help="Comma-separated predicted_grade list (default: S,A)")
    parser.add_argument("--offset", type=int, default=0, help="SQL OFFSET for candidate pagination")
    parser.add_argument("--max-fetch", type=int, default=0, help="Max candidate papers to fetch (default: limit * 4)")
    parser.add_argument("--insert-hits", action="store_true", help="Atomically insert verified hits into scanner_hits")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary to stdout")
    args = parser.parse_args(argv)

    if args.local_dir is not None:
        hits = fvs.scan_directory(args.local_dir)
        inserted: list[int] = []
        if args.insert_hits and hits:
            pid = args.paper_id or args.local_dir.name
            with connect() as conn:
                inserted = insert_hits_atomic(conn, pid, hits)
        payload = {
            "mode": "local",
            "directory": str(args.local_dir),
            "hit_count": len(hits),
            "inserted_ids": inserted,
            "hits": hits,
        }
        if args.json:
            print(json.dumps(payload, indent=2, default=str))
        else:
            print(f"[local] {args.local_dir}: {len(hits)} hit(s), inserted={inserted}")
            for h in hits:
                print(f"  - batch_v11/{h['rule']} (score={h['score']}): {h['summary']}")
        return 0

    grades = tuple(g.strip().upper() for g in args.grades.split(",") if g.strip())
    fetch_cap = args.max_fetch if args.max_fetch > 0 else max(args.limit * 4, 60)

    t0 = time.monotonic()
    with connect() as conn:
        candidates = query_candidate_papers(
            conn,
            min_citations=args.min_citations,
            grades=grades,
            fetch_cap=fetch_cap,
            offset=args.offset,
        )

    scanned_with_both = 0
    fetched_total = 0
    total_raw_hits = 0
    total_inserted = 0
    all_results: list[dict[str, Any]] = []
    flagged_leads: list[dict[str, Any]] = []

    for paper in candidates:
        if scanned_with_both >= args.limit:
            break
        fetched_total += 1
        res = scan_remote_paper(paper, cache_root=CACHE_ROOT)
        all_results.append(res)
        if res["status"] in ("clean", "flagged"):
            scanned_with_both += 1
        if res["hits"]:
            total_raw_hits += len(res["hits"])
            inserted_ids: list[int] = []
            if args.insert_hits:
                with connect() as conn:
                    inserted_ids = insert_hits_atomic(conn, paper["pmcid"], res["hits"], paper_meta=paper)
                total_inserted += len(inserted_ids)
            res["inserted_ids"] = inserted_ids
            flagged_leads.append(res)
            if not args.json:
                print(
                    f"[HIT] {paper['pmcid']} ({paper.get('journal')}, {paper.get('citations')} cites, "
                    f"grade {paper.get('predicted_grade')}): {len(res['hits'])} raw hit(s), inserted={inserted_ids}",
                    flush=True,
                )
                for h in collapse_hits_by_rule(res["hits"]):
                    print(f"      batch_v11/{h['rule']} [{h['score']}]: {h['summary']}", flush=True)
        elif not args.json:
            print(
                f"[{res['status']}] {paper['pmcid']} (pdf={res['pdfs']}, xlsx={res['xlsxs']}, "
                f"cites={paper.get('citations')}, scanned={scanned_with_both}/{args.limit})",
                flush=True,
            )

    elapsed = round(time.monotonic() - t0, 1)
    summary_payload = {
        "mode": "live",
        "elapsed_sec": elapsed,
        "candidates_fetched": fetched_total,
        "papers_scanned_with_pdf_and_xlsx": scanned_with_both,
        "flagged_papers": len(flagged_leads),
        "raw_hits": total_raw_hits,
        "inserted_hits": total_inserted,
        "leads": flagged_leads,
    }
    if args.json:
        print(json.dumps(summary_payload, indent=2, default=str))
    else:
        print(
            f"\nDone in {elapsed}s: fetched={fetched_total}, scanned(pdf+xlsx)={scanned_with_both}, "
            f"flagged_papers={len(flagged_leads)}, raw_hits={total_raw_hits}, inserted_hits={total_inserted}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
