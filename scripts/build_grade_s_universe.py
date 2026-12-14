# /// script
# requires-python = ">=3.12"
# dependencies = ["duckdb>=1.4", "requests>=2.31", "psycopg[binary]>=3.2"]
# ///
"""Run uv run scripts/build_grade_s_universe.py --apply from the project root.

The cache directory defines one snapshot. Reuse it after interruptions, or specify
a fresh --cache for a new harvest. Only --apply writes to PostgreSQL. The migration
must already be installed in a transaction. Grades predict impact, not integrity.
An FDA link means the text names a granted device identifier. It does not
establish which papers supported the regulator's decision. Trial links include
background, derived and result references. The manuscript label follows NIH's
is_manuscript field. See impact_signals for license, open access and MID.
"""

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote

import duckdb
import requests
from audit_db import ROOT, connect
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

CACHE = ROOT / "data_tmp/grade_s_graph"
BUCKET = "pmc-oa-opendata"
S3 = f"https://{BUCKET}.s3.amazonaws.com/"
VENUES = [
    "Nature",
    "Science",
    "Cell",
    "N Engl J Med",
    "Lancet",
    "JAMA",
    "Nat Med",
    "Nat Neurosci",
    "Nat Cancer",
    "Nat Genet",
    "Nat Immunol",
    "Nat Biotechnol",
    "Nat Cell Biol",
    "Nat Metab",
    "Nat Aging",
    "Nat Microbiol",
    "Nat Commun",
    "Sci Adv",
    "Sci Transl Med",
    "Cancer Cell",
    "Cell Stem Cell",
    "Cell Metab",
    "Neuron",
    "Immunity",
    "Mol Cell",
    "Cell Rep",
    "PLoS Biol",
    "eLife",
    "EMBO J",
    "J Clin Invest",
    "Proc Natl Acad Sci U S A",
    "J Clin Oncol",
    "Circulation",
    "Eur Heart J",
    "Crit Care",
    "BMC Med",
    "Redox Biol",
    "Theranostics",
    "Mol Cancer",
    "Cell Death Dis",
]
LOCAL = threading.local()


def client():
    if not hasattr(LOCAL, "session"):
        s = LOCAL.session = requests.Session()
        s.headers["User-Agent"] = (
            "ScienceAudit/2.0 (bibliometric research; https://science.mbuffett.com)"
        )
        s.mount(
            "https://",
            HTTPAdapter(
                max_retries=Retry(
                    total=4,
                    backoff_factor=1,
                    status_forcelist=[429, 500, 502, 503, 504],
                )
            ),
        )
    return LOCAL.session


def cached(channel, url, **params):
    key = hashlib.sha256(
        requests.Request("GET", url, params=params).prepare().url.encode()
    ).hexdigest()
    file = CACHE / channel / (key + ".json.gz")
    if file.exists():
        with gzip.open(file) as src:
            return json.load(src)
    r = client().get(url, params=params, timeout=(10, 90))
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise ValueError(data["error"])
    file.parent.mkdir(exist_ok=True)
    tmp = file.with_suffix(".part")
    tmp.write_bytes(gzip.compress(r.content, compresslevel=2))
    tmp.replace(file)
    return data


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def icite(pmids, fields="pmid,title,citation_count,is_research_article"):
    def fetch(batch):
        url = "https://icite.od.nih.gov/api/pubs?pmids=" + ",".join(batch)
        return cached("icite", url, fl=fields)["data"]

    with ThreadPoolExecutor(3) as pool:
        for i, page in enumerate(pool.map(fetch, chunks(sorted(set(pmids)), 300))):
            if i % 100 == 0:
                print("iCite batch", i, "of", math.ceil(len(pmids) / 300))
            yield from page


def flagship_ids(db):
    return [
        p
        for (p,) in db.execute(
            """
        SELECT DISTINCT pmid FROM ids JOIN inventory USING(pmcid)
        WHERE journal IN (SELECT unnest(?)) AND pmid IS NOT NULL
        """,
            [VENUES],
        ).fetchall()
    ]


