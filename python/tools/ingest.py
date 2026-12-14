"""Ingestion pipeline for OpenAlex, PubMed Central OA S3, and Harvard Dataverse."""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.db import ROOT_DIR, init_db, upsert_paper

PMC_S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com"
NCBI_IDCONV = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"
OPENALEX_BASE = "https://api.openalex.org"
DATAVERSE_BASE = "https://dataverse.harvard.edu"
DATA_DIR = ROOT_DIR / "data" / "papers"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "ResearchAuditWorkbench/0.1 (mailto:audit-research@example.org)"})


def doi_to_pmcid(doi: str) -> str | None:
    clean = doi.replace("https://doi.org/", "").replace("http://dx.doi.org/", "").strip()
    r = SESSION.get(NCBI_IDCONV, params={"ids": clean, "format": "json"}, timeout=20)
    r.raise_for_status()
    records = r.json().get("records", [])
    if records and records[0].get("pmcid"):
        return records[0]["pmcid"]
    return None


def pmcid_to_doi(pmcid: str) -> str | None:
    r = SESSION.get(NCBI_IDCONV, params={"ids": pmcid, "format": "json"}, timeout=20)
    r.raise_for_status()
    records = r.json().get("records", [])
    if records and records[0].get("doi"):
        return records[0]["doi"]
    return None


def fetch_openalex_by_doi(doi: str) -> dict[str, Any] | None:
    clean = doi.replace("https://doi.org/", "").strip()
    url = f"{OPENALEX_BASE}/works/https://doi.org/{quote(clean, safe='/')}"
    r = SESSION.get(url, timeout=20)
    if r.status_code != 200:
        return None
    return r.json()


def search_openalex(
    query: str,
    per_page: int = 15,
    min_citations: int = 20,
    from_year: int = 2015,
    oa_only: bool = True,
) -> list[dict[str, Any]]:
    filters = [f"publication_year:>{from_year - 1}", f"cited_by_count:>{min_citations - 1}"]
    if oa_only:
        filters.append("is_oa:true")
    params = {
        "search": query,
        "filter": ",".join(filters),
        "sort": "cited_by_count:desc",
        "per-page": per_page,
    }
    r = SESSION.get(f"{OPENALEX_BASE}/works", params=params, timeout=30)
    r.raise_for_status()
    results = r.json().get("results", [])

    # Batch map DOIs to PMCIDs
    dois = []
    for w in results:
        d = (w.get("doi") or "").replace("https://doi.org/", "")
        if d:
            dois.append(d)

    doi_map: dict[str, str] = {}
    if dois:
        try:
            conv = SESSION.get(NCBI_IDCONV, params={"ids": ",".join(dois[:50]), "format": "json"}, timeout=25)
            if conv.status_code == 200:
                for rec in conv.json().get("records", []):
                    if rec.get("doi") and rec.get("pmcid"):
                        doi_map[rec["doi"].lower()] = rec["pmcid"]
        except Exception:
            pass

    out = []
    for w in results:
        d = (w.get("doi") or "").replace("https://doi.org/", "")
        pmcid = doi_map.get(d.lower()) or (w.get("ids") or {}).get("pmcid")
        if pmcid and pmcid.startswith("https://"):
            pmcid = pmcid.rstrip("/").split("/")[-1]
        out.append(
            {
                "title": w.get("title"),
                "doi": d or None,
                "pmcid": pmcid,
                "year": w.get("publication_year"),
                "citations": w.get("cited_by_count", 0),
                "journal": ((w.get("primary_location") or {}).get("source") or {}).get("display_name"),
                "field": ((w.get("primary_topic") or {}).get("field") or {}).get("display_name"),
                "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])[:6] if a.get("author")],
            }
        )
    return out


