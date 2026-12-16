# /// script
# requires-python = ">=3.12"
# dependencies = ["duckdb>=1.4", "requests>=2.31", "psycopg[binary]>=3.2"]
# ///
"""Expand grade_s_candidates across ALL free public sources (>10 citations + recent flagships).

Streams included (all $0 public sources, deduplicated against existing DB rows):
  1. recent_flagship  : ALL 2024-2026 articles in 60+ flagship venues (any citation count,
                        so brand-new high-profile papers like 2026 Nature/Science/Cell are
                        scanned immediately without waiting for citations).
  2. repo_backed      : PMC articles with >min_citations citing Dryad, Zenodo, Figshare,
                        OSF, Dataverse, or GitHub data availability links (via Europe PMC).
  3. all_nihms        : ALL remaining NIH Author Manuscripts in PMC S3 with >min_citations
                        across every journal (not limited to flagship venues).
  4. all_pmc_oa       : ALL remaining PMC Open Access articles in PMC S3 with >min_citations
                        across every journal, prioritized by citations + publisher Source Data
                        availability (Springer Nature 10.1038/, eLife 10.7554/, PLOS, etc.).

Usage:
  uv run scripts/expand_free_corpus_v3.py --min-citations 10 --limit 250000          # dry-run counts
  uv run scripts/expand_free_corpus_v3.py --min-citations 10 --limit 250000 --apply  # commit to Cloud SQL
"""

import argparse
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import build_grade_s_universe as base
import expand_public_corpus_w2 as w2
from audit_db import ROOT, connect

CACHE = ROOT / "data_tmp/corpus_expansion_v3"
WAVE = "free_public_v3"

FLAGSHIP_VENUES = sorted(
    set(base.VENUES)
    | set(w2.VENUES)
    | {
        "Nature",
        "Science",
        "Cell",
        "N Engl J Med",
        "Lancet",
        "JAMA",
        "BMJ",
        "Ann Intern Med",
        "Nat Rev Drug Discov",
        "Nat Rev Cancer",
        "Nat Rev Immunol",
        "Nat Rev Neurosci",
        "Nat Rev Genet",
        "Nat Rev Mol Cell Biol",
        "Nat Phys",
        "Nat Chem",
        "Nat Mater",
        "Nat Nanotechnol",
        "Nat Photonics",
        "Nat Energy",
        "Nat Clim Chang",
        "Nat Mach Intell",
        "Nat Comput Sci",
        "Nat Ecol Evol",
        "Nat Hum Behav",
        "Nat Plants",
        "Nat Geosci",
        "Nat Astron",
        "Nat Food",
        "Nat Water",
        "Nat Synth",
        "Nat Mental Health",
        "Nat Cities",
        "Sci Robot",
        "Sci Signal",
        "Cell Genom",
        "Cell Syst",
        "Cell Chem Biol",
        "Cell Host Microbe",
        "Med",
        "JAMA Intern Med",
        "JAMA Psychiatry",
        "JAMA Pediatr",
        "JAMA Surg",
        "Lancet Psychiatry",
        "Lancet Respir Med",
        "Lancet Diabetes Endocrinol",
        "Lancet Gastroenterol Hepatol",
        "Lancet Public Health",
        "Lancet Glob Health",
        "Gastroenterology",
        "Hepatology",
        "Blood",
        "J Exp Med",
        "Am J Respir Crit Care Med",
        "Ann Neurol",
        "Brain",
        "Nucleic Acids Res",
        "Genome Biol",
        "Genome Res",
        "Mol Psychiatry",
        "Alzheimers Dement",
        "Diabetes Care",
        "J Am Soc Nephrol",
    }
)

SOURCE_DATA_DOI_PREFIXES = ("10.1038/", "10.7554/elife.", "10.1371/", "10.1126/", "10.1016/")


def repo_backed_pmcids(max_pages=40):
    """Fetch PMC IDs referencing major free data repositories (Dryad, Zenodo, Figshare, OSF, Dataverse)."""
    query = (
        'IN_PMC:Y AND HAS_FT:Y AND ('
        '"zenodo.org" OR "datadryad.org" OR "figshare.com" OR "osf.io" OR "dataverse.harvard.edu"'
        ') AND PUB_YEAR:[2015 TO 2026]'
    )
    ids = set()
    cursor = "*"
    for page_no in range(max_pages):
        try:
            page = base.cached(
                "epmc_repos",
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                query=query,
                format="json",
                pageSize=1000,
                cursorMark=cursor,
            )
        except Exception as exc:
            print(f"Warning: Europe PMC unavailable ({exc}); continuing with {len(ids)} repo IDs")
            break
        hits = page.get("resultList", {}).get("result", [])
        ids.update(p["pmcid"] for p in hits if p.get("pmcid"))
        nxt = page.get("nextCursorMark")
        if not hits or len(hits) < 1000 or not nxt or nxt == cursor:
            break
        cursor = nxt
    print(f"Europe PMC free-repository-backed PMCIDs harvested: {len(ids)}")
    return ids


