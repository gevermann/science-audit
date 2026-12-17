# /// script
# requires-python = ">=3.11"
# dependencies = ["requests>=2.32", "psycopg[binary]>=3.2"]
# ///
"""Queue non-PMC Nature Portfolio articles. Re-run to skip committed batches."""

import argparse
import html
import math
import re
import sys
import time
from collections import Counter
from itertools import islice
from pathlib import Path

import requests
from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import audit_db

FLAGSHIPS = {
    "Nature": "0028-0836",
    "Nature Medicine": "1078-8956",
    "Nature Genetics": "1061-4036",
    "Nature Biotechnology": "1087-0156",
    "Nature Cell Biology": "1465-7392",
    "Nature Materials": "1476-1122",
    "Nature Energy": "2058-7546",
}
JOURNALS = {
    **FLAGSHIPS,
    "Nature Catalysis": "2520-1158",
    "Nature Neuroscience": "1097-6256",
    "Nature Immunology": "1529-2908",
    "Nature Chemistry": "1755-4330",
    "Nature Physics": "1745-2473",
    "Nature Methods": "1548-7091",
    "Nature Nanotechnology": "1748-3387",
    "Nature Microbiology": "2058-5276",
    "Nature Plants": "2055-0278",
    "Nature Aging": "2662-8465",
    "Nature Metabolism": "2522-5812",
    "Nature Structural & Molecular Biology": "1545-9985",
    "Nature Chemical Biology": "1552-4450",
    "Nature Ecology & Evolution": "2397-334X",
    "Nature Biomedical Engineering": "2157-846X",
    "Nature Electronics": "2520-1131",
    "Nature Sustainability": "2398-9629",
    "Nature Photonics": "1749-4885",
    "Nature Climate Change": "1758-678X",
    "Nature Geoscience": "1752-0894",
    "Nature Astronomy": "2397-3366",
    "Nature Cancer": "2662-1347",
    "Nature Cardiovascular Research": "2731-0590",
    "Nature Synthesis": "2731-0582",
    "Nature Machine Intelligence": "2522-5839",
    "Nature Computational Science": "2662-8457",
    "Nature Water": "2731-6084",
    "Nature Mental Health": "2731-6076",
    "Nature Communications": "2041-1723",
    "Nature Human Behaviour": "2397-3374",
    "Nature Food": "2662-1355",
    "Nature Chemical Engineering": "2948-1198",
    "Nature Cities": "2731-9997",
    "Nature Health": "3005-0693",
    "Nature Sensors": "3059-4499",
}
OPENALEX = "https://api.openalex.org/works"
SELECT = "id,doi,ids,title,publication_year,cited_by_count,primary_location"


class MetadataClient:
    """Pace requests and keep API keys out of errors and redirects."""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = (
            "ScienceAudit/2.0 (mailto:audit@audit.science)"
        )
        self.session.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=4,
                    backoff_factor=1,
                    status_forcelist=(429, 500, 502, 503, 504),
                    raise_on_status=False,
                )
            ),
        )
        self.key = audit_db.get_env("OPENALEX_API_KEY")
        self.next_request = 0.0

    def get(self, url, params):
        if url == OPENALEX:
            params = {"mailto": "audit@audit.science", "select": SELECT, **params}
            if self.key:
                params["api_key"] = self.key
        time.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + 0.1
        try:
            with self.session.get(
                url, params=params, timeout=(10, 60), allow_redirects=False
            ) as response:
                if response.status_code != 200:
                    raise RuntimeError(f"{url} HTTP {response.status_code}")
                return response.json()
        except requests.RequestException as exc:
            raise RuntimeError(f"{url} {type(exc).__name__}") from None


def normalize_doi(value):
    return re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", (value or "").strip().lower()
    )


def clean_title(value):
    return " ".join(
        html.unescape(re.sub(r"</?[a-zA-Z][^<>]*>", "", value or "")).split()
    )


def canonical_id(doi, pmid):
    if pmid:
        return "PMID" + pmid
    return "DOI_" + re.sub(r"[^A-Za-z0-9._-]", "_", doi)


def score(journal, citations):
    top = journal in FLAGSHIPS
    specialty = journal in JOURNALS and journal != "Nature Communications"
    grade = (
        "S"
        if top and citations >= 100
        else "A"
        if specialty or citations >= 20
        else "B"
    )
    prestige = 60 if top else 35 if specialty else 15
    return grade, 30 + prestige + 12 * math.log1p(citations)


def existing_keys():
    # A single snapshot of both indexes, including synthetic identifiers.
    with audit_db.connect() as conn, conn.cursor(row_factory=tuple_row) as cur:
        keys = set()
        for pmcid, doi in cur.stream("SELECT pmcid, doi FROM grade_s_candidates"):
            keys.add(pmcid)
            if doi:
                keys.add(normalize_doi(doi))
        return keys