def trials():
    cond = (
        "cancer OR neoplasm OR leukemia OR lymphoma OR Alzheimer OR dementia OR Parkinson OR "
        "neurologic OR stroke OR cardiovascular OR cardiac OR heart OR coronary OR metabolic OR "
        "diabetes OR obesity OR autoimmune OR immunology OR immune OR stem cell OR sepsis OR "
        "critical illness OR intensive care"
    )
    params = {
        "query.cond": cond,
        "pageSize": 1000,
        "filter.advanced": "AREA[LeadSponsorClass]INDUSTRY AND (AREA[Phase]PHASE2 OR AREA[Phase]PHASE3 OR AREA[OverallStatus]TERMINATED)",
        "fields": "NCTId,Phase,WhyStopped,OverallStatus,ReferencesModule",
    }
    while True:
        page = cached("trials", "https://clinicaltrials.gov/api/v2/studies", **params)
        for study in page["studies"]:
            p = study["protocolSection"]
            status = p["statusModule"]
            phases = p.get("designModule", {}).get("phases", [])
            reason = status.get("whyStopped", "")
            stopped = status["overallStatus"] == "TERMINATED"
            efficacy = stopped and bool(
                re.search(
                    r"futil|efficacy|insufficient activity|lack of (benefit|effect)",
                    reason,
                    re.IGNORECASE,
                )
            )
            if not (efficacy or {"PHASE2", "PHASE3"}.intersection(phases)):
                continue
            nct = p["identificationModule"]["nctId"]
            for ref in p.get("referencesModule", {}).get("references", []):
                if ref.get("pmid"):
                    yield (
                        "pmid",
                        ref["pmid"],
                        "nct",
                        nct,
                        {
                            "phase": phases,
                            "status": status["overallStatus"],
                            "why_stopped": reason,
                            "efficacy_stop": efficacy,
                            "type": ref.get("type"),
                        },
                    )
        if not page.get("nextPageToken"):
            return
        params["pageToken"] = page["nextPageToken"]


def guidelines():
    orgs = [
        "AHA",
        "ACC",
        "ASCO",
        "ESMO",
        "WHO",
        "NCCN",
        "ATS",
        "ASH",
        "ESC",
        "ADA",
        "KDIGO",
        "NICE",
    ]
    terms = [f'"{o}"[ti]' for o in orgs] + [
        f'"{o}"[ti]'
        for o in (
            "American Heart Association",
            "American College of Cardiology",
            "American Society of Clinical Oncology",
            "American Diabetes Association",
            "European Society of Cardiology",
            "American Thoracic Society",
            "American Society of Hematology",
            "World Health Organization",
            "National Institute for Health and Care Excellence",
        )
    ]
    term = (
        "(Practice Guideline[pt] OR Guideline[pt]) AND 2018:2026[dp] AND ("
        + " OR ".join(terms)
        + ")"
    )
    data = cached(
        "guidelines",
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        db="pubmed",
        term=term,
        retmax=9999,
        retmode="json",
    )["esearchresult"]
    if len(data["idlist"]) != int(data["count"]) or not data["idlist"]:
        raise ValueError("Incomplete PubMed guideline search")
    print("PubMed guidelines", len(data["idlist"]))
    for guide in icite(data["idlist"], "pmid,references"):
        for cited in guide.get("references") or []:
            yield "pmid", str(cited), "guide", str(guide["pmid"]), {}


