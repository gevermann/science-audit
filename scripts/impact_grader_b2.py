"""Collect and grade the second citation-ordered batch. Dry run unless --apply."""

import argparse
import hashlib
import html
import json
import re
import time
from bisect import bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path

import psycopg
import requests
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data_tmp/impact_b2"
SQL = """
SELECT p.pmcid, p.doi, p.title, p.journal_canonical, p.venue_tier, p.field_canonical, p.year, p.citations,
       COUNT(f.id) FILTER (WHERE f.effective_verdict='confirmed' AND f.effective_severity='critical') AS crit_cnt,
       COUNT(f.id) FILTER (WHERE f.effective_verdict='confirmed' AND f.effective_severity='high') AS high_cnt
FROM papers p JOIN findings f ON f.paper_id = p.pmcid
WHERE f.effective_verdict = 'confirmed' AND f.effective_severity IN ('critical', 'high')
GROUP BY p.pmcid ORDER BY p.citations DESC, p.pmcid ASC LIMIT 200 OFFSET 145
"""
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
CT = "https://clinicaltrials.gov/api/v2/studies"
WIKI = "https://en.wikipedia.org/w/api.php"
CROSSREF = "https://api.crossref.org/works"
CONVERTER = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"


def connect():
    url = next(
        line.split("=", 1)[1].strip().strip("\"'")
        for line in (ROOT / ".env.local").read_text().splitlines()
        if line.startswith("DATABASE_URL=")
    )
    try:
        return psycopg.connect(url, row_factory=dict_row, connect_timeout=15)
    except psycopg.Error:
        raise SystemExit("Database connection failed") from None


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2))
    tmp.replace(path)


def get(session, url, **params):
    for attempt in range(6):
        try:
            time.sleep(
                1.2
                if url.startswith(CROSSREF)
                else 0.7
                if url.startswith(EUTILS)
                else 0.35
            )
            r = session.get(
                url,
                params=params,
                timeout=30,
                headers={
                    "User-Agent": "ScienceAudit/1.0 (bibliometric research; https://science.mbuffett.com)"
                },
            )
            r.raise_for_status()
            data = r.json()
            if not data.get("error") and not data.get("ERROR"):
                return data
            problem = str(data.get("error") or data.get("ERROR"))[:140]
        except requests.RequestException as exc:
            problem = str(exc)[:180]
            if exc.response is not None and exc.response.status_code in (400, 404):
                break
        print("Retry", url, problem, flush=True)
        time.sleep(2**attempt)
    raise RuntimeError((url, problem))


def crossref(papers):
    folder = CACHE / "crossref"
    folder.mkdir(exist_ok=True)
    missing = [p for p in papers if not (folder / (p["pmcid"] + ".json")).exists()]
    with requests.Session() as session:
        for group in batched(missing, 30):
            result = get(
                session,
                CROSSREF,
                filter=",".join("doi:" + p["doi"] for p in group),
                select="DOI,is-referenced-by-count,funder,clinical-trial-number",
                rows=len(group),
            )
            items = {row["DOI"].casefold(): row for row in result["message"]["items"]}
            for p in group:
                msg = items[p["doi"].casefold()]
                save(
                    folder / (p["pmcid"] + ".json"),
                    {
                        "doi": msg["DOI"],
                        "citations": msg["is-referenced-by-count"],
                        "funders": msg.get("funder", []),
                        "clinical_trial_numbers": msg.get("clinical-trial-number", []),
                        "retrieved_at": datetime.now(UTC).isoformat(),
                    },
                )
            print("Crossref", len(items), flush=True)