def score_candidate(citations, is_flagship, is_recent_flagship, is_repo, is_nihms, doi):
    has_pub_sd = bool(doi and doi.lower().startswith(SOURCE_DATA_DOI_PREFIXES))
    base_score = 30.0 + 18.0 * math.log10(1 + max(citations, 0))
    if is_recent_flagship:
        base_score += 32.0
    elif is_flagship:
        base_score += 18.0
    if is_repo:
        base_score += 10.0
    if has_pub_sd:
        base_score += 8.0
    if is_nihms:
        base_score += 4.0
    score = min(98.0, round(base_score, 4))
    if is_recent_flagship or (is_flagship and citations >= 150) or citations >= 400:
        grade = "S"
    elif is_flagship or is_repo or citations >= 50:
        grade = "A"
    else:
        grade = "B"
    return grade, score


def build_universe(db, min_citations, recent_year, limit, skip_epmc_repos=False):
    w2.index_existing(db)
    repo_ids = set() if skip_epmc_repos else repo_backed_pmcids()

    # Pull all unseen PMC S3 records (both NIHMS and PMC OA) with valid PMIDs
    rows = db.execute(
        """
        SELECT i.pmcid, i.pmid, i.doi, i.journal, i.yr, i.mid, inv.ver
        FROM ids i
        JOIN inventory inv USING(pmcid)
        ANTI JOIN seen USING(pmcid)
        ANTI JOIN seen s USING(doi)
        WHERE i.pmid IS NOT NULL
        QUALIFY count(*) OVER (PARTITION BY i.pmid) = 1
        """
    ).fetchall()
    print(f"Unseen PMC S3 inventory rows with unique PMID: {len(rows):,}")

    flagship_set = set(FLAGSHIP_VENUES)
    recent_flagships = []
    nihms_pool = []
    repo_pool = []
    oa_flagship_pool = []
    oa_broad_pool = []

    for r in rows:
        pmcid, pmid, doi, journal, yr, mid, ver = r
        is_flagship = journal in flagship_set
        is_nihms = bool(mid)
        if is_flagship and yr and yr >= recent_year:
            recent_flagships.append(r)
        elif pmcid in repo_ids:
            repo_pool.append(r)
        elif is_nihms:
            nihms_pool.append(r)
        elif is_flagship:
            oa_flagship_pool.append(r)
        else:
            oa_broad_pool.append(r)

    print(
        f"Unseen pools: recent_flagship={len(recent_flagships):,}, "
        f"repo_backed={len(repo_pool):,}, nihms={len(nihms_pool):,}, "
        f"oa_flagship={len(oa_flagship_pool):,}, oa_broad={len(oa_broad_pool):,}"
    )

    # Prioritize Springer Nature / eLife / PLOS / Science / Cell DOIs and recent years inside broad pools.
    def _sort_key(r):
        return (
            bool(r[2] and r[2].lower().startswith(SOURCE_DATA_DOI_PREFIXES)),
            r[4] or 0,
        )

    nihms_pool.sort(key=_sort_key, reverse=True)
    oa_flagship_pool.sort(key=_sort_key, reverse=True)
    oa_broad_pool.sort(key=_sort_key, reverse=True)

    # Keep iCite query batch bounded cleanly per wave so a 100k wave finishes in minutes.
    nihms_cap = min(len(nihms_pool), max(limit, 80_000))
    broad_cap = min(len(oa_broad_pool), max(limit, 80_000))
    to_query = (
        recent_flagships
        + repo_pool
        + oa_flagship_pool
        + nihms_pool[:nihms_cap]
        + oa_broad_pool[:broad_cap]
    )
    print(f"Querying NIH iCite citations for {len(to_query):,} candidate PMIDs...")
    pmid_to_row = {str(r[1]): r for r in to_query}
    citations_map = {}
    for rec in base.icite(list(pmid_to_row.keys()), "pmid,citation_count"):
        citations_map[str(rec["pmid"])] = int(rec.get("citation_count") or 0)

    ranked = []
    recent_set = {r[0] for r in recent_flagships}
    for pmid, r in pmid_to_row.items():
        pmcid, _, doi, journal, yr, mid, ver = r
        cites = citations_map.get(pmid, 0)
        is_recent_flagship = pmcid in recent_set
        if not is_recent_flagship and cites <= min_citations:
            continue
        is_flagship = journal in flagship_set
        is_repo = pmcid in repo_ids
        is_nihms = bool(mid)
        grade, score = score_candidate(cites, is_flagship, is_recent_flagship, is_repo, is_nihms, doi)
        cohort = (
            "recent_flagship"
            if is_recent_flagship
            else ("repo_backed" if is_repo else ("nihms_broad" if is_nihms else "pmc_oa_broad"))
        )
        ranked.append((score, cites, pmcid, pmid, doi, journal or "", yr, ver, bool(mid), grade, cohort, is_flagship, is_repo))

    ranked.sort(reverse=True)
    print(f"Eligible candidates passing filter (>{min_citations}c or recent flagship): {len(ranked):,}")
    selected = ranked[:limit]
    by_cohort = {}
    for item in selected:
        by_cohort[item[10]] = by_cohort.get(item[10], 0) + 1
    print(f"Selected top {len(selected):,} by priority_score: {by_cohort}")
    return selected


