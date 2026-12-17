# /// script
# requires-python = ">=3.11"
# dependencies = ["requests>=2.32", "psycopg[binary]>=3.2"]
# ///
"""Prioritize OpenAlex siblings of confirmed papers and export lab clusters.

uv run scripts/ingest_author_blast_radius.py --dry-run --limit-seeds 10
Only --apply modifies Postgres. Both modes replace the JSONL manifest.
Use a fresh --cache-dir to refresh the OpenAlex snapshot.
"""

import argparse
import hashlib
import json
import math
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import audit_db

ROOT = Path.home() / ".cache/blast_radius"
SPRINGER = ("10.1038/", "10.1007/", "10.1186/")
FLAGSHIP = (
    "10.1038/",
    "10.1126/",
    "10.1016/j.cell.",
    "10.1056/",
    "10.1016/s0140-6736",
    "10.7554/",
    "10.1073/",
)
SEED_FIELDS = "id,doi,ids,authorships"
AUTHOR_FIELDS = "id,display_name,orcid,works_count,last_known_institutions,affiliations"
WORK_FIELDS = "id,doi,ids,title,publication_year,cited_by_count,primary_location"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--min-severity", choices=("critical", "high"), default="critical"
    )
    parser.add_argument("--limit-seeds", type=int, default=0)
    parser.add_argument("--max-author-works", type=int, default=400)
    parser.add_argument("--max-papers-per-author", type=int, default=60)
    parser.add_argument("--min-year", type=int, default=2014)
    parser.add_argument(
        "--include-first", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument("--include-audited", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", dest="apply", action="store_false")
    parser.add_argument(
        "--write-clusters", type=Path, default=ROOT / "lab_clusters.jsonl"
    )
    parser.add_argument("--cache-dir", type=Path, default=ROOT / "openalex_cache")
    args = parser.parse_args(argv)
    if (
        args.limit_seeds < 0
        or min(args.max_author_works, args.max_papers_per_author) < 1
    ):
        parser.error(
            "seed limit must be nonnegative and author limits must be positive"
        )
    if not 1 <= args.min_year <= 2026:
        parser.error("min-year must be between 1 and 2026")
    return args


def load_seeds(args):
    with audit_db.connect() as conn:
        conn.read_only = True
        return conn.execute(
            """
            SELECT p.pmcid, p.doi, p.journal_canonical AS journal, p.year,
                   p.citations, p.impact_grade,
                   count(*) FILTER (WHERE f.effective_severity='critical') AS critical_count,
                   count(*) FILTER (WHERE f.effective_severity='high') AS high_count,
                   bool_or(f.conclusion_impact='changes_or_invalidates_outcome') AS changes_outcome,
                   max(f.created_at) AS latest_created_at
            FROM papers p JOIN findings f ON f.paper_id=p.pmcid
            WHERE f.effective_verdict='confirmed'
            GROUP BY p.pmcid
            HAVING bool_or(f.effective_severity='critical'
                           OR (%s='high' AND f.effective_severity='high'))
            ORDER BY critical_count DESC, changes_outcome DESC, high_count DESC,
                     p.citations DESC, p.pmcid
            LIMIT %s
            """,
            (args.min_severity, args.limit_seeds or None),
        ).fetchall()


def chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i : i + size]


@contextmanager
def atomic_output(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        "w", dir=path.parent, delete=False, encoding="utf-8"
    ) as out:
        tmp = Path(out.name)
        try:
            yield out
            out.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


class OpenAlex:
    def __init__(self, cache_dir, min_interval=0.14):
        self.cache_dir = cache_dir
        self.email = audit_db.require_env("UNPAYWALL_EMAIL")
        self.key = audit_db.require_env("OPENALEX_API_KEY")
        self.local = threading.local()
        self.stats = Counter()
        self.lock = threading.Lock()
        self.min_interval = min_interval
        self.next_request = 0.0

    def _pace(self):
        with self.lock:
            now = time.monotonic()
            wait = max(0.0, self.next_request - now)
            self.next_request = max(now, self.next_request) + self.min_interval
        if wait > 0:
            time.sleep(wait)

    def _backoff_all(self, delay):
        with self.lock:
            self.next_request = max(self.next_request, time.monotonic() + delay)

    def get(self, endpoint, **params):
        digest = hashlib.sha256(json.dumps([endpoint, params], sort_keys=True).encode())
        path = self.cache_dir / (digest.hexdigest() + ".json")
        if path.exists():
            with self.lock:
                self.stats["cached"] += 1
            return json.loads(path.read_bytes())

        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
            self.local.session.headers["User-Agent"] = (
                f"ScienceAudit/1.0 (mailto:{self.email})"
            )
        # Avoid urllib3 retry warnings and exception strings containing keyed URLs.
        for attempt in range(7):
            self._pace()
            with self.lock:
                self.stats["requests"] += 1
                self.stats["retries"] += int(attempt > 0)
            delay = min(30, 2**attempt)
            try:
                with self.local.session.get(
                    "https://api.openalex.org/" + endpoint,
                    params=dict(params, api_key=self.key, mailto=self.email),
                    timeout=(10, 45),
                    allow_redirects=False,
                ) as response:
                    status = response.status_code
                    if status == 200:
                        data = response.json()
                        with atomic_output(path) as out:
                            json.dump(data, out)
                        return data
                    if status == 404 and endpoint.startswith("works/pmcid:"):
                        return None
                    error = f"HTTP {status}"
                    if status != 429 and status < 500:
                        break
                    retry = response.headers.get("Retry-After", "")
                    if retry.isdigit():
                        delay = max(delay, int(retry))
                    if status == 429:
                        self._backoff_all(delay)
                        if attempt < 6:
                            continue
            except requests.RequestException as exc:
                error = type(exc).__name__
            if attempt < 6:
                time.sleep(delay)
        raise RuntimeError(f"OpenAlex {endpoint} failed ({error})") from None

    def batch(self, endpoint, field, values, size, select):
        for group in chunks(sorted(set(values)), size):
            yield from self.get(
                endpoint,
                filter=field + ":" + "|".join(group),
                select=select,
                **{"per-page": 100},
            )["results"]


def normalize_doi(value):
    return re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", (value or "").strip().lower()
    )


