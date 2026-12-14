"""Wave 11. Run discover, crossref, extract, metadata, scan in that order.
Only scan and extract are offline. No candidate automatically becomes a finding.
"""

import csv
import gzip
import json
import re
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import requests
from lxml import etree as ET

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/sweeps/accession_ethics_w11"
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
CROSS = "https://api.crossref.org/works"
GEO = "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi"
S3 = "https://pmc-oa-opendata.s3.amazonaws.com"
LAST = 0.0


def save(name, value):
    path = OUT / name
    path.parent.mkdir(exist_ok=True, parents=True)
    data = json.dumps(value, ensure_ascii=False, indent=1).encode()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(data) if path.suffix == ".gz" else data)
    tmp.replace(path)


def read(name):
    path = OUT / name
    return json.loads(
        gzip.decompress(path.read_bytes())
        if path.suffix == ".gz"
        else path.read_bytes()
    )


def get(url, **params):
    global LAST
    for attempt in range(5):
        if "ncbi.nlm.nih.gov" in url:
            time.sleep(max(0, LAST + 0.42 - time.monotonic()))
            LAST = time.monotonic()
        try:
            r = requests.get(
                url,
                params=params,
                timeout=55,
                headers={"User-Agent": "ResearchIntegrityAudit/1.0"},
            )
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if attempt == 4 or (
                e.response is not None and e.response.status_code in (400, 404)
            ):
                raise
            time.sleep(2**attempt)


def crossref():
    watch = OUT / "crossref/watch.csv.gz"
    watch.parent.mkdir(exist_ok=True, parents=True)
    if not watch.exists():
        watch.write_bytes(
            gzip.compress(
                get(
                    "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
                ).content
            )
        )
    # Retraction links point from notice to article. Index ALL notices once.
    cursor = "*"
    count = 0
    for i in range(200):
        name = f"crossref/page{i}.json.gz"
        if not (OUT / name).exists():
            page = get(
                CROSS,
                filter="update-type:retraction",
                rows=1000,
                select="DOI,update-to",
                cursor=cursor,
            ).json()["message"]
            save(name, page)
            time.sleep(1.1)
        page = read(name)
        count += len(page["items"])
        print(i, count, page["total-results"], flush=True)
        if not page["items"] or count >= page["total-results"]:
            break
        cursor = page["next-cursor"]


def inventory():
    paths = defaultdict(list)
    for p in (ROOT / "data").rglob("*xml*"):
        if OUT in p.parents or not p.name.endswith(
            (".xml", ".xml.gz", ".nxml", ".nxml.gz")
        ):
            continue
        key = re.search(r"PMC\d+", p.name)
        if key and ".pubmed." not in p.name and len(key[0]) <= 11:
            paths[key[0]].append(p)
    return {
        k: str(
            max(
                v,
                key=lambda p: (
                    int(m[1]) if (m := re.search(r"\.(\d+)\.xml", p.name)) else 1,
                    p.stat().st_size,
                    str(p),
                ),
            ).relative_to(ROOT)
        )
        for k, v in sorted(paths.items())
    }


def parse(raw):
    return ET.fromstring(raw, ET.XMLParser(resolve_entities=False, no_network=True))