def wikipedia():
    pages = (
        "Alzheimer's disease|Cancer|Breast cancer|Lung cancer|Immunotherapy|Heart failure|"
        "Cardiovascular disease|Coronary artery disease|Diabetes|Type 2 diabetes|Sepsis|"
        "Vaccine|COVID-19 vaccine|Stem cell|Stem-cell therapy|CRISPR|CRISPR gene editing|"
        "Longevity|Life extension|Artificial intelligence in healthcare|Deep learning|"
        "Parkinson's disease|Stroke|Obesity|HIV/AIDS|Multiple sclerosis|Hypertension"
    )
    for page in pages.split("|"):
        data = cached(
            "wiki",
            "https://en.wikipedia.org/w/api.php",
            action="parse",
            page=page,
            redirects=1,
            prop="externallinks",
            format="json",
        )["parse"]
        for link in data["externallinks"]:
            link = unquote(link)
            for pattern, field in [
                (r"ncbi\.nlm\.nih\.gov/(?:pubmed/)?(\d+)", "pmid"),
                (r"ncbi\.nlm\.nih\.gov/(?:pmc/)?articles/(PMC\d+)", "pmcid"),
                (r"doi\.org/(10\.\d{4,9}/[^?#]+)", "doi"),
            ]:
                if match := re.search(pattern, link, re.IGNORECASE):
                    value = match[1].lower() if field == "doi" else match[1].upper()
                    yield field, value, "wiki", data["title"], {}


def xml_key(pmcid, version):
    return f"{pmcid}.{version}/{pmcid}.{version}.xml"


def regulatory_mentions(item):
    pmcid, version = item
    file = CACHE / "mentions" / f"{pmcid}.{version}.json"
    if file.exists():
        return json.loads(file.read_text())
    r = client().get(S3 + xml_key(pmcid, version), timeout=45)
    r.raise_for_status()
    article = ET.fromstring(r.content)
    mentions = set()
    for part in [article.find("front"), article.find("body")]:
        if part is None:
            continue
        text = "".join(part.itertext())
        for m in re.finditer(r"\b(?:K|DEN|P)\d{6}\b", text):
            context = text[max(0, m.start() - 180) : m.end() + 180]
            if re.search(
                r"FDA|food and drug|510\s*\(k\)|pre.?market|De Novo|\bPMA\b",
                context,
                re.IGNORECASE,
            ):
                mentions.add(m[0])
    tmp = file.with_suffix(".part")
    tmp.write_text(json.dumps(sorted(mentions)))
    tmp.replace(file)
    return sorted(mentions)


def fda(db):
    query = (
        'IN_PMC:Y AND (TITLE_ABS:"510(k)" OR TITLE_ABS:"FDA cleared" OR '
        'TITLE_ABS:"premarket approval" OR (TITLE_ABS:"De Novo" AND TITLE_ABS:FDA)) '
        "AND (TITLE_ABS:validation OR TITLE_ABS:diagnostic OR TITLE_ABS:accuracy "
        'OR TITLE_ABS:"deep learning" OR TITLE_ABS:performance)'
    )
    ids = set()
    cursor = "*"
    while cursor:
        page = cached(
            "epmc",
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            query=query,
            format="json",
            pageSize=1000,
            cursorMark=cursor,
        )
        hits = page["resultList"]["result"]
        ids.update(p["pmcid"] for p in hits if p.get("pmcid"))
        cursor = page.get("nextCursorMark") if hits and len(hits) == 1000 else None
    keys = db.execute(
        "select pmcid, ver from inventory where pmcid in (select unnest(?)) order by pmcid",
        [sorted(ids)],
    ).fetchall()
    (CACHE / "mentions").mkdir(exist_ok=True)
    refs = defaultdict(set)
    with ThreadPoolExecutor(6) as pool:
        for (pmcid, _), numbers in zip(keys, pool.map(regulatory_mentions, keys)):
            for number in numbers:
                refs[number].add(pmcid)
    print("Europe PMC validation papers", len(keys), "potential device IDs", len(refs))
    for route, field in [("510k", "k_number"), ("pma", "pma_number")]:
        numbers = sorted(x for x in refs if x.startswith("P") == (route == "pma"))
        for batch in chunks(numbers, 12):
            search = " OR ".join(f"{field}:{n}" for n in batch)
            try:
                data = cached(
                    "fda",
                    f"https://api.fda.gov/device/{route}.json",
                    search=search,
                    limit=1000,
                )
            except requests.HTTPError as exc:
                if exc.response.status_code == 404:
                    continue
                raise
            if data["meta"]["results"]["total"] > len(data["results"]):
                raise ValueError("Incomplete openFDA results")
            for d in data["results"]:
                if d.get("supplement_number") or d["decision_code"] not in (
                    "SESE",
                    "DENG",
                    "APPR",
                ):
                    continue
                number = d[field]
                for pmcid in sorted(refs[number]):
                    yield (
                        "pmcid",
                        pmcid,
                        "fda",
                        number,
                        {
                            "device": d.get("device_name") or d.get("trade_name"),
                            "decision": d["decision_code"],
                            "date": d["decision_date"],
                            "match": "FDA identifier in article text",
                        },
                    )