def trials(session, paper):
    doi, pmid = paper["doi"], paper["pmid"]
    query = f'AREA[ReferenceCitation]"{doi}"'
    if pmid:
        query += f" OR AREA[ReferencePMID]{pmid}"
    args = {
        "query.term": query,
        "fields": "NCTId,StudyType,Phase,LeadSponsorName,LeadSponsorClass,EnrollmentCount,EnrollmentType,OverallStatus,ReferencesModule",
        "pageSize": 100,
        "countTotal": "true",
    }
    results = []
    while True:
        page = get(session, CT, **args)
        for study in page["studies"]:
            s = study["protocolSection"]
            refs = [
                ref
                for ref in s.get("referencesModule", {}).get("references", [])
                if (pmid and ref.get("pmid") == pmid)
                or re.search(
                    r"(?<![\w./])" + re.escape(doi) + r"(?![\w/-])",
                    ref.get("citation", ""),
                    re.IGNORECASE,
                )
            ]
            if refs:
                design = s.get("designModule", {})
                results.append(
                    {
                        "nct_id": s["identificationModule"]["nctId"],
                        "phase": design.get("phases"),
                        "study_type": design.get("studyType"),
                        "sponsor": s["sponsorCollaboratorsModule"]["leadSponsor"],
                        "enrollment": design.get("enrollmentInfo"),
                        "status": s["statusModule"]["overallStatus"],
                        "references": refs,
                    }
                )
        if "nextPageToken" not in page:
            return {
                "query": query,
                "total_hits": page["totalCount"],
                "studies": results,
            }
        args["pageToken"] = page["nextPageToken"]


def wikipedia(session, paper):
    query = " OR ".join(f'insource:"{x}"' for x in [paper["doi"], paper["pmid"]] if x)
    args = {
        "action": "query",
        "list": "search",
        "format": "json",
        "srnamespace": 0,
        "srsearch": query,
        "srlimit": 50,
    }
    hits = []
    while True:
        page = get(session, WIKI, **args)
        for entry in page["query"]["search"]:
            snippet = html.unescape(re.sub("<[^>]*>", "", entry["snippet"]))
            hits.append(
                {"title": entry["title"], "pageid": entry["pageid"], "snippet": snippet}
            )
        if "continue" not in page:
            return {"query": query, "hits": hits}
        args.update(page["continue"])


def collect(source, papers):
    folder = CACHE / source.__name__
    folder.mkdir(exist_ok=True)
    with requests.Session() as session:
        for i, p in enumerate(papers, 1):
            path = folder / (p["pmcid"] + ".json")
            if not path.exists():
                result = source(session, p)
                result["retrieved_at"] = datetime.now(UTC).isoformat()
                save(path, result)
            if i % 30 == 0 or i == len(papers):
                print(source.__name__, i, flush=True)


def pubmed(papers):
    links_file = CACHE / "citedin.json"
    types_file = CACHE / "types.json"
    links = json.loads(links_file.read_text()) if links_file.exists() else {}
    types = json.loads(types_file.read_text()) if types_file.exists() else {}
    with requests.Session() as session:
        missing = [p["pmid"] for p in papers if p["pmid"] and p["pmid"] not in links]
        for ids in batched(missing, 40):
            result = get(
                session,
                EUTILS + "elink.fcgi",
                dbfrom="pubmed",
                db="pubmed",
                id=ids,
                linkname="pubmed_pubmed_citedin",
                retmode="json",
            )
            for link in result["linksets"]:
                if "ERROR" in link or "error" in link or len(link["ids"]) != 1:
                    raise ValueError(link.keys())
                links[link["ids"][0]] = sorted(
                    {
                        uid
                        for db in link.get("linksetdbs", [])
                        if db["linkname"] == "pubmed_pubmed_citedin"
                        for uid in db["links"]
                    }
                )
            if set(ids) - links.keys():
                raise ValueError(set(ids) - links.keys())
            save(links_file, links)
        all_ids = {uid for ids in links.values() for uid in ids}
        title_file = CACHE / "review_titles.json"
        titles = json.loads(title_file.read_text()) if title_file.exists() else {}
        print("citing PMIDs", len(all_ids), flush=True)
        for ids in batched(sorted(all_ids - types.keys()), 150):
            result = get(
                session,
                EUTILS + "esummary.fcgi",
                db="pubmed",
                id=",".join(ids),
                retmode="json",
            )["result"]
            for uid in ids:
                types[uid] = result[uid]["pubtype"]
                if set(result[uid]["pubtype"]) & (
                    set.union(*TYPES.values()) | {"Consensus Statement"}
                ):
                    titles[uid] = result[uid]["title"]
            save(title_file, titles)
            save(types_file, types)
            print("publication types", len(types), flush=True)