def text(el):
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def discover():
    existing = inventory()
    save("inventory.json", existing)
    print("baseline", len(existing), flush=True)
    chosen = {}
    for kind, query, n in [
        (
            "guideline",
            "(TITLE:guideline OR TITLE:guidelines OR (TITLE:consensus AND TITLE:recommendations)) AND (TITLE:cancer OR TITLE:carcinoma OR TITLE:cardiac OR TITLE:cardiovascular OR TITLE:sepsis OR TITLE:stroke OR TITLE:depression OR TITLE:infection OR TITLE:infectious OR TITLE:heart OR TITLE:neurology OR TITLE:psychiatry OR TITLE:COVID-19 OR TITLE:intensive) AND CITED:[80 TO *]",
            40,
        ),
        (
            "oncology",
            '(TITLE:cancer OR TITLE:carcinoma) AND (TITLE:biomarker OR TITLE:prognostic OR TITLE:signature) AND ABSTRACT:"gene expression omnibus" AND BODY:GSE*',
            20,
        ),
    ]:
        q = f"OPEN_ACCESS:Y AND IN_PMC:Y AND SRC:MED AND PUB_YEAR:[2019 TO 2025] AND {query}"
        page = get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            query=q,
            format="json",
            pageSize=500,
        ).json()
        save(kind + ".json.gz", page)
        rows = [
            r
            for r in page["resultList"]["result"]
            if r.get("pmcid")
            and r["pmcid"] not in existing
            and r.get("doi")
            and not re.search(
                r"proposed guideline|are genetic testing guidelines|limit indoor airborne|protocol|review|assessment of|implementation|adherence|evaluation of|compliance|bibliometric|retract|correction|commentary|summary of|appraisal|survey|guideline[s]? (?:in|on) practice|impact of|comparison of|quality of|editorial",
                r["title"],
                re.IGNORECASE,
            )
        ]
        rows.sort(key=lambda r: -r["citedByCount"])
        print(kind, len(rows), flush=True)
        candidates = rows[:110]
        for offset in range(0, len(candidates), 40):
            block = candidates[offset : offset + 40]
            pmc = get(
                EUTILS + "esummary.fcgi",
                db="pmc",
                id=",".join(r["pmcid"][3:] for r in block),
                retmode="json",
            ).json()["result"]
            save(f"{kind}-pmc-{offset}.json", pmc)
            for r in block:
                pid = r["pmcid"]
                if not pmc.get(pid[3:], {}).get("title") or pid in chosen:
                    continue
                try:
                    if kind == "guideline":
                        time.sleep(1.05)
                        rec = get(CROSS + "/" + r["doi"]).json()["message"]
                        save(f"crossref/{pid}.json.gz", rec)
                        if rec["is-referenced-by-count"] < 50:
                            continue
                        r["crossref"] = rec["is-referenced-by-count"]
                    stem = pid + ".1"
                    raw = get(f"{S3}/{stem}/{stem}.xml").content
                    tree = parse(raw)
                    if (
                        tree.find("body") is None
                        or (kind == "oncology" and not re.search(rb"GSE\d{3,}", raw))
                        or (kind == "guideline" and len(tree.findall(".//ref")) < 10)
                    ):
                        continue
                    (OUT / f"xml/{pid}.xml.gz").write_bytes(gzip.compress(raw))
                    chosen[pid] = dict(r, kind=kind)
                    print(len(chosen), pid, r["title"], flush=True)
                    save("fresh.json", chosen)
                    if sum(v["kind"] == kind for v in chosen.values()) >= n:
                        break
                except (requests.RequestException, ET.XMLSyntaxError) as exc:
                    print(exc, flush=True)
            if sum(v["kind"] == kind for v in chosen.values()) >= n:
                break


def raw_xml(path):
    path = ROOT / path
    return (
        gzip.decompress(path.read_bytes())
        if path.suffix == ".gz"
        else path.read_bytes()
    )


ACC = re.compile(r"\b(?:GSE|PRJNA)[1-9]\d{1,8}\b", re.IGNORECASE)
GUIDE = re.compile(
    r"\bguidelines?\b|\bconsensus (?:statement|recommendations?|guidance|document)|\b(?:clinical practice|expert panel) recommendations?\b",
    re.IGNORECASE,
)
IGNORE = re.compile(
    r"\b(?:adherence|compliance|bibliometric|erratum|correction|survey|implementation of|evaluation of|appraisal|guideline development|protocol for|awareness|concordance|comparison of|quality of guidelines)\b",
    re.IGNORECASE,
)


def fetch_summary(db, keys):
    folder = "pubmed" if db == "pubmed" else "geo_cache"
    keys = set(keys)
    for p in (OUT / folder).glob(f"{db}-*.json.gz"):
        keys.difference_update(read(p))
    size = 160 if db == "pubmed" else 35
    keys = sorted(keys)
    print(db, len(keys), flush=True)
    for offset in range(0, len(keys), size):
        batch = keys[offset : offset + size]
        ids = [
            str(200000000 + int(k[3:])) if db == "gds" else k.removeprefix("PRJNA")
            for k in batch
        ]
        try:
            res = get(
                EUTILS + "esummary.fcgi", db=db, id=",".join(ids), retmode="json"
            ).json()["result"]
            rows = {}
            for key, uid in zip(batch, ids):
                rec = res.get(uid, {})
                if (
                    "error" in rec
                    or rec.get(
                        {
                            "gds": "accession",
                            "bioproject": "project_acc",
                            "pubmed": "uid",
                        }[db]
                    )
                    != key
                ):
                    print("missing", db, key, flush=True)
                    continue
                rows[key] = rec
            if rows:
                save(f"{folder}/{db}-{time.time_ns()}.json.gz", rows)
            print(db, offset, len(rows), flush=True)
        except (requests.RequestException, KeyError) as e:
            print("failed", db, offset, str(e)[:120], flush=True)


