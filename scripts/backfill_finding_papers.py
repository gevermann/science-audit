#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["requests", "psycopg[binary]"]
# ///
"""Link studies identified in existing evidence. Only --apply writes to Postgres."""

import argparse
import html
import re
from collections import Counter
from dataclasses import dataclass
from urllib.parse import quote

import requests
from audit_db import connect
from requests.adapters import HTTPAdapter, Retry

REUSE = "cross_paper_image_reuse"
DEPENDENCY = "retracted_source_dependency"
PMC = re.compile(r"PMC[0-9]+", re.IGNORECASE)
DOI = re.compile(r"10\.\d{4,9}/[-\w.();:/]+", re.IGNORECASE)


def clean(value):
    return " ".join(re.sub(r"<[^>]+>", "", html.unescape(value or "")).split())


def doi_of(value):
    match = DOI.search(str(value))
    if not match:
        return ""
    doi = match[0].lower().rstrip(".,;")
    if doi.endswith(")") and doi.count(")") > doi.count("("):
        doi = doi[:-1]
    return doi


@dataclass(frozen=True)
class Study:
    pmcid: str = ""
    pmid: str = ""
    doi: str = ""

    @classmethod
    def from_paper(cls, paper):
        return cls(paper["pmcid"], paper["pmid"] or "", doi_of(paper["doi"]))

    def identifiers(self):
        return [k for k in (self.pmcid, "PMID" + self.pmid if self.pmid else "", self.doi) if k]


def text_studies(text):
    for pattern in (PMC, DOI):
        for match in pattern.finditer(text):
            if re.search(
                r"(?:correction|notice|erratum|retraction)\s*(?:doi)?[: ]*$",
                text[: match.start()],
                re.IGNORECASE,
            ):
                continue
            if pattern == PMC:
                yield Study(pmcid=match[0].upper())
            else:
                yield Study(doi=doi_of(match[0]))


def paper_records(value):
    """Study lists, individual records and maps keyed by PMCID. Ignore nested notice metadata."""
    if isinstance(value, str):
        yield from text_studies(value)
    elif isinstance(value, list):
        for item in value:
            yield from paper_records(item)
    elif isinstance(value, dict):
        for key in value:
            if PMC.fullmatch(key):
                yield Study(pmcid=key.upper())
        for key in ("pmcid", "paper_id", "id", "url", "doi"):
            if value.get(key):
                yield from text_studies(str(value[key]))


def citation_ranges(text):
    for group in re.findall(r"\[([0-9, –-]+)\]", text):
        for start, end in re.findall(r"(\d+)(?:\s*[-–]\s*(\d+))?", group):
            yield range(int(start), int(end or start) + 1)


def references(row):
    e = row["evidence_json"]
    text = row["title"] + "\n" + row["summary"]
    yield from text_studies(text)
    for key in (
        "papers",
        "related_papers",
        "paper_a",
        "paper_b",
        "paired_paper",
        "companion",
        "other_paper_id",
        "other_pmcid",
        "other_doi",
        "source_paper",
        "source_pmcid",
        "source_doi",
        "target_pmcid",
        "target_doi",
        "counterpart_pmcid",
        "counterpart_doi",
        "retracted_pmcid",
        "retracted_doi",
        "source_urls",
    ):
        yield from paper_records(e.get(key))

    if row["role"] != "retracted_source":
        return

    # A notice can have its own PMCID, DOI and PMID. Only follow the originals.
    files = e.get("source_files") or {}
    if isinstance(files, dict):
        original = list(paper_records(files.get("original")))
        yield from original or paper_records(files.get("original.cr"))
    for name in e.get("checksums") or {}:
        if name.startswith("supplements/"):
            yield from text_studies(name)
    trials = e.get("trials")
    if isinstance(trials, dict):
        for pmid in trials.keys() & (e.get("notice_urls") or {}).keys():
            if pmid.isdigit():
                yield Study(pmid=pmid)
    for pmid, record in (e.get("pm") or {}).items():
        if any(link[0] == "RetractionIn" for link in record.get("links", [])):
            yield Study(pmid=pmid, doi=doi_of(record.get("doi")))

    chronology = e.get("chronology") or {}
    refs = chronology.get("references") or chronology.get("refs") or {}
    # Some findings share the entire review chronology but discuss different trials.
    cited = list(citation_ranges(text))
    for label, ref in refs.items():
        if ref.get("role") == "background" or not ref.get("notice_doi"):
            continue
        number = re.search(r"\d+$", label)
        if cited and number and not any(int(number[0]) in group for group in cited):
            continue
        original = ref.get("original") or {}
        yield Study(
            pmid=original.get("pmid") or ref.get("pmid") or "",
            doi=doi_of(original.get("doi") or ref.get("original_doi")),
        )