def normalize_pmcid(value):
    match = re.search(
        r"(?:^|/)(?:PMC)?(\d+)/?$", str(value or "").strip(), re.IGNORECASE
    )
    return "PMC" + match[1] if match else None


def canonical_id(pmcid, doi):
    if pmcid:
        return pmcid
    if doi:
        return "DOI_" + re.sub(r"[^A-Za-z0-9._-]+", "_", doi)


def corpus_source(pmcid, doi):
    if pmcid.startswith("PMC"):
        return "blast_radius_pmc"
    return (
        "blast_radius_springer" if doi.startswith(SPRINGER) else "blast_radius_non_pmc"
    )


def work_doi(work):
    return normalize_doi(work.get("doi") or (work.get("ids") or {}).get("doi"))


def short_id(value):
    return (value or "").rstrip("/").split("/")[-1]


def institutions(profile):
    return [
        *(profile.get("last_known_institutions") or []),
        *(
            a["institution"]
            for a in profile.get("affiliations") or []
            if a.get("institution")
        ),
    ]


def is_eligible_author(profile, seed_institution_ids, max_author_works=400):
    count = profile.get("works_count")
    if count is None or count > max_author_works:
        return False
    ids = {short_id(i.get("id")) for i in institutions(profile)} - {""}
    return bool(
        profile.get("orcid") or ids.intersection(map(short_id, seed_institution_ids))
    )