ETHICS = re.compile(
    r"\b(?:ethic(?:s|al)?|IRB|IACUC|institutional review board|animal care and use committee|human research committee)\b",
    re.IGNORECASE,
)
APPROVAL = re.compile(
    r"(?<![\w/-])(?:[A-Z]{1,12}[-/]?)?\d{2,10}(?:[-/][A-Z\d]{1,10}){1,5}(?![\w/-])|(?<![\w/-])[A-Z]{2,10}\d{5,12}(?![\w/-])"
)
GENERIC = re.compile(
    r"^(?:TCGA|UKB|GSE|GSM|PRJ|NCT|EUDRA|CHICTR|ISRCTN|H2020|NSFC|NIH|COVID|SARS|HIV|ICD|ISO|ARRIVE|HRECOVERY|PLOS|PMC|GCP|GB/T|[A-Z]\d{2}[A-Z]{2})"
)
UMBRELLA = re.compile(
    r"\b(?:biobank|TCGA|cancer genome atlas|umbrella|multicent(?:er|re)|multi-site|follow-up|secondary analysis|consortium|pooled cohort)\b",
    re.IGNORECASE,
)
TRIAL = re.compile(r"\b(?:NCT\d{8}|ISRCTN\d+|ChiCTR\w+)\b", re.IGNORECASE)
DISEASES = re.compile(
    r"\b(?:lung|breast|ovarian|gastric|colorectal|liver|pancreatic|prostate|cervical) cancer\b|\b(?:glioblastoma|melanoma|leukemia|schizophrenia|parkinson.s disease|alzheimer.s disease)\b",
    re.IGNORECASE,
)


def approvals(paragraph):
    normalized = re.sub("[‐‑‒–—−]", "-", paragraph.upper())
    for m in APPROVAL.finditer(normalized):
        aid = m[0]
        if (
            re.fullmatch(r"IRB0\d{7}|\d+/\d+/(?:EU|UE|EC|EEC)|(?:RS|AB)\d+", aid)
            or GENERIC.match(aid)
            or len(aid) < 7
            or len(re.sub(r"\D", "", aid)) < 5
            or not re.search("[A-Z]", aid)
        ):
            continue
        before = re.split(r";|(?<!No)(?<!no)\.\s+(?=[A-Z])", paragraph[: m.start()])[
            -1
        ][-245:]
        if not ETHICS.search(before) or re.search(
            r"grant|collection #|directive|reagent|funded|funding|support(?:ed)? by|project number|trial registration|license number|registered|biobank|TCGA|Helsinki \(?$",
            before,
            re.IGNORECASE,
        ):
            continue
        if re.search(
            r"approval|approved|protocol|permit|IRB|IACUC|\bno\b|reference|number",
            before,
            re.IGNORECASE,
        ):
            yield aid


def guideline_refs(tree):
    refs = []
    for ref in tree.findall(".//ref-list/ref"):
        title = text(ref.find(".//article-title"))
        pmids = set()
        dois = set()
        for el in ref.iter("pub-id", "ext-link", "object-id"):
            kind = el.get("pub-id-type", "")
            value = text(el)
            if kind == "pmid" and value.isdigit():
                pmids.add(value)
            if kind == "doi" and value.startswith("10."):
                dois.add(value.lower())
            href = el.get("{http://www.w3.org/1999/xlink}href", "")
            if m := re.search(
                r"(?:pubmed/|pubmed.ncbi.nlm.nih.gov/|[?&]list_uids=)(\d+)",
                href,
                re.IGNORECASE,
            ):
                pmids.add(m[1])
            if "doi.org/" in href:
                dois.add(href.split("doi.org/")[-1].lower())
        body = text(ref)
        pmids.update(re.findall(r"PMID\s*:?\s*(\d{5,9})", body, re.IGNORECASE))
        if not dois:
            dois.update(
                d.rstrip(".,;)")
                for d in re.findall(r"10\.\d{4,9}/[^\s\]]+", body.lower())
            )
        refs.append(
            {
                "rid": ref.get("id", ""),
                "pmids": sorted(pmids),
                "dois": sorted(dois),
                "title": title,
            }
        )
    return refs