def resolve(db, edges):
    # Three bulk hash joins. Reject ambiguous identifiers instead of assigning
    # evidence to an arbitrary PMCID. All work here is local.
    out = defaultdict(lambda: defaultdict(dict))
    for field in ("pmid", "pmcid", "doi"):
        lookup = defaultdict(list)
        for kind, value, channel, source, details in edges:
            if kind == field:
                lookup[value].append((channel, source, details))
        if not lookup:
            continue
        pairs = db.execute(
            f"""
            SELECT {field} ident, min(pmcid) FROM ids
            WHERE {field} IN (SELECT unnest(?))
            GROUP BY 1 HAVING count(distinct pmcid)=1
            """,
            [list(lookup)],
        ).fetchall()
        for value, pmcid in pairs:
            for channel, source, details in lookup[value]:
                out[pmcid][channel][source] = details
    return out


def linked(db):
    edges = [*trials(), *guidelines(), *wikipedia(), *fda(db)]
    start = time.monotonic()
    graph = resolve(db, edges)
    print(
        "Mapped",
        len(edges),
        "edges to",
        len(graph),
        "PMCIDs in",
        round(time.monotonic() - start, 2),
        "seconds",
    )
    return graph


def metadata(db, graph):
    return db.execute(
        """
        SELECT pmcid,pmid,doi,journal,yr,mid,ver FROM ids JOIN inventory USING(pmcid)
        WHERE journal IN (SELECT unnest(?)) OR pmcid IN (SELECT unnest(?))
        ORDER BY pmcid
        """,
        [VENUES, sorted(graph)],
    ).fetchall()


def read_record(item):
    pmcid, version = item
    r = client().get(f"{S3}metadata/{pmcid}.{version}.json", timeout=30)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    meta = r.json()
    if meta["pmcid"] != pmcid or meta["version"] != version:
        raise ValueError("Unexpected S3 metadata")
    if meta["is_retracted"] or not (meta["is_manuscript"] or meta["is_pmc_openaccess"]):
        return None
    uri = (meta.get("xml_url") or "").split("?")[0]
    if uri != f"s3://{BUCKET}/{xml_key(pmcid, version)}":
        return None
    return {
        k: meta.get(k)
        for k in ("mid", "title", "is_manuscript", "license_code", "is_pmc_openaccess")
    }


def records(items):
    directory = CACHE / "records"
    directory.mkdir(exist_ok=True)
    out = {}
    for file in sorted(directory.glob("*.json.gz")):
        with gzip.open(file) as src:
            out.update(json.load(src))
    missing = [(p, v) for p, v in items if f"{p}.{v}" not in out]
    print("PMC metadata to verify", len(missing))
    with ThreadPoolExecutor(16) as pool:
        for i, batch in enumerate(chunks(missing, 1000)):
            result = {
                f"{p}.{v}": m for (p, v), m in zip(batch, pool.map(read_record, batch))
            }
            tmp = directory / f"{len(out)}.part"
            tmp.write_bytes(gzip.compress(json.dumps(result).encode(), compresslevel=2))
            tmp.replace(tmp.with_suffix(".json.gz"))
            out.update(result)
            if i % 5 == 0:
                print("Verified PMC metadata", len(out))
    return out