def list_pmc_s3_objects(pmcid: str) -> tuple[str | None, list[dict[str, Any]]]:
    """List files in s3://pmc-oa-opendata for the latest version of a PMCID."""
    r = SESSION.get(PMC_S3_BASE, params={"list-type": "2", "prefix": f"{pmcid}."}, timeout=30)
    r.raise_for_status()
    root = ET.fromstring(r.text)
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    objs = []
    for content in root.findall("s3:Contents", ns):
        key = content.findtext("s3:Key", "", ns)
        size = int(content.findtext("s3:Size", "0", ns))
        objs.append({"key": key, "size": size})
    if not objs:
        return None, []
    # Pick highest version prefix, e.g. PMC12345.2/ over PMC12345.1/
    versions = sorted({o["key"].split("/")[0] for o in objs if "/" in o["key"]})
    if not versions:
        return None, objs
    latest = versions[-1]
    filtered = [o for o in objs if o["key"].startswith(latest + "/")]
    return latest, filtered


def _download_file(url: str, dest: Path) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with SESSION.get(url, stream=True, timeout=60) as r:
        if r.status_code != 200:
            return False
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
    return True


def fetch_pmc_paper(
    identifier: str,
    field_override: str | None = None,
    max_file_mb: float = 20.0,
    max_figures: int = 20,
    max_supplements: int = 12,
) -> dict[str, Any]:
    init_db()
    if identifier.upper().startswith("PMC"):
        pmcid = identifier.upper()
        doi = pmcid_to_doi(pmcid)
    else:
        doi = identifier.replace("https://doi.org/", "").strip()
        pmcid = doi_to_pmcid(doi)
        if not pmcid:
            raise RuntimeError(f"Could not map DOI {doi} to a PMCID in PubMed Central")

    latest_prefix, objs = list_pmc_s3_objects(pmcid)
    if not objs:
        raise RuntimeError(f"No open-access objects found in s3://pmc-oa-opendata for {pmcid}")

    paper_dir = DATA_DIR / pmcid
    paper_dir.mkdir(parents=True, exist_ok=True)

    xml_path = None
    pdf_path = None
    figures: list[str] = []
    supplements: list[str] = []
    other_files: list[str] = []

    max_bytes = int(max_file_mb * 1024 * 1024)
    img_exts = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".gif", ".webp"}
    supp_exts = {".xlsx", ".xls", ".csv", ".tsv", ".txt", ".zip", ".dta", ".sav", ".r", ".py", ".do", ".docx", ".doc", ".ods"}

    for obj in objs:
        key = obj["key"]
        size = obj["size"]
        fname = key.split("/")[-1]
        ext = Path(fname).suffix.lower()
        url = f"{PMC_S3_BASE}/{quote(key, safe='/')}"

        if ext == ".xml":
            dest = paper_dir / fname
            if _download_file(url, dest):
                xml_path = str(dest)
        elif ext == ".pdf" and size <= max_bytes and not pdf_path:
            dest = paper_dir / fname
            if _download_file(url, dest):
                pdf_path = str(dest)
        elif ext in img_exts and size <= max_bytes and len(figures) < max_figures:
            dest = paper_dir / "figures" / fname
            if _download_file(url, dest):
                figures.append(str(dest))
        elif (ext in supp_exts or re.search(r"supp|esm|mmc|data|table|source", fname, re.I)) and size <= max_bytes and len(supplements) < max_supplements:
            dest = paper_dir / "supplements" / fname
            if _download_file(url, dest):
                supplements.append(str(dest))
        else:
            other_files.append(f"{fname} ({size}B)")

    # Extract metadata from OpenAlex + JATS XML fallback
    oa = fetch_openalex_by_doi(doi) if doi else None
    title = (oa or {}).get("title") or pmcid
    journal = ((oa or {}).get("primary_location") or {}).get("source", {}) or {}
    journal_name = journal.get("display_name") or ""
    year = (oa or {}).get("publication_year")
    citations = (oa or {}).get("cited_by_count", 0)
    field = field_override or (((oa or {}).get("primary_topic") or {}).get("field") or {}).get("display_name") or "Biomedicine"
    authors = [a["author"]["display_name"] for a in ((oa or {}).get("authorships") or [])[:10] if a.get("author")]

    # If JATS XML was downloaded, parse it right away for clean title/journal/tables
    parsed_summary = {}
    if xml_path:
        from tools.verifiers.parse_jats import parse_jats_file

        parsed = parse_jats_file(Path(xml_path))
        if parsed.get("title") and (title == pmcid or not title):
            title = parsed["title"]
        if parsed.get("journal") and not journal_name:
            journal_name = parsed["journal"]
        if parsed.get("year") and not year:
            year = parsed["year"]
        if parsed.get("authors") and not authors:
            authors = parsed["authors"][:10]
        if parsed.get("doi") and not doi:
            doi = parsed["doi"]
        parsed_path = paper_dir / "parsed.json"
        parsed_path.write_text(json.dumps(parsed, indent=2))
        parsed_summary = {
            "parsed_json": str(parsed_path),
            "table_count": len(parsed.get("tables", [])),
            "figure_caption_count": len(parsed.get("figures", [])),
            "section_count": len(parsed.get("sections", [])),
        }

    assets = {
        "s3_prefix": latest_prefix,
        "pdf": pdf_path,
        "figures": figures,
        "supplements": supplements,
        "skipped_or_other": other_files[:20],
        **parsed_summary,
    }
    record = {
        "id": pmcid,
        "doi": doi,
        "pmcid": pmcid,
        "title": title,
        "authors": authors,
        "journal": journal_name,
        "year": year,
        "citations": citations,
        "field": field,
        "source": "pmc_oa",
        "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
        "status": "queued",
        "local_dir": str(paper_dir),
        "xml_path": xml_path,
        "assets": assets,
    }
    upsert_paper(record)
    return record


