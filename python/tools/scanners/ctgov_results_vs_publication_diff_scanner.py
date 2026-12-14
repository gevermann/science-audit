"""Offline, conservative screening. No detector writes to the audit database."""

import argparse
import calendar
import gzip
import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path

import requests
from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/sweeps/ctgov_results_diff_w19"
CACHE = OUT / "ctgov_cache"
API = "https://clinicaltrials.gov/api/v2/"
NCT = re.compile(r"(?<![A-Za-z])NCT[\s:#–-]*(\d{8})(?!\d)", re.IGNORECASE)
AREAS = [
    "cancer",
    "cardiovascular disease",
    "depression OR pain",
    "Alzheimer OR Parkinson OR stroke",
    "sepsis OR critical illness",
]
LOCK = threading.Lock()
LAST = {}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    raw = path.read_bytes()
    return gzip.decompress(raw) if path.suffix == ".gz" else raw


def load(path):
    return json.loads(read(path))


def write(path, raw):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(
        gzip.compress(raw, compresslevel=3, mtime=0) if path.suffix == ".gz" else raw
    )
    tmp.replace(path)


def save(path, obj):
    write(path, json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=2).encode())


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def get(url, params=None):
    host = url.split("/")[2]
    for i in range(4):
        with LOCK:
            delay = (
                LAST.get(host, 0)
                + (0.45 if "ncbi" in host or "clinicaltrials" in host else 0.12)
                - time.monotonic()
            )
            if delay > 0:
                time.sleep(delay)
            LAST[host] = time.monotonic()
        try:
            r = requests.get(url, params=params, timeout=40)
            if r.status_code not in [429, 500, 502, 503, 504] or i == 3:
                r.raise_for_status()
                return r.content
            hint = r.headers.get("Retry-After", "")
        except (requests.ConnectionError, requests.Timeout):
            if i == 3:
                raise
            hint = ""
        time.sleep(max(2 ** (i + 1), int(hint) if hint.isdigit() else 0))


def search(area):
    path = OUT / "search" / f"{area}.json.gz"
    if not path.exists():
        params = {
            "filter.advanced": "AREA[HasResults]true AND AREA[StudyType]INTERVENTIONAL AND AREA[DesignAllocation]RANDOMIZED AND AREA[OverallStatus]COMPLETED",
            "query.cond": area,
            "pageSize": 1000,
            "fields": "NCTId,ReferencesModule",
            "sort": "ResultsFirstPostDate:desc",
        }
        write(path, get(API + "studies", params))
    rows = []
    for study in load(path)["studies"]:
        p = study["protocolSection"]
        for ref in p.get("referencesModule", {}).get("references", []):
            if ref.get("type") in ("RESULT", "DERIVED") and ref.get("pmid"):
                rows.append(
                    (
                        p["identificationModule"]["nctId"],
                        ref["pmid"],
                        ref.get("citation", ""),
                    )
                )
    print(area, len(rows), flush=True)
    return rows


def convert(chunk):
    ids = ",".join(chunk)
    path = OUT / "search" / f"{sha(ids.encode())}.json.gz"
    if not path.exists():
        write(
            path,
            get(
                "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/",
                {"ids": ids, "format": "json", "tool": "clinical-results-audit"},
            ),
        )
    return {
        str(r["pmid"]): r["pmcid"]
        for r in load(path)["records"]
        if r.get("pmcid") and r.get("pmid")
    }


def discover():
    with ThreadPoolExecutor(3) as pool:
        refs = dict(zip(AREAS, pool.map(search, AREAS)))
        ids = sorted({x[1] for rows in refs.values() for x in rows})
        mapping = {}
        for batch in pool.map(
            convert, [ids[i : i + 150] for i in range(0, len(ids), 150)]
        ):
            mapping.update(batch)
    candidates = {
        a: [(mapping[i], n, i, c) for n, i, c in rows if i in mapping]
        for a, rows in refs.items()
    }
    save(OUT / "discovery.json", candidates)
    print({a: len(x) for a, x in candidates.items()})


def ids(s):
    return {"NCT" + n for n in NCT.findall(s)}


def text(node):
    return " ".join(" ".join(node.itertext()).split())