def extract_one(entry):
    pid, path = entry
    tree = parse(raw_xml(path))
    front = tree.find("front/article-meta")
    if front is None:
        return pid, {"error": tree.tag, "path": path}
    ident = [
        text(el).removeprefix("PMC")
        for el in front.findall("article-id")
        if el.get("pub-id-type") in ("pmc", "pmcid", "pmcaid")
    ]
    if ident and pid[3:] not in ident:
        return pid, {"error": ident, "path": path}
    title = text(front.find("title-group/article-title"))
    affs = [text(x) for x in front.iter("aff")]
    authors = [text(x).casefold() for x in front.findall(".//contrib/name/surname")]
    year = text(front.find("pub-date[@pub-type='epub']/year")) or text(
        front.find("pub-date/year")
    )
    doi = text(front.find("article-id[@pub-id-type='doi']"))
    data = {"path": path, "title": title, "year": year, "doi": doi}
    if (
        GUIDE.search(title)
        or re.search(
            r"\b(?:expert|international|society) consensus\b", title, re.IGNORECASE
        )
        or tree.get("article-type") == "guideline"
    ) and not IGNORE.search(title):
        data["refs"] = guideline_refs(tree)
    # Separate superscript citation labels from study and accession numbers.
    for x in tree.iter("xref"):
        if x.get("ref-type") == "bibr":
            x.text = " " + (x.text or "")
            x.tail = " " + (x.tail or "")
    spans = {}
    claims = defaultdict(list)
    trials = set()
    for el in tree.iter("p", "fn", "data-availability", "ethics-statement", "td", "th"):
        if any(
            par.tag in ("ref-list", "sub-article", "ack", "funding-group")
            for par in el.iterancestors()
        ):
            continue
        para = text(el)
        trials.update(TRIAL.findall(para))
        if ETHICS.search(para):
            for aid in approvals(para):
                spans[aid] = para
        for acc in sorted(set(ACC.findall(para))):
            claims[acc.upper()].append(para)
    if claims or spans:
        data.update(
            affs=affs,
            authors=authors,
            claims=dict(claims),
            approvals=spans,
            trials=sorted(trials),
        )
    return pid, data


def extract():
    from multiprocessing import Pool

    paths = read("inventory.json")
    paths.update(
        {
            pid: str((OUT / f"xml/{pid}.xml.gz").relative_to(ROOT))
            for pid in read("fresh.json")
        }
    )
    started = time.monotonic()
    with Pool(5) as pool:
        papers = dict(pool.imap(extract_one, paths.items(), chunksize=30))
    for pid, r in read("fresh.json").items():
        if r["kind"] == "guideline" and "refs" not in papers[pid]:
            papers[pid]["refs"] = guideline_refs(parse(raw_xml(paths[pid])))
    for pid in read("exclude.json") if (OUT / "exclude.json").exists() else []:
        if pid in papers:
            papers[pid].pop("refs", None)
    save("papers.json.gz", papers)
    save(
        "extract.json",
        {
            "seconds": time.monotonic() - started,
            "errors": {k: v for k, v in papers.items() if "error" in v},
        },
    )
    print("parsed", len(papers), sum("error" in p for p in papers.values()))


def metadata():
    papers = read("papers.json.gz")
    keys = {k for p in papers.values() for k in p.get("claims", {})}
    pmids = {
        k for p in papers.values() for ref in p.get("refs", []) for k in ref["pmids"]
    }
    fetch_summary("pubmed", pmids)
    fetch_summary("bioproject", [k for k in keys if k.startswith("PRJNA")])
    fetch_summary("gds", [k for k in keys if k.startswith("GSE")])
    owners()


def site_tokens(affs):
    # Overlap is a veto, not a claim of identity. Ignore generic descriptors.
    generic = {
        "department",
        "division",
        "research",
        "school",
        "center",
        "centre",
        "clinical",
        "institute",
        "university",
        "hospital",
        "medicine",
        "medical",
        "sciences",
        "science",
        "faculty",
        "laboratory",
        "college",
        "cancer",
        "affiliated",
        "general",
        "first",
        "second",
        "national",
        "health",
        "teaching",
        "surgery",
        "biology",
        "oncology",
        "china",
        "united",
        "states",
        "america",
        "country",
    }
    return {
        w
        for aff in affs
        for w in re.findall(r"[^\W\d_]{4,}", aff.casefold())
        if w not in generic
    }


