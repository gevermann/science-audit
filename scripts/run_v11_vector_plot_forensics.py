# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "PyMuPDF>=1.24,<2",
#   "numpy>=2,<3",
#   "scipy>=1.14,<2",
#   "psycopg[binary]>=3.2,<4",
#   "requests>=2.32,<3",
#   "defusedxml>=0.7",
# ]
# ///
"""CLI runner for Pillar 2: Pre-2020 flagship PDF vector plot forensics (batch_v11/vector_*).

Pulls high-citation pre-2021 Grade-S/A papers from Postgres, downloads their PDFs
from PMC Open Access S3 into ephemeral storage under ~/.cache/v11_vector_plot/,
runs vector plot extraction + statistical forensics, cleans up temp files after each
paper, and optionally inserts verified hits into scanner_hits under advisory lock 99001.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

import requests
from defusedxml import ElementTree as ET
from psycopg.types.json import Jsonb
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from batch_scanner.detectors import vector_plot_forensics as v11
from scripts.audit_db import connect

S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com/"
DEFAULT_CACHE = Path.home() / ".cache" / "v11_vector_plot"
MAX_PDF_BYTES = 40 << 20  # 40 MiB per PDF
_SKIP_SUPP_RX = re.compile(
    r"(?:disclosure|protocol|checklist|reporting[_ -]?summary|peer[_ -]?review|editorial|icmje|coi)",
    re.IGNORECASE,
)


def _make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "ScienceAudit-v11-VectorPlot/1.0"})
    session.mount(
        "https://",
        HTTPAdapter(
            max_retries=Retry(
                total=3,
                backoff_factor=0.6,
                status_forcelist=[429, 500, 502, 503, 504],
            )
        ),
    )
    return session


def fetch_candidates(
    db,
    *,
    limit: int,
    min_citations: int,
    max_year: int,
    grades: list[str],
    pmcids: list[str] | None = None,
    journal_regex: str | None = None,
) -> list[dict]:
    """Query Postgres for eligible high-citation pre-2021 Grade-S/A papers."""
    if pmcids:
        rows = db.execute(
            """SELECT pmcid, title, journal, year, citations, predicted_grade,
                      priority_score, corpus_source, s3_key
               FROM grade_s_candidates
               WHERE pmcid = ANY(%s)""",
            (pmcids,),
        ).fetchall()
        by_id = {r["pmcid"]: dict(r) for r in rows}
        return [
            by_id.get(
                pid,
                {
                    "pmcid": pid,
                    "title": "",
                    "journal": "",
                    "year": None,
                    "citations": None,
                    "predicted_grade": None,
                    "priority_score": None,
                    "corpus_source": "manual",
                    "s3_key": None,
                },
            )
            for pid in pmcids
        ]

    pool_limit = max(limit * 3, limit + 40)
    params: list = [grades, min_citations, max_year]
    journal_clause = ""
    if journal_regex:
        journal_clause = "AND journal ~* %s"
        params.append(journal_regex)
    params.append(pool_limit)

    rows = db.execute(
        f"""SELECT pmcid, title, journal, year, citations, predicted_grade,
                   priority_score, corpus_source, s3_key
            FROM grade_s_candidates
            WHERE predicted_grade = ANY(%s)
              AND citations >= %s
              AND year <= %s
              AND pmcid LIKE 'PMC%%'
              AND s3_key IS NOT NULL
              AND s3_key <> ''
              {journal_clause}
            ORDER BY (corpus_source = 'pmc_oa') DESC,
                     priority_score DESC NULLS LAST,
                     citations DESC NULLS LAST,
                     pmcid
            LIMIT %s""",
        tuple(params),
    ).fetchall()
    return [dict(r) for r in rows]


def list_s3_pdfs(session: requests.Session, paper: dict, max_pdfs: int = 2) -> list[tuple[str, int]]:
    """List PDF keys for a PMC paper on PMC OA S3, prioritizing the main article PDF."""
    pmcid = paper["pmcid"]
    s3_key = paper.get("s3_key") or ""
    first_seg = s3_key.split("/")[0] if "/" in s3_key else ""
    prefix = (
        first_seg + "/"
        if re.fullmatch(re.escape(pmcid) + r"\.\d+", first_seg)
        else pmcid + "."
    )

    versions: dict[int, list[tuple[str, int]]] = {}
    params: dict[str, str] = {"list-type": "2", "prefix": prefix}
    while True:
        with session.get(S3_BASE, params=params, timeout=15) as resp:
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        for item in root.findall("{*}Contents"):
            key = item.findtext("{*}Key") or ""
            size = int(item.findtext("{*}Size") or "0")
            m = re.match(re.escape(pmcid) + r"\.(\d+)/", key)
            if m and key.lower().endswith(".pdf") and 0 < size <= MAX_PDF_BYTES:
                versions.setdefault(int(m.group(1)), []).append((key, size))
        token = root.findtext("{*}NextContinuationToken")
        if not token:
            break
        params["continuation-token"] = token

    if not versions:
        return []

    latest = versions[max(versions)]
    main_pdfs = [
        (k, sz) for k, sz in latest if Path(k).name.startswith(pmcid + ".")
    ]
    supp_pdfs = [
        (k, sz)
        for k, sz in latest
        if not Path(k).name.startswith(pmcid + ".") and not _SKIP_SUPP_RX.search(Path(k).name)
    ]
    supp_pdfs.sort(key=lambda pair: pair[1])
    selected = (main_pdfs + supp_pdfs)[:max_pdfs]
    return selected


def download_s3_pdf(session: requests.Session, key: str, dest: Path) -> Path:
    """Stream one PDF from PMC S3 into dest with size bound."""
    written = 0
    with session.get(S3_BASE + quote(key), stream=True, timeout=(8, 45)) as resp:
        resp.raise_for_status()
        with dest.open("wb") as out:
            for chunk in resp.iter_content(chunk_size=1 << 18):
                if not chunk:
                    continue
                written += len(chunk)
                if written > MAX_PDF_BYTES:
                    raise ValueError(f"PDF exceeds {MAX_PDF_BYTES} bytes")
                out.write(chunk)
    return dest


def scan_one_paper(
    paper: dict,
    cache_dir: Path,
    *,
    max_pdfs: int = 2,
    max_pages: int = 80,
) -> dict:
    """Download PDFs for one paper, scan them, and always clean up temp directory."""
    pmcid = paper["pmcid"]
    work_dir = cache_dir / pmcid
    session = _make_session()
    t0 = time.monotonic()
    result = {
        "pmcid": pmcid,
        "paper": paper,
        "pdfs_found": 0,
        "pdfs_scanned": 0,
        "pages": 0,
        "panels": 0,
        "bar_dot_panels": 0,
        "dot_panels": 0,
        "brackets": 0,
        "hits": [],
        "error": None,
        "elapsed_s": 0.0,
    }
    try:
        pdf_keys = list_s3_pdfs(session, paper, max_pdfs=max_pdfs)
        result["pdfs_found"] = len(pdf_keys)
        if not pdf_keys:
            return result
        work_dir.mkdir(parents=True, exist_ok=True)
        for idx, (key, _sz) in enumerate(pdf_keys):
            safe_name = f"{idx}-{Path(key).name[-120:]}"
            local_pdf = work_dir / safe_name
            download_s3_pdf(session, key, local_pdf)
            pdf_hits, stats = v11.scan_pdf(local_pdf, max_pages=max_pages)
            result["pdfs_scanned"] += 1
            result["pages"] += stats["pages"]
            result["panels"] += stats["panels"]
            result["bar_dot_panels"] += stats["bar_dot_panels"]
            result["dot_panels"] += stats["dot_panels"]
            result["brackets"] += stats["brackets"]
            for h in pdf_hits:
                h["asset"] = Path(key).name
                h["s3_key"] = key
            result["hits"].extend(pdf_hits)
            local_pdf.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
    finally:
        session.close()
        shutil.rmtree(work_dir, ignore_errors=True)
        result["elapsed_s"] = round(time.monotonic() - t0, 2)
    return result


def hit_summary(hit: dict) -> str:
    """Build a concise human-readable summary for scanner_hits.summary."""
    rule = hit["rule"]
    page = hit.get("page", "?")
    plabel = hit.get("panel_label") or "?"
    if rule == "vector_dot_vs_bar_or_errorbar_mismatch":
        return (
            f"Vector dot vs bar/errorbar mismatch p.{page} panel {plabel} "
            f"({hit.get('subkind')}, bar_dev={hit.get('max_bar_dev_frac', 0):.1%}, "
            f"err_dev={hit.get('max_err_rel_dev', 0):.1%})"
        )
    if rule == "vector_dot_exact_symmetric_or_midpoint":
        return (
            f"Vector dot symmetric/midpoint triplets p.{page} panel {plabel} "
            f"({hit.get('matched_groups')}/{hit.get('eligible_groups')} groups, "
            f"max_err={hit.get('max_midpoint_err_pt')}pt, p={hit.get('p_panel')})"
        )
    if rule == "vector_dot_phantom_pvalue":
        br = hit.get("bracket", {})
        return (
            f"Vector dot phantom p-value p.{page} panel {plabel} "
            f"(printed {br.get('raw_label')!r}, min recomputed p={hit.get('min_recomputed_p')})"
        )
    return f"Review {rule.replace('_', ' ')} p.{page} panel {plabel}"


def insert_hits(db, paper: dict, hits: list[dict]) -> list[int]:
    """Insert verified v11 hits into scanner_hits under advisory lock 99001."""
    if not hits:
        return []
    inserted_ids: list[int] = []
    pmcid = paper["pmcid"]
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(99001)")
        next_id = db.execute(
            "SELECT COALESCE(MAX(id), 0) + 1 AS id FROM scanner_hits"
        ).fetchone()["id"]
        for hit in hits:
            scanner = "batch_v11/" + hit["rule"]
            fp_payload = {
                k: v for k, v in hit.items() if k not in ("fingerprint", "paper_meta")
            }
            fingerprint = hashlib.sha256(
                json.dumps(fp_payload, sort_keys=True).encode()
            ).hexdigest()
            exists = db.execute(
                """SELECT id FROM scanner_hits
                   WHERE paper_id = %s
                     AND scanner_name = %s
                     AND evidence_json->>'fingerprint' = %s""",
                (pmcid, scanner, fingerprint),
            ).fetchone()
            if exists:
                continue
            evidence = dict(
                hit,
                fingerprint=fingerprint,
                grade=paper.get("predicted_grade"),
                paper_meta={
                    "journal": paper.get("journal"),
                    "year": paper.get("year"),
                    "citations": paper.get("citations"),
                    "title": (paper.get("title") or "")[:240],
                },
            )
            db.execute(
                """INSERT INTO scanner_hits (id, paper_id, scanner_name, score, status, summary, evidence_json)
                   VALUES (%s, %s, %s, %s, 'new', %s, %s)""",
                (
                    next_id,
                    pmcid,
                    scanner,
                    float(hit.get("score", 0.95)),
                    hit_summary(hit),
                    Jsonb(evidence),
                ),
            )
            inserted_ids.append(next_id)
            next_id += 1
    return inserted_ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=50, help="Target number of PDF-bearing papers to scan")
    parser.add_argument("--min-citations", type=int, default=150)
    parser.add_argument("--max-year", type=int, default=2021)
    parser.add_argument("--grades", type=str, default="S,A", help="Comma-separated predicted_grade values")
    parser.add_argument("--journal-regex", type=str, default=None, help="Optional Postgres ~* filter on journal")
    parser.add_argument("--pmcids", type=str, default=None, help="Optional comma-separated PMCIDs to scan")
    parser.add_argument("--max-pdfs-per-paper", type=int, default=2)
    parser.add_argument("--max-pages", type=int, default=80)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=None, help="Optional JSONL path for hits")
    parser.add_argument("--insert-hits", action="store_true", help="Insert hits into Postgres scanner_hits")
    args = parser.parse_args(argv)

    if args.limit < 1 or args.workers < 1:
        parser.error("--limit and --workers must be >= 1")

    grades = [g.strip().upper() for g in args.grades.split(",") if g.strip()]
    pmcids = [p.strip() for p in args.pmcids.split(",") if p.strip()] if args.pmcids else None
    cache_dir = args.cache_dir.expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    out_path = args.out.expanduser() if args.out else (cache_dir / "v11_vector_plot_hits.jsonl")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    start = time.monotonic()
    with connect() as db:
        candidates = fetch_candidates(
            db,
            limit=args.limit,
            min_citations=args.min_citations,
            max_year=args.max_year,
            grades=grades,
            pmcids=pmcids,
            journal_regex=args.journal_regex,
        )

    print(
        f"v11_vector_plot: candidates={len(candidates)} target_limit={args.limit} "
        f"min_citations={args.min_citations} max_year={args.max_year} "
        f"grades={grades} insert_hits={args.insert_hits}",
        flush=True,
    )

    scanned_with_pdf = 0
    attempted = 0
    totals = Counter()
    rule_counts = Counter()
    all_hits: list[tuple[dict, dict]] = []
    inserted_total = 0

    with out_path.open("w", encoding="utf-8") as out_fh:
        # Process in small batches so we stop promptly once `limit` PDF papers are scanned
        idx = 0
        while idx < len(candidates) and scanned_with_pdf < args.limit:
            remaining = args.limit - scanned_with_pdf
            batch_size = min(len(candidates) - idx, remaining)
            batch = candidates[idx : idx + batch_size]
            idx += batch_size

            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futs = {
                    pool.submit(
                        scan_one_paper,
                        paper,
                        cache_dir,
                        max_pdfs=args.max_pdfs_per_paper,
                        max_pages=args.max_pages,
                    ): paper
                    for paper in batch
                }
                for fut in as_completed(futs):
                    res = fut.result()
                    attempted += 1
                    paper = res["paper"]
                    if res["pdfs_scanned"] > 0:
                        scanned_with_pdf += 1
                    totals["pdfs"] += res["pdfs_scanned"]
                    totals["pages"] += res["pages"]
                    totals["panels"] += res["panels"]
                    totals["bar_dot_panels"] += res["bar_dot_panels"]
                    totals["dot_panels"] += res["dot_panels"]
                    totals["brackets"] += res["brackets"]
                    if res["error"]:
                        totals["errors"] += 1

                    hits = res["hits"]
                    if hits:
                        for h in hits:
                            rule_counts[h["rule"]] += 1
                            all_hits.append((paper, h))
                            out_fh.write(
                                json.dumps({"paper_id": paper["pmcid"], **h}, sort_keys=True) + "\n"
                            )
                        out_fh.flush()
                        if args.insert_hits:
                            with connect() as db:
                                new_ids = insert_hits(db, paper, hits)
                                inserted_total += len(new_ids)

                    print(
                        f"[{scanned_with_pdf}/{args.limit}] {paper['pmcid']} "
                        f"({paper.get('predicted_grade')}, {paper.get('year')}, "
                        f"cites={paper.get('citations')}, {paper.get('journal')}) "
                        f"pdfs={res['pdfs_scanned']} pages={res['pages']} "
                        f"panels={res['panels']} bar_dot={res['bar_dot_panels']} "
                        f"brackets={res['brackets']} hits={len(hits)} "
                        f"t={res['elapsed_s']}s"
                        + (f" err={res['error']}" if res["error"] else ""),
                        flush=True,
                    )

    elapsed = round(time.monotonic() - start, 2)
    print(
        f"DONE attempted={attempted} scanned_pdf_papers={scanned_with_pdf} "
        f"pdfs={totals['pdfs']} pages={totals['pages']} panels={totals['panels']} "
        f"bar_dot_panels={totals['bar_dot_panels']} dot_panels={totals['dot_panels']} "
        f"brackets={totals['brackets']} hits={len(all_hits)} "
        f"by_rule={dict(rule_counts)} inserted={inserted_total} "
        f"errors={totals['errors']} elapsed_s={elapsed}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