def resolve_authors(api, seeds, args):
    dois = ["https://doi.org/" + doi for s in seeds if (doi := normalize_doi(s["doi"]))]
    works = {work_doi(w): w for w in api.batch("works", "doi", dois, 40, SEED_FIELDS)}
    links = defaultdict(list)
    resolved = 0
    for seed in seeds:
        doi = normalize_doi(seed["doi"])
        work = works.get(doi)
        if not doi and (pmcid := normalize_pmcid(seed["pmcid"])):
            work = api.get("works/pmcid:" + pmcid, select=SEED_FIELDS)
        if not work:
            continue
        resolved += 1
        # A seed stored under a synthetic key may reappear with only its PMC
        # or OpenAlex ID in the author feed (and conversely for missing DOIs).
        if not doi:
            seed["doi"] = work_doi(work) or None
        seed["openalex_id"] = work.get("id")
        seed["openalex_pmcid"] = normalize_pmcid((work.get("ids") or {}).get("pmcid"))
        for entry in work.get("authorships") or []:
            pos = entry.get("author_position")
            if not (
                pos == "last"
                or (args.include_first and pos == "first")
                or entry.get("is_corresponding")
            ):
                continue
            aid = short_id((entry.get("author") or {}).get("id"))
            if re.fullmatch(r"A[1-9]\d*", aid):
                ids = {i.get("id") for i in entry.get("institutions") or []}
                links[aid].append((dict(seed, position=pos), ids))

    accepted = {}
    for profile in api.batch("authors", "openalex", links, 50, AUTHOR_FIELDS):
        aid = short_id(profile.get("id"))
        # An affiliation on one seed cannot validate an unrelated authorship.
        matched = [
            s
            for s, ids in links[aid]
            if is_eligible_author(profile, ids, args.max_author_works)
        ]
        if matched:
            names = institutions(profile)
            accepted[aid] = {
                "author_id": aid,
                "display_name": profile.get("display_name"),
                "orcid": profile.get("orcid"),
                "works_count": profile["works_count"],
                "institution": names[0].get("display_name") if names else None,
                "seed_papers": matched,
                "sibling_papers": [],
            }
    print(
        f"seeds={len(seeds)} resolved={resolved} authors_accepted={len(accepted)} "
        f"authors_skipped={len(links) - len(accepted)}",
        flush=True,
    )
    return accepted


def candidate(work):
    ids = work.get("ids") or {}
    doi = work_doi(work)
    pmcid = canonical_id(normalize_pmcid(ids.get("pmcid")), doi)
    if not pmcid:
        return None
    source = (work.get("primary_location") or {}).get("source") or {}
    pmid = short_id(ids.get("pmid"))
    return {
        "pmcid": pmcid,
        "pmid": pmid or None,
        "doi": doi or None,
        "title": work.get("title") or "",
        "journal": source.get("display_name") or "",
        "year": work.get("publication_year"),
        "citations": work.get("cited_by_count") or 0,
    }


def identifiers(rows):
    return {
        key for row in rows for key in (row["pmcid"], normalize_doi(row["doi"])) if key
    }


def author_works(api, aid, args, excluded, audited):
    papers = []
    seen = set()
    skipped = set()
    cursor = "*"
    while cursor:
        page = api.get(
            "works",
            filter=f"author.id:{aid},publication_year:{args.min_year}-2026,type:article",
            sort="cited_by_count:desc",
            cursor=cursor,
            select=WORK_FIELDS,
            **{"per-page": 100},
        )
        for work in page["results"]:
            if work.get("id") in excluded:
                continue
            paper = candidate(work)
            if not paper:
                continue
            keys = {paper["pmcid"], paper["doi"]} - {None}
            if keys & excluded or keys & seen:
                continue
            seen.update(keys)
            if keys & audited:
                skipped.add(paper["doi"] or paper["pmcid"])
                continue
            papers.append(paper)
            if len(papers) == args.max_papers_per_author:
                return papers, skipped
        following = page["meta"].get("next_cursor")
        if not page["results"] or following == cursor:
            break
        cursor = following
    return papers, skipped