def batch():
    CACHE.mkdir(parents=True, exist_ok=True)
    manifest = CACHE / "papers.json"
    with connect() as db:
        papers = db.execute(SQL).fetchall()
    # The clinical judgments below apply only to this reviewed cohort.
    digest = hashlib.sha256("\n".join(p["pmcid"] for p in papers).encode()).hexdigest()
    if digest != "232ca4293acaf3e8e6337536a918f305f1ff6970bfaf730e5e02db2a92b2cdb5":
        raise ValueError("Ranked cohort changed since manual review")
    if manifest.exists():
        saved = json.loads(manifest.read_text())
        if [{k: v for k, v in p.items() if k != "pmid"} for p in saved] != papers:
            raise ValueError("Batch changed")
        return saved
    with requests.Session() as session:
        records = get(
            session, CONVERTER, ids=",".join(p["pmcid"] for p in papers), format="json"
        )["records"]
    records = {r["pmcid"]: r for r in records}
    for p in papers:
        r = records[p["pmcid"]]
        if r.get("doi", p["doi"]).casefold() != p["doi"].casefold():
            raise ValueError(r)
        p["pmid"] = str(r["pmid"]) if r.get("pmid") else None
    if any(not p["pmid"] for p in papers):
        raise ValueError("Unresolved PubMed identifier")
    save(manifest, papers)
    return papers


def gather(papers):
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = [pool.submit(pubmed, papers), pool.submit(crossref, papers)] + [
            pool.submit(collect, s, papers) for s in (wikipedia, trials)
        ]
        for task in tasks:
            task.result()


# Manually checked in PMC full text. PubMed does not tag every consensus
# statement or recommendation as a Guideline. Preserve the original types.
GUIDANCE = {
    "PMC8892692": (
        9,
        "42216617",
        "PMC13240590",
        "ueg270190-bib-0283",
        "The iLATAM acute pancreatitis guideline discusses this neostigmine trial in its section on managing elevated abdominal pressure (reference 283).",
    ),
    "PMC5333470": (
        8,
        "41521792",
        "PMC12973352",
        "anae70123-bib-0090",
        "The PROSPECT recommendations on pain after open thoracotomy discuss this trial’s pain, opioid use and sedation results (reference 90).",
    ),
    "PMC4924363": (
        8,
        "41759225",
        "PMC12955645",
        "bib48",
        "The ESMO–ESTRO consensus cites this analysis in its discussion of toxicity when EGFR inhibitors are combined with radiotherapy (reference 48).",
    ),
    "PMC4472812": (
        8,
        "33187099",
        "PMC7697535",
        "B31-diagnostics-10-00935",
        "A pediatric lung ultrasound consensus cites this study in statements on examination technique and identifying pneumonia complications (reference 31).",
    ),
    "PMC3448670": (
        7,
        "25994193",
        "PMC4636513",
        "CR17",
        "An international expert panel’s position paper on thermal ablation of colorectal liver metastases lists this meta-analysis as reference 17.",
    ),
}

# Manual assessment of the citing titles in this batch. The highest bands
# require direct clinical evidence syntheses or professional guidance.
CLINICAL = {
    8: {"PMC5491897", "PMC5613398", "PMC9380378"},
    7: {"PMC3465282"},
    5: {"PMC7498535", "PMC4030259", "PMC7783989"},
    4: {"PMC7469810", "PMC6498652", "PMC11132453", "PMC8474812"},
    3: {"PMC6503193", "PMC6994569", "PMC5848309", "PMC5689614", "PMC6435535"},
    2: {
        "PMC3915131",
        "PMC5590737",
        "PMC6854648",
        "PMC5980212",
        "PMC6756236",
        "PMC5106768",
        "PMC4859961",
        "PMC4687320",
        "PMC4255101",
        "PMC7802123",
        "PMC9044631",
        "PMC7523862",
        "PMC10552216",
    },
    1: {
        "PMC6385235",
        "PMC4669834",
        "PMC5386557",
        "PMC3682261",
        "PMC4604731",
        "PMC5938701",
        "PMC4694875",
        "PMC6145328",
        "PMC8390751",
    },
}
BANDS = {
    9: "Cited in a multi-society practice guideline",
    8: "Directly discussed in professional guidance or extensively cited in clinical reviews and trials",
    7: "Cited in clinical evidence syntheses and trials or an expert position paper",
    5: "Several clinical or diagnostic citations, some indirect",
    4: "Moderate clinical research uptake",
    3: "Limited clinical or biomarker evidence synthesis",
    2: "Limited clinical review or trial citation",
    1: "Indirect translational citation only",
    0: "No verified clinical use credited",
}
TYPES = {
    "guidelines": {"Guideline", "Practice Guideline"},
    "trials": {"Randomized Controlled Trial", "Clinical Trial"},
    "reviews": {"Systematic Review", "Meta-Analysis"},
}
THRESHOLDS = [1, 5, 15, 35, 60, 100, 150, 250, 500, 1000]