def download(url, file, checksum=None):
    if not file.exists():
        tmp = file.with_suffix(".part")
        with client().get(url, stream=True, timeout=90) as r, tmp.open("wb") as dst:
            r.raise_for_status()
            for chunk in r.iter_content(1024 * 1024):
                dst.write(chunk)
        tmp.replace(file)
    if checksum:
        with file.open("rb") as src:
            if hashlib.file_digest(src, "md5").hexdigest() != checksum:
                file.unlink()
                raise ValueError("Inventory MD5 mismatch, rerun to resume")


def manifest():
    file = CACHE / "manifest.json"
    if not file.exists():
        prefix = f"inventory-reports/{BUCKET}/metadata/"
        r = client().get(
            S3, params={"list-type": 2, "delimiter": "/", "prefix": prefix}, timeout=30
        )
        r.raise_for_status()
        paths = [
            x.text
            for x in ET.fromstring(r.content).findall("{*}CommonPrefixes/{*}Prefix")
            if re.search(r"/\d{4}-\d{2}-\d{2}T.*Z/$", x.text)
        ]
        download(S3 + max(paths) + "manifest.json", file)
    data = json.loads(file.read_text())
    if (
        data["sourceBucket"] != BUCKET
        or data["fileSchema"] != "Bucket, Key, LastModifiedDate, ETag"
    ):
        raise ValueError("Unexpected S3 inventory format")
    return data


def build_index(db):
    tables = {x[0] for x in db.execute("SHOW TABLES").fetchall()}
    if "ids" not in tables:
        file = CACHE / "PMC-ids.csv.gz"
        download("https://ftp.ncbi.nlm.nih.gov/pub/pmc/PMC-ids.csv.gz", file)
        db.execute(
            """CREATE TABLE ids AS
            SELECT PMCID, PMID, lower(DOI) doi, "Journal Title" journal,
                   try_cast(Year as int) yr, "Manuscript Id" mid, ISSN, eISSN
            FROM read_csv(?, all_varchar=true, header=true, quote='"', escape='"')
            WHERE "Release Date"='live'""",
            [str(file)],
        )
    if "inventory" not in tables:
        files = []
        for part in manifest()["files"]:
            file = CACHE / Path(part["key"]).name
            download(S3 + part["key"], file, part["MD5checksum"])
            files.append(str(file))
        db.execute(
            """CREATE TABLE inventory AS
            SELECT split_part(key,'.',1)[10:] pmcid, max(split_part(key,'.',2)::int) ver
            FROM read_csv(?, header=false, columns={'bucket':'varchar','key':'varchar',
                           'modified':'varchar','etag':'varchar'}, quote='"')
            GROUP BY 1""",
            [files],
        )
    print(
        "Inventory matches, manuscript IDs",
        db.execute("""
        SELECT count(distinct pmcid),count(distinct pmcid) FILTER (mid IS NOT NULL)
        FROM ids JOIN inventory USING (pmcid)""").fetchone(),
    )