def search_dataverse(query: str, per_page: int = 10) -> list[dict[str, Any]]:
    r = SESSION.get(
        f"{DATAVERSE_BASE}/api/search",
        params={"q": query, "type": "dataset", "per_page": per_page, "sort": "date", "order": "desc"},
        timeout=25,
    )
    r.raise_for_status()
    items = r.json().get("data", {}).get("items", [])
    return [
        {
            "name": it.get("name"),
            "global_id": it.get("global_id"),
            "published_at": it.get("published_at"),
            "url": it.get("url"),
            "description": (it.get("description") or "")[:240],
        }
        for it in items
    ]


def fetch_dataverse_package(
    persistent_id: str,
    field_override: str | None = None,
    max_file_mb: float = 15.0,
    max_files: int = 20,
) -> dict[str, Any]:
    init_db()
    pid = persistent_id if persistent_id.startswith("doi:") else f"doi:{persistent_id.replace('https://doi.org/', '')}"
    r = SESSION.get(f"{DATAVERSE_BASE}/api/datasets/:persistentId/", params={"persistentId": pid}, timeout=30)
    r.raise_for_status()
    data = r.json()["data"]
    latest = data.get("latestVersion", {})
    fields = latest.get("metadataBlocks", {}).get("citation", {}).get("fields", [])
    meta_map = {f["typeName"]: f["value"] for f in fields}

    title = meta_map.get("title") or pid
    authors = []
    for a in meta_map.get("author", []):
        if isinstance(a, dict) and "authorName" in a:
            authors.append(a["authorName"]["value"])

    pub_date = data.get("publicationDate") or latest.get("releaseTime") or ""
    year = int(pub_date[:4]) if pub_date[:4].isdigit() else None
    subjects = meta_map.get("subject", [])
    field = field_override or (subjects[0] if isinstance(subjects, list) and subjects else "Social Sciences")

    related_pubs = []
    for pub in meta_map.get("publication", []):
        if isinstance(pub, dict):
            cite = (pub.get("publicationCitation") or {}).get("value", "")
            rel_id = (pub.get("publicationIDNumber") or {}).get("value", "")
            if cite or rel_id:
                related_pubs.append({"citation": cite, "id": rel_id})

    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", pid.replace("doi:", ""))
    paper_dir = DATA_DIR / f"DV_{slug}"
    paper_dir.mkdir(parents=True, exist_ok=True)
    (paper_dir / "dataverse_metadata.json").write_text(json.dumps(data, indent=2))

    max_bytes = int(max_file_mb * 1024 * 1024)
    downloaded_files: list[str] = []
    skipped_files: list[str] = []

    files = latest.get("files", [])
    # Prioritize code, readme, tables, and small/medium datasets
    priority_exts = {".r", ".do", ".py", ".csv", ".tab", ".tsv", ".dta", ".xlsx", ".xls", ".txt", ".md", ".pdf", ".log", ".rmd"}
    files_sorted = sorted(
        files,
        key=lambda f: (
            0 if Path(f.get("dataFile", {}).get("filename", "")).suffix.lower() in priority_exts else 1,
            f.get("dataFile", {}).get("filesize", 0),
        ),
    )

    for fobj in files_sorted:
        df = fobj.get("dataFile", {})
        fid = df.get("id")
        fname = df.get("filename", f"file_{fid}")
        fsize = df.get("filesize", 0)
        restricted = fobj.get("restricted", False)
        if restricted or fsize > max_bytes or len(downloaded_files) >= max_files:
            skipped_files.append(f"{fname} ({fsize}B, restricted={restricted})")
            continue
        url = f"{DATAVERSE_BASE}/api/access/datafile/{fid}?format=original"
        dest = paper_dir / "replication" / fname
        if _download_file(url, dest):
            downloaded_files.append(str(dest))
        else:
            # fallback without format=original
            url2 = f"{DATAVERSE_BASE}/api/access/datafile/{fid}"
            if _download_file(url2, dest):
                downloaded_files.append(str(dest))
            else:
                skipped_files.append(f"{fname} (download_failed)")

    # Look up related publication citations via OpenAlex if a DOI is present
    citations = 0
    journal = "Harvard Dataverse Replication Package"
    paper_doi = pid.replace("doi:", "")
    for rp in related_pubs:
        cand = rp.get("id", "")
        if "10." in cand:
            oa = fetch_openalex_by_doi(cand)
            if oa:
                citations = oa.get("cited_by_count", 0)
                journal = ((oa.get("primary_location") or {}).get("source") or {}).get("display_name") or journal
                paper_doi = cand
                break

    record = {
        "id": f"DV_{slug}",
        "doi": paper_doi,
        "pmcid": None,
        "title": title,
        "authors": authors[:10],
        "journal": journal,
        "year": year,
        "citations": citations,
        "field": field,
        "source": "harvard_dataverse",
        "url": f"https://doi.org/{pid.replace('doi:', '')}",
        "status": "queued",
        "local_dir": str(paper_dir),
        "xml_path": None,
        "assets": {
            "dataverse_doi": pid,
            "related_publications": related_pubs,
            "replication_files": downloaded_files,
            "skipped_files": skipped_files[:20],
        },
    }
    upsert_paper(record)
    return record


