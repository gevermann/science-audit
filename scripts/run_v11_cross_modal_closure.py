#!/usr/bin/env python3
"""Run batch_v11 Pillar 5 Cross-Modal Closure forensics on clinical/oncology papers.

Queries high-citation Grade-S/A clinical and oncology papers with PDFs + JATS XML
from Postgres (`grade_s_candidates`) and PMC Open Access S3, runs:
  - batch_v11/cross_modal_km_closure
  - batch_v11/cross_modal_consort_table_closure

Temporary downloads are stored in `~/.cache/v11_cross_modal/` and
removed immediately after each paper is scanned.

Usage:
    uv run --with-requirements batch_scanner/requirements.txt \
        python scripts/run_v11_cross_modal_closure.py \
        --limit 50 --min-citations 50 --insert-hits
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from defusedxml import ElementTree as ET
from psycopg.types.json import Jsonb
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from audit_db import connect  # noqa: E402
from batch_scanner.detectors import cross_modal_closure  # noqa: E402

S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com/"
EUROPE_PMC_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "v11_cross_modal"
MAX_FILE_BYTES = 60 << 20  # 60 MiB safety cap per asset

CLINICAL_JOURNALS = (
    "N Engl J Med",
    "Lancet",
    "Lancet Oncol",
    "JAMA",
    "JAMA Oncol",
    "Nat Med",
    "J Clin Oncol",
    "Nat Commun",
    "BMJ",
    "Ann Oncol",
    "Lancet Respir Med",
    "Lancet Infect Dis",
    "Lancet Neurol",
    "Lancet Gastroenterol Hepatol",
    "Lancet Haematol",
    "Lancet Diabetes Endocrinol",
    "Circulation",
    "Eur Heart J",
    "Blood",
    "Clin Cancer Res",
    "Nat Cancer",
    "JAMA Netw Open",
    "JAMA Intern Med",
    "JAMA Neurol",
    "Br J Cancer",
)

FLAGSHIP_TIER1_JOURNALS = (
    "N Engl J Med",
    "Lancet",
    "Lancet Oncol",
    "JAMA",
    "JAMA Oncol",
    "Nat Med",
    "J Clin Oncol",
    "BMJ",
    "Ann Oncol",
)

SUPPLEMENT_PDF_RX = re.compile(
    r"(?:appendix|supp|moesm|esm|mmc\d+|data[- _]?sharing|protocol|checklist|table)",
    re.IGNORECASE,
)


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "ScienceAudit-v11-CrossModal/1.0 (https://audit.science)"})
    s.mount(
        "https://",
        HTTPAdapter(
            max_retries=Retry(
                total=3,
                backoff_factor=0.6,
                respect_retry_after_header=True,
                status_forcelist=[429, 500, 502, 503, 504],
            )
        ),
    )
    return s


def query_candidates(
    conn,
    *,
    limit: int,
    min_citations: int,
    offset: int = 0,
    pool_multiplier: int = 6,
    pmcids: list[str] | None = None,
) -> list[dict[str, Any]]:
    if pmcids:
        return conn.execute(
            """
            SELECT pmcid, doi, title, journal, year, citations, predicted_grade,
                   corpus_source, s3_key, ftp_path
            FROM grade_s_candidates
            WHERE pmcid = ANY(%s)
            ORDER BY citations DESC NULLS LAST, pmcid
            """,
            (pmcids,),
        ).fetchall()

    pool_limit = max(limit * pool_multiplier, limit + 50)
    return conn.execute(
        """
        SELECT pmcid, doi, title, journal, year, citations, predicted_grade,
               corpus_source, s3_key, ftp_path
        FROM grade_s_candidates
        WHERE predicted_grade IN ('S', 'A')
          AND COALESCE(citations, 0) >= %s
          AND left(pmcid, 3) = 'PMC'
          AND corpus_source = 'pmc_oa'
          AND journal = ANY(%s)
          AND (
              title ILIKE '%%randomized%%'
              OR title ILIKE '%%randomised%%'
              OR title ILIKE '%%phase 3%%'
              OR title ILIKE '%%phase iii%%'
              OR title ILIKE '%%phase 2%%'
              OR title ILIKE '%%phase ii%%'
              OR title ILIKE '%%clinical trial%%'
              OR title ILIKE '%%trial%%'
              OR title ILIKE '%%survival%%'
              OR title ILIKE '%%chemotherapy%%'
              OR title ILIKE '%%immunotherapy%%'
              OR title ILIKE '%%carcinoma%%'
              OR title ILIKE '%%melanoma%%'
              OR title ILIKE '%%leukemia%%'
              OR title ILIKE '%%lymphoma%%'
              OR title ILIKE '%%myeloma%%'
              OR title ILIKE '%%cancer%%'
              OR title ILIKE '%%placebo%%'
          )
          AND title NOT ILIKE '%%meta-analysis%%'
          AND title NOT ILIKE '%%systematic review%%'
          AND title NOT ILIKE '%%protocol%%'
        ORDER BY
          (journal = ANY(%s)) DESC,
          (title ILIKE '%%randomized%%' OR title ILIKE '%%randomised%%' OR title ILIKE '%%phase 3%%' OR title ILIKE '%%phase iii%%') DESC,
          COALESCE(year, 0) >= 2020 DESC,
          citations DESC,
          pmcid
        LIMIT %s OFFSET %s
        """,
        (min_citations, list(CLINICAL_JOURNALS), list(FLAGSHIP_TIER1_JOURNALS), pool_limit, offset),
    ).fetchall()


def _download_bounded(session: requests.Session, url: str, dest: Path) -> bool:
    with session.get(url, stream=True, timeout=(8, 35)) as resp:
        if resp.status_code != 200:
            return False
        cl = resp.headers.get("Content-Length")
        if cl and cl.isdigit() and int(cl) > MAX_FILE_BYTES:
            return False
        written = 0
        with dest.open("wb") as out:
            for chunk in resp.iter_content(chunk_size=1 << 18):
                if not chunk:
                    continue
                written += len(chunk)
                if written > MAX_FILE_BYTES:
                    dest.unlink(missing_ok=True)
                    return False
                out.write(chunk)
    return written > 0


def fetch_paper_assets(
    session: requests.Session, paper: dict[str, Any], paper_dir: Path
) -> tuple[Path | None, Path | None]:
    """Fetch main article PDF and JATS XML from PMC OA S3 into paper_dir."""
    pmc = paper["pmcid"]
    s3_key = paper.get("s3_key") or ""
    prefix = s3_key.split("/")[0] if "/" in s3_key else ""
    params = {
        "list-type": 2,
        "prefix": (prefix + "/") if re.fullmatch(pmc + r"\.\d+", prefix) else (pmc + "."),
    }

    versions: dict[int, list[tuple[str, int]]] = {}
    while True:
        resp = session.get(S3_BASE, params=params, timeout=15)
        if resp.status_code != 200:
            break
        root = ET.fromstring(resp.content)
        for item in root.findall("{*}Contents"):
            k = item.findtext("{*}Key") or ""
            m = re.match(pmc + r"\.(\d+)/", k)
            if not m:
                continue
            size = int(item.findtext("{*}Size") or "0")
            versions.setdefault(int(m.group(1)), []).append((k, size))
        token = root.findtext("{*}NextContinuationToken")
        if not token:
            break
        params["continuation-token"] = token

    if not versions:
        return None, None

    objects = versions[max(versions)]

    # Select main article PDF (prefer exact <PMCid>.*.pdf, else largest non-supplement PDF)
    pdf_candidates = [(k, sz) for k, sz in objects if k.lower().endswith(".pdf") and 0 < sz <= MAX_FILE_BYTES]
    main_pdf_key = None
    for k, _ in pdf_candidates:
        fname = k.rsplit("/", 1)[-1].lower()
        if fname.startswith(pmc.lower()):
            main_pdf_key = k
            break
    if main_pdf_key is None:
        non_supp = [(k, sz) for k, sz in pdf_candidates if not SUPPLEMENT_PDF_RX.search(k.rsplit("/", 1)[-1])]
        if non_supp:
            non_supp.sort(key=lambda pair: pair[1], reverse=True)
            main_pdf_key = non_supp[0][0]

    # Select main article XML
    xml_candidates = [(k, sz) for k, sz in objects if k.lower().endswith((".xml", ".nxml")) and 0 < sz <= MAX_FILE_BYTES]
    main_xml_key = None
    for k, _ in xml_candidates:
        fname = k.rsplit("/", 1)[-1].lower()
        if fname.startswith(pmc.lower()):
            main_xml_key = k
            break
    if main_xml_key is None and xml_candidates:
        main_xml_key = xml_candidates[0][0]

    if main_pdf_key is None:
        return None, None

    paper_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = paper_dir / "article.pdf"
    if not _download_bounded(session, S3_BASE + quote(main_pdf_key), pdf_path):
        return None, None

    xml_path: Path | None = None
    if main_xml_key is not None:
        xp = paper_dir / "article.xml"
        if _download_bounded(session, S3_BASE + quote(main_xml_key), xp):
            xml_path = xp
    if xml_path is None:
        xp = paper_dir / "article.xml"
        try:
            if _download_bounded(session, EUROPE_PMC_BASE + pmc + "/fullTextXML", xp):
                xml_path = xp
        except Exception:
            pass

    return pdf_path, xml_path


def insert_hits(conn, paper: dict[str, Any], hits: list[dict[str, Any]]) -> list[int]:
    """Insert verified hits into scanner_hits under advisory lock 99001."""
    if not hits:
        return []
    inserted_ids: list[int] = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(99001)")
        next_id = conn.execute(
            "SELECT COALESCE(MAX(id), 0) + 1 AS id FROM scanner_hits"
        ).fetchone()["id"]
        for hit in hits:
            scanner_name = hit["scanner_name"]
            fp = hit["fingerprint"]
            exists = conn.execute(
                """
                SELECT id FROM scanner_hits
                WHERE paper_id = %s
                  AND scanner_name = %s
                  AND evidence_json->>'fingerprint' = %s
                """,
                (paper["pmcid"], scanner_name, fp),
            ).fetchone()
            if exists:
                continue
            evidence = {
                "fingerprint": fp,
                "module": hit.get("module", "cross_modal_v11"),
                "rule": hit["rule"],
                "subrule": hit.get("subrule"),
                "grade": paper.get("predicted_grade"),
                "journal": paper.get("journal"),
                "year": paper.get("year"),
                "citations": paper.get("citations"),
                "doi": paper.get("doi"),
                "title": paper.get("title"),
                "details": hit.get("evidence", {}),
            }
            conn.execute(
                """
                INSERT INTO scanner_hits (id, paper_id, scanner_name, score, status, summary, evidence_json)
                VALUES (%s, %s, %s, %s, 'new', %s, %s)
                """,
                (
                    next_id,
                    paper["pmcid"],
                    scanner_name,
                    float(hit.get("score", 0.95)),
                    hit["summary"][:500],
                    Jsonb(evidence),
                ),
            )
            inserted_ids.append(next_id)
            next_id += 1
    return inserted_ids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=50, help="Number of PDF+XML papers to scan.")
    parser.add_argument("--offset", type=int, default=0, help="Candidate SQL offset for sweeping deeper corpus slices.")
    parser.add_argument("--min-citations", type=int, default=50, help="Minimum citations filter.")
    parser.add_argument(
        "--insert-hits",
        action="store_true",
        help="Insert detected hits into Postgres scanner_hits under advisory lock 99001.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help="Temporary directory for downloaded PDF/XML files (cleaned after each paper).",
    )
    parser.add_argument(
        "--pmcids",
        type=str,
        default="",
        help="Optional comma-separated PMCIDs to scan instead of querying top candidates.",
    )
    parser.add_argument(
        "--pool-multiplier",
        type=int,
        default=6,
        help="Candidate pool multiplier to compensate for PMC records lacking a main PDF.",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON report output path.")
    args = parser.parse_args()

    pmcids = [p.strip() for p in args.pmcids.split(",") if p.strip()] if args.pmcids else None
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    session = make_session()

    with connect() as conn:
        candidates = query_candidates(
            conn,
            limit=args.limit,
            min_citations=args.min_citations,
            offset=args.offset,
            pool_multiplier=args.pool_multiplier,
            pmcids=pmcids,
        )

    print(
        f"[v11-cross-modal] Loaded {len(candidates)} candidates "
        f"(target limit={args.limit}, min_citations={args.min_citations}, insert_hits={args.insert_hits})",
        flush=True,
    )

    scanned = 0
    skipped_no_pdf = 0
    errors = 0
    total_hits = 0
    inserted_total = 0
    hits_by_rule: dict[str, int] = {}
    hits_by_subrule: dict[str, int] = {}
    all_results: list[dict[str, Any]] = []
    t0 = time.monotonic()

    for paper in candidates:
        if scanned >= args.limit:
            break
        pmc = paper["pmcid"]
        paper_dir = args.cache_dir / pmc
        try:
            pdf_path, xml_path = fetch_paper_assets(session, paper, paper_dir)
            if pdf_path is None:
                skipped_no_pdf += 1
                continue
            scanned += 1
            paper_hits = cross_modal_closure.scan_paper(
                pdf_path=pdf_path, xml_path=xml_path
            )
            inserted_ids: list[int] = []
            if paper_hits and args.insert_hits:
                with connect() as conn:
                    inserted_ids = insert_hits(conn, paper, paper_hits)
                inserted_total += len(inserted_ids)

            if paper_hits:
                total_hits += len(paper_hits)
                for h in paper_hits:
                    hits_by_rule[h["scanner_name"]] = hits_by_rule.get(h["scanner_name"], 0) + 1
                    sr = h.get("subrule", "unknown")
                    hits_by_subrule[sr] = hits_by_subrule.get(sr, 0) + 1
                    print(
                        f"  [HIT] {pmc} ({paper['journal']}, cit={paper['citations']}, grade={paper['predicted_grade']}): "
                        f"{h['scanner_name']} [{sr}] -> {h['summary']}",
                        flush=True,
                    )
                all_results.append(
                    {
                        "pmcid": pmc,
                        "journal": paper["journal"],
                        "year": paper["year"],
                        "citations": paper["citations"],
                        "grade": paper["predicted_grade"],
                        "doi": paper["doi"],
                        "title": paper["title"],
                        "inserted_ids": inserted_ids,
                        "hits": paper_hits,
                    }
                )
            elif scanned % 10 == 0:
                elapsed = time.monotonic() - t0
                print(
                    f"  [progress] scanned={scanned}/{args.limit} skipped_no_pdf={skipped_no_pdf} "
                    f"hits={total_hits} elapsed={elapsed:.1f}s",
                    flush=True,
                )
        except Exception as exc:
            errors += 1
            print(f"  [ERR] {pmc}: {type(exc).__name__}: {exc}", flush=True)
        finally:
            shutil.rmtree(paper_dir, ignore_errors=True)

    elapsed = time.monotonic() - t0
    summary = {
        "scanned_papers": scanned,
        "skipped_no_pdf": skipped_no_pdf,
        "errors": errors,
        "total_hits": total_hits,
        "inserted_hits": inserted_total,
        "hits_by_rule": hits_by_rule,
        "hits_by_subrule": hits_by_subrule,
        "elapsed_sec": round(elapsed, 2),
        "leads": all_results,
    }
    print(
        f"[v11-cross-modal] DONE: scanned={scanned} skipped_no_pdf={skipped_no_pdf} "
        f"errors={errors} total_hits={total_hits} inserted={inserted_total} "
        f"by_rule={hits_by_rule} by_subrule={hits_by_subrule} elapsed={elapsed:.1f}s",
        flush=True,
    )
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