def openalex(db):
    # Keep counts from distinct providers separate. OpenAlex can be enabled
    # when a daily request budget is available. Never send API keys in URLs.
    issns = db.execute(
        """SELECT DISTINCT coalesce(issn,eissn) AS serial FROM ids
        WHERE journal IN (SELECT unnest(?)) AND coalesce(issn,eissn) IS NOT NULL
        ORDER BY 1""",
        [VENUES],
    ).fetchall()
    journals = "|".join(x[0] for x in issns)
    params = {
        "filter": f"cited_by_count:>149,primary_location.source.issn:{journals},has_pmid:true",
        "per_page": 200,
        "select": "ids,cited_by_count",
        "cursor": "*",
    }
    if email := os.getenv("OPENALEX_MAILTO"):
        params["mailto"] = email
    counts = {}
    while params["cursor"]:
        page = cached("openalex", "https://api.openalex.org/works", **params)
        for paper in page["results"]:
            pmid = paper["ids"]["pmid"].rstrip("/").split("/")[-1]
            counts[pmid] = max(paper["cited_by_count"], counts.get(pmid, 0))
        params["cursor"] = page["meta"].get("next_cursor")
        if not page["results"]:
            break
    return counts


def rank(links, citations, flagship, premium):
    ncts = links.get("nct", {})
    devices = len(links.get("fda", {}))
    guides = len(links.get("guide", {}))
    wiki = len(links.get("wiki", {}))
    terminated = sum(t["status"] == "TERMINATED" for t in ncts.values())
    phase3 = sum("PHASE3" in t["phase"] for t in ncts.values())
    efficacy = sum(t["efficacy_stop"] for t in ncts.values())
    grade = "S" if devices or guides or ncts or (flagship and citations >= 500) else "A"
    # Diminishing returns keep a single long list of references from dominating.
    score = (
        40 * math.log2(1 + devices)
        + 35 * math.log2(1 + terminated)
        + 25 * math.log2(1 + phase3)
        + 15 * math.log2(1 + efficacy)
        + 10 * math.log2(1 + len(ncts))
        + 30 * math.log2(1 + guides)
        + 15 * math.log2(1 + wiki)
        + 20 * flagship
        + 20 * premium
        + 10 * math.log10(1 + citations)
    )
    return grade, round(score, 6)


def candidates(db, use_openalex):
    graph = linked(db)
    rows = metadata(db, graph)
    counts = openalex(db) if use_openalex else {}
    extra = [p for _, p, _, j, *_ in rows if p and j not in VENUES]
    if not use_openalex:
        counts = {
            str(p["pmid"]): p.get("citation_count") or 0
            for p in icite(flagship_ids(db))
        }
    for p in icite(extra, "pmid,citation_count"):
        counts[str(p["pmid"])] = p.get("citation_count") or 0
    selected = [
        (c, v)
        for c, p, _, j, _, _, v in rows
        if c in graph or (j in VENUES and counts.get(p, 0) >= 150)
    ]
    meta = records(selected)
    for pmcid, pmid, doi, journal, year, _, ver in rows:
        flagship = journal in VENUES
        citations = counts.get(pmid, 0)
        if pmcid not in graph and not (flagship and citations >= 150):
            continue
        article = meta[f"{pmcid}.{ver}"]
        if not article:
            continue
        manuscript = article["is_manuscript"]
        links = graph.get(pmcid, {})
        premium = (
            journal in ("Nature", "Science", "Cell") and manuscript and citations >= 300
        )
        grade, score = rank(links, citations, flagship, premium)
        key = xml_key(pmcid, ver)
        signals = {
            "flagship": flagship,
            "flagship_150": flagship and citations >= 150,
            "citation_source": (
                "OpenAlex" if use_openalex and flagship else "NIH iCite"
            )
            if pmid in counts
            else None,
            "manuscript_id": article["mid"],
            "license_code": article["license_code"],
            "pmc_openaccess": article["is_pmc_openaccess"],
            "trial_references": links.get("nct", {}),
            "device_mentions": links.get("fda", {}),
        }
        urls = {
            "xml": S3 + key,
            "metadata": f"{S3}metadata/{pmcid}.{ver}.json",
            "pmc": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
        }
        yield (
            pmcid,
            pmid,
            doi,
            article["title"] or "",
            journal or "",
            year,
            citations,
            "nih_author_manuscript" if manuscript else "pmc_oa",
            BUCKET,
            key,
            json.dumps(urls),
            *(
                json.dumps(sorted(links.get(ch, {})))
                for ch in ("fda", "nct", "guide", "wiki")
            ),
            grade,
            score,
            json.dumps(signals, sort_keys=True),
        )


