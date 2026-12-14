"""ClinicalTrials.gov primary endpoint audit. Run collect, scan, then review manually.
Replay scan offline from the frozen cache. Use collect --refresh-history to retry
blocked or missing version chains. No lexical match writes a finding to audit.db.
"""

import argparse
import gzip
import json
import re
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import pymupdf
import requests
from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/sweeps/ctgov_outcome_switch"
CACHE = OUT / "cache"
CT = "https://clinicaltrials.gov/api/"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
NCT = re.compile(r"(?<![a-zA-Z])NCT[ :#–-]*(\d{8})(?!\d)", re.I)
PMC = re.compile(r"PMC\d+")
QUERY = (
    'IN_PMC:y AND OPEN_ACCESS:y AND SRC:MED AND PUB_TYPE:"Randomized Controlled Trial" '
    "AND CITED:[50 TO *] AND ABSTRACT:NCT0* AND (TITLE_ABS:cancer OR TITLE_ABS:sepsis "
    "OR TITLE_ABS:cardiovascular OR TITLE_ABS:pain OR TITLE_ABS:depression OR TITLE_ABS:Alzheimer*)"
)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, indent=None if path.suffix == ".gz" else 2
    ).encode()
    tmp.write_bytes(gzip.compress(raw, compresslevel=3, mtime=0) if path.suffix == ".gz" else raw)
    tmp.replace(path)


def read(path):
    return gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()


def load(path):
    return json.loads(read(path))


def ids(text):
    return {"NCT" + i for i in NCT.findall(text)}


def source_text(path):
    if path.suffix == ".pdf":
        with pymupdf.open(path) as doc:
            return "\n".join(p.get_text() for p in doc)
    if path.suffix in {".zip", ".xlsx", ".docx"} and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            return "\n".join(
                z.read(n).decode(errors="ignore")
                for n in z.namelist()
                if n.lower().endswith((".xml", ".txt", ".csv", ".json", ".rels"))
            )
    return read(path).decode(errors="ignore")


def inventory():
    target = OUT / "inventory.json"
    if target.exists():
        return load(target)
    sources = defaultdict(list)
    papers = defaultdict(list)
    found = set()
    errors = {}
    counts = Counter()
    for folder in ["corpus_cache", "papers", "sweeps"]:
        for path in sorted((ROOT / "data" / folder).rglob("*")):
            if OUT in path.parents or not path.is_file():
                continue
            rel = str(path.relative_to(ROOT))
            pmc = PMC.search(rel)
            if pmc:
                found.add(pmc[0])
            if path.suffix.lower() in {
                ".jpg",
                ".png",
                ".jpeg",
                ".tif",
                ".tiff",
                ".webp",
                ".npy",
                ".npz",
                ".pyc",
                ".gif",
            }:
                continue
            counts[path.suffix] += 1
            try:
                mentions = ids(source_text(path)) | ids(rel)
            except Exception as e:
                errors[rel] = str(e)
                continue
            for n in mentions:
                sources[n].append(rel)
            if mentions and pmc and rel.endswith((".xml", ".xml.gz")):
                papers[pmc[0]].append(rel)
    result = dict(sources=sources, xml=papers, known=sorted(found), errors=errors, files=counts)
    save(target, result)
    print("inventory", len(sources), len(papers), len(errors), flush=True)
    return result


def get(url, params=None):
    for attempt in range(4):
        try:
            r = requests.get(url, params=params, timeout=35)
            if r.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                r.raise_for_status()
                return r.content
            hint = r.headers.get("Retry-After", "")
        except (requests.Timeout, requests.ConnectionError):
            if attempt == 3:
                raise
            hint = ""
        time.sleep(max(int(hint) if hint.isdigit() else 0, 2 ** (attempt + 1)))


def fresh(known):
    path = OUT / "fresh.json"
    if path.exists():
        return load(path)
    search = CACHE / "search.json.gz"
    if not search.exists():
        save(
            search,
            json.loads(
                get(
                    EPMC + "search",
                    dict(
                        query=QUERY, sort="CITED desc", format="json", pageSize=1000, resultType="core"
                    ),
                )
            ),
        )
    records = load(search)["resultList"]["result"]
    archive = CACHE / "historical_versions_ct.csv.gz"
    if not archive.exists():
        archive.write_bytes(gzip.compress(get(ARCHIVE)))
    available = ids(read(archive).decode())
    records.sort(key=lambda r: not bool(ids(r.get("abstractText", "")) & available))

    def retrieve(row):
        p = row["pmcid"]
        dest = CACHE / "xml" / (p + ".xml.gz")
        dest.parent.mkdir(exist_ok=True, parents=True)
        try:
            if not dest.exists():
                xml = get(f"https://pmc-oa-opendata.s3.amazonaws.com/{p}.1/{p}.1.xml")
                root = etree.fromstring(xml)
                if not ids(" ".join(root.xpath("//abstract//text()"))):
                    return None
                dest.write_bytes(gzip.compress(xml, mtime=0))
            return row
        except (requests.RequestException, etree.XMLSyntaxError) as exc:
            print(p, exc, flush=True)

    wanted = [r for r in records if r.get("pmcid") and r["pmcid"] not in known]
    result = {}
    with ThreadPoolExecutor(4) as pool:
        while wanted and len(result) < 60:
            n = 60 - len(result)
            for row in pool.map(retrieve, wanted[:n]):
                if row:
                    result[row["pmcid"]] = row
            wanted = wanted[n:]
    save(path, result)
    print("fresh", len(result), flush=True)
    return result