def score(clinical, industry, academic, public):
    base = 3 * clinical + 3 * industry + 2.5 * academic + 1.5 * public
    highest = max(clinical, industry, academic, public)
    value = round(0.65 * base + 0.35 * (highest * 10.0), 1)
    if value >= 75 or max(clinical, industry) >= 9:
        grade = "S"
    elif value >= 58 or highest >= 7:
        grade = "A"
    elif value >= 40:
        grade = "B"
    elif value >= 22:
        grade = "C"
    else:
        grade = "D"
    return value, grade


def load(name):
    return json.loads((CACHE / (name + ".json")).read_text())


def grade(p, links, types, titles, retrieved):
    key = p["pmcid"]
    cr, ct, wiki = [
        load(source + "/" + key) for source in ("crossref", "trials", "wikipedia")
    ]
    if cr["doi"].casefold() != p["doi"].casefold() or cr["citations"] != p["citations"]:
        raise ValueError(f"Review citation count for {key}")
    uids = links[p["pmid"]]
    groups = {
        group: [uid for uid in uids if names.intersection(types[uid])]
        for group, names in TYPES.items()
    }
    pubtypes = {
        uid: types[uid]
        for uid in uids
        if any(names.intersection(types[uid]) for names in TYPES.values())
        or "Consensus Statement" in types[uid]
    }
    pub = {
        "pmid": p["pmid"],
        "linkname": "pubmed_pubmed_citedin",
        "citing_pmids": uids,
        "total": len(uids),
        "publication_types": pubtypes,
        "citing_titles": {u: titles[u] for u in pubtypes},
        "counts": {k: len(v) for k, v in groups.items()},
        "type_counts": {
            t: sum(t in types[u] for u in uids)
            for t in sorted(set.union(*TYPES.values()))
        },
        "retrieved_at": retrieved,
    }
    evidence = {
        "pmcid": key,
        "doi": p["doi"],
        "venue_tier": p["venue_tier"],
        "pubmed": pub,
        "crossref": cr,
        "clinicaltrials_gov": ct,
        "wikipedia": wiki,
    }
    boost_ids = set(groups["guidelines"]) | {
        u for u in uids if "Meta-Analysis" in types[u]
    }
    bonus = int(p["venue_tier"] == "flagship" or len(boost_ids) >= 10)
    academic = min(10, bisect_right(THRESHOLDS, cr["citations"]) + bonus)
    clinical = next((n for n, keys in CLINICAL.items() if key in keys), 0)
    notes = []
    if key in GUIDANCE:
        clinical, uid, pmc, anchor, summary = GUIDANCE[key]
        if uid not in pubtypes:
            raise ValueError(f"Missing guidance citation for {key}")
        evidence["guidance"] = {
            "pmid": uid,
            "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmc}/#{anchor}",
            "context": summary,
        }
        notes.append(summary)
    if clinical and not pubtypes:
        raise ValueError(f"Missing clinical evidence for {key}")

    # A study's own publications do not show downstream use. Only credit
    # explicit industry background citations. No inference of causal reliance.
    background = [
        s
        for s in ct["studies"]
        if any(ref["type"] == "BACKGROUND" for ref in s["references"])
    ]
    commercial = [
        s["nct_id"] for s in background if s["sponsor"]["class"] == "INDUSTRY"
    ]
    industry = 4 if commercial else 0
    if commercial:
        notes.append(
            f"Industry-sponsored study {commercial[0]} lists this paper as background."
        )
    elif background:
        s = background[0]
        notes.append(
            f"The {s['sponsor']['name']} study {s['nct_id']} lists this paper as background (registry status {s['status'].lower()})."
        )
    for article in wiki["hits"]:
        if not (
            p["doi"].lower() in article["snippet"].lower()
            and p["pmid"] in article["snippet"]
        ):
            raise ValueError(f"Review Wikipedia snippet for {key}")
        article["url"] = f"https://en.wikipedia.org/?curid={article['pageid']}"
    public = 5 if wiki["hits"] else 0
    if public:
        notes.append(
            f"English Wikipedia cites the paper in its article on {wiki['hits'][0]['title']}."
        )
    retracted = sum("Retracted Publication" in types[uid] for uid in groups["reviews"])
    if retracted:
        total = len(groups["reviews"])
        notes.append(
            f"Of {total} citing systematic reviews or meta-analyses, PubMed marks {retracted} as retracted."
        )
    elif clinical and key not in GUIDANCE:
        parts = []
        for group, singular, plural in (
            (
                "reviews",
                "systematic review or meta-analysis",
                "systematic reviews or meta-analyses",
            ),
            ("trials", "clinical trial report", "clinical trial reports"),
        ):
            n = len(groups[group])
            if n:
                parts.append(f"{n} {singular if n == 1 else plural}")
        notes.append("PubMed lists " + " and ".join(parts) + " citing this paper.")
    if not clinical:
        n = cr["citations"]
        publications = "publication" if len(uids) == 1 else "publications"
        citations = "citation" if n == 1 else "citations"
        notes.append(
            f"Crossref records {n} {citations} and PubMed lists {len(uids)} citing {publications}."
        )
    evidence["scoring"] = {
        "clinical": BANDS[clinical],
        "industry_background_ncts": commercial,
        "academic_citations": cr["citations"],
        "academic_bonus": bonus,
        "guideline_or_meta_count": len(boost_ids),
        "wikipedia_articles": len(wiki["hits"]),
    }
    value, letter = score(clinical, industry, academic, public)
    return {
        "pmcid": key,
        "clinical": clinical,
        "industry": industry,
        "academic": academic,
        "public": public,
        "score": value,
        "grade": letter,
        "summary": " ".join(notes),
        "evidence": evidence,
    }


