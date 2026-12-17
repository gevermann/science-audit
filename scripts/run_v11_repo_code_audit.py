#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "requests>=2.32",
#   "psycopg[binary]>=3.2",
#   "defusedxml>=0.7",
#   "lxml>=5",
#   "numpy>=2",
#   "scipy>=1.14",
#   "pandas>=2",
#   "scikit-learn>=1.5",
# ]
# ///
"""Pillar 3 CLI Runner: Code & Replication-Package Forensics + Sandboxed Re-Execution (batch_v11/code_*).

Queries high-citation Grade-S/A papers from Postgres whose JATS XML or `grade_s_candidates`
metadata links GitHub, Zenodo, OSF, or Dryad repositories; politely downloads bounded
code/data packages into `~/.cache/v11_repo_code/<paper_id>/`; runs all 4
`batch_v11/code_*` detectors; and optionally inserts verified hits atomically into
`scanner_hits` under `pg_advisory_xact_lock(99001)`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from batch_scanner.detectors.repo_code_audit import (
    DEFAULT_CACHE_DIR,
    PoliteRepoFetcher,
    audit_repository,
    extract_code_repo_links,
    extract_paper_metrics,
)
from scripts.audit_db import connect

PMC_S3_URL = "https://pmc-oa-opendata.s3.amazonaws.com/"
EPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EPMC_FULLTEXT_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"

EPMC_QUERIES = [
    '"github.com" AND "SMOTE" AND OPEN_ACCESS:Y',
    '"github.com" AND "scikit-learn" AND "AUROC" AND OPEN_ACCESS:Y',
    '"github.com" AND "XGBoost" AND "AUC" AND OPEN_ACCESS:Y',
    '"zenodo.org" AND "scikit-learn" AND OPEN_ACCESS:Y',
]


def _extract_urls_from_json(value: Any) -> list[str]:
    urls: list[str] = []
    if isinstance(value, str):
        urls.append(value)
    elif isinstance(value, list):
        for item in value:
            urls.extend(_extract_urls_from_json(item))
    elif isinstance(value, dict):
        for v in value.values():
            urls.extend(_extract_urls_from_json(v))
    return urls


def discover_epmc_repo_pmcids(
    session: requests.Session,
    *,
    max_pmcids: int = 600,
    min_interval: float = 0.5,
) -> list[str]:
    """Use Europe PMC Search API to discover Open-Access PMCIDs that link GitHub/Zenodo/OSF."""
    seen: list[str] = []
    seen_set: set[str] = set()
    per_query = max(60, max_pmcids // max(1, len(EPMC_QUERIES)))

    for query in EPMC_QUERIES:
        cursor = "*"
        collected_here = 0
        while cursor and collected_here < per_query and len(seen) < max_pmcids:
            payload = None
            for attempt in range(3):
                time.sleep(min_interval if attempt == 0 else min(4.0, 1.5 * attempt))
                try:
                    resp = session.get(
                        EPMC_SEARCH_URL,
                        params={
                            "query": query,
                            "resultType": "lite",
                            "format": "json",
                            "pageSize": min(100, per_query - collected_here),
                            "cursorMark": cursor,
                            "sort": "CITED desc",
                        },
                        timeout=20,
                    )
                    if resp.status_code == 200:
                        payload = resp.json()
                        break
                    if resp.status_code not in (429, 500, 502, 503, 504):
                        break
                except (requests.RequestException, ValueError):
                    continue
            if not payload:
                break

            results = (payload.get("resultList") or {}).get("result") or []
            if not results:
                break
            for item in results:
                pmcid = item.get("pmcid")
                if pmcid and pmcid.startswith("PMC") and pmcid not in seen_set:
                    seen_set.add(pmcid)
                    seen.append(pmcid)
                    collected_here += 1
            nxt = payload.get("nextCursorMark")
            if not nxt or nxt == cursor:
                break
            cursor = nxt
    return seen


def select_candidates(
    *,
    limit: int,
    min_citations: int,
    explicit_pmcids: list[str] | None = None,
    session: requests.Session | None = None,
) -> list[dict[str, Any]]:
    """Query Postgres `grade_s_candidates` for high-citation Grade-S/A papers with code/data repos."""
    with connect() as conn:
        if explicit_pmcids:
            rows = conn.execute(
                """
                SELECT pmcid, doi, title, journal, year, citations, predicted_grade,
                       corpus_source, s3_key, source_urls, impact_signals
                FROM grade_s_candidates
                WHERE pmcid = ANY(%s)
                ORDER BY citations DESC
                """,
                (explicit_pmcids,),
            ).fetchall()
            found_ids = {r["pmcid"] for r in rows}
            for pid in explicit_pmcids:
                if pid not in found_ids:
                    rows.append(
                        {
                            "pmcid": pid,
                            "doi": None,
                            "title": "",
                            "journal": "",
                            "year": None,
                            "citations": 0,
                            "predicted_grade": "A",
                            "corpus_source": "manual",
                            "source_urls": [],
                            "impact_signals": {},
                        }
                    )
            return list(rows)[:limit]

        # 1) Directly linked repo candidates already recorded in grade_s_candidates
        direct_rows = conn.execute(
            """
            SELECT pmcid, doi, title, journal, year, citations, predicted_grade,
                   corpus_source, s3_key, source_urls, impact_signals
            FROM grade_s_candidates
            WHERE predicted_grade IN ('S', 'A')
              AND citations >= %s
              AND (
                source_urls::text ~* 'github\\.com|zenodo|osf\\.io|dryad'
                OR impact_signals::text ~* 'github\\.com|zenodo|osf\\.io|dryad'
              )
            ORDER BY citations DESC, priority_score DESC
            LIMIT %s
            """,
            (min_citations, max(10, limit // 3)),
        ).fetchall()

        selected: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        # 2) Europe PMC Open-Access papers referencing GitHub/Zenodo/OSF intersected with Grade-S/A DB rows
        epmc_session = session or requests.Session()
        epmc_pmcids = discover_epmc_repo_pmcids(epmc_session, max_pmcids=max(300, limit * 12))
        epmc_rows: list[dict[str, Any]] = []
        if epmc_pmcids:
            epmc_rows = conn.execute(
                """
                SELECT pmcid, doi, title, journal, year, citations, predicted_grade,
                       corpus_source, s3_key, source_urls, impact_signals
                FROM grade_s_candidates
                WHERE pmcid = ANY(%s)
                  AND predicted_grade IN ('S', 'A')
                  AND citations >= %s
                ORDER BY (CASE WHEN predicted_grade = 'S' THEN 0 ELSE 1 END),
                         citations DESC, priority_score DESC
                LIMIT %s
                """,
                (epmc_pmcids, min_citations, limit * 2),
            ).fetchall()

        # Interleave PMC GitHub/ML papers first (richer JATS + Python/Jupyter repos) with datacite Zenodo rows
        for row in epmc_rows:
            if row["pmcid"] not in seen_ids:
                seen_ids.add(row["pmcid"])
                selected.append(dict(row))
            if len(selected) >= max(limit - min(8, len(direct_rows)), int(limit * 0.8)):
                break

        for row in direct_rows:
            if row["pmcid"] not in seen_ids:
                seen_ids.add(row["pmcid"])
                selected.append(dict(row))
            if len(selected) >= limit:
                break

        # Top up with remaining epmc_rows if still below limit
        for row in epmc_rows:
            if len(selected) >= limit:
                break
            if row["pmcid"] not in seen_ids:
                seen_ids.add(row["pmcid"])
                selected.append(dict(row))

        return selected[:limit]


def fetch_jats_xml_cached(
    pmcid: str,
    cache_dir: Path,
    session: requests.Session,
    *,
    s3_key: str | None = None,
    min_interval: float = 0.5,
) -> str | None:
    """Fetch JATS XML for a PMC article (PMC OA S3 first, then Europe PMC fallback) and cache it."""
    if not pmcid.startswith("PMC"):
        return None
    paper_dir = cache_dir / pmcid
    paper_dir.mkdir(parents=True, exist_ok=True)
    xml_path = paper_dir / "article.xml"
    if xml_path.is_file() and xml_path.stat().st_size > 200:
        return xml_path.read_text(encoding="utf-8", errors="replace")

    # 1) Direct AWS PMC OA S3 XML (fast & reliable, avoids EPMC 503s)
    if s3_key and s3_key.lower().endswith((".xml", ".nxml")):
        try:
            resp = session.get(PMC_S3_URL + quote(s3_key), timeout=15)
            if resp.status_code == 200 and len(resp.content) > 200:
                xml_path.write_bytes(resp.content)
                return resp.content.decode("utf-8", errors="replace")
        except requests.RequestException:
            pass

    # 2) Europe PMC fullTextXML fallback
    time.sleep(min_interval)
    try:
        resp = session.get(EPMC_FULLTEXT_URL.format(pmcid=pmcid), timeout=20)
        if resp.status_code != 200 or len(resp.content) < 200:
            return None
        xml_path.write_bytes(resp.content)
        return resp.content.decode("utf-8", errors="replace")
    except requests.RequestException:
        return None


def insert_hits_atomic(hits: list[dict[str, Any]]) -> list[int]:
    """Atomically insert verified batch_v11/code_* hits into `scanner_hits` under advisory lock 99001."""
    if not hits:
        return []
    inserted_ids: list[int] = []
    with connect() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(99001)")
            next_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS id FROM scanner_hits").fetchone()["id"]
            for hit in hits:
                paper_id = hit["paper_id"]
                scanner_name = hit["scanner_name"]
                fingerprint = hit["fingerprint"]
                existing = conn.execute(
                    """
                    SELECT id FROM scanner_hits
                    WHERE paper_id = %s
                      AND scanner_name = %s
                      AND evidence_json->>'fingerprint' = %s
                    """,
                    (paper_id, scanner_name, fingerprint),
                ).fetchone()
                if existing:
                    continue

                evidence = {k: v for k, v in hit.items() if k != "paper_id"}
                conn.execute(
                    """
                    INSERT INTO scanner_hits (id, paper_id, scanner_name, score, status, summary, evidence_json)
                    VALUES (%s, %s, %s, %s, 'new', %s, %s)
                    """,
                    (
                        next_id,
                        paper_id,
                        scanner_name,
                        float(hit.get("score", 0.95)),
                        str(hit.get("summary", f"Review {hit['rule'].replace('_', ' ')}"))[:500],
                        Jsonb(evidence),
                    ),
                )
                inserted_ids.append(next_id)
                next_id += 1

    # Post-commit readback verification on a fresh connection
    if inserted_ids:
        with connect() as verify_conn:
            cnt = verify_conn.execute(
                "SELECT COUNT(*) AS c FROM scanner_hits WHERE id = ANY(%s)",
                (inserted_ids,),
            ).fetchone()["c"]
            if cnt != len(inserted_ids):
                raise RuntimeError(f"Post-commit readback mismatch: expected {len(inserted_ids)}, got {cnt}")
    return inserted_ids


def audit_paper_candidate(
    paper: dict[str, Any],
    fetcher: PoliteRepoFetcher,
    session: requests.Session,
    *,
    cache_dir: Path,
    max_repos_per_paper: int = 2,
    enable_sandbox: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    pmcid = paper["pmcid"]
    jats_xml = fetch_jats_xml_cached(pmcid, cache_dir, session, s3_key=paper.get("s3_key"))
    extra_urls = _extract_urls_from_json(paper.get("source_urls")) + _extract_urls_from_json(
        paper.get("impact_signals")
    )
    links = extract_code_repo_links(jats_xml, extra_urls=extra_urls)
    paper_metrics = extract_paper_metrics(jats_xml) if jats_xml else {}

    paper_report: dict[str, Any] = {
        "paper_id": pmcid,
        "doi": paper.get("doi"),
        "journal": paper.get("journal"),
        "year": paper.get("year"),
        "citations": paper.get("citations"),
        "predicted_grade": paper.get("predicted_grade"),
        "links_found": len(links),
        "repos_audited": [],
        "hits_count": 0,
    }
    paper_hits: list[dict[str, Any]] = []

    for link in links[:max_repos_per_paper]:
        fetched = fetcher.fetch_repo(pmcid, link)
        repo_summary = {
            "provider": fetched.provider,
            "repo_id": fetched.repo_id,
            "repo_url": fetched.repo_url,
            "commit_sha": fetched.commit_sha,
            "status": fetched.status,
            "files_count": len(fetched.files),
            "total_bytes": fetched.total_bytes,
            "from_cache": fetched.from_cache,
            "error": fetched.error,
        }
        paper_report["repos_audited"].append(repo_summary)

        if fetched.status != "ok" or not fetched.files:
            continue

        hits = audit_repository(
            fetched.local_dir,
            fetched.files,
            repo_url=fetched.repo_url,
            repo_provider=fetched.provider,
            repo_id=fetched.repo_id,
            commit_sha=fetched.commit_sha,
            paper_metrics=paper_metrics,
            enable_sandbox=enable_sandbox,
        )
        for h in hits:
            h["paper_id"] = pmcid
            h["paper_doi"] = paper.get("doi")
            h["paper_journal"] = paper.get("journal")
            h["paper_year"] = paper.get("year")
            h["paper_citations"] = paper.get("citations")
            h["grade"] = paper.get("predicted_grade")
            paper_hits.append(h)

    paper_report["hits_count"] = len(paper_hits)
    return paper_report, paper_hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=40, help="Maximum papers to audit (default: 40)")
    parser.add_argument("--min-citations", type=int, default=50, help="Minimum citations filter (default: 50)")
    parser.add_argument("--insert-hits", action="store_true", help="Insert verified hits into scanner_hits")
    parser.add_argument("--no-sandbox", action="store_true", help="Disable sandboxed Python re-execution")
    parser.add_argument("--max-repos-per-paper", type=int, default=2, help="Max linked repos to fetch per paper")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="Local cache directory")
    parser.add_argument("--pmcids", type=str, default="", help="Comma-separated specific PMCIDs to audit")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to write full JSON audit report")
    args = parser.parse_args(argv)

    explicit = [p.strip() for p in args.pmcids.split(",") if p.strip()] if args.pmcids else None
    session = requests.Session()
    session.headers.setdefault(
        "User-Agent",
        "AuditScience-CodeForensics/1.1 (+https://audit.science; polite-academic-audit)",
    )
    fetcher = PoliteRepoFetcher(cache_dir=args.cache_dir, min_interval=0.55)

    try:
        candidates = select_candidates(
            limit=args.limit,
            min_citations=args.min_citations,
            explicit_pmcids=explicit,
            session=session,
        )
        print(
            f"[v11/code] Selected {len(candidates)} Grade-S/A candidate papers (min_citations={args.min_citations})",
            flush=True,
        )

        reports: list[dict[str, Any]] = []
        all_hits: list[dict[str, Any]] = []
        repos_with_code = 0

        for idx, paper in enumerate(candidates, 1):
            rep, hits = audit_paper_candidate(
                paper,
                fetcher,
                session,
                cache_dir=args.cache_dir,
                max_repos_per_paper=args.max_repos_per_paper,
                enable_sandbox=not args.no_sandbox,
            )
            reports.append(rep)
            all_hits.extend(hits)
            ok_repos = [r for r in rep["repos_audited"] if r["status"] == "ok"]
            repos_with_code += len(ok_repos)
            print(
                f"  [{idx}/{len(candidates)}] {paper['pmcid']} (cit={paper.get('citations')}, grade={paper.get('predicted_grade')}) "
                f"links={rep['links_found']} ok_repos={len(ok_repos)} hits={len(hits)}",
                flush=True,
            )

        by_rule = Counter(h["scanner_name"] for h in all_hits)
        inserted_ids: list[int] = []
        if args.insert_hits and all_hits:
            inserted_ids = insert_hits_atomic(all_hits)

        summary = {
            "papers_audited": len(candidates),
            "repos_with_code": repos_with_code,
            "total_hits": len(all_hits),
            "hits_by_scanner": dict(by_rule),
            "inserted_hit_ids": inserted_ids,
            "inserted_count": len(inserted_ids),
        }
        print("\n=== Pillar 3 (batch_v11/code_*) Summary ===", flush=True)
        print(json.dumps(summary, indent=2), flush=True)

        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps({"summary": summary, "papers": reports, "hits": all_hits}, indent=2),
                encoding="utf-8",
            )
        return 0
    finally:
        fetcher.close()
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
