# /// script
# requires-python = ">=3.11"
# dependencies = ["requests>=2.32", "psycopg[binary]>=3.2"]
# ///
"""Queue non-PMC articles with public dataset references (default 20+ citations)."""

import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import ingest_springer_nature_corpus as corpus

DATACITE = "https://api.datacite.org/dois"
REPOSITORIES = (
    "10.5061/dryad.",
    "10.5281/zenodo.",
    "10.6084/m9.figshare.",
    "10.7910/dvn/",
    "10.17605/osf.io/",
)
PREFIXES = (
    "10.1126/",
    "10.1016/j.cell.",
    "10.1016/j.immuni.",
    "10.1016/j.neuron.",
    "10.1016/j.molcel.",
    "10.1016/j.ccr.",
    "10.1016/j.cmet.",
    "10.1056/",
    "10.1016/s0140-6736",
    "10.1001/jama.",
    "10.1073/pnas.",
    "10.1136/bmj.",
)
# Publisher prefixes also include other journals, e.g. Science Advances.
ISSNS = {
    "0036-8075",
    "1095-9203",
    "1946-6234",
    "1946-6242",
    "2470-9468",
    "0092-8674",
    "1074-7613",
    "1535-6108",
    "0896-6273",
    "1097-2765",
    "1550-4131",
    "0028-4793",
    "0140-6736",
    "0098-7484",
    "0027-8424",
    "0959-8138",
    "1756-1833",
}


def datasets(client, max_pages):
    # DataCite's query parser treats slash as a regexp delimiter. Use a single
    # character wildcard here and validate the exact DOI and relation locally.
    papers = " OR ".join(p.replace("/", "?") + "*" for p in PREFIXES)
    repos = " OR ".join(p.split("/")[0] + "*" for p in REPOSITORIES)
    query = (
        f"relatedIdentifiers.relatedIdentifier:({papers}) AND "
        "relatedIdentifiers.relationType:(IsSupplementTo OR IsReferencedBy) AND "
        f"doi:({repos})"
    )
    cursor = "*"
    number = 0
    while cursor and (max_pages is None or number < max_pages):
        page = client.get(
            DATACITE,
            {
                "resource-type-id": "dataset",
                "query": query,
                "page[size]": 500,
                "page[cursor]": cursor,
                "fields[dois]": "doi,relatedIdentifiers",
            },
        )
        number += 1
        if number == 1:
            print(
                f"DataCite dataset matches before validation: {page['meta']['total']}",
                flush=True,
            )
        yield page["data"]
        next_url = page.get("links", {}).get("next")
        if not next_url:
            break
        next_cursor = parse_qs(urlparse(next_url).query)["page[cursor]"][0]
        if next_cursor == cursor:
            raise RuntimeError("DataCite cursor did not advance")
        cursor = next_cursor


def article_links(records):
    for item in records:
        attrs = item["attributes"]
        dataset = corpus.normalize_doi(attrs.get("doi") or item["id"])
        if not dataset.startswith(REPOSITORIES):
            continue
        for link in attrs.get("relatedIdentifiers") or []:
            if link.get("relationType") not in ("IsSupplementTo", "IsReferencedBy"):
                continue
            doi = corpus.normalize_doi(link.get("relatedIdentifier"))
            if doi.startswith(PREFIXES) and re.fullmatch(
                r"10\.\d+/[a-z0-9._()/-]+", doi
            ):
                yield doi, "https://doi.org/" + dataset


def enrich(client, seen, links, min_citations):
    keys = sorted(links)
    for i in range(0, len(keys), 50):
        filters = [
            "type:article",
            "has_pmcid:false",
            "doi:" + "|".join(keys[i : i + 50]),
        ]
        if min_citations:
            filters.append(f"cited_by_count:>{min_citations - 1}")
        page = client.get(
            corpus.OPENALEX,
            {
                "filter": ",".join(filters),
                "per-page": 50,
                "sort": "cited_by_count:desc",
            },
        )
        for work in page["results"]:
            doi = corpus.normalize_doi(work.get("doi"))
            source = (work.get("primary_location") or {}).get("source") or {}
            if doi not in links or ISSNS.isdisjoint(
                source.get("issn") or [source.get("issn_l")]
            ):
                continue
            row = corpus.candidate(work, seen, source="datacite_repo", urls=links[doi])
            if row:
                yield row


def repo_candidates(client, seen, args):
    links = defaultdict(set)
    # Group across all pages before writing so a paper keeps every dataset.
    # For a limited preview, join incrementally and stop at the requested count.
    preview = args.dry_run and args.limit is not None
    for records in datasets(client, args.max_pages):
        for doi, url in article_links(records):
            if doi not in seen:
                links[doi].add(url)
        if preview:
            yield from enrich(client, seen, links, args.min_citations)
            links.clear()
    yield from enrich(client, seen, links, args.min_citations)


def main(argv=None):
    parser = corpus.parser_for(__doc__, 20)
    parser.add_argument(
        "--max-pages", type=int, help="Maximum DataCite pages (500 records each)"
    )
    args = parser.parse_args(argv)
    corpus.validate(parser, args)
    if args.max_pages is not None and args.max_pages < 1:
        parser.error("Expected positive --max-pages")
    corpus.run(args, repo_candidates)


if __name__ == "__main__":
    main()