def existing_candidates(papers):
    if not papers:
        return []
    ids = sorted({p["pmcid"] for p in papers})
    dois = sorted({p["doi"] for p in papers if p["doi"]})
    # There is no index on lower(doi). Scan once for the whole harvest.
    with audit_db.connect() as conn:
        conn.read_only = True
        return conn.execute(
            """SELECT pmcid, lower(doi) AS doi, scan_status FROM grade_s_candidates
               WHERE pmcid=ANY(%s) OR lower(doi)=ANY(%s) ORDER BY pmcid""",
            (ids, dois),
        ).fetchall()


def priority_score(doi, citations, author_ids, seeds):
    score = 900.0 if any(s["critical_count"] for s in seeds) else 750.0
    score += 50 * min(3, len(set(author_ids)) - 1)
    if any(s["changes_outcome"] or s["critical_count"] >= 2 for s in seeds):
        score += 30
    if any(s["position"] in ("first", "last") for s in seeds):
        score += 20
    score += min(40.0, math.log10(max(0, citations) + 1) * 15)
    return score + (25 if (doi or "").startswith(FLAGSHIP) else 0)


def plan_candidates(by_author, clusters, existing, excluded, audited, skipped):
    by_id = {r["pmcid"]: r for r in existing}
    by_doi = {r["doi"]: r for r in existing if r["doi"]}
    # A second OpenAlex record for a DOI may supply a previously missing PMC ID.
    pmc = {
        p["doi"]: p["pmcid"]
        for group in by_author.values()
        for p in group
        if p["doi"] and p["pmcid"].startswith("PMC")
    }
    grouped = {}
    authors = defaultdict(set)
    for aid, papers in by_author.items():
        for paper in papers:
            doi = paper["doi"]
            key = pmc.get(doi, paper["pmcid"])
            row = by_id.get(key) or by_doi.get(doi)
            if row:
                key = row["pmcid"]
                doi = doi or row["doi"]
            # Stored aliases can reveal an audited/seed match after discovery.
            if key in excluded or doi in excluded:
                continue
            if key in audited or doi in audited:
                skipped.add(doi or key)
                continue
            item = grouped.setdefault(key, dict(paper, pmcid=key, doi=doi))
            stored_doi = (row or item)["doi"]
            if key.startswith("DOI_") and stored_doi and doi != stored_doi:
                raise ValueError(f"Conflicting DOIs for synthetic ID {key}")
            item["doi"] = item["doi"] or doi
            authors[key].add(aid)

    for key, paper in grouped.items():
        aids = sorted(authors[key])
        seeds = [s for aid in aids for s in clusters[aid]["seed_papers"]]
        score = priority_score(paper["doi"], paper["citations"], aids, seeds)
        for aid in aids:
            clusters[aid]["sibling_papers"].append(dict(paper, priority_score=score))
        paper["priority_score"] = score
        paper["blast_radius"] = {
            "author_ids": aids,
            "seed_papers": sorted({s["pmcid"] for s in seeds}),
            "critical": any(s["critical_count"] for s in seeds),
            "changes_outcome": any(s["changes_outcome"] for s in seeds),
        }
        paper["corpus_source"] = corpus_source(key, paper["doi"] or "")
    return sorted(grouped.values(), key=lambda p: (-p["priority_score"], p["pmcid"]))


def harvest(api, seeds, clusters, args):
    excluded = identifiers(seeds)
    excluded.update(
        alias
        for seed in seeds
        for alias in (seed.get("openalex_id"), seed.get("openalex_pmcid"))
        if alias
    )
    audited = set()
    if not args.include_audited:
        with audit_db.connect() as conn:
            conn.read_only = True
            audited = identifiers(
                conn.execute("SELECT pmcid, lower(doi) AS doi FROM papers")
            )
    skipped = set()
    by_author = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {
            aid: pool.submit(author_works, api, aid, args, excluded, audited)
            for aid in sorted(clusters)
        }
        for aid, future in futures.items():
            by_author[aid], omitted = future.result()
            skipped.update(omitted)
    existing = existing_candidates([p for group in by_author.values() for p in group])
    papers = plan_candidates(by_author, clusters, existing, excluded, audited, skipped)
    return papers, {r["pmcid"]: r["scan_status"] for r in existing}, len(skipped)