def extract(raw):
    root = etree.fromstring(
        raw, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    )
    if root.tag != "article":
        return None

    def join(query):
        return "\n".join(text(t) for t in root.xpath(query))

    def aid(key):
        return join(f'front/article-meta/article-id[@pub-id-type="{key}"]').split("\n")[
            0
        ]

    pmc = aid("pmcid") or aid("pmc")
    sections = defaultdict(list)
    for para in root.xpath(
        "body//p[not(ancestor::table-wrap)]|back//ack//p|back//funding-group"
    ):
        heads = " ".join(text(x) for x in para.xpath("ancestor::sec/title"))
        tag = "other"
        if re.search(
            "discussion|introduction|background|limitation|conclusion",
            heads,
            re.IGNORECASE,
        ):
            tag = "excluded"
        elif re.search(
            "method|design|patient|participant|registration|ethic|funding|procedures|material",
            heads,
            re.IGNORECASE,
        ):
            tag = "methods"
        elif re.search(
            "result|finding|safety|efficacy|outcome|adverse", heads, re.IGNORECASE
        ):
            tag = "results"
        sections[tag].append(text(para))
    return dict(
        pmc="PMC" + pmc.removeprefix("PMC") if pmc else "",
        doi=aid("doi"),
        pmid=aid("pmid"),
        title=join("front/article-meta/title-group/article-title"),
        kind=root.get("article-type"),
        abstract=join("front/article-meta/abstract"),
        metadata=join(
            "front/article-meta/funding-group|front/article-meta/custom-meta-group|front/article-meta/related-article|front/article-meta/clinical-trial-number"
        ),
        tables=join("body//table-wrap|floats-group//table-wrap"),
        **{k: "\n".join(v) for k, v in sections.items()},
    )


def inventory():
    known = set()
    files = []
    papers = {}
    failures = {}
    for p in sorted((ROOT / "data").rglob("*")):
        if OUT in p.parents:
            continue
        known.update(re.findall(r"PMC\d+", str(p)))
        if p.name.endswith((".xml", ".xml.gz", ".nxml", ".nxml.gz")):
            files.append(p)
    db = sqlite3.connect(f"file:{ROOT}/audit.db?mode=ro", uri=True)
    for table, col in [
        ("papers", "pmcid"),
        ("mission_queue", "pmcid"),
        ("scanner_hits", "paper_id"),
    ]:
        known.update(x[0] for x in db.execute(f"select {col} from {table}") if x[0])
    db.close()
    counts = Counter()
    for p in files:
        rel = str(p.relative_to(ROOT))
        try:
            raw = read(p)
            if not re.search(rb"<article\b", raw[:8000]):
                counts["nonarticle"] += 1
                continue
            pm = re.search(
                rb'<article-id[^>]+pub-id-type="pmc(?:id)?"[^>]*>\s*(?:PMC)?(\d+)', raw
            )
            pmc = "PMC" + pm[1].decode() if pm else ""
            if pmc:
                known.add(pmc)
            key = pmc or sha(raw)
            mentions = ids(raw.decode(errors="ignore"))
            if key in papers and len(mentions) <= len(papers[key]["mentions"]):
                continue
            if mentions:
                a = extract(raw)
                if not a:
                    counts["nonarticle"] += 1
                    continue
                write(OUT / "xml" / (key + ".xml.gz"), raw)
            papers[key] = {
                "path": rel,
                "sha256": sha(raw),
                "mentions": sorted(mentions),
            }
        except (OSError, ValueError, etree.XMLSyntaxError) as e:
            failures[rel] = str(e)
    save(
        OUT / "inventory.json",
        {
            "known": sorted(known),
            "files": len(files),
            "papers": papers,
            "errors": failures,
            "counts": counts,
        },
    )
    print(
        len(files),
        len(papers),
        sum(bool(x["mentions"]) for x in papers.values()),
        len(failures),
        flush=True,
    )


def registry(numbers):
    missing = []
    for n in sorted(set(numbers)):
        dest = CACHE / (n + ".json.gz")
        if dest.exists():
            continue
        for folder in ["ctgov_outcome_switch_w5", "ctgov_outcome_switch"]:
            old = OUT.parent / folder / "cache/current" / dest.name
            if (
                old.exists()
                and load(old)["protocolSection"]["identificationModule"]["nctId"] == n
            ):
                write(dest, read(old))
                break
        else:
            missing.append(n)
    print("requesting", len(missing), flush=True)

    def batch(chunk):
        try:
            studies = json.loads(
                get(
                    API + "studies",
                    {"filter.ids": ",".join(chunk), "pageSize": len(chunk)},
                )
            )["studies"]
            for s in studies:
                n = s["protocolSection"]["identificationModule"]["nctId"]
                if n in chunk:
                    save(CACHE / (n + ".json.gz"), s)
        except requests.RequestException as e:
            print("batch", e, flush=True)

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(batch, [missing[i : i + 25] for i in range(0, len(missing), 25)]))
    return [n for n in missing if not (CACHE / (n + ".json.gz")).exists()]