def apply_candidates(selected, verify_meta=True):
    """Verify PMC S3 metadata (optional) and insert into grade_s_candidates."""
    meta = {}
    if verify_meta:
        meta = base.records([(x[2], x[7]) for x in selected])
    rows_to_insert = []
    seen_ids, seen_dois = set(), set()
    for score, cites, pmcid, pmid, doi, journal, yr, ver, is_nihms, grade, cohort, is_flagship, is_repo in selected:
        article = meta.get(f"{pmcid}.{ver}") if verify_meta else None
        if verify_meta and not article:
            continue
        doi_l = doi.lower() if doi else None
        if pmcid in seen_ids or (doi_l and doi_l in seen_dois):
            continue
        seen_ids.add(pmcid)
        if doi_l:
            seen_dois.add(doi_l)
        manuscript = article["is_manuscript"] if article else is_nihms
        title = (article["title"] or "") if article else ""
        key = base.xml_key(pmcid, ver)
        signals = {
            "wave": WAVE,
            "cohort": cohort,
            "flagship": is_flagship,
            "repo_backed": is_repo,
            "citation_source": "NIH iCite",
        }
        if article:
            signals["manuscript_id"] = article.get("mid")
            signals["license_code"] = article.get("license_code")
            signals["pmc_openaccess"] = article.get("is_pmc_openaccess")
        urls = {
            "xml": base.S3 + key,
            "metadata": f"{base.S3}metadata/{pmcid}.{ver}.json",
            "pmc": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
        }
        rows_to_insert.append(
            (
                pmcid,
                pmid,
                doi,
                title,
                journal,
                yr,
                cites,
                "nih_author_manuscript" if manuscript else "pmc_oa",
                base.BUCKET,
                key,
                json.dumps(urls),
                "[]",
                "[]",
                "[]",
                "[]",
                grade,
                score,
                json.dumps(signals),
            )
        )

    print(f"Bulk-loading {len(rows_to_insert):,} candidates via PostgreSQL COPY...")
    cols = (
        "pmcid, pmid, doi, title, journal, year, citations, "
        "corpus_source, s3_bucket, s3_key, source_urls, "
        "fda_clearances, citing_ncts, guideline_pmids, wikipedia_articles, "
        "predicted_grade, priority_score, impact_signals"
    )
    inserted = 0
    with connect() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TEMP TABLE stage_candidates (LIKE grade_s_candidates INCLUDING DEFAULTS) ON COMMIT DROP"
                )
                with cur.copy(f"COPY stage_candidates ({cols}) FROM STDIN") as copy:
                    for row in rows_to_insert:
                        copy.write_row(row)
                cur.execute(
                    f"""
                    INSERT INTO grade_s_candidates ({cols})
                    SELECT {cols} FROM stage_candidates
                    ON CONFLICT (pmcid) DO NOTHING
                    """
                )
                inserted = cur.rowcount
    print(f"Done! Inserted {inserted:,} new candidates into grade_s_candidates.")
    return inserted


def main():
    ap = argparse.ArgumentParser(description="Expand corpus across all free public sources (>10c + recent flagships)")
    ap.add_argument("--min-citations", type=int, default=10, help="Minimum citations for non-recent-flagship papers (default: 10)")
    ap.add_argument("--recent-year", type=int, default=2024, help="Include ALL flagship papers from this year onward regardless of citations (default: 2024)")
    ap.add_argument("--limit", type=int, default=250_000, help="Max new candidates to select in this wave (default: 250,000)")
    ap.add_argument("--skip-epmc-repos", action="store_true", help="Skip Europe PMC data-repository harvest")
    ap.add_argument("--no-verify-meta", action="store_true", help="Skip per-paper S3 metadata JSON verification for speed on large waves")
    ap.add_argument("--apply", action="store_true", help="Write candidates to PostgreSQL (default: dry run)")
    args = ap.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    base.CACHE = CACHE
    w2.CACHE = CACHE

    t0 = time.monotonic()
    with duckdb.connect(str(CACHE / "pmc.duckdb")) as db:
        db.execute("SET threads=6")
        base.build_index(db)
        selected = build_universe(
            db,
            min_citations=args.min_citations,
            recent_year=args.recent_year,
            limit=args.limit,
            skip_epmc_repos=args.skip_epmc_repos,
        )
    if args.apply:
        apply_candidates(selected, verify_meta=not args.no_verify_meta)
    else:
        print("Dry run complete (pass --apply to insert into Cloud SQL). Top 10 preview:")
        for row in selected[:10]:
            print(f"  score={row[0]:.1f} cites={row[1]} {row[2]} ({row[6]}) {row[5]} [{row[10]}] doi={row[4]}")
    print(f"Elapsed: {time.monotonic() - t0:.1f}s")


if __name__ == "__main__":
    main()