def ethics_edges(papers):
    groups = defaultdict(list)
    for pid, p in papers.items():
        for aid in p.get("approvals", {}):
            groups[aid].append(pid)
    for aid, group in groups.items():
        for left, right in combinations(group, 2):
            pair = papers[left], papers[right]
            quotes = [p["approvals"][aid] for p in pair]
            reasons = []
            if any(UMBRELLA.search(q + " " + p["title"]) for p, q in zip(pair, quotes)):
                continue
            if set(pair[0]["trials"]) & set(pair[1]["trials"]):
                continue
            if set(pair[0]["authors"]) & set(pair[1]["authors"]):
                continue
            sites = [site_tokens(p["affs"]) for p in pair]
            if all(sites) and sites[0].isdisjoint(sites[1]):
                reasons.append("disjoint affiliation terms")
            diseases = [set(DISEASES.findall(p["title"].lower())) for p in pair]
            if all(len(x) == 1 for x in diseases) and diseases[0] != diseases[1]:
                reasons.append("different diseases")
            animal = [
                bool(re.search(r"\b(?:animal|IACUC|mice|rats)\b", q, re.IGNORECASE))
                for q in quotes
            ]
            human = [
                bool(
                    re.search(
                        r"\b(?:IRB|patients|participants|human)\b", q, re.IGNORECASE
                    )
                )
                for q in quotes
            ]
            if sum(animal) == sum(human) == 1 and animal != human:
                reasons.append("human vs animal")
            species = [
                {k for k, v in ORG.items() if re.search(v, q, re.IGNORECASE)}
                for q in quotes
            ]
            if all(len(g) == 1 for g in species) and species[0] != species[1]:
                reasons.append("different species")
            if reasons:
                yield {
                    "papers": [left, right],
                    "approval": aid,
                    "reasons": reasons,
                    "quotes": quotes,
                }


NUM = r"(?<![\w.,])([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,5})"
SAMPLES = NUM + r"\s+((?:[a-zA-Z-]+\s+){0,4})samples?\b"
DIRECT = re.compile(
    r"^(?:\s*(?:dataset|cohort|series|data set|[,:(\)])){0,3}\s*(?:which\s+)?(?:(?:contains?|includes?|comprises?|contained|included|comprised|containing|including|comprising|consists? of|consisted of|consisting of|has|had|with|provides?)\s+)?(?:a total of )?"
    + SAMPLES,
    re.IGNORECASE,
)
SECOND = re.compile(r"^\s*(?:,?\s*and|,|\+)\s*" + SAMPLES, re.IGNORECASE)
OWN = re.compile(
    r"(?:our (?:newly )?(?:sequenced|generated|[\w-]*seq|sequencing)|newly (?:sequenced|generated)|generated (?:by us|in (?:this|the present) (?:work|study|paper))).{0,100}?(?:deposited|submitted|uploaded)",
    re.IGNORECASE,
)
ORG = {
    "human": r"\b(?:human|homo sapiens)\b",
    "mouse": r"\b(?:mouse|murine|mice|mus musculus)\b",
    "rat": r"\b(?:rat|rats|rattus norvegicus)\b",
}
TAXA = {"homo sapiens": "human", "mus musculus": "mouse", "rattus norvegicus": "rat"}