EXCLUDE = r"\b(?:protocol|meta.analysis|systematic review|preprint|post.hoc|secondary analysis|subgroup|sub.study|ancillary|exploratory analysis|interim|pooled analysis|baseline characteristics|long.term follow.up|follow.up (?:of|study)|open.label extension|subanalysis|subcohort|rationale and design|economic evaluation|cost.effectiveness|one cent(?:er|re)|single.site analysis|subsample)\b"
REG = r"clinicaltrials\.gov|regist(?:ration|ered|ry)|trial (?:number|id)|identifier"


def eligible(a):
    abstract = a["abstract"]
    body = a.get("results", "")
    if a["kind"] not in ("research-article", "article") or re.search(
        EXCLUDE, a["title"], re.IGNORECASE
    ):
        return set()
    if re.search(
        r"\b(?:interim analysis|post.hoc analysis|secondary analysis|subgroup analysis of|subset of|sub.study|pooled analysis|systematic review|meta.analysis|study protocol|trial protocol|exploratory analysis|extended follow.up|follow.up analysis|subsample of|site.specific analysis)\b",
        abstract,
        re.IGNORECASE,
    ):
        return set()
    if re.search(
        r"nested (?:prospective |observational )|quality.of.life results|cohort of a|secondary (?:report|analys[ie]s)|post.hoc|subgroup (?:of|from)|substudy|site subset|(?:single|one)[ -](?:site|cent(?:er|re)) (?:subset|of)|previously reported primary|primary (?:outcome|endpoint).{0,160}(?:previously reported|reported previously)|primary analysis will|we will (?:recruit|randomi[sz]e)|results (?:will|are expected)",
        a["title"] + "\n" + abstract + "\n" + a.get("methods", "")[:1400],
        re.IGNORECASE,
    ):
        return set()
    if not re.search(
        "randomi[sz]",
        abstract + " " + a["title"] + " " + a.get("methods", ""),
        re.IGNORECASE,
    ):
        return set()
    if not re.search(
        r"\b(?:primary (?:efficacy |clinical |safety |study )?(?:end.?point|outcome|measure|objective|analysis|variable)|main outcome|primary result)",
        abstract + " " + a.get("methods", "") + " " + body,
        re.IGNORECASE,
    ) and not (
        re.search(
            r"(?:were (?:randomi[sz]ed|assigned|allocated)|randomly (?:assigned|allocated)|randomi[sz]ed controlled trial)",
            abstract,
            re.IGNORECASE,
        )
        and re.search(r"results|findings", abstract, re.IGNORECASE)
        and body
    ):
        return set()
    if not re.search(
        r"(?:\d\s*%|\bp\s*[<>=]\s*0?\.|\bCI\b|confidence interval|mean difference)",
        abstract + " " + body,
        re.IGNORECASE,
    ):
        return set()
    matches = set()
    for section in ("abstract", "methods", "metadata", "other"):
        for para in a.get(section, "").splitlines():
            if (
                section == "abstract"
                or section == "metadata"
                or re.search(REG, para, re.IGNORECASE)
            ):
                if re.search(
                    r"(?:prior|previous|earlier|another|background|original) (?:study|trial)|(?:study|trial).{0,90}NCT\d{8}.{0,12}(?:showed|demonstrated)|background.{0,150}NCT\d{8}.{0,200}(?:methods|objective)",
                    para,
                    re.IGNORECASE,
                ):
                    continue
                if re.search(
                    r"(?:assumptions|data|evidence|based on results) from|similar patients|reference trial|historical control",
                    para,
                    re.IGNORECASE,
                ):
                    continue
                if section == "abstract":
                    para = re.sub(
                        r"^.{0,40}(?:Background|Introduction)\b.*?(?=\b(?:Methods|Design|Results)\b)",
                        "",
                        para,
                        flags=re.IGNORECASE,
                    )
                if section == "other" and not re.search(
                    r"regist(?:ered|ration)", para, re.IGNORECASE
                ):
                    continue
                matches.update(ids(para))
    return matches if len(matches) == 1 else set()