def extract(row):
    primary = {row["paper_id"], doi_of(row["doi"]), "PMID" + (row["pmid"] or "")}
    studies = {s for s in references(row) if s.identifiers() and primary.isdisjoint(s.identifiers())}
    return sorted(studies, key=lambda s: (not s.pmcid, s.identifiers()))


def lookup(db, studies):
    keys = {key for study in studies for key in study.identifiers()}
    ids = sorted(k for k in keys if k.startswith("PM"))
    dois = sorted(k for k in keys if k.startswith("10."))
    pmids = [s.pmid for s in studies if s.pmid]
    rows = db.execute(
        """
        SELECT pmcid, pmid, doi, title, journal_canonical AS journal, year, citations, true AS present
        FROM papers WHERE pmcid = ANY(%s) OR pmid = ANY(%s)
          OR (doi <> '' AND lower(doi) = ANY(%s))
        UNION ALL
        SELECT pmcid, pmid, doi, title, journal, year, citations, false AS present
        FROM grade_s_candidates WHERE pmcid = ANY(%s) OR (doi <> '' AND lower(doi) = ANY(%s))
        ORDER BY present DESC, pmcid
        """,
        (ids, pmids, dois, ids, dois),
    )
    index = {}
    for paper in rows:
        for key in Study.from_paper(paper).identifiers():
            index.setdefault(key, paper)
    return index


def openalex(session, study):
    if study.pmcid:
        identifier = "pmcid:" + study.pmcid
    elif study.pmid:
        identifier = "pmid:" + study.pmid
    else:
        identifier = "doi:" + study.doi
    try:
        response = session.get(
            "https://api.openalex.org/works/" + quote(identifier, safe=":/"),
            params={
                "select": "ids,doi,title,publication_year,primary_location,cited_by_count,is_retracted"
            },
            timeout=6,
        )
        response.raise_for_status()
        work = response.json()
    except (requests.RequestException, ValueError):
        work = {}
    ids = work.get("ids") or {}
    pmid = study.pmid or (ids.get("pmid") or "").rstrip("/").split("/")[-1]
    pmc = (ids.get("pmcid") or "").rstrip("/").split("/")[-1].removeprefix("PMC")
    pmcid = study.pmcid or ("PMC" + pmc if pmc.isdigit() else "")
    if not pmcid and pmid.isdigit():
        pmcid = "PMID" + pmid
    if not pmcid and study.doi and doi_of(work.get("doi")) == study.doi:
        pmcid = "DOI_" + re.sub(r"[^A-Za-z0-9._-]+", "_", study.doi)
    journal = (work.get("primary_location") or {}).get("source") or {}
    return {
        "present": False,
        "pmcid": pmcid,
        "pmid": pmid or None,
        "doi": study.doi or doi_of(work.get("doi")) or None,
        "title": work.get("title"),
        "journal": journal.get("display_name"),
        "year": work.get("publication_year"),
        "citations": work.get("cited_by_count") or 0,
        "is_retracted": bool(work.get("is_retracted")),
    }


def figure_ref(evidence, pmcid):
    for side in ("source", "target", "counterpart"):
        if evidence.get(side + "_pmcid") == pmcid:
            label = evidence.get(side + "_figure_ref") or evidence.get(side + "_label") or ""
            return str(label).removeprefix(pmcid).strip()
    return ""


