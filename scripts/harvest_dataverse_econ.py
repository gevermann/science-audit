# /// script
# dependencies = ["requests>=2.32"]
# ///
"""Build local triage queues. Public data availability is inferred, never verified.
Run with uv run scripts/harvest_dataverse_econ.py --limit 5 --download-code-only.
Percentiles compare matched papers in this harvest, counting each DOI once.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DV = "https://dataverse.harvard.edu/api"
OSF = "https://api.osf.io/v2"
CODE = {".do", ".r", ".rmd", ".py", ".ipynb", ".m", ".jl"}
DATA = {
    ".dta",
    ".csv",
    ".tab",
    ".rds",
    ".rdata",
    ".sav",
    ".parquet",
    ".xlsx",
    ".xls",
    ".mat",
    ".sas7bdat",
}
ERRORS = (requests.RequestException, ValueError, KeyError)


def doi(value):
    match = re.fullmatch(
        r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[^\s?#]+)(?:[?#].*)?",
        unquote(value or "").strip(),
        re.IGNORECASE,
    )
    return match[1].lower().rstrip(".,;") if match else None


def publication_dois(dataset, datacite):
    """Retain relation provenance for title validation after the OpenAlex join."""
    candidates = {}
    for rel in datacite.get("relatedIdentifiers") or []:
        key = doi(rel.get("relatedIdentifier"))
        kind = rel.get("relationType")
        if key and (
            kind == "IsSupplementTo"
            or (kind == "IsDocumentedBy" and key not in candidates)
        ):
            candidates[key] = kind
    for pub in dataset.get("publications") or []:
        key = doi(pub.get("url")) or doi(pub.get("idNumber"))
        if key:
            candidates[key] = "publication"
    return candidates


def title_matches(package, paper):
    def words(title):
        return set(re.findall(r"\w+", (title or "").lower())) - {
            "replication",
            "data",
            "package",
            "for",
            "code",
            "materials",
            "and",
            "the",
            "of",
            "a",
        }

    a, b = words(package), words(paper)
    return len(a & b) >= 3 and len(a & b) >= 0.8 * max(len(a), len(b))


def openalex(session, keys):
    params = {
        "per_page": 50,
        "select": "doi,title,type,publication_year,primary_location,cited_by_count",
    }
    if os.getenv("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    works = {}
    keys = sorted(set(keys))
    for i in range(0, len(keys), 50):
        params["filter"] = "doi:" + "|".join(keys[i : i + 50])
        try:
            result = get(session, "https://api.openalex.org/works", **params)
        except ERRORS as exc:
            # Requests exceptions can contain the API key in the URL.
            print("OpenAlex batch unavailable", i, type(exc).__name__, file=sys.stderr)
            continue
        for work in result["results"]:
            if work.get("type") in (
                "article",
                "preprint",
                "book-chapter",
                "proceedings-article",
            ):
                works[doi(work["doi"])] = work
    return works


def rank(rows, works):
    groups = defaultdict(dict)
    for row in rows:
        row["papers"] = []
        for key, kind in sorted(row.pop("candidates").items()):
            w = works.get(key)
            if not w or (
                kind == "IsDocumentedBy"
                and not title_matches(row["title"], w.get("title"))
            ):
                continue
            source = (w.get("primary_location") or {}).get("source") or {}
            venue = source.get("id") or source.get("display_name")
            year = w.get("publication_year")
            citations = w["cited_by_count"]
            if venue and year:
                groups[venue, year][key] = citations
            row["papers"].append(
                {
                    "doi": key,
                    "relation": kind,
                    "venue": venue,
                    "year": year,
                    "citations": citations,
                }
            )
    queues = {
        k: [] for k in ("restricted_code_only", "public_reproducible", "unclassified")
    }
    for row in rows:
        for paper in row["papers"]:
            values = groups[paper["venue"], paper["year"]].values()
            n = paper["citations"]
            paper["percentile"] = (
                round(
                    100 * sum((v < n) + 0.5 * (v == n) for v in values) / len(values), 3
                )
                if values
                else None
            )
        files = row["files"]
        paths = [
            Path(f["path"].lower())
            for f in files
            if not f.get("restricted") and not f.get("error")
        ]
        code = any(p.suffix in CODE for p in paths)
        data = any(
            p.suffix in DATA
            and not re.search(
                r"(?:^|/)(?:fig|tab(?:le)?|result|output|appendix)", str(p)
            )
            for p in paths
        )
        restricted = any(f.get("restricted") for f in files) or re.search(
            r"\b(?:restricted|confidential|proprietary|not publicly available)\b",
            row.get("description") or "",
            re.IGNORECASE,
        )
        queue = "unclassified"
        if code:
            queue = (
                "restricted_code_only"
                if restricted or not data
                else "public_reproducible"
            )
        row["empirical_relevance"] = (
            int(code)
            + int(data)
            + int(
                bool(
                    re.search(
                        r"empirical|experiment|regression|survey|panel|randomiz|causal",
                        row["title"] + " " + (row.get("description") or ""),
                        re.IGNORECASE,
                    )
                )
            )
        )
        row["score"] = (
            max((p["percentile"] or 0 for p in row["papers"]), default=0)
            + 10 * row["empirical_relevance"]
        )
        queues[queue].append(row)
    for rows_in_queue in queues.values():
        rows_in_queue.sort(key=lambda r: (-r["score"], r["id"]))
    return queues


def get(session, url, **params):
    response = session.get(url, params=params, timeout=40)
    response.raise_for_status()
    return response.json()


def relations(session, pid):
    if not doi(pid):
        return {}
    try:
        return get(session, "https://api.datacite.org/dois/" + doi(pid))["data"][
            "attributes"
        ]
    except ERRORS as exc:
        print(pid, "DataCite unavailable", type(exc).__name__, file=sys.stderr)
        return {}


def dataverse(session, collection, limit):
    start = 0
    while start < limit:
        page = get(
            session,
            DV + "/search",
            q="*",
            type="dataset",
            subtree=collection,
            start=start,
            per_page=min(100, limit - start),
        )["data"]
        for item in page["items"]:
            pid = item["global_id"]
            try:
                version = get(
                    session, DV + "/datasets/:persistentId", persistentId=pid
                )["data"]["latestVersion"]
                pubs = list(item.get("publications") or [])
                for field in version["metadataBlocks"]["citation"]["fields"]:
                    if field["typeName"] == "publication":
                        for p in field["value"]:
                            pubs.append(
                                {
                                    "url": p.get("publicationURL", {}).get("value"),
                                    "idNumber": p.get("publicationIDNumber", {}).get(
                                        "value"
                                    ),
                                }
                            )
                files = []
                for entry in version["files"]:
                    f = entry["dataFile"]
                    path = "/".join(
                        filter(None, [entry.get("directoryLabel"), entry["label"]])
                    )
                    files.append(
                        {
                            "path": path,
                            "url": f"{DV}/access/datafile/{f['id']}",
                            "restricted": entry.get("restricted", False),
                            "expected_md5": f.get("md5"),
                        }
                    )
                yield {
                    "id": pid,
                    "collection": collection,
                    "title": item["name"],
                    "description": item.get("description"),
                    "files": files,
                    "candidates": publication_dois(
                        {"publications": pubs}, relations(session, pid)
                    ),
                }
            except ERRORS as exc:
                print(pid, type(exc).__name__, file=sys.stderr)
        start += len(page["items"])
        if not page["items"] or start >= page["total_count"]:
            break


def pages(session, url, **params):
    while url:
        page = get(session, url, **params)
        yield from page["data"]
        url = page["links"].get("next")
        params = {}


def osf(session, limit):
    from itertools import islice

    for node in islice(
        pages(session, OSF + "/nodes/", **{"filter[title]": "replication"}), limit
    ):
        base = f"{OSF}/nodes/{node['id']}/"
        attrs = node["attributes"]
        try:
            files = []
            folders = [base + "files/osfstorage/"]
            seen = set()
            while folders:
                url = folders.pop()
                if url in seen:
                    continue
                seen.add(url)
                for f in pages(session, url):
                    a = f["attributes"]
                    if a["kind"] == "folder":
                        folders.append(
                            f["relationships"]["files"]["links"]["related"]["href"]
                        )
                    else:
                        files.append(
                            {
                                "path": a["materialized_path"].lstrip("/"),
                                "url": f["links"]["download"],
                                "expected_md5": (a.get("extra") or {})
                                .get("hashes", {})
                                .get("md5"),
                            }
                        )
            candidates = {}
            for identifier in pages(session, base + "identifiers/"):
                a = identifier["attributes"]
                if a["category"] == "doi":
                    candidates.update(
                        publication_dois({}, relations(session, a["value"]))
                    )
            yield {
                "id": "osf:" + node["id"],
                "collection": "osf",
                "title": attrs["title"],
                "description": attrs.get("description"),
                "files": files,
                "candidates": candidates,
            }
        except ERRORS as exc:
            print(node["id"], type(exc).__name__, file=sys.stderr)


def download(session, row, root):
    directory = root / hashlib.sha256(row["id"].encode()).hexdigest()[:20]
    for f in row["files"]:
        path = Path(f["path"])
        if f.get("restricted") or not (
            path.name.lower().startswith("readme") or path.suffix.lower() in CODE
        ):
            continue
        target = directory / path
        if (
            path.is_absolute()
            or ".." in path.parts
            or not target.resolve().is_relative_to(root.resolve())
        ):
            f["error"] = "unsafe_path"
            continue
        try:
            response = session.get(f["url"], timeout=60)
            response.raise_for_status()
            content = response.content
            f.update(
                md5=hashlib.md5(content, usedforsecurity=False).hexdigest(),
                sha256=hashlib.sha256(content).hexdigest(),
            )
            if f.get("expected_md5") and f["expected_md5"].lower() != f["md5"]:
                f["error"] = "checksum_mismatch"
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            f["local_path"] = str(target)
        except requests.HTTPError as exc:
            f["error"] = f"HTTP {exc.response.status_code}"
        except requests.RequestException as exc:
            f["error"] = type(exc).__name__


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--collections",
        nargs="+",
        default=["qje", "restat", "ajps", "jop", "osf"],
        help="Dataverse aliases or osf, comma or space separated",
    )
    parser.add_argument(
        "--limit", type=int, default=100, help="datasets per collection"
    )
    parser.add_argument("--output", type=Path, default=Path("manifest.json"))
    parser.add_argument("--download-code-only", action="store_true")
    args = parser.parse_args()
    session = requests.Session()
    session.headers["User-Agent"] = "science-audit/1.0 (+https://audit.science)"
    session.mount(
        "https://",
        HTTPAdapter(
            max_retries=Retry(
                total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504]
            )
        ),
    )
    rows = {}
    for name in ",".join(args.collections).split(","):
        source = (
            osf(session, args.limit)
            if name == "osf"
            else dataverse(session, name, args.limit)
        )
        for row in source:
            rows[row["id"]] = row
    if args.download_code_only:
        for row in rows.values():
            download(session, row, args.output.parent / "code")
    works = openalex(
        session, (key for row in rows.values() for key in row["candidates"])
    )
    queues = rank(rows.values(), works)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(queues, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