def download(row):
    import pymupdf

    area, pmc, n, pmid, _ = row
    dest = OUT / "fresh"
    base = f"https://pmc-oa-opendata.s3.amazonaws.com/{pmc}.1/{pmc}.1"
    try:
        xml = dest / (pmc + ".xml.gz")
        raw = read(xml) if xml.exists() else get(base + ".xml")
        a = extract(raw)
        if (
            not a
            or a["pmc"] != pmc
            or a["pmid"] != pmid
            or n not in eligible(a)
            or n not in ids(a["abstract"])
        ):
            return "screen"
        pdf = dest / (pmc + ".pdf")
        data = read(pdf) if pdf.exists() else get(base + ".pdf")
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if n not in ids(" ".join(p.get_text() for p in doc)):
                return "pdf_nct"
        write(xml, raw)
        write(pdf, data)
        return {
            "area": area,
            "pmc": pmc,
            "nct": n,
            "pmid": pmid,
            "title": a["title"],
            "xml_sha256": sha(raw),
            "pdf_sha256": sha(data),
            "url": base,
        }
    except (
        requests.RequestException,
        OSError,
        ValueError,
        etree.XMLSyntaxError,
        RuntimeError,
    ) as exc:
        return str(exc)[:75]


def fresh():
    inv = load(OUT / "inventory.json")
    known = set(inv["known"])
    known.update(n for rec in inv["papers"].values() for n in rec["mentions"])
    groups = load(OUT / "discovery.json")
    selected = load(OUT / "fresh.json") if (OUT / "fresh.json").exists() else []
    known.update(x[k] for x in selected for k in ("pmc", "nct"))
    attempts = Counter()
    for area, rows in groups.items():
        rows = [
            (area, *r)
            for r in rows
            if not re.search(EXCLUDE + "|correction|erratum", r[-1], re.IGNORECASE)
        ]
        rows.sort(key=lambda r: not re.search("randomi[sz]ed", r[-1], re.IGNORECASE))
        groups[area] = rows
    with ThreadPoolExecutor(6) as pool:
        while len(selected) < 80:
            batch = []
            counts = Counter(x["area"] for x in selected)
            for area in sorted(groups, key=lambda a: counts[a]):
                rows = groups[area]
                while rows and (rows[0][1] in known or rows[0][2] in known):
                    rows.pop(0)
                if not rows:
                    continue
                row = rows.pop(0)
                known.add(row[1])
                batch.append(row)
                if len(selected) + len(batch) >= 80:
                    break
            if not batch:
                break
            for x in pool.map(download, batch):
                if isinstance(x, str):
                    attempts[x.split(" for url")[0]] += 1
                elif x["nct"] not in known:
                    selected.append(x)
                    known.add(x["nct"])
            save(OUT / "fresh.json", selected)
            print(
                len(selected),
                sum(attempts.values()),
                attempts.most_common(4),
                flush=True,
            )
    save(OUT / "fresh_missing.json", registry(x["nct"] for x in selected))


def sentences(s):
    return re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n+", s)


def latest_actual(field):
    if field.get("type") != "ACTUAL":
        return None
    value = field.get("date", "")
    if len(value) == 7:
        value += f"-{calendar.monthrange(*map(int, value.split('-')))[1]}"
    return date.fromisoformat(value) if len(value) == 10 else None


def chronology(a, status, n):
    submitted = status.get("studyFirstSubmitDate")
    if not submitted:
        return []
    start = latest_actual(status.get("startDateStruct", {}))
    end = latest_actual(status.get("primaryCompletionDateStruct", {}))
    d = date.fromisoformat(submitted)
    if not ((start and (d - start).days > 180) or (end and d > end)):
        return []
    full = "\n".join(
        a.get(k, "")
        for k in ("abstract", "methods", "metadata", "other", "results", "excluded")
    )
    if re.search(
        r"retrospectively registered|retrospective registration|registered retrospectively|late registration|registered after|delayed registration|ACTRN|ANZCTR|ISRCTN|ChiCTR|EudraCT|CTRI/",
        full,
        re.IGNORECASE,
    ):
        return []
    claim = r"\b(?:prospectively (?:pre-?)?registered|registered prospectively|registered (?:prior to|before) (?:the )?(?:first )?(?:patient |participant |subject )?(?:enrol[l]?ment|recruitment|was enrolled))\b"
    for para in full.splitlines():
        if n not in ids(para) and "clinicaltrials.gov" not in para.lower():
            continue
        for s in sentences(para):
            if re.search(claim, s, re.IGNORECASE) and not re.search(
                r"\b(?:not|never|without|requirement|should|lack|unable|failed)\b",
                s,
                re.IGNORECASE,
            ):
                return [{"code": "CT4", "quote": s, "registration": para}]
    return []