def candidate(work, seen, *, source, urls=()):
    ids = work.get("ids") or {}
    doi = normalize_doi(work.get("doi"))
    if ids.get("pmcid") or doi in seen or not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
        return None
    match = re.search(r"(\d+)/?$", str(ids.get("pmid") or ""))
    pmid = match[1] if match else None
    key = canonical_id(doi, pmid)
    if key in seen or len(key) > 255:
        return None
    journal = ((work.get("primary_location") or {}).get("source") or {}).get(
        "display_name"
    ) or ""
    citations = work.get("cited_by_count") or 0
    grade, priority = score(journal, citations)
    seen.update((key, doi))
    return {
        "pmcid": key,
        "pmid": pmid,
        "doi": doi,
        "title": clean_title(work.get("title")),
        "journal": journal,
        "year": work.get("publication_year"),
        "citations": citations,
        "corpus_source": source,
        "source_urls": sorted(set(urls)),
        "predicted_grade": grade,
        "priority_score": priority,
    }


def nature_candidates(client, seen, args):
    journals = FLAGSHIPS if args.journal_tier == "flagships" else JOURNALS
    filters = [
        "type:article",
        "has_pmcid:false",
        f"publication_year:{args.years}",
        "primary_location.source.issn:" + "|".join(journals.values()),
    ]
    if args.min_citations:
        filters.append(f"cited_by_count:>{args.min_citations - 1}")
    cursor = "*"
    while cursor:
        page = client.get(
            OPENALEX,
            {
                "filter": ",".join(filters),
                "sort": "cited_by_count:desc",
                "per-page": 200,
                "cursor": cursor,
            },
        )
        if cursor == "*":
            print(
                f"OpenAlex matches before local deduplication: {page['meta'].get('count')}",
                flush=True,
            )
        for work in page["results"]:
            if normalize_doi(work.get("doi")).startswith("10.1038/"):
                row = candidate(work, seen, source="springer_nature")
                if row:
                    yield row
        next_cursor = page["meta"].get("next_cursor")
        if next_cursor == cursor:
            raise RuntimeError("OpenAlex cursor did not advance")
        cursor = next_cursor


def insert_batch(rows):
    # Use the table's own composite type for conversion, preserving JSON arrays.
    with audit_db.connect() as conn:
        return conn.execute(
            """
            INSERT INTO grade_s_candidates
                (pmcid, pmid, doi, title, journal, year, citations, corpus_source,
                 source_urls, predicted_grade, priority_score, scan_status, has_source_data, impact_signals)
            SELECT pmcid, pmid, doi, title, journal, year, citations, corpus_source,
                   source_urls, predicted_grade, priority_score, 'pending', FALSE, '{}'::jsonb
            FROM jsonb_populate_recordset(NULL::grade_s_candidates, %s)
            ON CONFLICT (pmcid) DO NOTHING
        """,
            (Jsonb(rows),),
        ).rowcount


def run(args, candidates):
    seen = existing_keys()
    client = MetadataClient()
    grades = Counter()
    inserted = 0
    try:
        stream = islice(candidates(client, seen, args), args.limit)
        while batch := list(islice(stream, 1000)):
            grades.update(row["predicted_grade"] for row in batch)
            if not args.dry_run:
                inserted += insert_batch(batch)
                print(f"Committed {inserted:,} new candidates", flush=True)
    finally:
        client.session.close()
    print(
        f"{'Dry run' if args.dry_run else 'Complete'}: {grades.total():,} eligible, "
        f"{inserted:,} inserted, grades {dict(grades)}"
    )


def parser_for(description, min_citations):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--min-citations", type=int, default=min_citations)
    parser.add_argument("--limit", type=int, help="Maximum new papers")
    parser.add_argument(
        "--dry-run", action="store_true", help="Read existing keys, never write"
    )
    return parser


def validate(parser, args):
    if args.min_citations < 0 or (args.limit is not None and args.limit < 1):
        parser.error("Expected nonnegative citations and a positive limit")


def main(argv=None):
    parser = parser_for(__doc__, 0)
    parser.add_argument("--years", default="2015-2026")
    parser.add_argument("--journal-tier", choices=["flagships", "all"], default="all")
    args = parser.parse_args(argv)
    validate(parser, args)
    if not re.fullmatch(r"\d{4}-\d{4}", args.years) or args.years[:4] > args.years[-4:]:
        parser.error("Expected --years YYYY-YYYY in ascending order")
    run(args, nature_candidates)


if __name__ == "__main__":
    main()