def assertions(acc, paragraphs):
    for para in dict.fromkeys(paragraphs):
        for clause in re.split(
            r"(?<=[.;!?])\s+|,\s+(?=GSE\d+\s+(?:with|contain|includ))", para
        ):
            if [m.upper() for m in ACC.findall(clause)] != [acc]:
                continue
            if re.search(
                r"\b(?:pooled|merged|combined|augmented|imputed|simulated|synthetic|replicates|xenografts?|orthologs?|super[- ]?series|subseries|respectively)\b",
                clause,
                re.IGNORECASE,
            ):
                continue
            left, right = ACC.split(clause)
            if OWN.search(left) and not re.search(
                r"previous|published|reanaly|publicly|download", clause, re.IGNORECASE
            ):
                yield {"kind": "ownership", "quote": clause}
            match = DIRECT.match(right)
            if not match:
                match = re.match(
                    r"^\s*\(\s*(?:n\s*=\s*)?" + SAMPLES, right, re.IGNORECASE
                )
            if match:
                n = int(match[1].replace(",", ""))
                second = SECOND.match(right[match.end() :])
                if (
                    second
                    and re.search(
                        r"tumou?r|cancer|carcinoma|malignant", match[2], re.IGNORECASE
                    )
                    and re.search(
                        "normal|control|healthy|adjacent", second[2], re.IGNORECASE
                    )
                ):
                    n += int(second[1].replace(",", ""))
                yield {"kind": "count", "value": n, "quote": clause}
            elif (
                (
                    m := re.search(
                        SAMPLES
                        + r"\s+(?:(?:were )?(?:obtained|downloaded|derived) )?from (?:the )?(?:dataset )?$",
                        left,
                        re.IGNORECASE,
                    )
                )
                or (
                    m := re.match(
                        r"^\s*(?:dataset|series|cohort)?\s*\(n\s*=\s*" + NUM + r"\s*\)",
                        right,
                        re.IGNORECASE,
                    )
                )
                and re.search(r"\bsamples?\b", left, re.IGNORECASE)
            ):
                yield {
                    "kind": "count",
                    "value": int(m[1].replace(",", "")),
                    "quote": clause,
                }
            species = [k for k, v in ORG.items() if re.search(v, clause, re.IGNORECASE)]
            if len(species) == 1 and (
                re.search(
                    r"\b(?:human|mouse|rat|murine) (?:patient |tumor |tissue |brain |blood )*(?:samples|specimens|tissues)\s*\($",
                    left,
                    re.IGNORECASE,
                )
                or re.search(
                    r"\b(?:human|mouse|rat|murine) (?:[a-z-]+ ){0,3}(?:samples|tissues|specimens) (?:were )?(?:obtained |downloaded |derived )?from (?:the )?(?:GEO )?(?:dataset |accession |series )?$",
                    left,
                    re.IGNORECASE,
                )
                or re.match(
                    r"^[\s,:(]*(?:dataset |series )?(?:contains?|contained|includes?|included|comprises?|comprised|consists? of|with)\s+[^.;]{0,60}\b(?:samples?|specimens?|tissues?)\b",
                    right,
                    re.IGNORECASE,
                )
                or re.search(
                    r"\b(?:samples?|specimens?|tissues?)\s+(?:(?:were )?(?:obtained|downloaded|derived) )?from (?:the )?(?:dataset )?$",
                    left,
                    re.IGNORECASE,
                )
            ):
                yield {"kind": "species", "value": species[0], "quote": clause}


def conflicts(claim, rec, paper, owner=None):
    if claim["kind"] == "count":
        total = rec.get("n_samples")
        return bool(total and 0 < int(total) < claim["value"])
    if claim["kind"] == "species":
        label = (rec.get("taxon") or rec.get("organism_name", "")).lower().strip()
        official = TAXA.get(label)
        return bool(official and (official == "human") != (claim["value"] == "human"))
    if claim["kind"] != "ownership" or not owner or not paper["year"].isdigit():
        return False
    cutoff = int(paper["year"]) - 3
    if not all(
        d and d[:4].isdigit() and int(d[:4]) <= cutoff
        for d in (rec.get("pdat"), owner.get("submitted"))
    ):
        return False
    authors = set(paper["authors"])
    other = set(owner["authors"])
    sites = site_tokens(paper["affs"])
    submitter = site_tokens([owner["institution"]])
    return bool(
        authors
        and other
        and authors.isdisjoint(other)
        and sites
        and submitter
        and sites.isdisjoint(submitter)
    )


def summaries(db):
    folder = "pubmed" if db == "pubmed" else "geo_cache"
    for f in sorted((OUT / folder).glob(f"{db}-*.json.gz")):
        yield from read(f).items()


def owners():
    papers = read("papers.json.gz")
    records = dict(summaries("gds"))
    for p in papers.values():
        for acc, pars in p.get("claims", {}).items():
            if acc not in records or not p["year"].isdigit():
                continue
            if int((records[acc].get("pdat") or "9999")[:4]) > int(p["year"]) - 3:
                continue
            if not any(c["kind"] == "ownership" for c in assertions(acc, pars)):
                continue
            name = f"geo_cache/{acc}.soft"
            if (OUT / name).exists():
                continue
            print(acc, flush=True)
            raw = get(GEO, acc=acc, targ="self", form="text", view="full").content
            if raw.startswith(("^SERIES = " + acc).encode()):
                (OUT / name).write_bytes(raw)