def windows(s):
    matches = re.findall(
        r"\b(?:(\d+)[ -]?(day|week|month|year)s?|(day|week|month|year)\s+(\d+))\b",
        s.lower(),
    )
    return {(int(x or w), y or z) for x, y, z, w in matches}


def endpoint_terms(s):
    s = re.sub(r"\b(deaths?|died)\b", "mortality", s.lower())
    return set(re.findall("[a-z0-9]+", s)) - {
        "the",
        "was",
        "a",
        "an",
        "at",
        "in",
        "on",
        "of",
        "for",
        "and",
        "by",
        "from",
        "to",
        "days",
        "day",
        "weeks",
        "week",
        "months",
        "month",
        "year",
        "years",
        "primary",
        "outcome",
        "endpoint",
        "number",
        "percentage",
        "proportion",
        "participants",
        "patients",
        "subjects",
        "with",
        "is",
    }


def band(op, value):
    p = float(value)
    if 0 <= p <= 1:
        if (op in ("", "=", "<=", "≤") and p < 0.05) or (op == "<" and p <= 0.05):
            return "low"
        if op in ("", "=", ">=", "≥", ">") and p >= 0.10:
            return "high"
    return None


NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
PV = r"([<>=≤≥]{0,2})\s*(" + NUMBER + r")(?!\d|\.\d|[eE][+-]?\d)"
PRIMARY = (
    r"\bprimary (?:efficacy |clinical |study )?(?:outcome|end.?point)(?: measure)?\b"
)


def paired_table(m, tables):
    """Link a single endpoint using two complete published arm estimates and CIs."""
    values = [
        x
        for c in m.get("classes", [])
        for cat in c.get("categories", [])
        for x in cat.get("measurements", [])
    ]
    if len(values) != 2 or len({x.get("groupId") for x in values}) != 2:
        return None
    points = [
        tuple(x.get(k, "") for k in ("value", "lowerLimit", "upperLimit"))
        for x in values
    ]
    if len(set(points)) != 2 or not all(
        re.fullmatch(r"-?\d+\.\d+", v) for row in points for v in row
    ):
        return None
    for table in tables.splitlines():
        for row in points:
            pattern = (
                r"(?<![\d.])"
                + r"\s*(?:\(|,|to|–|-)\s*".join(map(re.escape, row))
                + r"(?![\d.])"
            )
            if not re.search(pattern, table):
                break
        else:
            return points
    return None


