"""Clinical closure screens. Run from workspace root. No automatic promotion."""

import concurrent.futures
import gzip
import hashlib
import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from decimal import Decimal as D
from pathlib import Path

import requests
from lxml import etree as ET

OUT = Path("data/sweeps/composite_change_gate_w17")
PMC = re.compile(r"PMC\d+", re.IGNORECASE)
S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
TOPICS = {
    "Alzheimer": '"CDR-SB" OR "ADAS-Cog"',
    "Parkinson": '"UPDRS" OR "MDS-UPDRS"',
    "Psychiatry": '"PANSS" OR ("HADS" AND depression)',
    "Pain": '"WOMAC" OR ("HADS" AND pain)',
    "Oncology/cardiology": '("hierarchical testing" OR "gatekeeping" OR "fixed-sequence" OR "HADS") AND (cancer OR carcinoma OR cardiovascular OR cardiac OR heart OR oncology)',
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def save(name, x):
    (OUT / name).write_text(
        json.dumps(x, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    )


def paths():
    for base in ["data/papers", "data/sweeps"]:
        for d, dirs, files in os.walk(base):
            if Path(d) == OUT:
                dirs.clear()
                continue
            dirs.sort()
            for f in sorted(files):
                yield Path(d) / f


def fetch(url, **params):
    for attempt in range(4):
        try:
            r = requests.get(url, params=params, timeout=25)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if attempt == 3 or (
                e.response is not None and e.response.status_code in (403, 404)
            ):
                raise
            time.sleep(2**attempt)


def eutils(method, **params):
    time.sleep(0.45)
    return fetch(
        f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/{method}.fcgi",
        db="pubmed",
        retmode="json",
        **params,
    ).json()


def parse(b):
    return ET.fromstring(b, ET.XMLParser(resolve_entities=False, no_network=True))


def plain(e):
    return " ".join("".join(e.itertext()).split()) if e is not None else ""


def download(r):
    try:
        version = r["pmcid"] + ".1"
        url = S3 + version + "/" + version + ".xml"
        b = fetch(url).content
        root = parse(b)
        if root.get("article-type") != "research-article" or not root.findall("body"):
            return
        ids = {
            a.get("pub-id-type"): plain(a).lower()
            for a in root.findall("front/article-meta/article-id")
        }
        if ids.get("doi") != r["doi"].lower() or ids.get("pmid") != r["pmid"]:
            return
        cr = fetch("https://api.crossref.org/works/" + r["doi"]).json()["message"]
        if cr["DOI"].lower() != r["doi"].lower() or cr["is-referenced-by-count"] < 40:
            return
        return dict(
            r,
            url=url,
            sha256=sha(b),
            citations=cr["is-referenced-by-count"],
            indexed=cr["indexed"]["date-time"],
        ), b
    except (requests.RequestException, ET.Error, KeyError, ValueError) as e:
        print(r["pmcid"], str(e)[:140], flush=True)


def discover():
    OUT.mkdir(exist_ok=True)
    dest = OUT / "fresh"
    dest.mkdir(exist_ok=True)
    prior = OUT / "prior.json"
    if not prior.exists():
        known = {m.upper() for f in paths() for m in PMC.findall(str(f))}
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as c:
            for field, t in [
                ("pmcid", "papers"),
                ("pmcid", "mission_queue"),
                ("paper_id", "scanner_hits"),
            ]:
                for key, doi in c.execute(f"select {field},doi from {t}"):
                    known.update(PMC.findall(str(key).upper()))
                    if doi:
                        known.add(doi.lower())
        save("prior.json", sorted(known))
    known = set(json.loads(prior.read_text()))
    selected = [json.loads(f.read_text()) for f in sorted(dest.glob("*/metadata.json"))]
    for r in selected:
        known.update([r["pmcid"], r["doi"].lower()])
    for goal in (16, 80):
        for topic, query in TOPICS.items():

            def enough(topic=topic, goal=goal):
                return (
                    len(selected) >= 80
                    or sum(x["topic"] == topic for x in selected) >= goal
                )

            if enough():
                continue
            term = f'({query}) AND randomized AND randomized controlled trial[pt] AND "pubmed pmc"[sb] AND 2000:2024[dp]'
            ids = eutils("esearch", term=term, retmax=1200, sort="relevance")[
                "esearchresult"
            ]["idlist"]
            print(topic, len(ids), flush=True)
            for start in range(0, len(ids), 80):
                if enough():
                    break
                batch = ids[start : start + 80]
                info = eutils("esummary", id=",".join(batch))["result"]
                records = []
                for uid in batch:
                    meta = info[uid]
                    a = {d["idtype"]: d["value"] for d in meta["articleids"]}
                    if (
                        a.get("pmc")
                        and a["pmc"] not in known
                        and a.get("doi")
                        and a["doi"].lower() not in known
                        and "Randomized Controlled Trial" in meta["pubtype"]
                    ):
                        records.append(
                            {
                                "pmid": uid,
                                "pmcid": a["pmc"],
                                "doi": a["doi"],
                                "title": meta["title"],
                                "topic": topic,
                                "query": term,
                                "journal": meta["source"],
                                "year": meta["pubdate"][:4],
                                "pubtype": meta["pubtype"],
                            }
                        )
                links = {}
                for i in range(0, len(records), 30):
                    data = eutils(
                        "elink",
                        dbfrom="pubmed",
                        linkname="pubmed_pubmed_citedin",
                        id=[x["pmid"] for x in records[i : i + 30]],
                    )
                    for link in data["linksets"]:
                        links[link["ids"][0]] = sum(
                            len(d["links"]) for d in link.get("linksetdbs", [])
                        )
                for r in records:
                    r["citedin"] = links.get(r["pmid"], 0)
                candidates = sorted(
                    [r for r in records if r["citedin"] >= 12],
                    key=lambda r: -r["citedin"],
                )
                print(start, len(records), len(candidates), flush=True)
                with concurrent.futures.ThreadPoolExecutor(4) as pool:
                    for i in range(0, len(candidates), 5):
                        if enough():
                            break
                        for result in pool.map(download, candidates[i : i + 5]):
                            if not result:
                                continue
                            r, b = result
                            if r["pmcid"] in known or r["doi"].lower() in known:
                                continue
                            folder = dest / r["pmcid"]
                            folder.mkdir(exist_ok=True)
                            (folder / Path(r["url"]).name).write_bytes(b)
                            save(folder.relative_to(OUT) / "metadata.json", r)
                            known.update([r["pmcid"], r["doi"].lower()])
                            selected.append(r)
                            print(len(selected), r["pmcid"], r["citations"], flush=True)
                            if enough():
                                break
    save("discovery.json", sorted(selected, key=lambda r: r["pmcid"]))


SCALE = r"\b(?:panss|hads|dass(?:[ -]?21)?|womac|bpi|cdr(?:[ -]?sb)?|(?:mds[ -]?)?updrs|adas[ -]?cog(?:11)?|gcs|sofa|nihss|mayo)\b"
DELTA = r"\b(?:changes?|differences?|delta|diff\.?|improvement)\b|[Δδ∆]"
GATE = r"hierarch|gate[ -]?keep|fixed[ -]?sequen|only if|sequential testing"


def norm(s):
    return " ".join(s.lower().translate(str.maketrans("−–—‐‑", "-----")).split())


def grid(table):
    """Logical 1-based coordinates after expanding JATS spans, retaining source rows."""
    cells = {}
    head = 0
    rows = table.findall(".//tr")
    for i, row in enumerate(rows):
        col = 0
        if row.getparent().tag == "thead" or all(x.tag == "th" for x in row):
            head = i + 1
        for x in row:
            if x.tag not in ("th", "td"):
                continue
            while (i, col) in cells:
                col += 1
            value = plain(x)
            try:
                h, w = int(x.get("rowspan", "1")), int(x.get("colspan", "1"))
            except ValueError:
                return [], 0
            if not (1 <= w <= 128 and 1 <= h <= len(rows) and col + w <= 256):
                return [], 0
            for y in range(i, i + h):
                for z in range(col, col + w):
                    if (y, z) in cells:
                        return [], 0
                    cells[y, z] = value
            col += w
    size = max((z + 1 for _, z in cells), default=0)
    if any((i, z) not in cells for i in range(head) for z in range(size)):
        return [], 0
    return [
        [cells.get((i, z), "") for z in range(size)] for i in range(len(rows))
    ], head


def extract(root):
    if root.tag.startswith("{"):
        ns = root.tag.partition("}")[0] + "}"
        for x in root.iter():
            if isinstance(x.tag, str):
                x.tag = x.tag.removeprefix(ns)
    ids = {
        a.get("pub-id-type"): plain(a)
        for a in root.findall("front/article-meta/article-id")
    }
    pmc = ids.get("pmc") or ids.get("pmcid") or ids.get("pmcaid", "")
    if pmc.isdigit():
        pmc = "PMC" + pmc
    body = root.find("body")
    tables = []
    methods = []
    results = []
    wraps = root.findall(".//table-wrap")
    for n, w in enumerate(wraps, 1):
        s = norm(" ".join(w.itertext()))
        if not re.search(SCALE + "|" + DELTA, s):
            continue
        for j, table in enumerate(w.findall(".//table"), 1):
            rows, head = grid(table)
            if rows:
                tables.append(
                    {
                        "label": plain(w.find("label")),
                        "id": w.get("id"),
                        "index": [n, j],
                        "caption": plain(w.find("caption")),
                        "foot": plain(w.find("table-wrap-foot")),
                        "rows": rows,
                        "head": head,
                    }
                )
    bodytext = norm(" ".join(body.itertext())) if body is not None else ""
    roster = [
        x[0]
        for x in re.finditer(
            r"\ball (?:\d+ )?(?:participants|patients|subjects) completed (?:the study|both visits|both assessments|all assessments|all visits|the trial)(?: and were included in the analysis)?\b|\bno (?:participants|patients|subjects) were lost to follow-up\b",
            bodytext,
        )
    ]
    if body is not None and re.search(GATE, bodytext):
        for sec in body.iter("sec"):
            name = plain(sec.find("title"))
            kind = norm(name + " " + sec.get("sec-type", ""))
            if re.search(
                "methods?|statistic|analysis plan|multiplicity|testing procedure", kind
            ):
                dest = methods
            elif re.search("results?|findings|efficacy|outcomes?", kind):
                dest = results
            else:
                continue
            for i, p in enumerate(sec.findall(".//p"), 1):
                text = plain(p)
                if dest is methods and not re.search(
                    GATE + "|alpha|α|significance level|" + CAVEAT + "|" + COMPLEX,
                    norm(text),
                ):
                    continue
                dest.append([name, i, text])
        if not methods or not any(re.search(GATE, norm(x[2])) for x in methods):
            methods = []
            results = []
    return {
        "pmcid": pmc,
        "doi": ids.get("doi", ""),
        "tables": tables,
        "roster": roster,
        "methods": methods,
        "results": results,
        "gate_caveat": bool(methods and re.search(CAVEAT, bodytext)),
        "wraps": len(wraps),
    }


def xml_bytes(f):
    b = f.read_bytes()
    return gzip.decompress(b) if b.startswith(b"\x1f\x8b") else b


def read_file(f):
    entry = {"path": str(f)}
    try:
        b = xml_bytes(f)
        key = entry["sha256"] = sha(b)
        root = parse(b)
        name = ET.QName(root).localname
        if name not in ("article", "pmc-articleset"):
            entry["status"] = "other:" + root.tag
            return entry, []
        articles = [root] if name == "article" else root.findall("article")
        docs = [dict(extract(r), path=str(f), sha256=key) for r in articles]
        entry.update(
            status="article",
            pmcid=[a["pmcid"] for a in docs],
            doi=[a["doi"] for a in docs],
        )
        return entry, docs
    except (ET.Error, OSError, EOFError) as e:
        entry.update(status="error", error=str(e)[:200])
        return entry, []


def prepare(replay=False):
    start = time.perf_counter()
    if replay:
        files = [
            Path(x["path"]) for x in json.loads((OUT / "inventory.json").read_text())
        ]
    else:
        files = sorted(
            [
                f
                for f in paths()
                if f.name.lower().endswith(
                    (".xml", ".jats", ".nxml", ".xml.gz", ".jats.gz", ".nxml.gz")
                )
            ]
            + list(OUT.glob("*/*/*.xml"))
        )
    seen = set()
    inventory = []
    output = "replay.jsonl.gz" if replay else "extract.jsonl.gz"
    with (
        gzip.open(OUT / output, "wt", compresslevel=3) as stream,
        concurrent.futures.ProcessPoolExecutor(5) as pool,
    ):
        for entry, docs in pool.map(read_file, files, chunksize=24):
            inventory.append(entry)
            if entry.get("sha256") in seen:
                entry["status"] = "duplicate"
                continue
            if "sha256" in entry:
                seen.add(entry["sha256"])
            for a in docs:
                print(json.dumps(a, ensure_ascii=False), file=stream)
    if replay:
        assert sha(gzip.decompress((OUT / output).read_bytes())) == sha(
            gzip.decompress((OUT / "extract.jsonl.gz").read_bytes())
        )
        assert inventory == json.loads((OUT / "inventory.json").read_text())
    else:
        save("inventory.json", inventory)
    save(
        "preparation" + ("_replay" if replay else "") + ".json",
        {
            "paths": len(files),
            "seconds": time.perf_counter() - start,
            "status": Counter(i["status"] for i in inventory),
        },
    )


# Canonical full, unweighted versions only. Ambiguous versions require an explicit sum.
SCALES = {
    "panss": (
        "positive(?: symptoms?)?",
        "negative(?: symptoms?)?",
        "general(?: psychopathology)?",
    ),
    "hads": ("anxiety|a", "depression|d"),
    "dass-21": ("depression", "anxiety", "stress"),
    "womac": ("pain", "stiffness", "physical function|function"),
    "bpi": ("worst pain", "least pain", "average pain", "pain (?:now|right now)"),
    "bpi interference": (
        "general activity",
        "mood",
        "walking ability",
        "normal work",
        "relations with (?:other people|others)",
        "sleep",
        "enjoyment of life",
    ),
    "cdr-sb": (
        "memory",
        "orientation",
        "judg(?:e)?ment and problem solving",
        "community affairs",
        "home and hobbies",
        "personal care",
    ),
    "updrs": ("part (?:i|1)", "part (?:ii|2)", "part (?:iii|3)", "part (?:iv|4)"),
    "adas-cog": (
        "word recall",
        "commands",
        "constructional praxis",
        "delayed word recognition|word recognition",
        "naming (?:objects and fingers|objects)",
        "ideational praxis",
        "orientation",
        "remembering test instructions",
        "spoken language ability",
        "word finding difficulty",
        "comprehension(?: of spoken language)?",
    ),
    "gcs": (
        "eye(?: opening| response)?",
        "verbal(?: response)?",
        "motor(?: response)?",
    ),
    "sofa": (
        "respirat(?:ion|ory)",
        "coagulation",
        "liver|hepatic",
        "cardiovascular",
        "central nervous system|cns",
        "renal|kidney",
    ),
    "nihss": (
        "level of consciousness|1a",
        "loc questions|1b",
        "loc commands|1c",
        "best gaze|2",
        "visual|3",
        "facial palsy|4",
        "left arm|5a",
        "right arm|5b",
        "left leg|6a",
        "right leg|6b",
        "limb ataxia|7",
        "sensory|8",
        "best language|9",
        "dysarthria|10",
        "extinction and inattention|11",
    ),
    "mayo": (
        "stool frequency",
        "rectal bleeding",
        "endoscop(?:y|ic findings)",
        "physician'?s? global assessment",
    ),
}
BAD = r"\b(?:medians?|iqr|interquartile|quartiles?|percentiles?|adjusted|ancova|least[ -]?squares?|lsm|ls[ -]?means?|estimated marginal|model[ -]?based|mean ranks?|geometric|mixed[ -]?effects?|mmrm|imput\w*|locf|itt|intention[ -]to[ -]treat|per[ -]protocol|missing data|dropouts?|attrition|prorat\w*|normaliz\w*|normalis\w*|weighted|standardized|transformed|relative change|percent(?:age)? change|change ratio|truncat\w*)\b|%\s*change|change\s*%"
SE = r"\b(?:se|sem|s\.e\.m|s\.e|standard errors?|ci|confidence intervals?)\b"
SD = r"\b(?:sd|s\.d|standard deviations?)\b"
COMPLETE = r"\b(?:complete[ -]cases?|paired (?:observations|data|samples?|participants|measurements|analysis|subjects|patients)|same (?:participants|patients|subjects|individuals|cohort)|no missing (?:values|observations)|(?:all|only) (?:\d+ )?(?:participants|patients|subjects) (?:completed|with complete)|completers only|complete (?:paired )?data (?:for|at) (?:all|both))\b"
NUM = r"[+-]?(?:\d{1,10}(?:\.\d{1,10})?|\.\d{1,10})"
VALUE = re.compile(rf"({NUM})(?:\s*(?:±\s*({NUM})|\(\s*({NUM})\s*\)))?[*†‡]*")
N = r"\bn\s*=\s*(\d+)"
STAT = r"\b(?:means?|arithmetic|sd|standard deviations?|scores?|subscales?|subscores?|points?)\b"


def value(s):
    m = VALUE.fullmatch(re.sub(r"^([+-]) +", r"\1", norm(s).replace("·", ".")))
    if m:
        return m[1], m[2] or m[3]


def margin(tokens):
    return sum(D("0.5").scaleb(D(x).as_tuple().exponent) for x in tokens)


def closure(kind, tokens):
    """Total first. For paired means, admit both possible subtraction orders."""
    x, *rest = map(D, tokens)
    tol = margin(tokens)
    if kind == "C1":
        expected = sum(rest)
        bounds = [expected]
        residual = abs(x - expected)
    elif kind == "C2a":
        d = rest[1] - rest[0]
        bounds = sorted({d, -d})
        residual = min(abs(x - y) for y in bounds)
    elif kind == "C2b":
        lo, hi = abs(rest[1] - rest[0]), sum(rest)
        bounds = [lo, hi]
        residual = max(lo - x, x - hi, D(0))
    else:
        raise ValueError(kind)
    if residual > tol:
        return {
            "kind": kind,
            "tokens": tokens,
            "bounds": list(map(str, bounds)),
            "residual": str(residual),
            "rounding": str(tol),
            "excess": str(residual - tol),
        }


def clean(s):
    return " ".join(
        re.sub(N + "|" + STAT + r"|[(),±:*†‡/;]", " ", norm(s)).split()
    ).strip(" -")


def scale_key(s):
    s = re.sub(r"^mds[ -]?", "", s)
    return {
        "dass21": "dass-21",
        "cdrsb": "cdr-sb",
        "adascog": "adas-cog",
        "adas-cog11": "adas-cog",
    }.get(s.replace(" ", "-"), s.replace(" ", "-"))


def composite(labels, context):
    scales = {scale_key(x) for x in re.findall(SCALE, context + " " + " ".join(labels))}
    for scale in sorted(scales):
        if scale not in SCALES:
            continue
        if re.search(
            r"modified|partial|short form|nonmotor|0\s*(?:-|to)\s*100|0-4 scale|average of|mean of (?:the )?(?:items|domains)|rescal|0-100|100-point",
            context,
        ):
            continue
        if scale == "womac" and not re.search(
            r"\braw\b|0\s*(?:-|to)\s*96|96-point|sum of", context
        ):
            continue
        if scale in ("bpi", "adas-cog", "dass-21", "nihss", "mayo") and not re.search(
            r"additive|summed|sum of|unweighted sum|parts? i\s*(?:-|through|to)\s*iv|0-176|0-70",
            context,
        ):
            continue
        if scale == "bpi" and "interference" in context:
            scale = "bpi interference"
        parts = SCALES[scale]
        matched = defaultdict(list)
        for i, label in enumerate(labels):
            found = re.findall(SCALE, label)
            if any(scale_key(x) != scale.split()[0] for x in found):
                continue
            if len(scales) > 1 and not found:
                continue
            name = clean(re.sub(SCALE, " ", label))
            name = re.sub(r"^change (?:from baseline |in )?", "", name)
            if scale == "updrs" and found and re.fullmatch("i{1,3}|iv|[1-4]", name):
                name = "part " + name
            if scale.startswith("bpi"):
                name = name.replace("severity ", "").replace("interference ", "")
            if name in ("total", "overall", "sum of boxes", "total sum") or (
                not name and found and "cdr" not in found
            ):
                matched[0].append(i)
            for k, pattern in enumerate(parts, 1):
                if re.fullmatch(pattern, name):
                    matched[k].append(i)
        if len(matched) == len(parts) + 1 and all(
            len(v) == 1 for v in matched.values()
        ):
            indices = [matched[i][0] for i in range(len(parts) + 1)]
            if len({bool(re.search(DELTA, labels[i])) for i in indices}) == 1:
                yield scale, indices


PRE = r"\b(?:baseline|pre(?:[ -]?(?:test|treatment|intervention|operative))?|before(?: treatment| intervention)?|week 0|day 0)\b"
POST = r"\b(?:post(?:[ -]?(?:test|treatment|intervention|operative))?|after(?: treatment| intervention)?|follow[ -]?up|endpoint|end of (?:treatment|study)|(?:week|month|day) [1-9]\d*|[1-9]\d* (?:weeks?|months?|days?))\b"


def longitudinal(labels):
    groups = defaultdict(lambda: defaultdict(list))
    arms = []
    contrasts = []
    for i, label in enumerate(labels):
        name = clean(re.sub(r"\(?95\s*%\s*(?:ci|confidence interval)\)?", "", label))
        if re.search(r"%|percent|ratio|relative|annual|rate|p[ -]?value|slope", name):
            continue
        if re.search(
            r"between[ -](?:group|arm)|treatment difference|difference (?:in|of) changes?|difference between",
            name,
        ):
            contrasts.append(i)
            continue
        if re.search(DELTA, name):
            if re.search(
                r"\b(?:arm|group|treatment|placebo|control|intervention|active)\b", name
            ):
                arms.append(i)
            role = "delta"
            key = re.sub(
                r"\b(?:from|in|to|at|within[ -]group|within[ -]arm)\b|"
                + DELTA
                + "|"
                + PRE
                + "|"
                + POST,
                " ",
                name,
            )
        elif re.search(PRE, name):
            role = "pre"
            key = re.sub(PRE, " ", name)
        elif re.search(POST, name):
            role = "post"
            key = re.sub(POST, " ", name)
        else:
            continue
        groups[" ".join(key.split()).strip(" -")][role].append(i)
    for g in groups.values():
        if all(len(g[k]) == 1 for k in ("pre", "post", "delta")):
            ids = [g[k][0] for k in ("delta", "pre", "post")]
            delta, _, post = [labels[i] for i in ids]
            if re.findall(POST, delta) and set(re.findall(POST, delta)) != set(
                re.findall(POST, post)
            ):
                continue
            yield "paired", ids
    if (
        len(contrasts) == 1
        and len(arms) == 2
        and clean(labels[arms[0]]) != clean(labels[arms[1]])
    ) and len({tuple(re.findall(POST, labels[i])) for i in arms}) == 1:
        yield "contrast", contrasts + arms


def vectors(t):
    rows = t["rows"]
    if not rows or not rows[0]:
        return
    h = t["head"] or 1
    if h >= len(rows):
        return
    headers = [norm(" ".join(dict.fromkeys(x))) for x in zip(*rows[:h])]
    for i, row in enumerate(rows[h:], h):
        if len(row) >= 4:
            yield (
                headers[1:],
                row[1:],
                [(i + 1, j + 1) for j in range(1, len(row))],
                norm(row[0] + " " + row[1])
                if re.fullmatch(r"(?:study )?(?:group|arm)", headers[1])
                else norm(row[0]),
            )
    labels = [norm(r[0]) for r in rows[h:]]
    for j in range(1, len(headers)):
        if len(headers) > 1 and re.fullmatch(
            r"(?:study )?(?:group|arm|visit|time(?:point)?)", headers[1]
        ):
            if j == 1:
                continue
            groups = defaultdict(list)
            for i in range(h, len(rows)):
                if rows[i][1]:
                    groups[norm(rows[i][1])].append(i)
            for group, indices in groups.items():
                yield (
                    [norm(rows[i][0]) for i in indices],
                    [rows[i][j] for i in indices],
                    [(i + 1, j + 1) for i in indices],
                    headers[j] + " " + group,
                )
        else:
            yield (
                labels,
                [r[j] for r in rows[h:]],
                [(i + 1, j + 1) for i in range(h, len(rows))],
                headers[j],
            )


def screen_table(t, stats, review, roster=()):
    base = norm(t["caption"] + " " + t["foot"])
    if re.search(BAD, base):
        stats["table context excluded"] += 1
        return []
    out = []
    for labels, cells, coords, fixed in vectors(t):
        context = f"{base} {fixed}"
        joined = " ".join(labels)
        if (
            not fixed
            or re.search(BAD, context)
            or re.search(
                r"^(?:p\b|p[ -]?value|effect size|statistics?|difference\b|t[ -]?test|z[ -]?score|f\b|correlation|odds ratio|%|ratio)",
                fixed,
            )
        ):
            continue
        denominators = [
            cells[i]
            for i, label in enumerate(labels)
            if re.fullmatch("number|n|sample size", label) and cells[i].isdigit()
        ]
        if len(set(denominators)) > 1:
            continue
        tests = []
        if re.search(SCALE, context + " " + joined):
            tests.extend(composite(labels, context))
        if re.search(DELTA, joined):
            tests.extend(longitudinal(labels))
        for mode, idx in tests:
            local = [labels[i] for i in idx]
            ctx = " ".join([context, *local])
            delta_ci = (
                mode == "paired"
                and re.search(r"95\s*%\s*(?:ci|confidence interval)", local[0])
                and not re.search(SE, context + " " + " ".join(local[1:]))
            )
            sd_only = mode == "paired" and (
                (
                    all(
                        re.search(SD, label) and not re.search(r"\bmeans?\b", label)
                        for label in local
                    )
                )
                or (
                    re.search(SD, fixed)
                    and not re.search(r"\bmeans?\b", fixed)
                    and all(not re.search(r"\bmeans?\b", label) for label in local)
                )
            )
            if (
                re.search(BAD, ctx)
                or re.search(r"\b(?:s\.?e\.?m?|standard error)\b", ctx)
                or (re.search(SE, ctx) and not delta_ci)
                or (not sd_only and not re.search(r"\bmeans?\b", ctx))
            ):
                continue
            if (
                not sd_only
                and not re.search(r"\bmeans?\b", context)
                and not all(re.search(r"\bmeans?\b", s) for s in local)
            ):
                continue
            vals = [value(cells[i]) for i in idx]
            if delta_ci:
                m = re.fullmatch(
                    rf"({NUM})\s*\(\s*{NUM}\s*(?:,|to)\s*{NUM}\s*\)",
                    norm(cells[idx[0]]),
                )
                if not m:
                    continue
                vals[0] = (m[1], None)
            if not all(vals):
                continue
            if not sd_only and any(
                re.fullmatch(
                    r"(?:pre|post|baseline|change|follow-up) (?:sd|standard deviation)",
                    s,
                )
                for s in local
            ):
                continue
            if any(v[1] for v in vals) and not re.search(SD, ctx):
                continue
            if len(set(re.findall(N, ctx))) > 1 and mode != "contrast":
                continue
            if mode == "paired" and re.search(
                r"between[ -](arm|group)|treatment effect", ctx
            ):
                continue
            if mode == "contrast" and not re.search(r"unadjusted|raw difference", ctx):
                continue
            kind = "C2a" if mode in ("paired", "contrast") else "C1"
            if sd_only:
                if any(v[1] or D(v[0]) < 0 for v in vals):
                    continue
                kind = "C2b"
            checks = [(kind, [v[0] for v in vals])]
            if (
                mode == "paired"
                and all(v[1] and D(v[1]) >= 0 for v in vals)
                and (re.search(SD, context) or all(re.search(SD, s) for s in local))
            ):
                checks.append(("C2b", [v[1] for v in vals]))
            for rule, tokens in checks:
                eligible = bool(
                    re.search(COMPLETE, ctx)
                    or any("included in the analysis" in r for r in roster)
                )
                stats[rule + (" eligible" if eligible else " roster unverified")] += 1
                if result := closure(rule, tokens):
                    result.update(
                        roster=roster,
                        table=t["label"],
                        index=t["index"],
                        id=t["id"],
                        coordinates=[coords[i] for i in idx],
                        labels=local,
                        axis=fixed,
                        mode=mode,
                    )
                    if eligible:
                        out.append(result)
                    else:
                        review.append(result)
    return out


# Exclude families whose branching or alpha allocation cannot be reconstructed.
COMPLEX = r"recycl|interim|amend|spending|graphical|fallback|bonferroni|hochberg|holm\b|parallel|co-primary|non[ -]?inferior|one[ -]?sided|alternative sequence|subgroup|reorder|split alpha"
CAVEAT = r"\b(?:nominal\w*|exploratory|descriptive\w*|hypothesis[ -]generating|unadjusted|not adjusted|not confirmatory|cannot claim|could not be tested|no formal|not formally|without adjustment)\b"
PRIMARY = r"primary (?:end[ -]?point|outcome)"
SECONDARY = r"(?:key )?secondary (?:end[ -]?point|outcome)"
PVAL = r"\bp(?:[ -]?value)?\s*(=|>|≥|>=)\s*(0?\.\d+|1\.0+)(?![\de-])"


def chains(method):
    if re.search(
        r"\b(?:not|never|non-significant|insignificant)\b", method
    ) or not re.search(r"\btest(?:ed|ing|s)?\b", method):
        return
    if re.search(
        SECONDARY
        + r"s?.{0,110}only if (?:the )?"
        + PRIMARY
        + r".{0,90}(?:statistically significant|significant|was met)",
        method,
    ):
        yield ["primary", "secondary"]
    if re.search(r"hierarch|fixed[ -]?sequen|gate[ -]?keep", method):
        if re.search(
            PRIMARY + r".{0,80}(?:followed by|then).{0,30}" + SECONDARY, method
        ):
            yield ["primary", "secondary"]
        match = re.search(
            r"(?:following order|in this order|fixed sequence|testing order|hierarchically)\s*:\s*([^.!?]{3,240})",
            method,
        )
        if match:
            names = [
                re.sub(r"^(?:then |the |\(?\d+\)? )+", "", x.strip())
                for x in re.split(
                    r"\s*(?:, (?:then |and )?|; (?:then )?| followed by | then | → | > )\s*",
                    match[1],
                )
            ]
            if (
                2 <= len(names) <= 6
                and all(2 <= len(x) <= 75 for x in names)
                and len(set(names)) == len(names)
            ):
                yield names


def failure(sentence, alpha):
    matches = re.findall(PVAL, sentence)
    if len(matches) == 1:
        op, x = matches[0]
        lower = D(x) - (margin([x]) if op == "=" else 0)
        if lower > alpha:
            return {"p": op + x, "lower": str(lower), "alpha": str(alpha)}
    elif not matches and alpha == D(".05") and not re.search(r"\bp\s*[<≤]", sentence):
        m = re.search(
            rf"\b95\s*%\s*(?:ci|confidence interval)\s*[:,=( ]*({NUM})\s*(?:to|,|-)\s*({NUM})",
            sentence,
        )
        if m and re.search(
            r"\b(?:hr|rr|or\s*=|hazard ratio|risk ratio|odds ratio|mean difference|risk difference)\b",
            sentence,
        ):
            null = D(0 if "difference" in sentence else 1)
            if D(m[1]) + margin([m[1]]) < null < D(m[2]) - margin([m[2]]):
                return {
                    "interval": [m[1], m[2]],
                    "null": str(null),
                    "alpha": str(alpha),
                }


def screen_gates(a, stats):
    methods = list(dict.fromkeys(x[2] for x in a["methods"]))
    text = norm(" ".join(methods)).replace("·", ".")
    if not re.search(GATE, text):
        return []
    if not re.search(
        r"hierarch\w* (?:testing|procedure|order)|tested hierarch|gate[ -]?keep|fixed[ -]?sequen|only if (?:the )?primary",
        text,
    ):
        return []
    stats["gate language"] += 1
    plans = {tuple(chain): m for m in methods for chain in chains(norm(m))}
    if len(plans) != 1:
        return []
    chain, method = next(iter(plans.items()))
    stats["serial plan"] += 1
    if re.search(COMPLEX, text):
        stats["serial plan complex"] += 1
        return []
    alpha = set(
        re.findall(
            r"(?:\balpha\b|α|significance level|two-sided level|threshold)\s*(?:of|=|was|:|at)?\s*(0?\.\d+)",
            text,
        )
    )
    if re.search(r"(?:two-sided|significance level of|alpha of) 5\s*%", text):
        alpha.add("0.05")
    alpha.update(
        re.findall(
            r"(?:significant at (?:the )?|two-sided |2-sided )(0?\.\d+) level", text
        )
    )
    levels = set(map(D, alpha))
    if len(levels) != 1 or not D(0) < min(levels) <= D(".1"):
        stats["serial plan alpha unclear"] += 1
        return []
    if a.get("gate_caveat") or re.search(
        CAVEAT,
        norm(
            " ".join(
                [
                    *methods,
                    *(x[2] for x in a["results"]),
                    *(t["foot"] for t in a["tables"]),
                ]
            )
        ),
    ):
        stats["serial plan caveat"] += 1
        return []
    stats["serial plan evaluable"] += 1
    results = defaultdict(dict)
    for sec, i, p in a["results"]:
        for sentence in re.split(r"(?<=[.!?])\s+", p):
            s = norm(sentence).replace("·", ".")
            matching = [
                j
                for j, name in enumerate(chain)
                if re.search(
                    r"\b"
                    + (
                        {"primary": PRIMARY, "secondary": SECONDARY}.get(
                            name, re.escape(name)
                        )
                    )
                    + r"\b",
                    s,
                )
            ]
            if len(matching) != 1 or re.search(COMPLEX, s):
                continue
            results[matching[0]][s] = [sec, i, sentence]
    for j in sorted(results):
        failed = [
            (m, v) for s, v in results[j].items() if (m := failure(s, min(levels)))
        ]
        if len(failed) != 1 or len(results[j]) != 1:
            continue
        for k in range(j + 1, len(chain)):
            for s, claim in results[k].items():
                if re.search(
                    r"\b(?:not|no|non|neither|without|failed|lack|unlikely|would|if|could|wasn.t)\b",
                    s,
                ):
                    continue
                if re.search(
                    r"\b(?:statistically significant|confirmatory benefit|confirmatory significance|multiplicity-controlled benefit)\b",
                    s,
                ):
                    stats["blocked claim"] += 1
                    return [
                        dict(
                            kind="C3",
                            chain=list(chain),
                            method=method,
                            upstream=j,
                            downstream=k,
                            source=failed[0][1],
                            claim=claim,
                            **failed[0][0],
                        )
                    ]
    return []


def screen(a, stats):
    checks = []
    review = []
    for t in a["tables"]:
        checks.extend(screen_table(t, stats, review, a.get("roster", ())))
    checks.extend(screen_gates(a, stats))
    for result in checks + review:
        result.update({k: a.get(k) for k in ("pmcid", "doi", "path", "sha256")})
    return checks, review


def scan(replay=False):
    start = time.perf_counter()
    stats = Counter()
    checks = []
    review = []
    papers = set()
    fresh = {r["pmcid"] for r in json.loads((OUT / "discovery.json").read_text())}
    source = "replay.jsonl.gz" if replay else "extract.jsonl.gz"
    with gzip.open(OUT / source) as stream:
        for line in stream:
            a = json.loads(line)
            papers.add(a["pmcid"] or a["doi"] or a["sha256"])
            stats["documents"] += 1
            stats["wraps"] += a["wraps"]
            stats["tables retained"] += len(a["tables"])
            hits, uncertain = screen(a, stats)
            checks.extend(hits)
            review.extend(uncertain)
    stats.update(
        papers=len(papers),
        fresh=len(papers & fresh),
        reviews=len(review),
        candidates=len(checks),
    )
    outputs = {
        "screen.json": dict(stats),
        "candidates.json": checks,
        "roster_unverified.json": review,
    }
    for name, result in outputs.items():
        if replay:
            assert json.loads(json.dumps(result)) == json.loads(
                (OUT / name).read_text()
            )
        else:
            save(name, result)
    save(
        "timing" + ("_replay" if replay else "") + ".json",
        {"seconds": time.perf_counter() - start},
    )
    print(stats)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["discover", "prepare", "screen", "replay"])
    stage = parser.parse_args().stage
    if stage == "discover":
        discover()
    elif stage == "prepare":
        prepare()
    elif stage == "replay":
        prepare(True)
        scan(True)
    else:
        scan()