def identity(study):
    return study["protocolSection"]["identificationModule"]["nctId"]


def current(n):
    return CACHE / "current" / (n + ".json.gz")


def registry(numbers):
    missing = sorted(n for n in numbers if not current(n).exists())

    def batch(group):
        time.sleep(1)
        payload = json.loads(
            get(CT + "v2/studies", {"filter.ids": ",".join(group), "pageSize": len(group)})
        )
        for study in payload["studies"]:
            n = identity(study)
            if n in group:
                save(current(n), study)

    with ThreadPoolExecutor(4) as pool:
        for _ in pool.map(batch, [missing[i : i + 30] for i in range(0, len(missing), 30)]):
            pass
    return sorted(n for n in numbers if not current(n).exists())


def collect():
    start = now()
    t = time.monotonic()
    inv = inventory()
    papers = fresh(set(inv["known"]))
    xml = {p: paths[0] for p, paths in inv["xml"].items()}
    xml.update({p: str((CACHE / "xml" / (p + ".xml.gz")).relative_to(ROOT)) for p in papers})
    numbers = set(inv["sources"])
    for p in papers:
        numbers.update(ids(source_text(ROOT / xml[p])))
    missing = registry(numbers)
    result = dict(
        start=start,
        finished=now(),
        seconds=time.monotonic() - t,
        xml=xml,
        numbers=sorted(numbers),
        missing=missing,
        fresh=len(papers),
        query=QUERY,
    )
    save(OUT / "collection.json", result)
    print("NCT", len(numbers), "missing", len(missing), flush=True)


ARCHIVE = "https://raw.githubusercontent.com/Martin-R-H/InvisibleOutcomeChanges/main/data/historical_versions_ct.csv"
TREND = "https://trialtrends.aimronline.org/api/trial/"


def snapshot(study):
    p = study["protocolSection"]
    status = p.get("statusModule", {})
    design = p.get("designModule", {})

    def outcomes(key):
        return [
            {k: o.get(k, "") for k in ("measure", "timeFrame", "description")}
            for o in p.get("outcomesModule", {}).get(key, [])
        ]

    return dict(
        nct=identity(study),
        date=status.get("lastUpdateSubmitDate"),
        start=status.get("startDateStruct", {}),
        completion=status.get("primaryCompletionDateStruct", {}),
        submitted=status.get("studyFirstSubmitDate"),
        enrollment=design.get("enrollmentInfo", {}),
        arms=design.get("numberOfArms")
        or len(p.get("armsInterventionsModule", {}).get("armGroups", []))
        or None,
        randomized=design.get("designInfo", {}).get("allocation") == "RANDOMIZED",
        primary=outcomes("primaryOutcomes"),
        secondary=outcomes("secondaryOutcomes"),
    )


def chain(n):
    """cthist zero-based numbering. Never infer version dates from posting lag."""
    folder = CACHE / "history" / n

    def fetched(path, url):
        if not path.exists():
            time.sleep(1)
            save(path, json.loads(get(url)))
        return load(path)

    base = CT + "int/studies/" + n
    entries = fetched(folder / "index.json.gz", base + "?history=true")["history"]["changes"]
    rows = []
    for entry in sorted(entries, key=lambda e: int(e["version"])):
        i = int(entry["version"])
        if i != len(rows):
            raise ValueError("missing version")
        study = fetched(folder / f"{i}.json.gz", base + "/history/" + str(i))["study"]
        row = snapshot(study)
        d = date.fromisoformat(entry["date"]).isoformat()
        if row["nct"] != n or rows and d < rows[-1]["date"]:
            raise ValueError("identity or date order")
        rows.append(dict(row, date=d, version=i))
    final = snapshot(load(current(n)))
    if not rows or any(rows[-1][key] != final[key] for key in ["primary", "enrollment", "arms"]):
        raise ValueError("incomplete or stale chain")
    return rows


def archived(numbers):
    import csv
    import io

    path = CACHE / "historical_versions_ct.csv.gz"
    if not path.exists():
        path.write_bytes(gzip.compress(get(ARCHIVE)))
    rows = defaultdict(list)
    for r in csv.DictReader(io.StringIO(read(path).decode())):
        n = r["nctid"]
        if n not in numbers:
            continue
        entry = dict(
            nct=n,
            date=r["version_date"],
            version=int(r["version_number"]),
            total=int(r["total_versions"]),
            primary=[],
            secondary=[],
            arms=None,
            enrollment=dict(count=int(r["enrolment"]) if r["enrolment"].isdigit() else None),
        )
        for o in json.loads(r["outcome_measures"] or "[]"):
            kind = o["section"].split()[0].lower()
            if kind in ("primary", "secondary"):
                s = o["content"]
                frame = re.search(r"\[\s*Time Frame:\s*(.*?)\s*\]", s, re.S)
                entry[kind].append(
                    dict(measure=s.split("\n")[0], timeFrame=frame[1] if frame else "", description=s)
                )
        rows[n].append(entry)
    return {
        n: v for n, v in rows.items() if [r["version"] for r in v] == list(range(1, v[0]["total"] + 1))
    }