def outcomes(report, measures, context, tables=""):
    prim = [m for m in measures if m.get("type") == "PRIMARY"]
    if not prim or re.search(
        "non.inferiority|co.primary|amend(?:ment|ed)|changed (?:the )?primary|revised (?:the )?primary|protocol change|modified (?:the )?primary|change in (?:the )?primary (?:outcome|endpoint) (?:definition|measure)|original primary|prespecified change",
        context,
        re.IGNORECASE,
    ):
        return []
    paired = paired_table(prim[0], tables) if len(prim) == 1 else None
    for s in sentences(report):
        if not re.search(PRIMARY, s, re.IGNORECASE) or re.search(
            r"subgroup|secondary|adjusted|post.hoc|per.protocol|sensitivity|interaction|interim|one.sided",
            s,
            re.IGNORECASE,
        ):
            continue

        def match(m, s=s):
            terms = endpoint_terms(m["title"])
            return (
                bool(terms)
                and terms <= endpoint_terms(s)
                and (
                    not windows(m.get("timeFrame", ""))
                    or windows(m["timeFrame"]) == windows(s)
                )
            )

        matched = [m for m in prim if match(m)]
        if not matched and re.search(
            PRIMARY + r"\s+(?:was|is|:|defined as)", s, re.IGNORECASE
        ):
            secondary = [
                m["title"]
                for m in measures
                if m.get("type") == "SECONDARY" and match(m)
            ]
            declared = endpoint_terms(s)
            terms = set().union(*(endpoint_terms(m["title"]) for m in prim))
            domains = {
                "mortality",
                "pain",
                "survival",
                "depression",
                "hospitalization",
                "stroke",
                "remission",
                "recurrence",
                "fatigue",
            }
            if not (declared & terms) and (
                secondary or (declared & domains and terms & domains)
            ):
                return [
                    {
                        "code": "CT1-role",
                        "quote": s,
                        "primary": [m["title"] for m in prim],
                        "secondary": secondary,
                    }
                ]
        linked_via_table = (
            not matched
            and paired
            and re.search(
                r"superiority|between.group|treatment effect", s, re.IGNORECASE
            )
        )
        if linked_via_table:
            matched = prim
        if len(matched) != 1:
            continue
        m = matched[0]
        analyses = m.get("analyses", [])
        if len(analyses) != 1 or len(m.get("groups", [])) > 2:
            continue
        x = analyses[0]
        if (
            x.get("nonInferiorityType", "").startswith("NON_INFERIORITY")
            or x.get("ciNumSides") == "ONE_SIDED"
            or x.get("pValueComment")
        ):
            continue
        evidence = {
            "quote": s,
            "measure": m["title"],
            "timeFrame": m.get("timeFrame"),
            "analysis": x,
        }
        posted = re.fullmatch(PV, str(x.get("pValue", "")).strip())
        published = re.findall(r"\bp(?:[ -]?value)?\s*" + PV, s, re.IGNORECASE)
        if (
            posted
            and len(published) == 1
            and {band(*posted.groups()), band(*published[0])} == {"low", "high"}
        ):
            if linked_via_table:
                return [
                    dict(
                        code="CT1-contrast-review",
                        published=published[0],
                        arm_estimates=paired,
                        **evidence,
                    )
                ]
            return [dict(code="CT1-p", published=published[0], **evidence)]
        metric = x.get("paramType", "").lower()
        if metric not in (
            "hazard ratio",
            "risk ratio",
            "odds ratio",
            "mean difference",
        ):
            continue
        estimate = re.search(
            r"\b"
            + metric
            + r"\s*[=:]?\s*(-?"
            + NUMBER
            + r")\s*[,;( ]+\s*95% CI[,: ]+(-?"
            + NUMBER
            + r")\s*(?:to|–|-)\s*(-?"
            + NUMBER
            + r")",
            s,
            re.IGNORECASE,
        )
        if estimate and str(x.get("ciPctValue")) == "95":
            try:
                val, lo, hi = (
                    float(x[k]) for k in ("paramValue", "ciLowerLimit", "ciUpperLimit")
                )
            except (ValueError, TypeError, KeyError):
                continue
            v, l, h = map(float, estimate.groups())
            if not (lo <= val <= hi and l <= v <= h):
                continue
            if metric != "mean difference" and lo <= 0:
                continue
            inverse = (-hi, -lo) if metric == "mean difference" else (1 / hi, 1 / lo)
            if all(h < a or l > b for a, b in [(lo, hi), inverse]):
                return [
                    dict(code="CT1-estimate", published=estimate.groups(), **evidence)
                ]
    return []


def flow_counts(flow):
    periods = flow.get("periods", [])
    if len(periods) != 1:
        return {}
    starts = [m for m in periods[0].get("milestones", []) if m.get("type") == "STARTED"]
    if len(starts) != 1:
        return {}
    counts = {
        x["groupId"]: int(x["numSubjects"])
        for x in starts[0].get("achievements", [])
        if str(x.get("numSubjects", "")).isdigit()
    }
    groups = flow.get("groups", [])
    if (
        len(groups) < 2
        or len(groups) != len(counts)
        or any(g["id"] not in counts for g in groups)
    ):
        return {}
    return (
        {g["title"]: counts[g["id"]] for g in groups}
        if len({g["title"] for g in groups}) == len(groups)
        else {}
    )


def discrepancy(x, y):
    return abs(x - y) >= max(15, 0.1 * max(x, y))