def main() -> None:
    p = argparse.ArgumentParser(description="Ingest academic papers and datasets for auditing")
    sub = p.add_subparsers(dest="cmd", required=True)

    s1 = sub.add_parser("search-openalex")
    s1.add_argument("query")
    s1.add_argument("--per-page", type=int, default=15)
    s1.add_argument("--min-citations", type=int, default=20)
    s1.add_argument("--from-year", type=int, default=2015)

    s2 = sub.add_parser("fetch-pmc")
    s2.add_argument("identifier", help="PMCID (e.g., PMC1234567) or DOI")
    s2.add_argument("--field", default=None)

    s3 = sub.add_parser("search-dataverse")
    s3.add_argument("query")
    s3.add_argument("--per-page", type=int, default=10)

    s4 = sub.add_parser("fetch-dataverse")
    s4.add_argument("persistent_id", help="Dataverse DOI, e.g. doi:10.7910/DVN/...")
    s4.add_argument("--field", default=None)

    args = p.parse_args()
    if args.cmd == "search-openalex":
        print(json.dumps(search_openalex(args.query, args.per_page, args.min_citations, args.from_year), indent=2))
    elif args.cmd == "fetch-pmc":
        print(json.dumps(fetch_pmc_paper(args.identifier, args.field), indent=2))
    elif args.cmd == "search-dataverse":
        print(json.dumps(search_dataverse(args.query, args.per_page), indent=2))
    elif args.cmd == "fetch-dataverse":
        print(json.dumps(fetch_dataverse_package(args.persistent_id, args.field), indent=2))


if __name__ == "__main__":
    main()