COLUMNS = [
    "pmcid",
    "pmid",
    "doi",
    "title",
    "journal",
    "year",
    "citations",
    "corpus_source",
    "s3_bucket",
    "s3_key",
    "source_urls",
    "fda_clearances",
    "citing_ncts",
    "guideline_pmids",
    "wikipedia_articles",
    "predicted_grade",
    "priority_score",
    "impact_signals",
]


def load(rows):
    cols = ",".join(COLUMNS)
    fields = COLUMNS[1:]
    assignments = ",".join(f"{k}=excluded.{k}" for k in fields)
    existing = ",".join("c." + k for k in fields)
    incoming = ",".join("excluded." + k for k in fields)
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(99001)")
        cur.execute(
            f"CREATE TEMP TABLE incoming ON COMMIT DROP AS SELECT {cols} FROM grade_s_candidates WITH NO DATA"
        )
        with cur.copy(f"COPY incoming ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute("""UPDATE grade_s_candidates c SET scan_status='skipped_audited', updated_at=now()
                       WHERE scan_status='pending' AND EXISTS
                       (SELECT FROM papers p WHERE p.pmcid=c.pmcid)""")
        skipped = cur.rowcount
        cur.execute(f"""INSERT INTO grade_s_candidates AS c ({cols})
            SELECT DISTINCT {cols} FROM incoming i
            WHERE NOT EXISTS (SELECT FROM papers p WHERE p.pmcid=i.pmcid)
            ON CONFLICT (pmcid) DO UPDATE SET {assignments}, updated_at=now()
            WHERE c.scan_status='pending' AND ({existing}) IS DISTINCT FROM ({incoming})""")
        changed = cur.rowcount
    print("Committed rows changed", changed, "existing audited rows skipped", skipped)


def verify():
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(99001)")
        sample = conn.execute("""SELECT pmcid, corpus_source, s3_key FROM (
            SELECT *, row_number() OVER (PARTITION BY corpus_source ORDER BY random()) n
            FROM grade_s_candidates WHERE scan_status='pending') r WHERE n<=10""").fetchall()
    for source in ("nih_author_manuscript", "pmc_oa"):
        if sum(x["corpus_source"] == source for x in sample) != 10:
            raise ValueError("Insufficient sample for " + source)
    for row in sample:
        r = client().get(S3 + row["s3_key"], timeout=45)
        print(row["corpus_source"], r.status_code, row["s3_key"])
        if r.status_code != 200 or row["pmcid"][3:] not in {
            (x.text or "").removeprefix("PMC")
            for x in ET.fromstring(r.content).iter("article-id")
            if x.get("pub-id-type") in ("pmcid", "pmc", "pmcaid")
        }:
            raise ValueError("S3 XML verification failed")


def main():
    global CACHE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--verify", action="store_true", help="Check random live queue samples"
    )
    parser.add_argument(
        "--openalex",
        action="store_true",
        help="Use OpenAlex for flagship citations instead of NIH iCite",
    )
    args = parser.parse_args()
    CACHE = args.cache.resolve()
    CACHE.mkdir(parents=True, exist_ok=True)
    if args.verify and not args.apply:
        verify()
        return
    with duckdb.connect(str(CACHE / "pmc.duckdb")) as db:
        db.execute("SET threads=6")
        build_index(db)
        rows = list(candidates(db, args.openalex))
    print("Qualified before audit exclusion", len(rows))
    if args.apply:
        load(rows)
        for part in manifest()["files"]:
            (CACHE / Path(part["key"]).name).unlink(missing_ok=True)
        (CACHE / "PMC-ids.csv.gz").unlink(missing_ok=True)
        if args.verify:
            verify()


if __name__ == "__main__":
    main()