def owner_info(acc):
    path = OUT / f"geo_cache/{acc}.soft"
    if not path.exists():
        return None
    soft = path.read_text(errors="replace")

    def field(name):
        return re.findall("^!Series_" + name + " = (.+)$", soft, re.MULTILINE)

    dates = field("submission_date")
    return {
        "authors": [s.split(",")[-1].strip().casefold() for s in field("contributor")],
        "institution": " ".join(field("contact_institute")),
        "submitted": dates[0][-4:] if dates else "",
    }


def retraction_index():
    # Supplement publisher updates with the Crossref Retraction Watch export.
    index = {}
    watch = OUT / "crossref/watch.csv.gz"
    if watch.exists():
        with gzip.open(watch, "rt") as f:
            for row in csv.DictReader(f):
                if row["RetractionNature"] != "Retraction":
                    continue
                entry = {
                    "source": "Crossref Retraction Watch",
                    "notice": row["RetractionDOI"],
                    "pmid": row["RetractionPubMedID"],
                    "date": row["RetractionDate"].split()[0],
                }
                for key in [
                    row["OriginalPaperDOI"].lower(),
                    row["OriginalPaperPubMedID"],
                ]:
                    if key.startswith("10.") or (key.isdigit() and int(key) > 0):
                        index[key] = entry
    for f in sorted((OUT / "crossref").glob("page*.json.gz")):
        for item in read(f)["items"]:
            for update in item.get("update-to", []):
                if update["type"] == "retraction":
                    key = update["DOI"].lower()
                    index[key] = dict(
                        index.get(key, {}),
                        notice=item.get("DOI"),
                        date=update["updated"]["date-time"][:10],
                        source=update.get("source", "Crossref"),
                    )
    return index


def contexts(tree, rid):
    if not rid:
        return
    seen = set()
    refs = {el.get("id"): i for i, el in enumerate(tree.findall(".//ref-list/ref"))}
    for el in tree.findall(".//xref[@ref-type='bibr']"):
        rids = el.get("rid", "").split()
        hit = rid in rids
        other = el.getnext()
        if (
            not hit
            and len(rids) == 1
            and other is not None
            and other.tag == "xref"
            and re.fullmatch(r"\s*[-–—]\s*", el.tail or "")
        ):
            first, last = refs.get(rids[0]), refs.get(other.get("rid"))
            hit = (
                first is not None
                and last is not None
                and first < refs.get(rid, -1) < last
            )
        if not hit:
            continue
        parent = next(el.iterancestors("tr"), None)
        if parent is None:
            parent = next(
                (
                    a
                    for a in el.iterancestors()
                    if a.tag in ("p", "list-item", "caption")
                ),
                None,
            )
        if parent is None:
            continue
        quote = text(parent)
        if parent.tag == "p" and text(el):
            # Do not attach a recommendation about a different intervention
            # several sentences later to a background citation.
            sentences = re.split(r"(?<!Fig\.)(?<=[.!?])\s+", quote)
            linked = [
                v
                for v in sentences
                if re.search(r"(?<!\d)" + re.escape(text(el)) + r"(?!\d)", v)
            ]
            if len(linked) == 1 and not re.search(
                r"retract|withdrawn|superseded", quote, re.IGNORECASE
            ):
                quote = linked[0]
        section = parent.getparent()
        if (
            section.tag == "sec"
            and text(section.find("title")).lower() == "evidence summary"
        ):
            prev = section.getprevious()
            if (
                prev is not None
                and text(prev.find("title")).lower() == "recommendation"
            ):
                quote = text(prev.find("p")) + " " + quote
        if quote in seen:
            continue
        seen.add(quote)
        yield quote


def support(context):
    if re.search(
        r"\b(?:retract\w*|withdrawn|withdrawal|superseded|republished|excluded|expression of concern|insufficient evidence)\b",
        context,
        re.IGNORECASE,
    ):
        return False
    return bool(
        re.search(
            r"\b(?:recommend(?:s|ed)?|should|we (?:do not )?suggest|is considered preferable|is indicated|strong recommendation|is advised|endorses?)\b",
            context,
            re.IGNORECASE,
        )
    )


def chronology(year, notice):
    if not year.isdigit():
        return "unknown"
    match = re.search(r"\b(?:19|20)\d\d\b", notice.get("date", ""))
    if not match:
        return "unknown"
    return (
        "predated"
        if match[0] < year
        else "postdated"
        if match[0] > year
        else "same year, check dates"
    )