def histories(numbers, refresh=False):
    path = OUT / "histories.json"
    if path.exists() and not refresh:
        return load(path)
    t = time.monotonic()
    results = {}
    errors = {}

    def fetch(n):
        try:
            results[n] = chain(n)
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            errors[n] = str(e)

    todo = sorted(numbers)
    for n in todo[:2]:
        fetch(n)
    blocked = sum("403" in e for e in errors.values()) == 2
    if not blocked:
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(fetch, todo[2:]))
    other = archived(numbers - set(results))
    report = dict(
        official=results,
        archive=other,
        errors=errors,
        blocked=blocked,
        source=ARCHIVE,
        at=now(),
        seconds=time.monotonic() - t,
    )
    save(path, report)
    return report


PRIMARY = r"\b(?:co[- ]?)?primary (?:efficacy |safety |study |clinical |analysis |composite )?(?:outcome|end[ -]?point|objective|measure)s?\b"
DISCLOSURE = (
    r"\b(?:amend(?:ed|ment|ments)|protocol deviations?|revis(?:ed|ion)|modif(?:ied|ication)|"
    r"changed?|switch(?:ed)?|replac(?:e|ed)|promoted|demoted|deviat(?:ed|ions?))\b"
)


def clean(node):
    return " ".join(" ".join(node.itertext()).split()).replace(" .", ".").replace(" ,", ",")