def enrollment(report, flow, design):
    counts = flow_counts(flow)
    if design.get("enrollmentInfo", {}).get("type") != "ACTUAL":
        return []
    if not counts or int(design.get("enrollmentInfo", {}).get("count", -1)) != sum(
        counts.values()
    ):
        return []
    if re.search(
        "cohort|clinician|provider|caregiver|physician", " ".join(counts), re.IGNORECASE
    ):
        return []
    if re.search(
        "cluster|crossover|cross.over|run.in|lead.in|non.random",
        report + " " + str(flow.get("preAssignmentDetails", "")),
        re.IGNORECASE,
    ):
        return []
    for s in sentences(report):
        if re.search(
            r"\b(?:subset|site|randomi[sz]ed to receive only|planned|needed|target|will|would|at least|among|of whom|first|remaining|eligible for randomization)\b",
            s,
            re.IGNORECASE,
        ):
            continue
        m = re.search(
            r"\b(?:a total of |overall,? |we (?:randomi[sz]ed|randomly assigned) |^)(\d[\d,]*) (?:participants|patients|subjects|adults|individuals|children|women|men)\b",
            s,
            re.IGNORECASE,
        )
        if not m or not (
            re.match(r"we (?:randomi[sz]ed|randomly assigned)", m[0], re.IGNORECASE)
            or re.match(
                r"\s+(?:were |underwent )(?:randomi[sz](?:ed|ation)|randomly (?:assigned|allocated))",
                s[m.end() :],
                re.IGNORECASE,
            )
        ):
            continue
        if re.search(
            r"\band \d+|(?:randomi[sz]ed|assigned|allocated) to (?!either|one of|two|three|four)",
            s[m.end() :],
            re.IGNORECASE,
        ) and not re.search(r"\bn\s*=", s, re.IGNORECASE):
            continue
        total = int(m[1].replace(",", ""))
        if discrepancy(total, sum(counts.values())):
            return [
                {"code": "CT3-total", "quote": s, "started": counts, "total": total}
            ]
        arms = {}
        for name in counts:
            q = re.search(
                r"\b"
                + re.escape(name)
                + r"(?: (?:group|arm))? *\(\s*(?:n\s*=\s*)?(\d+)\s*\)",
                s,
                re.IGNORECASE,
            )
            if q:
                arms[name] = int(q[1])
        if (
            len(arms) == len(counts)
            and sum(arms.values()) == total
            and any(discrepancy(x, arms[k]) for k, x in counts.items())
        ):
            return [{"code": "CT3-arm", "quote": s, "started": counts, "arms": arms}]
    return []


def safety(report, ae, flow):
    groups = ae.get("eventGroups", [])
    horizon = windows(ae.get("timeFrame", ""))
    if (
        not groups
        or len(horizon) != 1
        or re.search(
            r"last dose|after discontinuation|plus|follow.up period|up to|until",
            ae.get("timeFrame", ""),
            re.IGNORECASE,
        )
    ):
        return []
    for s in sentences(report):
        if windows(s) != horizon or re.search(
            r"\b(?:related|attributed|associated|in relation|causal|grade|unexpected|drug|treatment.emergent|due to|caused|possibly|considered|placebo|control|arm|group|before|after discontinuation|during treatment only)\b",
            s,
            re.IGNORECASE,
        ):
            continue
        if not re.search(
            r"all (?:\d+ )?(?:randomi[sz]ed|treated)|safety (?:population|set|analysis)",
            s,
            re.IGNORECASE,
        ):
            continue
        for field, label, threshold in [
            ("deaths", r"deaths?", 3),
            ("serious", r"(?:serious adverse events?|SAEs?)", 5),
        ]:
            risk = [g.get(field + "NumAtRisk") for g in groups]
            affected = [g.get(field + "NumAffected") for g in groups]
            if (
                any(not isinstance(x, int) for x in risk + affected)
                or any(x > y for x, y in zip(affected, risk))
                or max(affected) < threshold
            ):
                continue
            if not re.search(
                r"(?:\bn\s*=\s*|\ball\s+|\bof\s+)" + str(sum(risk)) + r"\b",
                s,
                re.IGNORECASE,
            ):
                continue
            if re.search(r"all (?:\d+ )?randomi[sz]ed", s, re.IGNORECASE):
                if sorted(risk) != sorted(flow_counts(flow).values()):
                    continue
            elif not re.search(
                r"(?:safety (?:population|set)|all treated|at least one dose)",
                ae.get("description", ""),
                re.IGNORECASE,
            ):
                continue
            q = re.search(
                r"\b(no|zero|\d+) (?:all.cause )?" + label + r"\b", s, re.IGNORECASE
            )
            if not q:
                continue
            published = int(q[1]) if q[1].isdigit() else 0
            if (
                published * 3 <= max(affected)
                and max(affected) - published >= threshold
            ):
                yield {
                    "code": "CT2-" + field,
                    "quote": s,
                    "published": published,
                    "timeFrame": ae["timeFrame"],
                    "groups": [
                        {
                            k: g.get(k)
                            for k in [
                                "id",
                                "title",
                                field + "NumAffected",
                                field + "NumAtRisk",
                            ]
                        }
                        for g in groups
                    ],
                }


