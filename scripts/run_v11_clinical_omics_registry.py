# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "lxml>=5",
#   "numpy>=2,<3",
#   "psycopg[binary]>=3.2,<4",
#   "requests>=2.32,<3",
#   "scipy>=1.14,<2",
# ]
# ///
"""Run batch_v11 ClinicalTrials.gov, GEO metadata cross-check & RCT Carlisle-Stouffer audits.

Queries high-citation Grade-S/A papers from PostgreSQL, fetches JATS XML from PMC S3
(or Europe PMC fallback) with local caching, runs Pillar 4 detectors, and optionally
inserts verified hits into ``scanner_hits`` under ``pg_advisory_xact_lock(99001)``.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import quote

import requests
from lxml import etree
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from batch_scanner.detectors.clinical_omics_registry import (  # noqa: E402
    DEFAULT_CACHE_DIR,
    GSE_RX,
    NCT_RX,
    RegistryClient,
    hit_fingerprint,
    scan_xml_bytes,
)
from scripts.audit_db import connect  # noqa: E402

S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com/"
EPMC_BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/"

CLINICAL_JOURNALS = (
    "N Engl J Med",
    "Lancet",
    "Lancet Oncol",
    "Lancet Infect Dis",
    "Lancet Neurol",
    "Lancet Respir Med",
    "Lancet Glob Health",
    "Lancet Psychiatry",
    "Lancet Diabetes Endocrinol",
    "JAMA",
    "JAMA Oncol",
    "JAMA Intern Med",
    "JAMA Neurol",
    "JAMA Psychiatry",
    "JAMA Cardiol",
    "JAMA Netw Open",
    "BMJ",
    "Nat Med",
    "J Clin Oncol",
    "Circulation",
    "Ann Intern Med",
    "Eur Heart J",
)

RELEVANT_XML_RX = re.compile(
    r"NCT\d{8}|\brandomi[sz](?:ed|ing|ation)\b|GSE\d{3,8}",
    re.IGNORECASE,
)


def query_candidates(
    db,
    *,
    limit: int,
    min_citations: int,
    grades: tuple[str, ...],
    mode: str,
) -> list[dict]:
    """Query balanced clinical trial and omics candidates from grade_s_candidates."""
    overfetch = max(limit * 4, 120)
    clinical_rows: list[dict] = []
    omics_rows: list[dict] = []

    if mode in ("all", "clinical", "rct"):
        clinical_rows = db.execute(
            """
            SELECT pmcid, pmid, doi, title, journal, year, citations,
                   predicted_grade, s3_key, citing_ncts
            FROM grade_s_candidates
            WHERE predicted_grade = ANY(%s)
              AND citations >= %s
              AND pmcid LIKE 'PMC%%'
              AND (
                    journal = ANY(%s)
                    OR title ~* '\\brandomi[sz](?:ed|ing|ation)\\b'
                    OR (citing_ncts IS NOT NULL AND jsonb_array_length(citing_ncts) > 0)
                  )
              AND title !~* 'meta[- ]?analysis|systematic review|study protocol|trial protocol|mendelian randomi[sz]|risk of bias|appraisal tool|erratum|correction|corrigendum|retraction|editorial|commentary|guideline|pooled analysis|secondary analysis|post[- ]?hoc|subgroup analysis'
            ORDER BY
                CASE WHEN journal = ANY(%s) AND title ~* '\\brandomi[sz](?:ed|ing|ation)|trial|versus|placebo' THEN 0
                     WHEN journal = ANY(%s) THEN 1
                     WHEN citing_ncts IS NOT NULL AND jsonb_array_length(citing_ncts) > 0 THEN 2
                     ELSE 3 END,
                citations DESC,
                pmcid
            LIMIT %s
            """,
            (
                list(grades),
                min_citations,
                list(CLINICAL_JOURNALS),
                list(CLINICAL_JOURNALS),
                list(CLINICAL_JOURNALS),
                overfetch,
            ),
        ).fetchall()

    if mode in ("all", "geo"):
        omics_rows = db.execute(
            """
            SELECT pmcid, pmid, doi, title, journal, year, citations,
                   predicted_grade, s3_key, citing_ncts
            FROM grade_s_candidates
            WHERE predicted_grade = ANY(%s)
              AND citations >= %s
              AND pmcid LIKE 'PMC%%'
              AND title ~* 'RNA[- ]?seq|transcriptom|microarray|expression profil|epigenom|ChIP[- ]?seq|ATAC[- ]?seq|methylat|proteom|gene expression'
              AND title !~* 'review|meta[- ]?analysis|protocol|software|benchmark|pipeline|package|database|tool\\b|reconstruct|alignment|integrat(?:ed|ing) analysis|scenic|seurat|stringtie|trinity'
            ORDER BY citations DESC, pmcid
            LIMIT %s
            """,
            (list(grades), min_citations, overfetch),
        ).fetchall()

    # Interleave clinical (~60%) and omics (~40%) so --limit scans both pools
    if mode == "all":
        merged: list[dict] = []
        seen: set[str] = set()
        ci = oi = 0
        while (ci < len(clinical_rows) or oi < len(omics_rows)) and len(merged) < overfetch:
            for _ in range(3):
                if ci < len(clinical_rows):
                    row = clinical_rows[ci]
                    ci += 1
                    if row["pmcid"] not in seen:
                        seen.add(row["pmcid"])
                        merged.append(dict(row, _pool="clinical"))
            for _ in range(2):
                if oi < len(omics_rows):
                    row = omics_rows[oi]
                    oi += 1
                    if row["pmcid"] not in seen:
                        seen.add(row["pmcid"])
                        merged.append(dict(row, _pool="omics"))
        return merged

    rows = clinical_rows if mode in ("clinical", "rct") else omics_rows
    pool_tag = "clinical" if mode in ("clinical", "rct") else "omics"
    return [dict(r, _pool=pool_tag) for r in rows]


def fetch_pmc_xml(
    paper: dict,
    cache_dir: Path,
    session: requests.Session,
) -> bytes | None:
    """Fetch and locally gzip-cache JATS XML for a PMC article."""
    pmcid = paper["pmcid"]
    xml_cache = cache_dir / "xml" / f"{pmcid}.xml.gz"
    if xml_cache.is_file():
        try:
            return gzip.decompress(xml_cache.read_bytes())
        except (OSError, EOFError):
            pass

    s3_key = (paper.get("s3_key") or "").strip()
    urls: list[str] = []
    if s3_key.lower().endswith((".xml", ".nxml")):
        urls.append(S3_BASE + quote(s3_key))
    urls.append(f"{S3_BASE}{pmcid}.1/{pmcid}.1.xml")
    urls.append(f"{EPMC_BASE}{pmcid}/fullTextXML")

    for url in urls:
        try:
            resp = session.get(url, timeout=25)
            if resp.status_code == 200 and b"<article" in resp.content[:8192]:
                xml_cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = xml_cache.with_suffix(".xml.gz.tmp")
                tmp.write_bytes(gzip.compress(resp.content, compresslevel=3))
                tmp.replace(xml_cache)
                return resp.content
        except requests.RequestException:
            continue

    # Last resort: S3 prefix listing to find latest version XML key
    try:
        resp = session.get(
            S3_BASE,
            params={"list-type": 2, "prefix": f"{pmcid}."},
            timeout=15,
        )
        if resp.status_code == 200:
            root = etree.fromstring(resp.content)
            keys = [
                el.text
                for el in root.findall("{*}Contents/{*}Key")
                if el.text and el.text.lower().endswith((".xml", ".nxml"))
            ]
            if keys:
                key = sorted(keys)[-1]
                r2 = session.get(S3_BASE + quote(key), timeout=25)
                if r2.status_code == 200 and b"<article" in r2.content[:8192]:
                    xml_cache.parent.mkdir(parents=True, exist_ok=True)
                    tmp = xml_cache.with_suffix(".xml.gz.tmp")
                    tmp.write_bytes(gzip.compress(r2.content, compresslevel=3))
                    tmp.replace(xml_cache)
                    return r2.content
    except (requests.RequestException, etree.XMLSyntaxError):
        pass

    return None


def insert_hits(db, records: list[dict]) -> int:
    """Insert verified batch_v11 hits into scanner_hits under advisory lock 99001."""
    if not records:
        return 0
    inserted = 0
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(99001)")
        next_id = db.execute(
            "SELECT COALESCE(MAX(id), 0) + 1 AS id FROM scanner_hits"
        ).fetchone()["id"]
        for rec in records:
            paper_id = rec["paper_id"]
            scanner_name = "batch_v11/" + rec["rule"]
            fp = rec["fingerprint"]
            exists = db.execute(
                """
                SELECT id FROM scanner_hits
                WHERE paper_id = %s
                  AND scanner_name = %s
                  AND evidence_json->>'fingerprint' = %s
                """,
                (paper_id, scanner_name, fp),
            ).fetchone()
            if exists:
                continue
            evidence_json = {
                "rule": rec["rule"],
                "module": rec["module"],
                "asset": rec["asset"],
                "score": rec["score"],
                "fingerprint": fp,
                "grade": rec.get("grade"),
                "citations": rec.get("citations"),
                "journal": rec.get("journal"),
                "title": rec.get("title"),
                "evidence": rec["evidence"],
            }
            db.execute(
                """
                INSERT INTO scanner_hits
                    (id, paper_id, scanner_name, score, status, summary, evidence_json)
                VALUES (%s, %s, %s, %s, 'new', %s, %s)
                """,
                (
                    next_id,
                    paper_id,
                    scanner_name,
                    float(rec["score"]),
                    rec["summary"][:500],
                    Jsonb(evidence_json),
                ),
            )
            next_id += 1
            inserted += 1
    return inserted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=60, help="Number of eligible papers to scan")
    parser.add_argument("--min-citations", type=int, default=50, help="Minimum citation threshold")
    parser.add_argument(
        "--grades",
        type=str,
        default="S,A",
        help="Comma-separated predicted_grade values (default: S,A)",
    )
    parser.add_argument(
        "--mode",
        choices=("all", "clinical", "rct", "geo"),
        default="all",
        help="Detector/corpus subset to run",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help="Local cache directory for CT.gov JSON, GEO SOFT, and PMC XML",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional JSONL output file for hits")
    parser.add_argument(
        "--insert-hits",
        action="store_true",
        help="Insert verified hits into scanner_hits (status='new')",
    )
    args = parser.parse_args(argv)

    if args.limit < 1:
        parser.error("--limit must be >= 1")
    grades = tuple(g.strip().upper() for g in args.grades.split(",") if g.strip())
    if not grades:
        parser.error("--grades must contain at least one grade")

    cache_dir = args.cache_dir.expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    client = RegistryClient(cache_dir=cache_dir)
    xml_session = requests.Session()
    xml_session.headers["User-Agent"] = (
        "AuditScienceForensics/1.1 (+https://audit.science; research-audit)"
    )

    t0 = time.monotonic()
    with connect() as db:
        candidates = query_candidates(
            db,
            limit=args.limit,
            min_citations=args.min_citations,
            grades=grades,
            mode=args.mode,
        )

    print(
        f"v11 clinical/omics registry audit: candidates={len(candidates)} "
        f"target_limit={args.limit} min_citations={args.min_citations} "
        f"grades={grades} mode={args.mode} insert={args.insert_hits}",
        flush=True,
    )

    enable_ctgov = args.mode in ("all", "clinical")
    enable_carlisle = args.mode in ("all", "clinical", "rct")
    enable_geo = args.mode in ("all", "geo")

    stats = Counter()
    all_records: list[dict] = []

    for paper in candidates:
        if stats["scanned"] >= args.limit:
            break
        pmcid = paper["pmcid"]
        xml_bytes = fetch_pmc_xml(paper, cache_dir, xml_session)
        if not xml_bytes:
            stats["xml_fetch_failed"] += 1
            continue

        text_probe = xml_bytes.decode("utf-8", errors="ignore")
        has_nct = bool(NCT_RX.search(text_probe))
        has_rand = bool(re.search(r"\brandomi[sz](?:ed|ing|ation)\b", text_probe, re.IGNORECASE))
        has_gse = bool(GSE_RX.search(text_probe))
        if not (has_nct or has_rand or has_gse):
            stats["skipped_no_signal"] += 1
            continue

        stats["scanned"] += 1
        if has_nct:
            stats["with_nct"] += 1
        if has_rand:
            stats["with_randomized"] += 1
        if has_gse:
            stats["with_gse"] += 1

        hits = scan_xml_bytes(
            xml_bytes,
            asset=f"{pmcid}.xml",
            client=client,
            enable_ctgov=enable_ctgov and has_nct,
            enable_carlisle=enable_carlisle and has_rand,
            enable_geo=enable_geo and has_gse,
        )
        for h in hits:
            fp = hit_fingerprint(pmcid, h)
            rec = {
                "paper_id": pmcid,
                "doi": paper.get("doi"),
                "journal": paper.get("journal"),
                "year": paper.get("year"),
                "citations": paper.get("citations"),
                "grade": paper.get("predicted_grade"),
                "title": paper.get("title"),
                "fingerprint": fp,
                **h,
            }
            all_records.append(rec)
            stats[f"hit:{h['rule']}"] += 1
            print(
                f"  [HIT] {pmcid} ({paper.get('journal')}, {paper.get('year')}, "
                f"cit={paper.get('citations')}) batch_v11/{h['rule']}: {h['summary']}",
                flush=True,
            )

        if stats["scanned"] % 15 == 0:
            print(
                f"  progress: scanned={stats['scanned']}/{args.limit} "
                f"hits={len(all_records)} elapsed={time.monotonic() - t0:.1f}s",
                flush=True,
            )

    if args.out:
        out_path = args.out.expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            for rec in all_records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    inserted = 0
    if args.insert_hits and all_records:
        with connect() as db:
            inserted = insert_hits(db, all_records)

    print(
        f"DONE scanned={stats['scanned']} with_nct={stats['with_nct']} "
        f"with_randomized={stats['with_randomized']} with_gse={stats['with_gse']} "
        f"xml_failed={stats['xml_fetch_failed']} skipped_no_signal={stats['skipped_no_signal']} "
        f"total_hits={len(all_records)} inserted={inserted} "
        f"elapsed={time.monotonic() - t0:.1f}s",
        flush=True,
    )
    for k, v in sorted(stats.items()):
        if k.startswith("hit:"):
            print(f"  {k}: {v}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