UPSERT = """
    INSERT INTO grade_s_candidates AS g
        (pmcid, pmid, doi, title, journal, year, citations, corpus_source,
         predicted_grade, priority_score, impact_signals, scan_status)
    SELECT pmcid, pmid, doi, title, journal, year, citations, corpus_source,
           'S', priority_score, jsonb_build_object('blast_radius', blast_radius), 'pending'
    FROM jsonb_to_recordset(%s) AS incoming(
        pmcid text, pmid text, doi text, title text, journal text, year int,
        citations int, corpus_source text, priority_score float8, blast_radius jsonb)
    ON CONFLICT (pmcid) DO UPDATE SET
        impact_signals = coalesce(g.impact_signals, '{}'::jsonb) || excluded.impact_signals,
        priority_score = greatest(g.priority_score, excluded.priority_score),
        predicted_grade = 'S', updated_at = now()
    RETURNING pmcid, scan_status, xmax = 0 AS inserted
"""


def upsert_batches(conn, papers):
    existing = {}
    for batch in chunks(papers, 500):
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(99001)")
            rows = conn.execute(UPSERT, (Jsonb(batch),)).fetchall()
            if len(rows) != len(batch):
                raise RuntimeError("Incomplete candidate batch")
            existing.update(
                {r["pmcid"]: r["scan_status"] for r in rows if not r["inserted"]}
            )
    return existing


def verify_writes(papers):
    with audit_db.connect() as conn:
        conn.read_only = True
        rows = conn.execute(
            """SELECT pmcid, predicted_grade, priority_score, impact_signals->'blast_radius' AS tag
               FROM grade_s_candidates WHERE pmcid=ANY(%s)""",
            ([p["pmcid"] for p in papers],),
        )
        found = {r["pmcid"]: r for r in rows}
        for paper in papers:
            row = found.get(paper["pmcid"])
            if (
                not row
                or row["predicted_grade"] != "S"
                or row["priority_score"] < paper["priority_score"]
                or row["tag"] != paper["blast_radius"]
            ):
                raise RuntimeError(f"Readback failed for {paper['pmcid']}")


def write_clusters(path, clusters):
    with atomic_output(path) as out:
        for aid in sorted(clusters):
            print(json.dumps(clusters[aid], default=str, ensure_ascii=False), file=out)


def main(argv=None):
    args = parse_args(argv)
    start = time.monotonic()
    api = OpenAlex(args.cache_dir.expanduser())
    seeds = load_seeds(args)
    clusters = resolve_authors(api, seeds, args)
    papers, existing, skipped = harvest(api, seeds, clusters, args)
    if args.apply and papers:
        with audit_db.connect() as conn:
            existing = upsert_batches(conn, papers)
        verify_writes(papers)
    write_clusters(args.write_clusters.expanduser(), clusters)
    inserts = Counter(p["corpus_source"] for p in papers if p["pmcid"] not in existing)
    boosts = Counter(existing[p["pmcid"]] for p in papers if p["pmcid"] in existing)
    print("Applied" if args.apply else "Dry run (projected changes)")
    print(f"unique_siblings={len(papers)} already_audited_skipped={skipped}")
    print(
        f"new_inserts={inserts.total()}",
        *(
            f"{k}={inserts[k]}"
            for k in (
                "blast_radius_pmc",
                "blast_radius_springer",
                "blast_radius_non_pmc",
            )
        ),
    )
    print(f"existing_boosted={boosts.total()} by_scan_status={dict(boosts)}")
    print("Top 15 siblings by priority")
    for p in papers[:15]:
        print(f"{p['priority_score']:7.2f}  {p['pmcid']}  {p['title'][:95]}")
    print(
        f"clusters_written={len(clusters)} requests={api.stats['requests']} "
        f"retries={api.stats['retries']} cached={api.stats['cached']} "
        f"elapsed={time.monotonic() - start:.2f}s"
    )


if __name__ == "__main__":
    main()