def plan():
    with connect() as db:
        db.read_only = True
        findings = db.execute(
            """
            SELECT f.id, f.paper_id, p.doi, p.pmid, f.title, f.summary, f.evidence_json,
                   CASE WHEN %s IN (f.category_canonical, f.issue_type)
                        THEN 'retracted_source' ELSE 'counterpart' END AS role
            FROM findings f JOIN papers p ON p.pmcid = f.paper_id
            WHERE f.category_canonical = ANY(%s) OR f.issue_type = ANY(%s)
            ORDER BY f.id
            """,
            (DEPENDENCY, [REUSE, DEPENDENCY], [REUSE, DEPENDENCY]),
        ).fetchall()
        refs = [(row, study) for row in findings for study in extract(row)]
        index = lookup(db, {study for _, study in refs})
        existing = {
            (r["finding_id"], r["paper_id"])
            for r in db.execute(
                "SELECT finding_id, paper_id FROM finding_papers WHERE role <> 'primary' AND finding_id = ANY(%s)",
                ([row["id"] for row in findings],),
            )
        }

    # Resolve unique identifiers before taking the shared promotion lock.
    papers, links = {}, {}
    with requests.Session() as session:
        session.mount(
            "https://api.openalex.org/",
            HTTPAdapter(
                max_retries=Retry(
                    total=2, connect=0, read=0, status_forcelist=[429, 502, 503, 504], backoff_factor=0.5
                )
            ),
        )
        for row, study in refs:
            paper = next((index[k] for k in study.identifiers() if k in index), None)
            if not paper or (not paper["present"] and not clean(paper["title"])):
                metadata = openalex(session, study)
                if paper:
                    paper["title"] = metadata["title"]
                    paper["is_retracted"] = metadata["is_retracted"]
                else:
                    paper = metadata
                for key in Study.from_paper(paper).identifiers():
                    index.setdefault(key, paper)
            pmcid = paper["pmcid"]
            if not pmcid or len(pmcid) > 32:
                print(f"Unresolved study for finding {row['id']}: {study.identifiers()}")
                continue
            if pmcid == row["paper_id"] or (row["pmid"] and paper["pmid"] == row["pmid"]):
                continue
            if doi_of(row["doi"]) and doi_of(paper["doi"]) == doi_of(row["doi"]):
                continue
            if not paper["present"]:
                papers[pmcid] = paper
                paper["title"] = clean(paper["title"]) or f"Linked study {pmcid}"
                paper["journal"] = clean(paper["journal"]) or "Unknown Journal"
                paper["is_retracted"] = (
                    paper.get("is_retracted", False) or row["role"] == "retracted_source"
                )
            key = (row["id"], pmcid)
            links[key] = (row["role"], figure_ref(row["evidence_json"], pmcid))

    counts = Counter(role for role, _ in links.values())
    print(
        f"findings={len(findings)} linked_findings={len({i for i, _ in links})} links={len(links)} "
        f"counterpart={counts['counterpart']} retracted_source={counts['retracted_source']}"
    )
    placeholders = sum(p["title"].startswith("Linked study ") for p in papers.values())
    print(
        f"existing_links={len(links.keys() & existing)} new_links={len(links.keys() - existing)} "
        f"new_papers={len(papers)} placeholders={placeholders}"
    )
    return papers, links


def apply(papers, links):
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(99001)")
        with db.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO papers (pmcid, pmid, doi, title, journal_raw, journal_canonical,
                                    year, citations, is_retracted, status)
                VALUES (%(pmcid)s, %(pmid)s, %(doi)s, %(title)s, %(journal)s, %(journal)s,
                        %(year)s, %(citations)s, %(is_retracted)s, 'linked_counterpart')
                ON CONFLICT (pmcid) DO NOTHING
                """,
                papers.values(),
            )
            cur.executemany(
                """
                INSERT INTO finding_papers (finding_id, paper_id, role, figure_ref, notes)
                VALUES (%s, %s, %s, %s, '')
                ON CONFLICT (finding_id, paper_id) DO NOTHING
                """,
                [(i, p, role, figure) for (i, p), (role, figure) in links.items()],
            )
    with connect() as db:
        db.read_only = True
        rows = db.execute(
            "SELECT finding_id, paper_id, role FROM finding_papers WHERE finding_id = ANY(%s)",
            (list({i for i, _ in links}),),
        )
        actual = {(r["finding_id"], r["paper_id"]): r["role"] for r in rows}
        if any(actual.get(k) != role for k, (role, _) in links.items()):
            raise RuntimeError("Committed links do not match the planned roles")
    print(f"Verified {len(links)} links")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Report only (default)")
    mode.add_argument("--apply", action="store_true", help="Insert missing papers and links")
    args = parser.parse_args()
    result = plan()
    if args.apply:
        apply(*result)