def compare(a, study):
    p = study["protocolSection"]
    n = p["identificationModule"]["nctId"]
    status = p["statusModule"]
    design = p["designModule"]
    if (
        n not in eligible(a)
        or design.get("designInfo", {}).get("allocation") != "RANDOMIZED"
    ):
        return []
    hits = chronology(a, status, n)
    r = study.get("resultsSection")
    if not r:
        return hits
    report = a["abstract"] + "\n" + a.get("results", "")
    context = "\n".join(str(v) for v in a.values())
    flow = r.get("participantFlowModule", {})
    hits += outcomes(
        report,
        r.get("outcomeMeasuresModule", {}).get("outcomeMeasures", []),
        context,
        a.get("tables", ""),
    )
    hits += list(safety(report, r.get("adverseEventsModule", {}), flow))
    if status.get("overallStatus") == "COMPLETED":
        hits += enrollment(report, flow, design)
    return hits


def prepare():
    records = {}
    chosen = {x["pmc"] for x in load(OUT / "fresh.json")}
    excluded = (
        set(load(OUT / "exclusions.json"))
        if (OUT / "exclusions.json").exists()
        else set()
    )
    for folder in ["xml", "fresh"]:
        for path in sorted((OUT / folder).glob("*.xml.gz")):
            if path.name.split(".")[0] in excluded or (
                folder == "fresh" and path.name.split(".")[0] not in chosen
            ):
                continue
            raw = read(path)
            a = extract(raw)
            for n in eligible(a):
                records[path.name.split(".")[0]] = {
                    "article": a,
                    "nct": n,
                    "source": folder,
                    "xml_sha256": sha(raw),
                }
    save(OUT / "reports.json.gz", records)


def scan():
    counts = Counter()
    hits = []
    traces = {}
    posted = {}
    for pmc, row in load(OUT / "reports.json.gz").items():
        n = row["nct"]
        path = CACHE / (n + ".json.gz")
        if not path.exists():
            counts["missing"] += 1
            continue
        raw = read(path)
        study = json.loads(raw)
        p = study["protocolSection"]
        if p["identificationModule"]["nctId"] != n:
            raise ValueError(n)
        if p["designModule"].get("designInfo", {}).get("allocation") != "RANDOMIZED":
            counts["not_randomized"] += 1
            continue
        source = row["source"]
        counts[source] += 1
        r = study.get("resultsSection", {})
        status = p["statusModule"]
        if r:
            counts[source + "_results"] += 1
            measures = r.get("outcomeMeasuresModule", {}).get("outcomeMeasures", [])
            primary = [
                {
                    k: m.get(k)
                    for k in ["title", "timeFrame", "groups", "analyses", "denoms"]
                }
                for m in measures
                if m.get("type") == "PRIMARY"
            ]
            ae = r.get("adverseEventsModule", {})
            flow = r.get("participantFlowModule", {})
            posted[pmc] = {
                "primary": primary,
                "eventGroups": ae.get("eventGroups", []),
                "timeFrame": ae.get("timeFrame"),
                "started": flow_counts(flow),
            }
            counts["with_primary_analysis"] += any(m["analyses"] for m in primary)
            counts["with_primary_p"] += any(
                x.get("pValue") for m in primary for x in m["analyses"] or []
            )
            counts["with_death_counts"] += any(
                "deathsNumAffected" in g for g in ae.get("eventGroups", [])
            )
            counts["with_sae_counts"] += any(
                "seriousNumAffected" in g for g in ae.get("eventGroups", [])
            )
            counts["with_single_period_started"] += bool(posted[pmc]["started"])
            if status.get("overallStatus") == "COMPLETED":
                counts[source + "_completed_results"] += 1
        traces[pmc] = {
            "nct": n,
            "source": source,
            "xml_sha256": row["xml_sha256"],
            "registry_sha256": sha(raw),
            "status": status,
            "results": sorted(r),
        }
        for h in compare(row["article"], study):
            hits.append(dict(pmc=pmc, nct=n, title=row["article"]["title"], **h))
    result = {"counts": counts, "hits": hits, "traces": traces}
    save(OUT / "posted.json.gz", posted)
    save(OUT / "scan.json", result)
    print(counts, Counter(x["code"] for x in hits), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["inventory", "discover", "fresh", "prepare", "scan"]
    )
    action = parser.parse_args().action
    if action == "inventory":
        if (OUT / "inventory.json").exists():
            parser.error("Use a separate output directory for another snapshot")
        inventory()
        save(
            OUT / "missing.json",
            registry(
                n
                for p in load(OUT / "inventory.json")["papers"].values()
                for n in p["mentions"]
            ),
        )
    elif action == "discover":
        discover()
    elif action == "fresh":
        fresh()
    elif action == "prepare":
        prepare()
    else:
        scan()


if __name__ == "__main__":
    main()
