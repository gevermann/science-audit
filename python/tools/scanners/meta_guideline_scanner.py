"""Run with .venv/bin/python -B tools/scanners/meta_guideline_scanner.py
and one of fetch, test, scan, confirm, log. Cached snapshot in data/sweeps/meta_guideline.
After scan, review the XML and supporting files, recording only corroborated links
in reviewed.json. confirm refreshes Europe PMC records for the reviewed subset.
log persists the reviewed results and queues the top two documents.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from lxml import etree as ET
from scipy.special import chdtrc

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data/sweeps/meta_guideline"
NAME = "meta_guideline_scanner"
SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
S3 = "https://pmc-oa-opendata.s3.amazonaws.com"
TOPICS = {
    "cardiology": "cardiac cardiovascular coronary atrial",
    "oncology": "cancer carcinoma oncology chemotherapy",
    "alzheimers": "alzheimer dementia",
    "psychiatry": "psychiatry depression schizophrenia bipolar antidepressants",
    "nutrition": "nutrition diet dietary supplementation vitamin",
}
BASE = "OPEN_ACCESS:y AND IN_PMC:y AND PUB_YEAR:[2018 TO 2026] AND CITED:[50 TO *] AND SRC:MED"
META = '("meta-analysis") AND ("I2" OR "heterogeneity") AND TITLE:"meta-analysis"'
GUIDE = '(TITLE:guidelines OR TITLE:guideline) AND (PUB_TYPE:"Practice Guideline" OR PUB_TYPE:"Guideline" OR TITLE:"clinical practice")'
WITHDRAWN = 'PUB_TYPE:"Retracted Publication" AND SRC:MED AND (PUB_TYPE:"clinical trial" OR PUB_TYPE:"randomized controlled trial")'


def save(name, value):
    (OUT / name).write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False))


def read(name):
    return json.loads((OUT / name).read_text())


def get(url, **params):
    for attempt in range(4):
        try:
            res = requests.get(url, params=params, timeout=60)
            res.raise_for_status()
            return res.content
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def xml(content):
    return ET.fromstring(content, ET.XMLParser(resolve_entities=False, no_network=True))


def search(query, size, cursor="*"):
    return json.loads(get(SEARCH, query=query, format="json", pageSize=size, cursorMark=cursor))


def index(cached=False):
    cursor, records = "*", {}
    n = 0
    while True:
        n += 1
        name = f"trial{n}.json"
        page = read(name) if cached else search(WITHDRAWN, 1000, cursor)
        if page["request"]["queryString"] != WITHDRAWN or page["request"]["cursorMark"] != cursor:
            raise ValueError("Wrong index page")
        if not cached:
            save(name, page)
        rows = page["resultList"]["result"]
        for row in rows:
            records[row["pmid"]] = {k: row.get(k) for k in ("pmid", "doi", "title", "pubType", "pubYear")}
        print("Retractions", len(records), page["hitCount"], flush=True)
        if not rows or len(records) >= page["hitCount"]:
            break
        cursor = page["nextCursorMark"]
    if len(records) != page["hitCount"]:
        raise ValueError("Incomplete retraction snapshot")
    return records


def discover(topic):
    terms = " OR ".join("TITLE:" + term for term in TOPICS[topic].split())
    prefix = f"{BASE} AND ({terms}) AND "
    queries = [
        prefix + META + ' AND (TABLE:"weight" OR TABLE:pooled OR TABLE:overall)',
        prefix + META,
        prefix + GUIDE,
    ]
    papers = {}
    for i, query in enumerate(queries):
        page = search(query, 200)
        for p in sorted(page["resultList"]["result"], key=lambda r: -r["citedByCount"]):
            if (
                p.get("isOpenAccess") != "Y"
                or p.get("inPMC") != "Y"
                or not p.get("pmcid")
                or p["citedByCount"] < 50
                or re.search(
                    r"retract|correction:|protocol|in mice|animal studies|in rats|preclinical|umbrella review|network meta|bibliometric",
                    p["title"],
                    re.IGNORECASE,
                )
                or "retracted publication" in p["pubType"].lower()
            ):
                continue
            kind = "guide" if i == 2 else "meta"
            papers.setdefault(p["pmcid"], dict(p, kind=kind, topic=topic, query=i))
    print(topic, Counter(p["kind"] for p in papers.values()), flush=True)
    save(topic + ".json", {"queries": queries, "papers": list(papers.values())})
    return list(papers.values())


def download(p):
    pid = p["pmcid"]
    path = OUT / "xml" / f"{pid}.xml.gz"
    try:
        if not path.exists():
            listing = xml(get(S3, **{"list-type": 2, "prefix": pid + "."}))
            versions = [
                int(m[1])
                for k in listing.findall(".//{*}Key")
                if (m := re.fullmatch(rf"{pid}\.(\d+)/{pid}\.\1\.xml", k.text))
            ]
            stem = f"{pid}.{max(versions)}"
            url = f"{S3}/{stem}/{stem}.xml"
            raw = get(url)
            if xml(raw).tag != "article":
                raise ValueError("missing article")
            path.write_bytes(gzip.compress(raw))
            save(f"xml/{pid}.json", {"url": url, "sha256": hashlib.sha256(raw).hexdigest()})
        return dict(p, **read(f"xml/{pid}.json"))
    except (ValueError, requests.RequestException, ET.XMLSyntaxError) as exc:
        print(pid, str(exc), flush=True)
        return dict(p, error=str(exc))


def fetch():
    (OUT / "xml").mkdir(exist_ok=True, parents=True)
    start = time.time()
    with ThreadPoolExecutor(6) as ex:
        job = ex.submit(index)
        groups = list(ex.map(discover, TOPICS))
        picked = {}
        for kind, limit in [("meta", 45), ("guide", 7)]:
            for group in groups:
                eligible = [p for p in group if p["kind"] == kind and p["pmcid"] not in picked]
                picked.update((p["pmcid"], p) for p in eligible[:limit])
        print("Fetching", len(picked), flush=True)
        papers = list(ex.map(download, picked.values()))
        save("papers.json", papers)
        job.result()
    enrich()
    save("fetch.json", {"start": start, "seconds": time.time() - start})


def clean(node):
    if node is None:
        return ""
    return " ".join("".join(node.itertext()).replace("−", "-").replace("²", "2").split())


NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
INTERVAL = rf"\s*[\[(]?\s*({NUM})\s*(?:,|;|to|–|—|-)\s*({NUM})\s*[\])]?"
TRIPLE = re.compile(rf"({NUM})\s*[,;:]?{INTERVAL}", re.IGNORECASE)
MEASURE = re.compile(
    r"\b(OR|RR|HR|MD|SMD|odds ratio|relative risk|risk ratio|hazard ratio|(?:standardized )?mean differences?)\b",
    re.IGNORECASE,
)
SUMMARY = re.compile(
    r"^(?:USMD|overall|pooled|total|summary|combined|fixed effects?|random effects?)\b", re.IGNORECASE
)
Z = 1.959963984540054


def printed(token):
    x = float(token)
    delta = 0.5 * 10 ** (-len(token.partition(".")[2]))
    return x - delta, x + delta


def pool(rows, ratio):
    """Normal 95% CI inversion on the native analysis scale."""
    transform, back = (math.log, math.exp) if ratio else (float, float)
    values, variances = [], []
    for row in rows:
        y, lo, hi = map(transform, map(float, row))
        if not lo < y < hi:
            raise ValueError("invalid CI")
        values.append(y)
        variances.append(((hi - lo) / (2 * Z)) ** 2)

    def fit(tau2):
        weights = [1 / (v + tau2) for v in variances]
        total = sum(weights)
        mu = sum(w * y for w, y in zip(weights, values)) / total
        half = Z / math.sqrt(total)
        return [back(x) for x in (mu, mu - half, mu + half)], mu, weights

    fixed, mean, weights = fit(0)
    df = len(rows) - 1
    q = sum(w * (y - mean) ** 2 for w, y in zip(weights, values))
    c = sum(weights) - sum(w * w for w in weights) / sum(weights)
    tau2 = max(0, (q - df) / c)
    return {
        "FE": fixed,
        "DL": fit(tau2)[0],
        "Q": q,
        "df": df,
        "I2": 100 * max(0, 1 - df / q) if q else 0,
        "tau2": tau2,
        "p": float(chdtrc(df, q)),
    }


def q_bounds(rows, ratio):
    """Enclose inverse-variance Q using sum_i<j w_i w_j (yi-yj)^2 / sum_i w_i."""
    from itertools import combinations

    params = []
    for triple in rows:
        y, lo, hi = map(printed, triple)
        if ratio:
            if min(y + lo + hi) <= 0:
                return
            y, lo, hi = [tuple(map(math.log, pair)) for pair in (y, lo, hi)]
        if hi[0] <= lo[1] or y[0] > (lo[1] + hi[1]) / 2 or y[1] < (lo[0] + hi[0]) / 2:
            return
        params.append((y, (2 * Z / (hi[1] - lo[0])) ** 2, (2 * Z / (hi[0] - lo[1])) ** 2))
    low = high = 0.0
    for (a, w, W), (b, v, V) in combinations(params, 2):
        low += w * v * max(0, a[0] - b[1], b[0] - a[1]) ** 2
        high += W * V * max(abs(a[0] - b[1]), abs(b[0] - a[1])) ** 2
    return low / sum(t[2] for t in params), high / sum(t[1] for t in params)


def assess(rows, ratio, reported, weights, i2, q, inverse=False):
    result = pool(rows, ratio)
    flags = []
    if weights:
        bounds = list(zip(*map(printed, weights)))
        low, high = map(sum, bounds)
        result["possible_weight_total"] = [low, high]
        if low > 100 + 1e-8 or high < 100 - 1e-8:
            flags.append("weight total excludes 100%")
    if i2:
        il, ih = printed(i2)
        if ih < 0 or il > 100:
            flags.append("I2 outside 0–100%")
        elif bounds := (printed(q) if q else q_bounds(rows, ratio) if inverse else None):
            ql, qh = bounds
            result["Q_bounds"] = bounds

            def implied(x):
                return max(0, 100 * (1 - result["df"] / x)) if x > 0 else 0

            if ih < implied(ql) - 1e-6 or il > implied(qh) + 1e-6:
                flags.append(("reported Q" if q else "inverse-variance Q") + " and I2 incompatible at k-1 df")
    if reported:
        low, high = printed(reported[0])
        # Every positive-weight mean must lie in this hull, including on a log scale.
        # Requiring this extra witness avoids flagging other valid variance estimators.
        left = min(printed(r[0])[0] for r in rows)
        right = max(printed(r[0])[1] for r in rows)
        outside = low > right + 1e-9 or high < left - 1e-9
        null = 1 if ratio else 0
        lo = min(result[m][1] for m in ("FE", "DL"))
        hi = max(result[m][2] for m in ("FE", "DL"))
        flip = high < null < left or right < null < low
        if outside and (flip or low > hi + 0.15 * abs(hi) or high < lo - 0.15 * abs(lo)):
            flags.append(
                "pooled direction reversed" if flip else "pooled estimate beyond both models and study range"
            )
    result["flags"] = flags
    return result


def extract(table):
    """Split explicitly labelled table sections before checking complete blocks."""
    body = table.xpath("./tbody/tr|./tr")
    head = table.find("./thead/tr")
    if head is None:
        if not body:
            return
        head = body.pop(0)
    headers = [clean(c) for c in head.xpath("./th|./td") for _ in range(min(100, int(c.get("colspan", "1"))))]
    group, block = "", []
    for tr in body:
        if not clean(tr):
            continue
        if (
            len(tr)
            and clean(tr[0]) == clean(tr)
            and not re.match("heterogeneity", clean(tr), re.IGNORECASE)
            and not tr.xpath(".//xref")
            and not re.search(r"\d", clean(tr))
        ):
            if block and (item := analyze(headers, block)):
                yield dict(item, group=group)
            group, block = clean(tr), []
        else:
            block.append(tr)
    if block and (item := analyze(headers, block)):
        yield dict(item, group=group)


def analyze(headers, body):
    if not headers or not re.search(r"study|author|trial|reference|investigator", headers[0], re.IGNORECASE):
        return
    effects = [(i, m[0].lower()) for i, h in enumerate(headers) if (m := MEASURE.search(h))]
    if len(effects) != 1 or not re.search(r"95\s*%", " ".join(headers)):
        return
    col, measure = effects[0]
    ratio = measure.rstrip("s") not in ("smd", "md", "mean difference", "standardized mean difference")

    def find(pattern):
        return next((i for i, h in enumerate(headers) if re.search(pattern, h, re.IGNORECASE)), None)

    ci = find(r"\bCI\b|confidence interval")
    lower, upper = find("lower|lcl"), find("upper|ucl")
    wt = find(r"weight.*%|%.*weight")
    ic, qc = find(r"\bI\s*\^?2\b"), find(r"^Q(?: statistic)?$")
    rows, labels, weights = [], [], []
    reported = i2 = q = None
    for tr in body:
        cells = [clean(c) for c in tr.xpath("./th|./td")]
        if re.match(r"heterogeneity\b", clean(tr), re.IGNORECASE):
            if m := re.search(rf"\bI\s*\^?2\s*[=:]\s*({NUM})\s*%", clean(tr), re.IGNORECASE):
                i2 = m[1]
            if m := re.search(rf"\b(?:Q|Chi2)\s*[=:]\s*({NUM})", clean(tr), re.IGNORECASE):
                q = m[1]
            continue
        if (
            len(cells) != len(headers)
            or not cells[0]
            or tr.xpath("./*[@colspan>1 or @rowspan>1]")
            or reported
        ):
            return
        value = cells[col]
        if ci is not None and ci != col:
            value += " " + cells[ci]
        elif lower is not None and upper is not None:
            value += f" ({cells[lower]}, {cells[upper]})"
        match = TRIPLE.fullmatch(value)
        if not match:
            return
        triple = match.groups()
        mid, l, u = map(float, triple)
        if not l < mid < u or (ratio and l <= 0):
            return
        if SUMMARY.match(cells[0]):
            reported = triple
            if ic is not None and re.fullmatch(NUM, cells[ic].rstrip("%").strip()):
                i2 = cells[ic].rstrip("%").strip()
            if qc is not None and re.fullmatch(NUM, cells[qc]):
                q = cells[qc]
            continue
        if (
            cells[0] in labels
            or re.search(r"subgroup|subtotal|sensitivity|excluding", cells[0], re.IGNORECASE)
            or not (
                re.search(r"\b(?:19|20)\d\d|et al", cells[0], re.IGNORECASE)
                or re.search(r"\[\d+\]", cells[0])
                or tr.xpath('./*[1]//xref[@ref-type="bibr"]')
                or re.match(r"(?:study|trial)\s+\w+", cells[0], re.IGNORECASE)
            )
        ):
            return
        labels.append(cells[0])
        rows.append(triple)
        if wt is not None:
            token = cells[wt].rstrip("%").strip()
            if not re.fullmatch(NUM, token):
                return
            weights.append(token)
    if len(rows) >= 2 and (reported or i2 or q):
        return dict(
            measure=measure,
            labels=labels,
            rows=rows,
            reported=reported,
            weights=weights,
            reported_I2=i2,
            reported_Q=q,
            **assess(
                rows,
                ratio,
                reported,
                weights,
                i2,
                q,
                bool(re.search(r"\binverse[- ]variance\b|\bIV\b", " ".join(headers), re.IGNORECASE)),
            ),
        )


def doi_key(text):
    return re.sub(r"^(?:https?://(?:dx\.)?doi.org/|doi:\s*)", "", text.strip().lower()).rstrip(".,;")


def ref_ids(ref):
    pmids, dois = set(), set()
    for node in ref.iter("pub-id", "ext-link"):
        kind = node.get("pub-id-type") or node.get("ext-link-type")
        value = node.get("{http://www.w3.org/1999/xlink}href") or clean(node)
        if kind == "pmid" and value.isdigit():
            pmids.add(value)
        elif kind == "doi" or "doi.org/" in value:
            dois.add(doi_key(value))
    if not dois:
        for m in re.finditer(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", clean(ref), re.IGNORECASE):
            dois.add(doi_key(m[0]))
    return pmids, dois


def contexts(doc, rid):
    for xref in doc.xpath('.//body//xref[@ref-type="bibr"]|.//floats-group//xref[@ref-type="bibr"]'):
        if rid not in xref.get("rid", "").split():
            continue
        table = next(xref.iterancestors("table-wrap"), None)
        if table is not None:
            row = next(xref.iterancestors("tr"), None)
            if row is not None:
                yield {"kind": "table", "heading": clean(table.find("caption")), "text": clean(row)}
        else:
            p = next(xref.iterancestors("p"), None)
            if p is not None:
                yield {
                    "kind": "prose",
                    "heading": " / ".join(clean(s.find("title")) for s in xref.iterancestors("sec")),
                    "text": clean(p),
                }


def reliance(context):
    heading, body = context["heading"], context["text"]
    if re.search(
        r"exclud|did not|not included|not pooled|omitt|withdraw|retract|supersed|without|ineligible|protocol",
        heading + " " + body,
        re.IGNORECASE,
    ):
        return False
    if context["kind"] == "table":
        return bool(
            re.search(
                r"included (?:\w+ ){0,3}(?:studies|trials|RCTs)|(?:studies|trials) included|evidence (?:table|profile)|pooled analysis",
                heading,
                re.IGNORECASE,
            )
        )
    return bool(
        re.search(
            r"(?:we included|we pooled|included in (?:our|the) (?:meta-analysis|pooled analysis)|based (?:on|upon) .*trial|recommendation is supported by)",
            body,
            re.IGNORECASE,
        )
    )


def screen_refs(doc, records, by_doi):
    counts = Counter()
    matches = []
    for ref in doc.xpath(".//ref-list/ref"):
        counts["refs"] += 1
        pmids, dois = ref_ids(ref)
        counts["pmid_refs"] += bool(pmids)
        counts["doi_refs"] += bool(dois)
        if not (pmids or dois):
            continue
        counts["identifiable"] += 1
        candidates = (pmids & records.keys()) | {by_doi[d] for d in dois if d in by_doi}
        for pid in sorted(candidates):
            row = records[pid]
            rid = ref.get("id", "")
            cites = list(contexts(doc, rid))
            number = clean(ref.find("label")).rstrip(".")
            surname = clean(ref.find(".//surname"))
            if number.isdigit() and surname:
                for sup in doc.xpath(".//table-wrap//tr/*[1]//sup[not(xref)]"):
                    tr = next(sup.iterancestors("tr"))
                    if clean(sup) == number and surname in clean(tr[0]):
                        table = next(sup.iterancestors("table-wrap"))
                        cites.append(
                            {"kind": "table", "heading": clean(table.find("caption")), "text": clean(tr)}
                        )
            decisions = []
            if (pmids and pmids != {pid}) or (dois and row.get("doi") and dois != {doi_key(row["doi"])}):
                decisions.append("identifier conflict")
            if re.search(
                r"\bretract(?:ed|ion|ions|ing)?\b|withdrawn",
                clean(doc.find("body")) + " " + clean(doc.find(".//abstract")),
                re.IGNORECASE,
            ):
                decisions.append("disclosure or withdrawal language")
            if not re.search(r"retracted publication", row["pubType"], re.IGNORECASE):
                decisions.append("no formal retraction")
            if not re.search(r"clinical trial|randomized controlled trial", row["pubType"], re.IGNORECASE):
                decisions.append("trial type unconfirmed")
            if not any(map(reliance, cites)):
                decisions.append("no direct inclusion evidence")
            matches.append(
                {
                    "rid": rid,
                    "ref": clean(ref),
                    "trial": row,
                    "contexts": list({str(c): c for c in cites}.values()),
                    "abstentions": decisions,
                }
            )
    return counts, matches


def enrich():
    query = f'{BASE} AND {META} AND (TITLE:probiotics OR TITLE:probiotic OR TITLE:synbiotics) AND ("randomized" OR "randomised")'
    known = {p["pmcid"] for p in read("papers.json")}
    rows = search(query, 200)["resultList"]["result"]
    extra = []
    for p in sorted(rows, key=lambda r: -r["citedByCount"]):
        if (
            p.get("pmcid")
            and p["pmcid"] not in known
            and p["isOpenAccess"] == "Y"
            and p["inPMC"] == "Y"
            and p["citedByCount"] >= 50
            and not re.search(
                "retract|network meta|protocol|animals|in mice|in rats|umbrella review",
                p["title"] + p["pubType"],
                re.IGNORECASE,
            )
        ):
            extra.append(dict(p, topic="nutrition", kind="meta", query=query))
            known.add(p["pmcid"])
    with ThreadPoolExecutor(6) as ex:
        save("enriched.json", list(ex.map(download, extra[:25])))


def cohort():
    papers = [p for p in read("papers.json") if "error" not in p]
    selected = []
    for topic in TOPICS:
        selected.extend([p for p in papers if p["topic"] == topic and p["kind"] == "meta"][:30])
    selected.extend(p for p in read("enriched.json") if "error" not in p)
    selected.extend(
        p
        for p in papers
        if p["kind"] == "guide"
        and not re.search(r"systematic (?:literature )?review|from guidelines to", p["title"], re.IGNORECASE)
    )
    return selected[:200]


def scan():
    started = time.monotonic()
    records = index(cached=True)
    by_doi = {doi_key(r["doi"]): pid for pid, r in records.items() if r["doi"]}
    papers = cohort()
    assert 150 <= len(papers) <= 200 and len({p["pmcid"] for p in papers}) == len(papers)
    counts = Counter(pools=0, M1_flags=0, study_rows=0)
    audits = {}
    for paper in papers:
        pid = paper["pmcid"]
        raw = gzip.decompress((OUT / "xml" / f"{pid}.xml.gz").read_bytes())
        if hashlib.sha256(raw).hexdigest() != paper["sha256"]:
            raise ValueError("XML changed: " + pid)
        doc = xml(raw)
        stats, matches = screen_refs(doc, records, by_doi)
        pools = []
        for table in doc.xpath(".//table-wrap/table"):
            stats["tables"] += 1
            for pool_data in extract(table):
                pools.append(
                    dict(
                        pool_data,
                        table_id=table.getparent().get("id"),
                        caption=clean(table.getparent().find("caption")),
                    )
                )
                stats["pools"] += 1
                stats["study_rows"] += len(pool_data["rows"])
                stats["M1_flags"] += bool(pool_data["flags"])
        stats["M2_id_matches"] += len(matches)
        stats["M2_direct"] += sum(not m["abstentions"] for m in matches)
        counts.update(stats)
        counts[paper["kind"]] += 1
        audits[pid] = {"counts": stats, "matches": matches, "pools": pools}
    save("cohort.json", papers)
    save("audits.json", audits)
    stats = dict(
        counts,
        topics=Counter(p["topic"] for p in papers),
        papers=len(papers),
        M1_papers=sum(bool(r["pools"]) for r in audits.values()),
        M2_papers=sum(bool(r["matches"]) for r in audits.values()),
        index_size=len(records),
        index_query=WITHDRAWN,
        min_citations=min(p["citedByCount"] for p in papers),
        fetch=read("fetch.json"),
        scan_seconds=time.monotonic() - started,
    )
    save("metrics.json", stats)
    print(stats)


def confirm():
    papers = {p["pmcid"]: p for p in read("cohort.json")}
    pmids = set()
    for r in read("reviewed.json"):
        if r["detector"] == "M2":
            pmids.add(papers[r["pmcid"]]["pmid"])
            pmids.update(r["trials"])
    if not pmids:
        save("core.json", {"resultList": {"result": []}})
        return
    query = "SRC:MED AND (" + " OR ".join("EXT_ID:" + pid for pid in sorted(pmids)) + ")"
    page = json.loads(get(SEARCH, query=query, resultType="core", format="json", pageSize=len(pmids)))
    if {r["pmid"] for r in page["resultList"]["result"]} != pmids:
        raise ValueError("Incomplete source check")
    save("core.json", page)


def verified():
    """Require a reviewed witness tied to the snapshot for every promotion."""
    audits = read("audits.json")
    papers = {p["pmcid"]: p for p in read("cohort.json")}
    core = {p["pmid"]: p for p in read("core.json")["resultList"]["result"]}
    for review in read("reviewed.json"):
        pid = review["pmcid"]
        paper = papers[pid]
        if paper["sha256"] != review["sha256"]:
            raise ValueError("Stale review")
        if review["detector"] == "M1":
            item = audits[pid]["pools"][review["pool_index"]]
            if not item["flags"]:
                raise ValueError("Missing numeric witness")
            yield paper, review, [item]
            continue
        citing = core[paper["pmid"]]
        if (
            "Retracted Publication" in citing["pubTypeList"]["pubType"]
            or citing.get("commentCorrectionList")
            or citing["pmcid"] != pid
        ):
            raise ValueError("Recheck current citing record")
        evidence = []
        if review.get("supplement_sha256"):
            import pymupdf

            path = OUT / review["supplement"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != review["supplement_sha256"]:
                raise ValueError("Supplement changed")
            with pymupdf.open(path) as pdf:
                page = " ".join(pdf[review["page"] - 1].get_text().split())
            if review["caption"] not in page:
                raise ValueError("Missing forest plot")
        for pmid, witness in review["trials"].items():
            trial = core[pmid]
            (m,) = [m for m in audits[pid]["matches"] if m["trial"]["pmid"] == pmid]
            notices = [
                n for n in trial["commentCorrectionList"]["commentCorrection"] if n["type"] == "Retraction in"
            ]
            if (
                not notices
                or "Retracted Publication" not in trial["pubTypeList"]["pubType"]
                or doi_key(trial["doi"]) != doi_key(m["trial"]["doi"])
                or set(m["abstentions"]) - {"no direct inclusion evidence"}
                or (m["abstentions"] and not review.get("supplement_sha256"))
                or not witness
            ):
                raise ValueError("Unverified trial linkage")
            if m["abstentions"] and review["study_labels"][pmid] not in page:
                raise ValueError("Missing trial label in reviewed forest plot")
            evidence.append(
                dict(
                    m,
                    notices=notices,
                    witness=witness,
                    review_basis="supplement" if m["abstentions"] else "JATS",
                )
            )
        if evidence:
            yield paper, review, evidence


def log():
    from tools import db, ingest

    if (OUT / "receipt.json").exists():
        raise ValueError("Already logged. Archive the previous sweep before logging again.")
    hits = list(verified())
    metrics = read("metrics.json")
    tests = read("tests.json")
    if tests["fp"] or tests["fn"]:
        raise ValueError("Synthetic checks failed")
    raw = metrics["M1_flags"] + metrics["M2_id_matches"]
    items = metrics["identifiable"] + metrics["pools"]
    duration = metrics["fetch"]["seconds"] + metrics["scan_seconds"]
    metrics["verified_links"] = sum(len(e) for _, r, e in hits if r["detector"] == "M2")
    metrics["reviewed_papers"] = [p["pmcid"] for p, _, _ in hits]
    save("metrics.json", metrics)
    sid = db.log_sweep_run(
        NAME,
        "Europe PMC 2018–2026, OA PMC, ≥50 citations. Five topics plus targeted probiotic enrichment. Raw units are pools and reference links, verified units are citing papers.",
        metrics["papers"],
        items,
        raw,
        len(hits),
        duration,
        metrics=metrics,
    )
    ids = []
    for p, r, evidence in hits:
        ids.append(
            db.add_scanner_hit(
                NAME,
                r["detector"],
                p["pmcid"],
                r["summary"],
                sweep_id=sid,
                doi=p.get("doi"),
                title=p["title"],
                journal=p.get("journalTitle"),
                year=int(p["pubYear"]),
                score=r["score"],
                evidence={"review": r, "links": evidence, "source": p["url"], "citations": p["citedByCount"]},
            )
        )
    bid = db.add_detector_benchmark(
        NAME,
        "live",
        metrics["papers"],
        items,
        duration,
        raw,
        len(hits),
        len(hits),
        aux_dependencies=["Europe PMC MED trial retractions", "PMC JATS", "manual source review"],
        notes=f"Sweep {sid}. Acquisition plus scan, excludes review. {metrics['pools']} pools. Enriched sample. Raw links, verified papers.",
    )
    tid = db.add_detector_benchmark(
        NAME,
        "synthetic",
        tests["n"],
        tests["n"],
        tests["seconds"],
        tests["tp"],
        tests["tp"],
        notes=json.dumps(tests),
    )
    ingest.DATA_DIR = OUT / "queue"
    queued = []
    for p, r, _ in sorted(hits, key=lambda hit: -hit[1]["score"])[:2]:
        pid = p["pmcid"]
        with db.db_session() as c:
            existing = c.execute("SELECT status FROM papers WHERE id=?", (pid,)).fetchone()
        if not existing:
            ingest.fetch_pmc_paper(pid, field_override=p["topic"].title())
        queued.append({"pmcid": pid, "status": existing[0] if existing else "queued"})
    receipt = {"sweep": sid, "benchmarks": [bid, tid], "hits": ids, "queue": queued}
    save("receipt.json", receipt)
    print(receipt)


def test():
    start = time.monotonic()
    # Equal SE = 1, means 0 and 2. Independent closed-form checks.
    sample = [("0.0000", "-1.9600", "1.9600"), ("2.0000", "0.0400", "3.9600")]
    answer = pool(sample, False)
    for actual, expected in [
        (answer["FE"][0], 1),
        (answer["FE"][2], 1 + 1.96 / math.sqrt(2)),
        (answer["DL"][0], 1),
        (answer["DL"][1], -0.96),
        (answer["Q"], 2),
        (answer["I2"], 50),
        (answer["tau2"], 1),
        (answer["p"], 0.157299),
    ]:
        assert abs(actual - expected) < 0.005, (actual, expected)
    ratios = pool([("0.5", "0.25", "1"), ("2", "1", "4")], True)
    assert abs(ratios["FE"][0] - 1) < 1e-10 and abs(ratios["DL"][0] - 1) < 1e-10
    base = """<table><thead><tr><th>Study</th><th>IV MD (95% CI)</th><th>Weight (%)</th><th>I² (%)</th><th>Q</th></tr></thead><tbody>
    <tr><td>Trial A</td><td>0.0000 (−1.9600, 1.9600)</td><td>50.0</td><td/><td/></tr>
    <tr><td>Trial B</td><td>2.0000 (0.0400, 3.9600)</td><td>50.0</td><td/><td/></tr>
    <tr><td>Pooled</td><td>1.00 (-0.96, 2.96)</td><td>100</td><td>50.0</td><td>2.000</td></tr></tbody></table>"""
    cases = {}

    def numeric(name, source, expect, eligible=True):
        items = list(extract(xml(source.encode())))
        assert bool(items) == eligible, name
        cases["M1 " + name] = (expect, any(r["flags"] for r in items))

    numeric("consistent DL", base, False)
    numeric("pooled study blocks", base.replace("<tbody>", "<tbody><tr><td>Cardiac disease</td></tr>"), False)
    numeric("no summary or heterogeneity", base.split("<tr><td>Pooled")[0] + "</tbody></table>", False, False)
    numeric("rounding boundary", base.replace("50.0", "49.9", 1), False)
    numeric("missing study effect", base.replace("0.0000 (−1.9600, 1.9600)", "NA"), False, False)
    numeric("unknown subgroup", base.replace("Trial A", "Subtotal"), False, False)
    numeric("non 95 CI", base.replace("95%", "90%"), False, False)
    numeric("weights", base.replace("50.0", "30.0", 1), True)
    numeric("outside both", base.replace("1.00 (-0.96, 2.96)", "9.00 (8.00, 10.00)"), True)
    numeric("I2 range", base.replace("50.0</td><td>2.000", "130.0</td><td>2.000"), True)
    numeric("I2 mismatch", base.replace("2.000</td>", "10.000</td>"), True)
    numeric("inverted Q mismatch", base.replace("50.0</td><td>2.000", "95.0</td><td>"), True)
    numeric("inverted Q consistent", base.replace("2.000</td>", "</td>"), False)
    ratio = (
        base.replace("IV MD", "OR")
        .replace("0.0000 (−1.9600, 1.9600)", "0.5 [0.25–1.0]")
        .replace("2.0000 (0.0400, 3.9600)", "0.5 [0.25–1.0]")
        .replace("1.00 (-0.96, 2.96)", "0.5 [0.31–0.82]")
        .replace("50.0</td><td>2.000", "0</td><td>0")
    )
    numeric("log scale", ratio, False)
    numeric("reversed OR", ratio.replace("0.5 [0.31–0.82]", "1.5 [1.2–2.0]"), True)
    trial = {
        "pmid": "22",
        "doi": "10.1111/example",
        "pubType": "Retracted Publication; Randomized Controlled Trial",
    }
    citation = """<article><body><table-wrap><caption>Characteristics of included trials</caption><table><tbody>
    <tr><td>Test <xref ref-type="bibr" rid="R2">2</xref></td></tr></tbody></table></table-wrap></body>
    <back><ref-list><ref id="R2"><pub-id pub-id-type="pmid">22</pub-id><pub-id pub-id-type="doi">10.1111/EXAMPLE</pub-id></ref></ref-list></back></article>"""

    def cited(name, source, expect, row=trial):
        _, matches = screen_refs(xml(source.encode()), {"22": row}, {trial["doi"]: "22"})
        cases["M2 " + name] = (expect, any(not m["abstentions"] for m in matches))

    cited("included trial", citation, True)
    cited("DOI only", citation.replace('pmid">22', 'pmid">'), True)
    cited("PMID only", citation.replace('doi">10.1111/EXAMPLE', 'other">'), True)
    cited("unrelated ref", citation.replace('rid="R2"', 'rid="R3"'), False)
    cited("conflicting IDs", citation.replace('pmid">22', 'pmid">23'), False)
    cited("discussed", citation.replace("</body>", "<p>This study was retracted.</p></body>"), False)
    cited("explicit exclusion", citation.replace("included trials", "excluded trials"), False)
    cited(
        "expression of concern", citation, False, dict(trial, pubType="Clinical Trial; Expression of Concern")
    )
    cited("non-trial", citation, False, dict(trial, pubType="Retracted Publication; Editorial"))
    cited("background", citation.replace("Characteristics of included trials", "Prior reviews"), False)
    cited(
        "guideline support",
        citation.replace("Characteristics of included trials", "Evidence profile for recommendation 2"),
        True,
    )
    counts = Counter(
        ("tp" if found else "fn") if expected else ("fp" if found else "tn")
        for expected, found in cases.values()
    )
    stats = {
        "n": len(cases),
        "tp": counts["tp"],
        "tn": counts["tn"],
        "fp": counts["fp"],
        "fn": counts["fn"],
        "seconds": time.monotonic() - start,
        "fixtures": list(cases),
    }
    print(stats)
    save("tests.json", stats)
    assert not [k for k, (a, b) in cases.items() if a != b], cases


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = {f.__name__: f for f in (fetch, scan, test, confirm, log)}
    cli.add_argument("action", choices=commands)
    OUT.mkdir(exist_ok=True, parents=True)
    commands[cli.parse_args().action]()