def cited_retractions(pid, p, pubmed, index):
    tree = None
    for ref in p.get("refs", []):
        types = {
            label
            for k in ref["pmids"]
            for label in pubmed.get(k, {}).get("pubtype", [])
        }
        if types & {"Retraction of Publication", "Retraction Notice"}:
            continue
        notice = next((index[k] for k in ref["dois"] + ref["pmids"] if k in index), {})
        if "Retracted Publication" not in types and not notice:
            continue
        if tree is None:
            tree = parse(raw_xml(p["path"]))
        quotes = list(contexts(tree, ref["rid"]))
        active = any(map(support, quotes)) and not re.search(
            r"\b(?:retract\w*|withdrawn|superseded)\b", ref["title"], re.IGNORECASE
        )
        yield {
            "paper": pid,
            "ref": ref,
            "notice": notice,
            "types": sorted(types),
            "chronology": chronology(p["year"], notice),
            "quotes": quotes,
            "possible_support": active,
        }


def scan():
    papers = read("papers.json.gz")
    if read("extract.json")["errors"]:
        raise ValueError("Resolve XML errors first")
    stats = {}
    start = time.monotonic()
    graph = defaultdict(list)
    for pid, p in papers.items():
        for aid in p.get("approvals", {}):
            graph[aid].append(pid)
    a1 = list(ethics_edges(papers))
    stats["A1"] = {
        "papers": len(papers),
        "eligible": sum(bool(p.get("approvals")) for p in papers.values()),
        "items": sum(map(len, graph.values())),
        "groups": sum(len(v) > 1 for v in graph.values()),
        "raw": len(a1),
        "seconds": time.monotonic() - start,
    }
    save("approval_graph.json", graph)
    start = time.monotonic()
    records = dict(summaries("gds"))
    records.update(summaries("bioproject"))
    keys = set()
    a2 = []
    counts = Counter()
    eligible = 0
    all_claims = []
    for pid, p in papers.items():
        if not p.get("claims"):
            continue
        eligible += 1
        for acc, pars in p["claims"].items():
            keys.add(acc)
            for claim in assertions(acc, pars):
                all_claims.append(dict(paper=pid, accession=acc, **claim))
                if acc not in records:
                    continue
                counts[claim["kind"]] += 1
                rec = records[acc]
                if conflicts(claim, rec, p, owner_info(acc)):
                    meta = {
                        k: rec.get(k)
                        for k in [
                            "title",
                            "n_samples",
                            "taxon",
                            "organism_name",
                            "pdat",
                            "uid",
                            "pubmedids",
                        ]
                    }
                    a2.append(
                        {
                            "paper": pid,
                            "accession": acc,
                            "claim": claim,
                            "official": meta,
                        }
                    )
    save("claims.json", all_claims)
    save("missing-accessions.json", sorted(keys - records.keys()))
    stats["A2"] = {
        "papers": len(papers),
        "eligible": eligible,
        "items": sum(counts.values()),
        "claims": counts,
        "accessions": len(keys),
        "matched": len(keys & records.keys()),
        "gse": sum(k.startswith("GSE") for k in keys & records.keys()),
        "raw": len(a2),
        "seconds": time.monotonic() - start,
    }
    start = time.monotonic()
    pubmed = dict(summaries("pubmed"))
    index = retraction_index()
    refs = [r for p in papers.values() for r in p.get("refs", [])]
    pmids = {k for r in refs for k in r["pmids"]}
    dois = {k for r in refs for k in r["dois"]}
    matches = [
        e for pid, p in papers.items() for e in cited_retractions(pid, p, pubmed, index)
    ]
    a3 = [m for m in matches if m["possible_support"]]
    stats["A3"] = {
        "papers": sum("refs" in p for p in papers.values()),
        "items": len(refs),
        "with_ids": sum(bool(r["pmids"] or r["dois"]) for r in refs),
        "pmids": len(pmids),
        "resolved": len(pmids & pubmed.keys()),
        "dois": len(dois),
        "retracted_links": len(matches),
        "raw": len(a3),
        "seconds": time.monotonic() - start,
    }
    save("retracted_links.json", matches)
    save("missing-pmids.json", sorted(pmids - pubmed.keys()))
    save("candidates.json", {"A1": a1, "A2": a2, "A3": a3})
    save("stats.json", stats)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    import argparse

    actions = {f.__name__: f for f in (discover, crossref, extract, metadata, scan)}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=actions)
    actions[parser.parse_args().stage]()