AXES = ("clinical", "industry", "academic", "public")
FIELDS = (*AXES, "score", "grade", "summary", "evidence")


def write_grades(papers, results):
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        db.execute("SET LOCAL lock_timeout='5s'")
        current = db.execute(SQL).fetchall()
        if current != [{k: v for k, v in p.items() if k != "pmid"} for p in papers]:
            raise ValueError("Batch moved before update")
        with db.cursor() as cur:
            cur.executemany(
                """
                UPDATE papers SET impact_clinical=%(clinical)s, impact_industry=%(industry)s,
                 impact_academic=%(academic)s, impact_public=%(public)s, impact_score=%(score)s,
                 impact_grade=%(grade)s, impact_summary=%(summary)s, impact_evidence=%(evidence)s,
                 impact_graded_at=now()
                WHERE pmcid=%(pmcid)s AND impact_graded_at IS NULL AND impact_grade IS NULL
                  AND impact_evidence='{}'::jsonb AND impact_summary IS NULL AND impact_score IS NULL
                  AND impact_clinical IS NULL AND impact_industry IS NULL
                  AND impact_academic IS NULL AND impact_public IS NULL
            """,
                [r | {"evidence": Jsonb(r["evidence"])} for r in results],
            )
            if cur.rowcount != len(results):
                raise ValueError("Unexpected row count, rolling back")
        verify(db, results)
    with connect() as db:
        verify(db, results)


def verify(db, results):
    expected = {r["pmcid"]: r for r in results}
    fields = ", ".join("impact_" + field + " AS " + field for field in FIELDS)
    rows = db.execute(
        f"SELECT pmcid,{fields} FROM papers WHERE impact_graded_at IS NOT NULL AND pmcid=ANY(%s)",
        (list(expected),),
    ).fetchall()
    if len(rows) != len(results) or any(r != expected[r["pmcid"]] for r in rows):
        raise ValueError("Readback did not match evidence and grades")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    papers = batch()
    gather(papers)
    links, types = load("citedin"), load("types")
    retrieved = datetime.fromtimestamp(
        (CACHE / "types.json").stat().st_mtime, UTC
    ).isoformat()
    titles = load("review_titles")
    results = [grade(p, links, types, titles, retrieved) for p in papers]
    save(CACHE / "results.json", results)
    print(Counter(r["grade"] for r in results))
    for r in sorted(results, key=lambda r: -r["score"])[:12]:
        print(r["pmcid"], r["grade"], r["score"], *[r[k] for k in AXES], r["summary"])
    if args.apply:
        write_grades(papers, results)
        print("Committed and verified", len(results))


if __name__ == "__main__":
    main()