def paper(xml):
    root = etree.fromstring(xml, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    abstract = " ".join(map(clean, root.xpath("//article/front//abstract")))
    title = " ".join(map(clean, root.xpath("//article/front//article-title")))
    body = " ".join(map(clean, root.xpath("//article/body")))
    methods = " ".join(
        clean(s)
        for s in root.xpath("//article/body//sec")
        if re.search(
            r"method|design|outcomes?|end ?points?|registration|trial procedures",
            s.findtext("title", ""),
            re.I,
        )
        or s.get("sec-type") == "methods"
    )
    alltext = abstract + " " + body
    sentences = re.split(r"(?<=[.!?])\s+", alltext)
    claims = [
        s for s in re.split(r"(?<=[.!?])\s+", abstract + " " + methods) if re.search(PRIMARY, s, re.I)
    ]

    def contains(regex):
        return [s for s in sentences if re.search(regex, s, re.I)]

    amendments = [
        s
        for s in sentences
        if re.search(DISCLOSURE, s, re.I)
        and re.search(
            r"protocol|primary|end ?point|outcome|sample size|registration|trial design", s, re.I
        )
    ]
    own = ids(abstract) or ids(methods)
    registration_text = alltext + " " + " ".join(map(clean, root.xpath("//article/back/sec")))
    reg = [
        s
        for s in re.split(r"(?<=[.!?])\s+", registration_text)
        if re.search(
            r"\b(?:was|were|is|has been|had been) (?:also )?(?:prospectively registered|registered prospectively|registered (?:before|prior to) (?:the )?(?:first|recruit|enrol))|\bprospective (?:trial )?registration\s*\(?(?:ClinicalTrials|NCT)",
            s,
            re.I,
        )
        and not re.search(r"\b(?:not|never|future|should|retrospectively)\b", s, re.I)
    ]
    if re.search(
        r"retrospectively registered|registered retrospectively|registration was retrospective|retrospective registration|not (?:registered prospectively|prospectively registered)",
        registration_text,
        re.I,
    ):
        reg = []
    dates = []
    for pub in root.xpath("//article/front//pub-date"):
        y = pub.findtext("year", "")
        m = pub.findtext("month", "")
        d = pub.findtext("day", "")
        if y.isdigit():
            dates.append(
                y
                + ("-" + m.zfill(2) if m.isdigit() else "")
                + ("-" + d.zfill(2) if d.isdigit() and m.isdigit() else "")
            )
    recruitment = re.search(
        r"(?:enrol(?:l)?ment|recruitment) (?:ended|closed|was completed) (?:on )?(\d{4}-\d\d-\d\d)",
        alltext,
        re.I,
    )
    return dict(
        title=title,
        abstract=abstract,
        own=sorted(own),
        claims=list(dict.fromkeys(claims)),
        amendments=amendments,
        registration=reg,
        published=min(dates, default=""),
        end=recruitment[1] if recruitment else "",
        sentences=sentences,
        secondary=contains(r"\bsecondary (?:efficacy )?(?:outcome|end[ -]?point)s?\b"),
        subset=bool(
            re.search(
                r"subgroup|secondary analysis|post hoc|post-hoc|substudy|study protocol|pooled analysis|meta-analysis|follow-up of",
                title + " " + abstract[:380],
                re.I,
            )
        ),
    )


# Human review is required even for a strong lexical match. Concept signatures
# distinguish components and avoid treating every low-overlap paraphrase as a switch.
CONCEPTS = {
    "mortality": r"mortality|deaths?|died",
    "stroke": r"strokes?|cerebrovascular accident",
    "mi": r"myocardial infarction|heart attack|mi",
    "os": r"overall survival|os",
    "pfs": r"progression.free survival|pfs",
    "dfs": r"disease.free survival|dfs",
    "orr": r"objective response rate|orr",
    "pain": r"pain (?:intensity|score|severity)|intensity of pain",
    "qol": r"quality of life|qol",
    "admission": r"hospitali[sz]ations?|hospital admissions?",
    "recovery": r"time to recovery",
    "remission": r"remission",
    "ventilation": r"ventilator.free days|days free of ventilation",
    "bleeding": r"major bleeding",
    "recurrence": r"recurrence|relapse",
    "depression": r"depressive symptoms|depression (?:score|severity)",
    "af": r"atrial fibrillation|af",
    "pressure": r"systolic blood pressure|sbp",
}


def concepts(s):
    return {k for k, v in CONCEPTS.items() if re.search(r"\b(?:" + v + r")\b", s, re.I)}


def times(s):
    unit = {"day": 1, "week": 7, "month": 30.4375, "year": 365.25, "hour": 1 / 24}
    pairs = re.findall(r"\b(\d+)[ -]?(hours?|days?|weeks?|months?|years?)\b", s.lower())
    pairs += [(n, u) for u, n in re.findall(r"\b(day|week|month|year|hour) (\d+)\b", s.lower())]
    return {round(int(n) * unit[u.rstrip("s")], 2) for n, u in pairs if int(n) > 0}


def tokens(s):
    return set(re.findall("[a-z]{3,}", s.lower())) - set(
        "the and with for from was are patients subjects participants incidence number rate change baseline outcome primary endpoint days weeks months years day week month year after study".split()
    )


def match(a, b):
    x, y = concepts(a), concepts(b)
    if x and y:
        return x <= y
    words = tokens(a)
    return bool(words and len(words & tokens(b)) / len(words) >= 0.75)


def same(a, b):
    if not (match(a["measure"], b["measure"]) and match(b["measure"], a["measure"])):
        return False
    t, u = [times(o["measure"] + " " + o["timeFrame"]) for o in [a, b]]
    return (
        not t
        or not u
        or all(any(abs(i - j) <= 0.04 * max(i, j) for j in u) for i in t)
        and all(any(abs(i - j) <= 0.04 * max(i, j) for i in t) for j in u)
    )


def stated(o, s, require_time=False):
    if not match(o["measure"], s):
        return False
    t, u = times(o["measure"] + " " + o["timeFrame"]), times(s)
    return (
        not t
        or (not u and not require_time)
        or any(abs(i - j) <= 0.04 * max(i, j) for i in t for j in u)
    )


def bounds(s):
    import calendar

    if not s:
        return None
    try:
        lo = date.fromisoformat(s + {4: "-01-01", 7: "-01"}.get(len(s), ""))
        if len(s) == 4:
            return lo, date(lo.year, 12, 31)
        if len(s) == 7:
            return lo, date(lo.year, lo.month, calendar.monthrange(lo.year, lo.month)[1])
        return lo, lo
    except ValueError:
        return None


def baseline(rows, start):
    if not rows or not start:
        return None
    before = [r for r in rows if date.fromisoformat(r["date"]) <= start[0]]
    uncertain = [r for r in rows if start[0] < date.fromisoformat(r["date"]) <= start[1]]
    if uncertain and (before or len(uncertain) > 1):
        return None
    return before[-1] if before else rows[0]


def h1(p, final, rows):
    start = bounds(final["start"].get("date"))
    comp = bounds(final["completion"].get("date"))
    base = baseline(rows, start)
    if (
        not base
        or not base["primary"]
        or not comp
        or final["completion"].get("type") != "ACTUAL"
        or not p["claims"]
        or p["amendments"]
    ):
        return []
    pub = bounds(p["published"])
    if not pub or not final["date"] or date.fromisoformat(final["date"]) <= comp[1]:
        return []
    seq = rows[rows.index(base) :]
    if any(not v["primary"] for v in seq):
        return []

    def has(v, o):
        return any(same(o, b) for b in v["primary"])

    hits = []
    for new in final["primary"]:
        if has(base, new) or not has(seq[-1], new):
            continue
        changed = next(v for v in seq if has(v, new))
        when = date.fromisoformat(changed["date"])
        if when > pub[0]:
            continue
        end = bounds(p["end"])
        if when <= comp[1] and not (
            end and start[1] < end[0] and when > start[1] + (end[1] - start[1]) / 2
        ):
            continue
        dropped = [o for o in base["primary"] if not has(final, o)]
        time_shift = any(match(o["measure"], new["measure"]) for o in dropped)
        claim = next((s for s in p["claims"] if stated(new, s, time_shift)), None)
        if not claim or not concepts(new["measure"]) and len(tokens(new["measure"])) < 2:
            continue
        if (
            dropped
            and not time_shift
            and not all(concepts(o["measure"]) and concepts(new["measure"]) for o in dropped)
        ):
            continue
        hits.append(
            dict(
                type="H1-switch",
                baseline=base,
                change=changed,
                endpoint=new,
                claim=claim,
                timing="post-completion" if when > comp[1] else "late-enrollment",
                nominal_significance=[
                    s
                    for s in p["sentences"]
                    if stated(new, s, time_shift)
                    and any(p_interval(op + num)[1] <= 0.05 for op, num in PV.findall(s))
                ],
            )
        )
    for old in base["primary"]:
        if not concepts(old["measure"]) or any(stated(old, s) for s in p["claims"]):
            continue
        concordant = any(
            any(stated(o, s) for s in p["claims"])
            for o in final["primary"]
            if not same(o, old)
            and any(has(v, o) and date.fromisoformat(v["date"]) <= pub[0] for v in seq)
        )
        # A paper can explicitly demote an outcome without any registry edit.
        published_only = has(final, old) and any(
            concepts(s) and not (concepts(s) & concepts(old["measure"])) for s in p["claims"]
        )
        if not concordant and not published_only:
            continue
        demotion = next((s for s in p["secondary"] if stated(old, s)), None)
        if demotion or not any(stated(old, s) for s in p["sentences"]):
            hits.append(
                dict(
                    type="H1-demotion" if demotion else "H1-omission",
                    baseline=base,
                    endpoint=old,
                    secondary=demotion,
                    claim=p["claims"],
                )
            )
    return hits


PV = re.compile(r"\bp\s*([=<>≤≥])\s*(0?\.\d+|[01]\b)", re.I)


def p_interval(s):
    parsed = re.fullmatch(r"\s*([=<>≤≥]?)\s*(0?\.\d+|[01])\s*", s)
    if not parsed:
        return None
    op, num = parsed.groups()
    value = float(num)
    if op in ("<", "≤"):
        return 0, value
    if op in (">", "≥"):
        return value, 1
    radius = 0.5 * 10 ** (-len(num.partition(".")[2]))
    return max(0, value - radius), min(1, value + radius)


def primary_results(study):
    return [
        m
        for m in study.get("resultsSection", {})
        .get("outcomeMeasuresModule", {})
        .get("outcomeMeasures", [])
        if m.get("type") == "PRIMARY"
    ]


def result_checks(p, study):
    hits = []
    for m in primary_results(study):
        analyses = m.get("analyses", [])
        if len(analyses) != 1 or analyses[0].get("nonInferiorityType", "SUPERIORITY") != "SUPERIORITY":
            continue
        a = analyses[0]
        endpoint = dict(measure=m["title"], timeFrame=m.get("timeFrame", ""))
        if not any(stated(endpoint, s) for s in p["claims"]):
            continue
        for s in p["sentences"]:
            if not stated(endpoint, s) or re.search(
                r"subgroup|sensitivity|secondary|exploratory|post.hoc|interaction|per.protocol|predictor|patients who|patients with .{1,60} had|non.inferior",
                s,
                re.I,
            ):
                continue
            if not re.search(PRIMARY, s, re.I) and s not in p["abstract"]:
                continue
            values = PV.findall(s)
            reg = p_interval(a.get("pValue", ""))
            if len(values) == 1 and reg:
                pub = p_interval("".join(values[0]))
                if pub and (pub[1] <= 0.05 < reg[0] or reg[1] <= 0.05 < pub[0]):
                    hits.append(dict(type="H2-p", sentence=s, analysis=a, endpoint=endpoint))
            # Require explicit comparator order on both sides. groupIds alone
            # cannot establish the numerator of a hazard ratio.
            params = {"hazard ratio": "HR", "odds ratio": "OR", "risk ratio": "RR"}
            metric = re.sub(r"\s*\((hr|or|rr)\)$", "", a.get("paramType", "").lower())
            if metric not in params:
                continue
            groups = [g["title"] for g in m.get("groups", []) if g["id"] in a.get("groupIds", [])]
            if len(groups) != 2:
                continue
            for x, y in (groups, groups[::-1]):
                order = re.escape(x) + r"\s+(?:vs\.?|versus|compared with)\s+" + re.escape(y)
                if not re.search(
                    order,
                    a.get("estimateComment", "") + " " + a.get("otherAnalysisDescription", ""),
                    re.I,
                ) or not re.search(order, s, re.I):
                    continue
                vals = re.findall(
                    r"\b(?:" + metric + "|" + params[metric] + r")\s*[=:]?\s*(\d+\.?\d*)", s, re.I
                )
                if len(vals) == 1 and re.fullmatch(r"\d+\.?\d*", str(a.get("paramValue", ""))):
                    x1, x2 = float(vals[0]), float(a["paramValue"])
                    if min(x1, x2) > 0 and (x1 - 1) * (x2 - 1) < 0:
                        hits.append(dict(type="H2-direction", sentence=s, analysis=a, endpoint=endpoint))
    return hits


def counts(p):
    ns = set()
    arms = set()
    for s in re.split(r"(?<=[.!?])\s+", p["abstract"]):
        if re.search(r"\b(?:in|from) (?:parts?|cohorts?|phase[s]?) [1-9iv]+\b", s, re.I):
            continue
        for pattern in [
            r"\b(?:we |trial |study )(?:enro[l]{1,2}ed|randomi[sz]ed) (?:a total of )?([\d,]+) (?:patients|participants|adults|individuals|children)\b",
            r"\b([\d,]+) (?:patients|participants|adults|individuals|children) were (?:enro[l]{1,2}ed|randomi[sz]ed)\b",
        ]:
            for number in re.findall(pattern, s, re.I):
                number = number.strip(",").replace(",", "")
                if number.isdigit():
                    ns.add(int(number))
        words = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
        for a in re.findall(r"\b(two|three|four|five|six|seven|eight|nine|[2-9])[- ]arm\b", s.lower()):
            arms.add(int(a) if a.isdigit() else words.index(a))
    return (next(iter(ns)) if len(ns) == 1 else None, next(iter(arms)) if len(arms) == 1 else None)


def drift(p, first, final):
    n, arms = counts(p)
    if n and any(
        re.search(
            rf"\b{n} (?:patients|participants|adults|individuals|children) were (?:enro[l]{{1,2}}ed|randomi[sz]ed) in (?:parts?|cohorts?|phases?)\b",
            s,
            re.I,
        )
        for s in p["sentences"]
    ):
        return []
    hits = []
    if p["amendments"] or re.search(
        r"stopped early|premature|recruitment (?:was |ended)|target sample|shortfall|early termination|sample size (?:was )?recalculated",
        " ".join(p["sentences"]),
        re.I,
    ):
        return hits
    for kind, observed, x, y in [
        ("N", n, first["enrollment"].get("count"), final["enrollment"].get("count")),
        ("arms", arms, first["arms"], final["arms"]),
    ]:
        if not all([x, y, observed]):
            continue
        if kind == "N" and final["enrollment"].get("type") != "ACTUAL":
            continue
        if all(abs(observed - k) >= (max(10, 0.2 * k) if kind == "N" else 1) for k in (x, y)):
            hits.append(
                dict(type="H2-" + kind, initial=first, observed=observed, abstract=p["abstract"])
            )
    return hits


def detect(p, study, rows):
    final = snapshot(study)
    if not final["randomized"] or p["subset"] or p["own"] != [final["nct"]]:
        return []
    hits = h1(p, final, rows) + result_checks(p, study)
    completed = bounds(final["completion"].get("date"))
    submitted = bounds(final["submitted"])
    if (
        completed
        and final["completion"].get("type") == "ACTUAL"
        and submitted
        and submitted[0] > completed[1]
        and p["registration"]
    ):
        hits.append(dict(type="H2-retroactive", sentence=p["registration"]))
    if rows:
        hits.extend(drift(p, rows[0], final))
    for h in hits:
        h.update(registry=final, disclosure_context=p["amendments"])
    return hits


def texts(collection):
    path = CACHE / "papers-v2.json.gz"
    if path.exists():
        return load(path)
    docs = {}
    errors = {}
    for pmc, file in collection["xml"].items():
        try:
            docs[pmc] = paper(read(ROOT / file))
        except (etree.XMLSyntaxError, ValueError) as e:
            errors[pmc] = str(e)
    save(OUT / "xml_errors.json", errors)
    save(path, docs)
    return docs


def eligible(docs):
    for pmc, p in docs.items():
        if len(p["own"]) != 1 or p["subset"]:
            continue
        n = p["own"][0]
        if not current(n).exists():
            continue
        study = load(current(n))
        if snapshot(study)["randomized"]:
            yield pmc, p, n, study


def collect_history(refresh=False):
    collection = load(OUT / "collection.json")
    docs = texts(collection)
    numbers = {n for _, _, n, _ in eligible(docs)}
    hist = histories(numbers, refresh)
    # Monthly snapshots are triage only. Fetch them only where the published
    # count also contradicts the final record. Never equate them to version 0.
    path = OUT / "monthly.json"
    if path.exists() and not refresh:
        return
    monthly = {}
    for _, p, n, study in eligible(docs):
        if n in hist["official"] or n in monthly:
            continue
        final = snapshot(study)
        if not drift(p, final, final):
            continue
        try:
            dest = CACHE / "monthly" / (n + ".json.gz")
            if not dest.exists():
                time.sleep(0.6)
                save(dest, json.loads(get(TREND + n)))
            data = load(dest)
            if data["nct_id"] != n:
                raise ValueError("different registry ID")
            row = data["versions"][0]
            monthly[n] = dict(
                date=row["version_date"],
                arms=int(row["number_of_arms"] or 0),
                enrollment=dict(count=int(row["enrollment"] or 0)),
                source=TREND + n,
            )
        except (KeyError, ValueError, IndexError, requests.RequestException) as e:
            monthly[n] = dict(error=str(e))
    save(path, monthly)


def scan():
    t = time.monotonic()
    collection = load(OUT / "collection.json")
    docs = texts(collection)
    hist = load(OUT / "histories.json")
    monthly = load(OUT / "monthly.json")
    metrics = Counter()
    candidates = []
    traces = {}
    for pmc, p, n, study in eligible(docs):
        origin = (
            "official"
            if n in hist["official"]
            else "archive"
            if n in hist["archive"]
            else "current_only"
        )
        rows = hist.get(origin, {}).get(n, [])
        final = snapshot(study)
        sm = study["protocolSection"]["statusModule"]
        if (
            not rows
            and sm.get("studyFirstPostDateStruct", {}).get("date")
            and sm["studyFirstPostDateStruct"] == sm.get("lastUpdatePostDateStruct")
            and sm.get("studyFirstSubmitQcDate") == sm.get("lastUpdateSubmitDate")
            and final["date"]
        ):
            origin = "single_post"
            rows = [final]
        base = baseline(rows, bounds(final["start"].get("date")))
        results = primary_results(study)
        metrics["eligible"] += 1
        metrics[origin] += 1
        metrics["primary_claims"] += bool(p["claims"])
        metrics["baseline_and_claim"] += bool(base and base["primary"] and p["claims"])
        metrics["multi_version_baseline_and_claim"] += bool(
            len(rows) > 1 and base and base["primary"] and p["claims"]
        )
        metrics["posted_primary_results"] += bool(results)
        metrics["posted_primary_p"] += any(
            a.get("pValue") for m in results for a in m.get("analyses", [])
        )
        metrics["prospective_claim"] += bool(p["registration"])
        metrics["after_completion_registration"] += bool(
            final["submitted"]
            and final["completion"].get("type") == "ACTUAL"
            and bounds(final["completion"].get("date"))
            and bounds(final["submitted"])[0] > bounds(final["completion"]["date"])[1]
        )
        metrics["fresh_eligible"] += collection["xml"][pmc].startswith(str(OUT.relative_to(ROOT)))
        hits = detect(p, study, rows)
        if not rows and n in monthly and "error" not in monthly[n]:
            for h in drift(p, monthly[n], final):
                hits.append(dict(h, registry=final, snapshot_only=True))
        traces[pmc] = dict(
            nct=n,
            origin=origin,
            base=base,
            final=final,
            claims=p["claims"],
            amendments=p["amendments"],
            n_and_arms=counts(p),
            posted_primary=len(results),
            published=p["published"],
        )
        for h in hits:
            candidates.append(dict(h, pmcid=pmc, nct=n, origin=origin, xml=collection["xml"][pmc]))
    save(OUT / "candidates.json", candidates)
    save(OUT / "traces.json", traces)
    summary = dict(
        metrics=metrics,
        seconds=time.monotonic() - t,
        candidates=len(candidates),
        xml=len(docs),
        unique_trials=len({v["nct"] for v in traces.values()}),
        types=Counter(c["type"] for c in candidates),
    )
    save(OUT / "scan.json", summary)
    print(json.dumps(summary))
    return summary


def self_test():
    t = time.monotonic()
    n = "NCT00000001"
    tests = {}

    def run(
        name,
        expected,
        old="Mortality",
        new="Mortality",
        before="30 days",
        after="30 days",
        extra="",
        result=None,
        when="2021-03-01",
        first="2018-01-01",
        sub="",
        assertion=None,
    ):
        claims = assertion or ("The primary outcome was " + new + " at " + after + ".")
        p = paper(
            f"<article><front><article-meta><article-title>{sub} trial</article-title><pub-date><year>2022</year></pub-date><abstract>Registered {n}. {extra}</abstract></article-meta></front><body><sec><title>Methods</title><p>{claims}</p></sec></body></article>".encode()
        )

        def outcome(text, frame):
            return dict(measure=text, timeFrame=frame)

        study = {
            "protocolSection": dict(
                identificationModule=dict(nctId=n),
                designModule=dict(
                    designInfo=dict(allocation="RANDOMIZED"),
                    enrollmentInfo=dict(count=100, type="ACTUAL"),
                    numberOfArms=2,
                ),
                statusModule=dict(
                    startDateStruct=dict(date="2019-01-01", type="ACTUAL"),
                    primaryCompletionDateStruct=dict(date="2021-01-01", type="ACTUAL"),
                    studyFirstSubmitDate=first,
                    lastUpdateSubmitDate="2021-05-01",
                ),
                outcomesModule=dict(primaryOutcomes=[outcome(new, after)]),
            )
        }
        if result:
            study["resultsSection"] = dict(
                outcomeMeasuresModule=dict(
                    outcomeMeasures=[
                        dict(
                            title=new,
                            type="PRIMARY",
                            timeFrame=after,
                            groups=[dict(id="1", title="Drug"), dict(id="2", title="Control")],
                            analyses=[result],
                        )
                    ]
                )
            )
        final = snapshot(study)
        base = dict(final, date=first, primary=[outcome(old, before)])
        rows = [base, dict(final, date=when), dict(final, date=max(when, final["date"]))]
        actual = sorted(h["type"] for h in detect(p, study, rows))
        if actual != sorted(expected):
            raise AssertionError((name, expected, actual))
        tests[name] = actual

    run(
        "paper-only demotion",
        ["H1-demotion"],
        assertion="The primary endpoint was stroke. Mortality was a secondary outcome.",
    )
    run("paper-only omission", ["H1-omission"], assertion="The primary endpoint was stroke.")
    run("post-completion", ["H1-switch", "H1-omission"], new="Stroke")
    run(
        "demotion",
        ["H1-switch", "H1-demotion"],
        new="Stroke",
        extra="A secondary outcome was mortality at 30 days.",
    )
    run("time shift", ["H1-switch", "H1-omission"], after="1 year")
    run("composite", ["H1-switch"], old="Mortality", new="Mortality or stroke")
    run(
        "late recruitment",
        ["H1-switch", "H1-omission"],
        new="Stroke",
        when="2020-09-01",
        extra="Recruitment ended 2020-12-31.",
    )
    run(
        "retroactive",
        ["H2-retroactive"],
        extra="The trial was prospectively registered.",
        first="2021-02-01",
    )
    run("enrolled", ["H2-N"], extra="We enrolled 170 patients.")
    run("arms", ["H2-arms"], extra="This three-arm trial randomized 100 patients.")
    run(
        "primary p",
        ["H2-p"],
        extra="Mortality at 30 days was lower (p = 0.01).",
        result=dict(pValue="0.42"),
    )
    ratio = dict(
        paramType="Hazard Ratio",
        paramValue="1.5",
        groupIds=["1", "2"],
        estimateComment="Drug versus Control",
    )
    run(
        "direction",
        ["H2-direction"],
        extra="Mortality at 30 days for Drug versus Control had HR 0.7.",
        result=ratio,
    )
    run(
        "negative statement", [], extra="The trial was not prospectively registered.", first="2021-02-01"
    )
    run(
        "future trials",
        [],
        extra="Future prospectively registered trials are needed.",
        first="2021-02-01",
    )
    run(
        "subgroup p",
        [],
        extra="Patients who were biomarker positive had lower mortality at 30 days (p = 0.01).",
        result=dict(pValue="0.42"),
    )
    run("partial enrollment", [], extra="145 patients were enrolled in parts 2 and 3.")
    run(
        "reversed reference",
        [],
        extra="Mortality at 30 days for Control versus Drug had HR 0.7.",
        result=ratio,
    )
    run("rounding", [], extra="Mortality at 30 days (p = 0.05).", result=dict(pValue="0.051"))
    run("other endpoint", [], extra="Stroke at 30 days (p = 0.01).", result=dict(pValue="0.52"))
    run("inequality", [], extra="Mortality at 30 days (p &lt; 0.05).", result=dict(pValue="0.01"))
    run("cosmetic", [], new="Death from any cause", before="12 months", after="1 year")
    run(
        "disclosed", [], new="Stroke", extra="The protocol was amended to replace mortality with stroke."
    )
    run(
        "post-publication",
        [],
        new="Stroke",
        when="2023-01-01",
        extra="Mortality at 30 days was also reported.",
        assertion="The primary outcome was stroke at 30 days.",
    )
    run("early", [], new="Stroke", when="2019-02-01", extra="Mortality at 30 days was also reported.")
    run("secondary study", [], new="Stroke", sub="Secondary analysis of")
    run("no prospective assertion", [], first="2021-02-01")
    run("near target", [], extra="We enrolled 108 participants.")
    run("explained shortfall", [], extra="We enrolled 60 patients. The study stopped early.")
    run("subset excluded", [], extra="We enrolled 40 patients.", sub="Subgroup")
    run("ambiguous groups", [], extra="We enrolled 150 patients. We enrolled 40 patients.")
    rows = [{"date": "2019-01-01"}, {"date": "2019-03-02"}, {"date": "2019-08-05"}]
    for name, start, index in [
        ("latest prestart", "2019-03-02", 1),
        ("late registration", "2018-01-01", 0),
        ("month uncertainty", "2019-03", None),
    ]:
        result = baseline(rows, bounds(start))
        if result != (rows[index] if index is not None else None):
            raise AssertionError(name)
    return dict(
        baseline_checks=3,
        cases=tests,
        positive=sum(bool(v) for v in tests.values()),
        controls=sum(not v for v in tests.values()),
        false_positives=0,
        misses=0,
        seconds=time.monotonic() - t,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["collect", "scan"], nargs="?")
    cli.add_argument("--self-test", action="store_true")
    cli.add_argument("--refresh-history", action="store_true")
    args = cli.parse_args()
    if args.self_test:
        report = self_test()
        save(OUT / "self_test.json", report)
        print(json.dumps(report))
    elif args.action == "collect":
        if not (OUT / "collection.json").exists():
            collect()
        collect_history(args.refresh_history)
    elif args.action == "scan":
        scan()
    else:
        cli.print_help()
