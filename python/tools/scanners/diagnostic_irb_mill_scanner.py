"""Diagnostic table feasibility and cross-paper editorial signals.

Run fetch, test, scan, inspect candidates.json against XML, then log. Only
adjudicated evidence keyed by digest in reviewed.json is promoted. A hit is
a reporting inconsistency or a review lead, never a finding of intent.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction as F
from itertools import combinations
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import corpus_prep as cache
from tools import db, ingest
from tools.scanners.tabhash_impossibility_scanner import clean, grid

OUT = cache.SWEEPS / "diag_irb_mill"
NAME = "diagnostic_irb_mill_scanner"
TERMS = (
    '("sensitivity" AND "specificity" AND "AUC" AND ("PPV" OR "NPV")) '
    "AND (cancer OR Alzheimer OR sepsis OR stroke OR myocardial OR biomarker)"
)
QUERY = f"OPEN_ACCESS:y AND IN_PMC:y AND {TERMS} AND PUB_YEAR:[2018 TO 2026]"


def save(name, obj):
    cache.atomic_write(OUT / name, json.dumps(obj, ensure_ascii=False, indent=2).encode())


def read(name):
    return json.loads((OUT / name).read_bytes())


def get(url, **params):
    for attempt in range(3):
        r = None
        try:
            r = requests.get(url, params=params, timeout=35)
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt == 2 or (r is not None and r.status_code == 400):
                raise
            time.sleep(2**attempt)


def discover():
    """NCBI PMC equivalent query when Europe PMC is unavailable. Rank by OpenAlex."""
    ids = []
    for year in range(2018, 2027):
        term = f"open access[filter] AND {TERMS} AND {year}[dp]"
        path = f"pmc-{year}.json"
        if not (OUT / path).exists():
            page = get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                db="pmc",
                term=term,
                sort="relevance",
                retmode="json",
                retmax=800,
            )
            save(path, page.json()["esearchresult"])
            time.sleep(0.4)
        ids.extend("PMC" + x for x in read(path)["idlist"])
    cached = {
        m[0]
        for path in cache.DATA.rglob("*.xml*")
        if OUT not in path.parents and (m := cache.PMCID.search(str(path)))
    }
    ids = sorted(set(ids) - cached)
    scores = {}
    for i in range(0, len(ids), 100):
        group = "|".join(ids[i : i + 100])
        path = "oa-" + hashlib.sha256(group.encode()).hexdigest()[:12] + ".json"
        if not (OUT / path).exists():
            rows = get(
                "https://api.openalex.org/works",
                filter="pmcid:" + group,
                select="ids,cited_by_count,title,type",
                per_page=100,
            ).json()["results"]
            save(path, rows)
        for row in read(path):
            pid = "PMC" + row["ids"]["pmcid"].rstrip("/").split("/")[-1].removeprefix("PMC")
            title = row["title"] or ""
            if (
                pid in group.split("|")
                and row["type"] == "article"
                and not re.search(
                    "review|meta.analysis|protocol|retract|correction|consensus|guideline",
                    title,
                    re.IGNORECASE,
                )
            ):
                scores[pid] = row["cited_by_count"]
    ranked = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    save("ranking.json", ranked)
    return ranked


def download(pair):
    pid, citations = pair
    path = OUT / f"{pid}.xml.gz"
    try:
        if not path.exists():
            prefix, objects = ingest.list_pmc_s3_objects(pid)
            key = f"{prefix}/{prefix}.xml"
            size = next(obj["size"] for obj in objects if obj["key"] == key)
            raw = get(f"{ingest.PMC_S3_BASE}/{key}").content
            if len(raw) != size:
                raise ValueError("incomplete download")
            check_id(cache.xml_root(raw), pid)
            cache.atomic_write(path, gzip.compress(raw, compresslevel=3))
        return pid, citations, None
    except (StopIteration, requests.RequestException, SyntaxError, ValueError) as exc:
        return pid, citations, repr(exc)


def check_id(root, pid):
    values = {x.text for x in root.findall(".//article-id") if x.get("pub-id-type") in ("pmc", "pmcid")}
    if not values.intersection({pid, pid[3:]}):
        raise ValueError(f"expected {pid}, got {values}")


def fetch():
    start = time.perf_counter()
    ranked = read("ranking.json") if (OUT / "ranking.json").exists() else discover()
    selected, errors = {}, {}
    with ThreadPoolExecutor(6) as pool:
        while len(selected) < 200 and ranked:
            n = min(25, 200 - len(selected))
            for pid, count, error in pool.map(download, ranked[:n]):
                if error:
                    errors[pid] = error
                else:
                    selected[pid] = count
            ranked = ranked[n:]
            print(len(selected), len(errors), flush=True)
            save(
                "fresh.json",
                {
                    "query": QUERY,
                    "source": "NCBI PMC relevance top 800/year, OpenAlex citations, PMC OA S3",
                    "selected": selected,
                    "errors": errors,
                    "seconds": time.perf_counter() - start,
                },
            )
            if len(errors) >= 50 and not selected:
                raise RuntimeError(str(list(errors.items())[:3]))


# TP, FN, TN, FP. Each ratio is a sum of cells over a sum of cells.
RATIOS = {
    "sens": ((0,), (0, 1)),
    "spec": ((2,), (2, 3)),
    "ppv": ((0,), (0, 3)),
    "npv": ((2,), (1, 2)),
    "accuracy": ((0, 2), range(4)),
    "prev": ((0, 1), range(4)),
}
CELLS = ("tp", "fn", "tn", "fp")


def interval(token, pct=False):
    value = F(token.strip(" %"))
    unit = 100 if pct or "%" in token or abs(value) > 1 else 1
    decimals = len(token.strip(" %").partition(".")[2])
    delta = F(1, 2 * 10**decimals)
    return (value - delta) / unit, (value + delta) / unit


def det(a, b, c):
    return (
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - a[1] * (b[0] * c[2] - b[2] * c[0])
        + a[2] * (b[0] * c[1] - b[1] * c[0])
    )


def feasible(metrics, counts):
    """Exact linear feasibility over nonnegative cell masses, up to scale.

    Homogeneous ratio inequalities A x >= 0 form a pointed cone in R^4.
    Every nonzero extreme ray lies on three independent planes. The signed
    minors give its integer direction. Summing feasible rays gives a common
    solution with every required denominator positive iff each is positive
    on at least one ray. This also covers 0/100% and closed rounding ties.
    """
    planes = [tuple(int(i == j) for j in range(4)) for i in range(4)]
    required = [(0, 1), (2, 3)]
    for key, (num, den) in RATIOS.items():
        if key not in metrics:
            continue
        required.append(den)
        for sign, x in zip((1, -1), metrics[key]):
            planes.append(
                tuple(sign * ((i in num) * x.denominator - (i in den) * x.numerator) for i in range(4))
            )
    if counts:
        # A complete count table fixes the masses exactly.
        if not any(counts.values()):
            return False
        required.append(tuple(i for i, name in enumerate(CELLS) if counts[name]))
        for i, name in enumerate(CELLS):
            den = sum(counts.values())
            plane = tuple(den * int(i == j) - counts[name] for j in range(4))
            planes.extend([plane, tuple(-x for x in plane)])
    available = set()
    for rows in combinations(planes, 3):
        ray = [(-1) ** i * det(*(r[:i] + r[i + 1 :] for r in rows)) for i in range(4)]
        if max(ray) <= 0:
            ray = [-x for x in ray]
        if min(ray) < 0 or not any(ray):
            continue
        a, b, c, d = ray
        if all(a * w + b * x + c * y + d * z >= 0 for w, x, y, z in planes):
            available.update(i for i, x in enumerate(ray) if x)
            if all(available.intersection(den) for den in required):
                return True
    return False


def show(value):
    return f"{float(value):.9g}"


def prevalence_proof(metrics):
    """Independent outward bounds from each predictive value, where defined."""
    if not {"sens", "spec", "ppv", "npv"} <= metrics.keys():
        return {}
    s, S = metrics["sens"]
    t, T = metrics["spec"]
    u, U = metrics["ppv"]
    v, V = metrics["npv"]
    if min(s, t, u, v) <= 0 or max(S, T, U, V) >= 1:
        return {}

    def p(a, b):
        return str(a / (a + b))

    return {
        "from_ppv": [p(u * (1 - T), S * (1 - u)), p(U * (1 - t), s * (1 - U))],
        "from_npv": [p(t * (1 - V), V * (1 - s)), p(T * (1 - v), v * (1 - S))],
    }


def audit(metrics, counts, source, checks):
    """Check one threshold, one cohort, one classifier. Return source-review candidates."""
    failures = {}
    ratios = metrics.keys() & RATIOS.keys()
    if counts or len(ratios) >= 3:
        checks["2x2"] += 1
        if not feasible(metrics, counts):
            failures["2x2"] = (
                "No nonnegative 2×2 table satisfies all rounded ratios with positive denominators"
            )
    m = dict(metrics)
    if counts:
        for key, (num, den) in RATIOS.items():
            n = sum(counts[CELLS[i]] for i in den)
            if n:
                x = F(sum(counts[CELLS[i]] for i in num), n)
                m[key] = (x, x)
    if "sens" in m and "spec" in m:
        sl, sh = m["sens"]
        tl, th = m["spec"]
        if "auc" in m:
            checks["ROC"] += 1
            lo = max(sl, 0) * max(tl, 0)
            hi = 1 - max(1 - sh, 0) * max(1 - th, 0)
            if m["auc"][1] < lo or m["auc"][0] > hi:
                failures["ROC"] = f"AUC outside monotone ROC envelope [{show(lo)}, {show(hi)}]"
        if "j" in m:
            checks["Youden"] += 1
            if m["j"][1] < sl + tl - 1 or m["j"][0] > sh + th - 1:
                failures["Youden"] = f"J outside [{show(sl + tl - 1)}, {show(sh + th - 1)}]"
    if {"auc", "low", "high"} <= m.keys():
        checks["CI"] += 1
        if m["auc"][1] < m["low"][0] or m["auc"][0] > m["high"][1]:
            failures["CI"] = "AUC outside reported 95% CI even allowing rounding"
        if m["high"][0] > 1 and not re.search(r"truncat|capped|clippe?d|unbounded", source, re.IGNORECASE):
            failures["CI_limit"] = "Upper 95% limit exceeds 1, check interval method"
    return failures


LABELS = {
    "sens": r"sensitivity|sens\.?|se",
    "spec": r"specificity|spec\.?|sp",
    "ppv": r"ppv|positive predictive value|\+pv",
    "npv": r"npv|negative predictive value|-pv",
    "j": r"youden(?:['’]?s)?(?: j)?(?: index| statistic| coefficient)?|j index",
    "auc": r"auroc|auc(?:[- ]?roc)?|roc[- ]?auc|area under (?:the )?(?:roc )?curve",
    "accuracy": r"(?:diagnostic )?accuracy|acc",
    "prev": r"(?:disease )?prevalence",
    "tp": r"tp|true positives?",
    "tn": r"tn|true negatives?",
    "fp": r"fp|false positives?",
    "fn": r"fn|false negatives?",
}
LABEL = "|".join(f"(?P<{k}>{v})" for k, v in LABELS.items())
NUM = r"(?:\d{1,4}(?:\.\d+)?|\.\d+)\s*%?"
CI = r"95\s*%\s*(?:ci|confidence interval)s?"
RANGE = rf"({NUM})\s*(?:[-–—−,]|to)\s*({NUM})"
VAL = rf"(-?{NUM})(?!\w|\.\d|\s*[/±]|\s*(?:hours?|days?|months?|years?)\b)"
CELL = re.compile(rf"{VAL}(?:\s*[\[(].*?[\])])?\s*[*†‡]?", re.IGNORECASE)
HEADER = re.compile(rf"^(?:\(%\) )?(?:{LABEL})(?=$|[\s,(:%\[])", re.IGNORECASE)
TEXT = re.compile(rf"\b(?:{LABEL})\b\s*(?:of|was|is|=|:|to)?\s*{VAL}", re.IGNORECASE)
SIGNAL = re.compile(
    r"\b(?:sensitivity|specificity|sens|spec|ppv|npv|auc|auroc|roc|youden|tp|tn|true positive|area under)",
    re.IGNORECASE,
)


def key_for(match):
    return next(k for k, v in match.groupdict().items() if v)


def parse_entries(entries):
    metrics, counts = {}, {}
    for key, token, header in entries:
        if key in metrics or key in counts:
            return {}, {}
        token = token.strip()
        if key in CELLS:
            if token.isdecimal():
                counts[key] = int(token)
            continue
        pct = "%" in re.sub(CI, "", header, flags=re.IGNORECASE)
        if key in ("low", "high"):
            pct = pct or "%" in token or F(token.strip(" %")) > 2
            if not pct and F(token.strip(" %")) > 1:
                # 1.02 is an unbounded confidence limit, not 1.02 percent.
                metrics[key] = tuple(x * 100 for x in interval(token))
                continue
        metrics[key] = interval(token, pct)
    return metrics, counts if counts.keys() == set(CELLS) else {}


def table_entries(headers, row):
    entries = []
    for i, (h, cell) in enumerate(zip(headers, row)):
        m = HEADER.match(h)
        value = CELL.fullmatch(cell)
        if not (m and value) or re.search(
            r"balanced|partial|pr[- ]?auc|precision.recall|difference|change|cut.off|cut.point|cutpoint|threshold",
            h,
            re.IGNORECASE,
        ):
            continue
        key = key_for(m)
        entries.append((key, value[1], h))
        if key == "auc":
            ci = None
            if re.search(CI, h + " " + cell, re.IGNORECASE):
                ci = re.search(
                    RANGE, re.sub(CI, "", cell[value.end(1) :], flags=re.IGNORECASE), re.IGNORECASE
                )
            if not ci and i + 1 < len(row) and re.match(CI, headers[i + 1], re.IGNORECASE):
                ci = re.search(RANGE, row[i + 1], re.IGNORECASE)
            if (
                not ci
                and i + 2 < len(row)
                and all(re.match(CI, h, re.IGNORECASE) for h in headers[i + 1 : i + 3])
            ):
                ci = re.fullmatch(RANGE, row[i + 1] + "-" + row[i + 2], re.IGNORECASE)
            if ci:
                entries.extend([("low", ci[1], h), ("high", ci[2], h)])
    return entries


def text_entries(sentence):
    entries = []
    if len(re.findall(r"[≥≤<>]\s*\d", sentence)) > 1:
        return []
    sentence = re.sub(r"(?<=\d)·(?=\d)", ".", sentence)
    # Parallel lists are accepted only with an explicit one-to-one mapping.
    aligned = re.search(
        r"\b(sensitivity,? specificity,? (?:and )?(?:ppv|positive predictive values?),? (?:and )?(?:npv|negative predictive values?)) (?:were|of) ([\d.,% and]+),? respectively",
        sentence,
        re.IGNORECASE,
    )
    if aligned:
        tokens = re.findall(NUM, aligned[2])
        if len(tokens) == 4:
            return [
                (key, token, "%" if "%" in aligned[2] else "")
                for key, token in zip(("sens", "spec", "ppv", "npv"), tokens)
            ]
    for match in TEXT.finditer(sentence):
        key = key_for(match)
        if match[0].lower().split()[0] in ("se", "sp"):
            continue
        entries.append((key, match.groups()[-1], ""))
        if key == "auc":
            ci = re.match(rf"\s*[,;(\[]?\s*{CI}[, :=(\[]*{RANGE}", sentence[match.end() :], re.IGNORECASE)
            if ci:
                entries.extend([("low", ci[1], ""), ("high", ci[2], "")])
    return entries


ETHICS = re.compile(
    r"\b(?:ethic(?:s|al)?|IRB|institutional review board|approval (?:no|number|ID|code)|approved by)\b",
    re.IGNORECASE,
)
EXCLUDE = re.compile(
    r"UK\s*Biobank|NHANES|national biobank|SYXK|SCXK|IACUC|animal (?:care|ethics)|clinicaltrials\.gov",
    re.IGNORECASE,
)
ID = re.compile(r"(?<![\w/-])[A-Z][A-Za-z][A-Za-z0-9]*(?:[./-][A-Za-z0-9]+)*(?![\w/-])")
PHRASES = {
    "spinner": (
        "bosom peril",
        "counterfeit consciousness",
        "colossal information",
        "flag to clamor",
        "mean squared blunder",
        "random woodland",
        "profound learning",
    ),
    "prompt": ("as an ai language model", "regenerate response", "certainly, here is", "i apologize, but"),
}
LEAK = re.compile(
    r"\b(?:" + "|".join(f"(?P<{key}>{'|'.join(values)})" for key, values in PHRASES.items()) + r")\b",
    re.IGNORECASE,
)
GENERIC = {
    "the",
    "and",
    "for",
    "hospital",
    "hospitals",
    "university",
    "department",
    "centre",
    "center",
    "medical",
    "research",
    "health",
    "medicine",
    "institute",
    "of",
    "school",
    "college",
    "affiliated",
    "first",
    "second",
    "third",
    "fourth",
    "peoples",
    "people",
    "china",
    "usa",
    "national",
    "general",
    "science",
    "sciences",
    "clinical",
    "cancer",
}


def approvals(paragraph):
    paragraph = re.sub("[‐‑–−]", "-", paragraph)
    if EXCLUDE.search(paragraph):
        return
    for context in ETHICS.finditer(paragraph):
        excerpt = paragraph[context.start() : context.end() + 210]
        for match in ID.finditer(paragraph, context.start()):
            if match.end() > context.end() + 210:
                break
            code = match[0]
            if (
                len(code) < 8
                or len(code) > 45
                or len(set(code)) < 5
                or sum(c.isdigit() for c in code) < 4
                or re.match(
                    r"^(?:SYXK|SCXK|NCT|GSE|ISRCTN|ChiCTR|PMID|PMC|DOI|Helsinki|COVID|IACUC|IRB(?=[-./0-9])|REC(?=[-./0-9]))",
                    code,
                    re.IGNORECASE,
                )
            ):
                continue
            yield code, excerpt


def team(front):
    authors = set()
    for person in front.findall(".//contrib[@contrib-type='author']"):
        surname = clean(person.find(".//surname"))
        first = clean(person.find(".//given-names"))
        if surname and first:
            authors.add((surname + " " + first[0]).casefold())
    sites = set()
    for aff in front.findall(".//aff"):
        name = clean(aff).casefold()
        if re.search("hospital|university|clinic|centre|center|institute", name):
            sites.update(set(re.findall(r"[^\W\d_]{3,}", name)) - GENERIC)
    return sorted(authors), sorted(sites)


def collisions(index, checks):
    for code, papers in index.items():
        for (pid, a), (other, b) in combinations(papers.items(), 2):
            checks["IRB_pairs"] += 1
            if set(a["cohorts"]).intersection(b["cohorts"]):
                continue
            if all(a[k] and b[k] and set(a[k]).isdisjoint(b[k]) for k in ("authors", "sites")):
                yield pid, "IRB", {"code": code, "other": other, "teams": [a, b]}


def extract(root, pid, index, checks):
    front = root.find("front")
    codes = {}

    def diagnose(entries, evidence):
        metrics, counts = parse_entries(entries)
        if not (metrics or counts) or any(v[0] > 1 for k, v in metrics.items() if k in RATIOS):
            return
        errors = audit(metrics, counts, str(evidence), checks)
        if errors:
            yield (
                "diagnostic",
                dict(
                    evidence,
                    errors=errors,
                    entries=entries,
                    prevalence=prevalence_proof(metrics),
                    rounding={k: list(map(str, v)) for k, v in metrics.items()},
                ),
            )

    for node in root.xpath(
        "./front/article-meta/abstract//p|./body//p|./back//p[not(ancestor::ref-list)]|./floats-group//p"
    ):
        text = " ".join("".join(node.itertext()).split())
        if not text:
            continue
        checks["paragraphs"] += 1
        if ETHICS.search(text):
            codes.update(approvals(text))
        for match in LEAK.finditer(text):
            yield (
                match.lastgroup,
                {"phrase": match[0], "excerpt": text[max(0, match.start() - 140) : match.end() + 140]},
            )
        if SIGNAL.search(text) and not node.xpath("ancestor::table-wrap|.//table-wrap"):
            for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
                if len(sentence) <= 700 and SIGNAL.search(sentence):
                    yield from diagnose(text_entries(sentence), {"sentence": sentence})
    if codes:
        authors, sites = team(front)
        cohorts = sorted(
            set(re.findall(r"\b(?:CLHLS|CHARLS|NHANES|UKB|MIMIC|ADNI|TCGA)\b", " ".join(root.itertext())))
        )
        for code, excerpt in codes.items():
            index[code][pid] = {"authors": authors, "sites": sites, "excerpt": excerpt, "cohorts": cohorts}
        checks["IRB_ids"] += len(codes)
    for wrap in root.iter("table-wrap"):
        for table in wrap.iter("table"):
            if not SIGNAL.search(" ".join(table.itertext())):
                continue
            headers, rows = grid(table)
            if not headers or not rows:
                continue
            checks["tables"] += 1
            base = {
                "table": wrap.get("id") or clean(wrap.find("label")),
                "caption": clean(wrap.find("caption")),
                "foot": clean(wrap.find("table-wrap-foot")),
            }
            if re.search(
                r"rate of change|across .*fold|mean .*performance|relative change",
                base["caption"],
                re.IGNORECASE,
            ):
                continue
            for axis, labels, records in (
                ("row", headers, rows),
                ("column", [r[0] for r in rows], list(zip(*rows))[1:]),
            ):
                if not any(HEADER.match(h) for h in labels):
                    continue
                for n, row in enumerate(records, 1):
                    label = row[0] if axis == "row" else headers[n]
                    if re.search(r"\bp[- ]?value|\bp$|averag|pooled", label, re.IGNORECASE):
                        continue
                    yield from diagnose(
                        table_entries(labels, row),
                        dict(base, axis=axis, position=n, label=label, headers=labels, values=row),
                    )


def corpus():
    fresh = read("fresh.json")["selected"]
    seen = set()
    for path in sorted((cache.CACHE / "bundles").glob("*.json.gz")):
        bundle = json.loads(gzip.decompress(path.read_bytes()))
        pid = bundle["pmcid"]
        seen.add(pid)
        if bundle.get("xml_path"):
            yield pid, cache.DATA / bundle["xml_path"], bundle["xml_sha256"], "bundle"
        else:
            yield pid, cache.SWEEPS / f"reagent_cellline/backfill/{pid}.xml.gz", None, "backfill"
    if seen.intersection(fresh) or len(fresh) != 200:
        raise ValueError("Fresh cohort must contain 200 distinct additional papers")
    for pid in fresh:
        yield pid, OUT / f"{pid}.xml.gz", None, "fresh"


def scan():
    start = time.perf_counter()
    ledger, index, candidates = {}, defaultdict(dict), {}
    totals, sources, failures = Counter(), Counter(), {}

    def add(pid, kind, evidence):
        record = {"paper_id": pid, "detector": kind, "evidence": evidence}
        digest = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()[:16]
        candidates[digest] = record

    for pid, path, expected, source in corpus():
        try:
            digest, raw = cache.source_hash(path)
            if expected and expected != digest:
                raise ValueError("XML digest mismatch")
            root = cache.xml_root(raw)
            check_id(root, pid)
            checks = Counter()
            for kind, evidence in extract(root, pid, index, checks):
                add(pid, kind, evidence)
            totals.update(checks)
            sources[source] += 1
            ledger[pid] = {
                "path": str(path.relative_to(ROOT)),
                "sha256": digest,
                "checks": checks,
                "title": clean(root.find(".//article-title")),
                "doi": clean(root.find(".//article-id[@pub-id-type='doi']")),
                "journal": clean(root.find(".//journal-title")),
                "year": clean(root.find(".//pub-date/year")),
            }
        except (OSError, ValueError, SyntaxError) as e:
            failures[pid] = repr(e)
    for edge in collisions(index, totals):
        add(*edge)
    elapsed = time.perf_counter() - start
    summary = {
        "papers_scanned": len(ledger),
        "items_scanned": sum(totals.values()),
        "raw_hits": len(candidates),
        "duration_sec": elapsed,
        "metrics": {
            "sources": sources,
            "checks": totals,
            "failures": failures,
            "candidate_types": Counter(c["detector"] for c in candidates.values()),
            "query": QUERY,
            "sampling": read("fresh.json")["source"],
            "diagnostic_papers": sum(
                any(k in row["checks"] for k in ("2x2", "ROC", "CI", "Youden")) for row in ledger.values()
            ),
            "scanner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        },
    }
    for key, obj in (("summary", summary), ("ledger", ledger), ("index", index), ("candidates", candidates)):
        save(key + ".json", obj)
    print(json.dumps(summary, indent=2)[:2000])


def test():
    """Exercise extraction, arithmetic, and collision decisions as a pipeline."""
    start = time.perf_counter()
    results = Counter()

    def expect(name, actual, wanted):
        if set(actual) != set(wanted):
            raise AssertionError(f"{name} got {actual}, expected {wanted}")
        results["positive" if wanted else "negative"] += 1

    def article(text, surname="Lin", site="Alpha"):
        return cache.xml_root(
            f"""<article><front><article-meta><contrib-group>
        <contrib contrib-type="author"><name><surname>{surname}</surname><given-names>Mary</given-names></name></contrib>
        </contrib-group><aff>{site} Hospital</aff></article-meta></front>
        <body><p>{text}</p></body></article>""".encode()
        )

    def table(headers, values):
        return (
            "<table-wrap><table><thead><tr><th>Test</th><th>"
            + "</th><th>".join(headers.split("|"))
            + "</th></tr></thead><tbody><tr><td>Marker</td><td>"
            + "</td><td>".join(values.split("|"))
            + "</td></tr></tbody></table></table-wrap>"
        )

    quartet = "Sensitivity|Specificity|PPV|NPV"
    point = "Sensitivity|Specificity|AUC"
    counts = "TP|FN|TN|FP|Sensitivity|Accuracy"
    for content, wanted in [
        (table(quartet, "90%|80%|81.8%|88.9%"), []),
        (table(quartet, "90%|80%|81.8%|60.0%"), ["2x2"]),
        (table(quartet, "100%|100%|100%|100%"), []),
        (table(quartet + "|Prevalence", "90%|80%|81.8%|88.9%|20%"), ["2x2"]),
        (table(counts, "90|10|80|20|90%|85%"), []),
        (table(counts, "90|10|80|20|90%|86%"), ["2x2"]),
        (table(point, "90%|80%|0.720"), []),
        (table(point, "90%|80%|0.980"), []),
        (table(point, "90%|80%|0.700"), ["ROC"]),
        (table(point, "90%|80%|0.999"), ["ROC"]),
        (table(point + "|Youden’s index", "90%|80%|0.80|0.69"), []),
        (table(point + "|Youden’s J", "90%|80%|0.80|0.45"), ["Youden"]),
        (table(point + "|Youden’s cut-point", "90%|80%|0.80|0.45"), []),
        (table("AUC|95% CI", "0.91|0.71-0.88"), ["CI"]),
        (table("AUC (95% CI)", "0.91 (0.71-0.98)"), []),
        (table("AUC|95% CI|95% CI", "0.91|0.71|1.09"), ["CI_limit"]),
        ("Sensitivity 90%, specificity 80%, PPV 81.8%, NPV 30.0%.", ["2x2"]),
        ("Sensitivity, specificity, PPV, and NPV were 90%, 80%, 81.8%, 30%, respectively.", ["2x2"]),
        ("Sensitivity 90%, specificity 80%, AUC 0.72.", []),
        ("Sensitivity of 67·9% and specificity of 78·2% (AUC=0·730).", []),
        ("Sensitivity was 90%, specificity 80%, AUC was 0.67.", ["ROC"]),
        ("AUC = 0.92 (95% CI 0.70-0.84).", ["CI"]),
        ("AUC 0.92 (95% CI 0.89-1.02) truncated.", []),
        ("Accuracy 12 hours before onset (AUC 0.94, sensitivity 0.87 and specificity 0.87).", []),
        ("Patients with arterial hypertension were assessed.", []),
        (
            "<table-wrap><table><tr><th>Metric</th><th>P-value</th></tr>"
            + "".join(f"<tr><td>{k}</td><td>0.003</td></tr>" for k in quartet.split("|"))
            + "</table></table-wrap>",
            [],
        ),
    ]:
        found = [
            r
            for kind, e in extract(article(content), "A", defaultdict(dict), Counter())
            for r in e.get("errors", [kind])
        ]
        expect(content, found, wanted)
    if feasible({"prev": (F(0), F(0)), "spec": (F(1), F(1))}, {}):
        raise AssertionError("zero disease prevalence invalid")
    for kind, phrases in PHRASES.items():
        for phrase in phrases:
            expect(
                phrase,
                [k for k, _ in extract(article(phrase.upper()), "A", defaultdict(dict), Counter())],
                [kind],
            )

    for code, surname, site, context, wanted in [
        ("WDRY2021-KS050", "Li", "Beta", "", ["IRB"]),
        ("WDRY2021-KS050", "Lin", "Beta", "", []),
        ("WDRY2021-KS050", "Li", "Alpha", "", []),
        ("WDRY2021-KS050", "Li", "Beta", "CLHLS", []),
        ("SYXK-2021-1234", "Li", "Beta", "", []),
        ("SCXK-2021-1234", "Li", "Beta", "", []),
        ("WDRY2021-KS050", "Li", "Beta", "UK Biobank", []),
        ("WDRY2021-KS050", "Li", "Beta", "NHANES", []),
        ("20210500432", "Li", "Beta", "", []),
        ("ABC1234", "Li", "Beta", "", []),
    ]:
        index = defaultdict(dict)
        text = f"Ethics Committee approval number {code}. {context}"
        for pid, paper in enumerate([article(text), article(text, surname, site)]):
            list(extract(paper, pid, index, Counter()))
        expect(text, [kind for _, kind, _ in collisions(index, Counter())], wanted)
    results["seconds"] = time.perf_counter() - start
    print(dict(results))
    return results


def log():
    summary, ledger = read("summary.json"), read("ledger.json")
    reviewed, candidates = read("reviewed.json"), read("candidates.json")
    if (
        summary["metrics"]["failures"]
        or summary["metrics"]["scanner_sha256"] != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    ):
        raise RuntimeError("Rescan with current code and a complete corpus before logging")
    results = test()
    hits = []
    for pid, review in reviewed.items():
        meta = ledger[pid]
        if cache.source_hash(ROOT / meta["path"])[0] != meta["sha256"]:
            raise ValueError("XML changed since scan")
        rows = [candidates[key] for key in review["keys"]]
        if not rows or any(r["paper_id"] != pid for r in rows):
            raise ValueError("Review does not match candidate")
        hits.append(
            {
                "paper_id": pid,
                "detector_type": rows[0]["detector"],
                "title": meta["title"],
                "journal": meta["journal"],
                "doi": meta["doi"],
                "year": int(meta["year"] or 0) or None,
                "score": review["score"],
                "summary": review["summary"],
                "evidence": {
                    "xml_path": meta["path"],
                    "xml_sha256": meta["sha256"],
                    "review": review,
                    "rows": [r["evidence"] for r in rows],
                },
            }
        )
    if (OUT / "receipt.json").exists():
        raise RuntimeError("Sweep already logged")
    n = len(hits)
    summary["metrics"].update(
        verified_rows=sum(len(h["evidence"]["rows"]) for h in hits),
        raw_papers=len({c["paper_id"] for c in candidates.values()}),
    )
    sid = db.log_sweep_run(
        NAME,
        "All cached PMCIDs with XML backfill and 200 fresh citation-ranked PMC articles",
        high_precision_hits=n,
        **summary,
    )
    ids = [db.add_scanner_hit(NAME, sweep_id=sid, **h) for h in hits]
    bid = db.add_detector_benchmark(
        NAME,
        "xml_sweep",
        summary["papers_scanned"],
        summary["items_scanned"],
        summary["duration_sec"],
        summary["raw_hits"],
        n,
        aux_dependencies=["JATS XML", "SHA256"],
        notes=f"Sweep {sid}. Raw signals per source location, source-checked reporting discrepancies per paper. Includes XML IO and parsing, excludes discovery, manual review and queue. No attribution of intent.",
    )
    fixtures = results["positive"] + results["negative"]
    tid = db.add_detector_benchmark(
        NAME,
        "synthetic",
        fixtures,
        fixtures,
        results["seconds"],
        results["positive"],
        results["positive"],
        notes=f"Exact expected rule sets. {results['negative']} clean controls. No errors. Synthetic only.",
    )
    save("receipt.json", {"sweep_id": sid, "hit_ids": ids, "benchmark_ids": [bid, tid], "tests": results})
    print(read("receipt.json"))


def queue():
    receipt = read("receipt.json")
    ranked = sorted(read("reviewed.json").items(), key=lambda item: -item[1]["score"])
    ingest.DATA_DIR = OUT / "queue"
    for pid, _ in ranked[:2]:
        with db.db_session() as conn:
            record = conn.execute("SELECT status,xml_path FROM papers WHERE id=?", (pid,)).fetchone()
        if record:
            print(pid, "already present", record["status"])
            continue
        paper = ingest.fetch_pmc_paper(pid, field_override="Diagnostic biomarkers")
        if not paper["xml_path"] or paper["status"] != "queued":
            raise ValueError(f"Incomplete ingest for {pid}")
        receipt.setdefault("queued", []).append(pid)
        save("receipt.json", receipt)
        print(pid, paper["status"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    commands = {"fetch": fetch, "test": test, "scan": scan, "log": log, "queue": queue}
    cli.add_argument("command", choices=commands)
    OUT.mkdir(parents=True, exist_ok=True)
    commands[cli.parse_args().command]()
