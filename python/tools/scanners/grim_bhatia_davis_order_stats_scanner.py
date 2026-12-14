"""Exact necessary conditions for raw clinical summaries. Candidates require review.

Run from repository root with -B -m tools.scanners.grim_bhatia_davis_order_stats_scanner
and an index prepared by the Wave 16 extract.py. Coordinates are one-based within
the expanded JATS body and include the stub column. No database side effects.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from fractions import Fraction as F
from functools import lru_cache
from math import ceil, floor, isqrt
from pathlib import Path

D = Path(__file__).resolve().parents[2] / "data/sweeps/grim_bhatia_w16"


def interval(s):
    v = F(s)
    h = F(1, 2 * 10 ** len(s.partition(".")[2]))
    return v - h, v + h


def bounded(mean, sd, n, a, b):
    """Conservative closed rounding envelope. Return exact proof if disjoint."""
    lo, hi = interval(mean)
    a, b = F(a), F(b)
    if a > b:
        return {"reason": "reversed extrema", "min_lower": str(a), "max_upper": str(b)}
    if lo > b or hi < a:
        return {
            "reason": "mean",
            "domain": [str(a), str(b)],
            "mean_interval": [str(lo), str(hi)],
        }
    if sd is None or n == 1:
        return
    x = max(max(lo, a), min(min(hi, b), (a + b) / 2))
    # Unknown sample size: n/(n-1) <= 2 for every n >= 2.
    m = n or 2
    limit = F(m, m - 1) * (x - a) * (b - x)
    low = max(0, interval(sd)[0])
    if low**2 > limit:
        return {
            "reason": "variance",
            "domain": [str(a), str(b)],
            "mean_interval": [str(lo), str(hi)],
            "maximizing_mean": str(x),
            "sd_lower": str(low),
            "variance_upper": str(limit),
            "n_bound": m,
        }


def nonnegative(mean, sd, n):
    hi = interval(mean)[1]
    low = max(0, interval(sd)[0])
    if hi < 0:
        return {"reason": "negative mean", "mean_upper": str(hi)}
    if n and n >= 2 and low**2 > n * hi**2:
        return {
            "reason": "nonnegative variance",
            "mean_upper": str(hi),
            "sd_lower": str(low),
            "variance_upper": str(n * hi**2),
        }


def order(fields):
    """Closed intervals admit a monotonic selection iff no earlier lower exceeds a later upper."""
    for j, (key, s) in enumerate(fields):
        for prev, t in fields[:j]:
            if interval(t)[0] > interval(s)[1]:
                return {
                    "reason": "order",
                    "left": prev,
                    "right": key,
                    "left_lower": str(interval(t)[0]),
                    "right_upper": str(interval(s)[1]),
                }


def int_range(lo, hi, printed):
    # Nonnegative values: lower tie allowed by half-up, upper only by half-even at even last digit.
    return ceil(lo), floor(hi) - int(hi.denominator == 1 and int(printed[-1]) % 2 == 1)


def squares(n, total, cap):
    """Extremal sum of squares of n integers in [0,cap] at fixed total."""
    k, r = divmod(total, n)
    u, v = divmod(total, cap) if cap else (0, 0)
    return n * k * k + (2 * k + 1) * r, u * cap * cap + v * v


@lru_cache(80000)
def attainable(n, total, cap, lo, hi):
    """Branch on the largest observation. Prune by parity and sharp convex extrema."""
    if total < 0 or total > n * cap:
        return False
    bottom, top = squares(n, total, cap)
    lo = max(bottom, lo)
    hi = min(top, hi)
    lo += (total - lo) % 2
    hi -= (hi - total) % 2
    if lo > hi:
        return False
    if lo == bottom or hi == top:
        return True
    # Here total and hi are positive. x_max >= sum(x^2)/sum(x).
    first = max((total + n - 1) // n, (lo + total - 1) // total)
    last = min(
        cap, total, isqrt(hi), (total + isqrt((n - 1) * (n * hi - total**2))) // n
    )
    for x in range(last, first - 1, -1):
        if attainable(n - 1, total - x, x, lo - x * x, hi - x * x):
            return True
    return False


def grim(mean, sd, n, a, b):
    """Reject only if neither rounding convention nor divisor works for any n-2..n."""
    ml, mh = interval(mean)
    if sd is not None:
        sl, sh = interval(sd)
        sl = max(0, sl)
    trials = []
    for m in range(n, max(1, n - 3), -1):
        left, right = int_range(m * ml, m * mh, mean)
        for s in range(
            max(left, a * m), min(right, b * m if b is not None else right) + 1
        ):
            if sd is None:
                return
            t = s - a * m
            for divisor in (m - 1, m):
                offset = F(t * t, m)
                l, h = int_range(divisor * sl**2 + offset, divisor * sh**2 + offset, sd)
                cap = min(t, b - a) if b is not None else t
                if attainable(m, t, cap, l, h):
                    return
                trials.append(
                    {
                        "n": m,
                        "sum": s,
                        "divisor": divisor,
                        "shift": a,
                        "sum_sq_interval": [l, h],
                    }
                )
    return {
        "reason": "GRIMMER" if trials else "GRIM",
        "trials": trials,
        "tested_n": list(range(n, max(1, n - 3), -1)),
        "domain": [a, b],
    }


NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
SPAN = rf"[\[(]\s*({NUM})\s*(?:to|[-,;])\s*({NUM})\s*[\])]"
MED = re.compile(rf"({NUM})\s*{SPAN}(?:\s*[,;]?\s*{SPAN})?")
PAIR = re.compile(
    rf"({NUM})\s*%?\s*(?:±\s*({NUM})|\(\s*({NUM})\s*\))\s*%?(?:\s*[,;]?\s*{SPAN})?"
)
PLAIN = re.compile(NUM)
EXCLUDE = re.compile(
    r"\b(?:changes?|changed|delta|difference[s]?|reduction|increase|improvement|gain|decrease|relative|normalized|normalised|rescaled|transformed|adjusted|ancova|weighted|imput\w*|ls[- ]?means?|least[- ]squares?|estimated marginal|model[- ]based|item[- ]averaged|mean item|per item|average item|standardized|standardised|z[- ]?scores?|log\w*|ratio|percentile)\b|[δ∆]|%\s*of max"
)
AMBIG = re.compile(
    r"\b(?:se|sem|standard errors?|variance|ic|ci|cri|credible intervals?|confidence intervals?|sd of|2\s*[x×*]?\s*s\.?d|two standard deviations?)\b|±\s*2\s*(?:standard|sd)"
)
MEAN = re.compile(r"\bmeans?\b")
SD = re.compile(r"\b(?:s\.?d\.?s?|standard deviations?)\b")
MEDIAN = re.compile(r"\bmedians?\b")
IQR = re.compile(r"\b(?:iqrs?|interquartile|q1\s*[-,/–]\s*q3|25th.*75th)\b")
RANGE = re.compile(r"\b(?:ranges?|min(?:imum)?\s*[-,/; ]+\s*max(?:imum)?)\b")
MISSING = re.compile(
    r"\b(?:missing|incomplete|available cases?|attrition|lost to follow|drop[- ]?outs?|varying n|multiple observations?|prorat\w*|averaged|repeated measures?|multiple imputation)\b"
)
N = re.compile(r"\bn\s*[=:]\s*([1-9]\d*)\b(?![.,]\d)")
COUNT = re.compile(
    r"^(?:number of (?:falls|visits|admissions|hospitalizations|episodes|events|seizures|sick days|days absent|days of absence)|(?:count of )?(?:sick days|days absent|days of absence))\b"
)
NONNEG = re.compile(
    r"^(?:age\b(?! at| of)|weight\b|body mass index\b|bmi\b|height\b|length of stay\b|hospital stay\b|duration\b|time to\b|creatinine\b|blood loss\b|hospital days\b)"
)
SCALES = {
    "mmse": (0, 30),
    "moca": (0, 30),
    "epds": (0, 30),
    "phq-9": (0, 27),
    "gad-7": (0, 21),
    "gcs": (3, 15),
    "apgar": (0, 10),
    "nihss": (0, 42),
    "barthel": (0, 100),
    "mrs": (0, 6),
    "ecog": (0, 5),
    "kps": (0, 100),
    "hads-a": (0, 21),
    "hads-d": (0, 21),
    "hads-total": (0, 42),
    "panss-pos": (7, 49),
    "panss-neg": (7, 49),
    "panss-total": (30, 210),
    "spo2": (0, 100),
    "lvef": (0, 100),
    "vas": (0, 10),
    "nrs": (0, 10),
}
INTEGER = {"mmse", "moca", "epds", "phq-9", "gad-7", "gcs", "apgar", "nihss", "count"}
SCALE = re.compile(
    r"\b(?:mmse|moca|epds|phq[- ]?9|gad[- ]?7|gcs|apgar|nihss|barthel|mrs|ecog|kps|hads[- ](?:anxiety|depression|a|d|total)|panss[- ](?:pos(?:itive)?|neg(?:ative)?|total)|spo2|lvef|vas|nrs)\b"
)
MODIFIED = re.compile(
    r"\b(?:grade|gap|modified|abbreviated|short|subscale|items?|component|version|motor|verbal|eye|adapted|adjustment|partial|subscore|t[- ]score|deficit|change|percentage|rate|proportion|index of|percent|maximum possible)\b|[<>≤≥=]"
)


def norm(s):
    return " ".join(
        s.lower()
        .translate(str.maketrans("–—−‐‑₂", "-----2"))
        .replace("+/-", "±")
        .split()
    )


def age_bounds(methods):
    matches = set(
        re.findall(
            r"(?:eligib\w*|inclusion|included|enrolled|recruited|participants were|patients were)[^.;]{0,90}?\b(?:age[d]?|ages)(?: of| between| from| range of| was)?\s*[:(]?\s*(\d{1,3})\s*(?:-|to|and)\s*(\d{1,3})\s*(?:years?|yrs?)\b",
            methods,
        )
    )
    if len(matches) == 1:
        a, b = map(int, matches.pop())
        if 0 < a < b <= 120:
            return a, b


def scale(label, context, ages):
    if re.search(
        r"\b(?:gap|group|category|strata|quartile)\b|[<>≤≥]|\bn\s*\(?%|\bage\s+\d",
        label,
    ):
        return
    if COUNT.search(label):
        return "count", 0, None
    if re.match(r"^age(?:\s|[,(:]|$)", label) and not re.search(
        r"\b(?:at|of|onset|months?|weeks?|days?|diagnosis|gestational|maternal|infant|child|partner)\b",
        label,
    ):
        if ages and re.search(r"years?|yrs?", label):
            return "age", *ages
        return "age", 0, None
    hits = SCALE.findall(label)
    if len(hits) != 1:
        if NONNEG.search(label):
            return "nonnegative", 0, None
        return
    if MODIFIED.search(label.replace("modified rankin", "rankin")):
        return
    key = hits[0].replace(" ", "-").replace("phq9", "phq-9").replace("gad7", "gad-7")
    key = {
        "hads-anxiety": "hads-a",
        "hads-depression": "hads-d",
        "panss-positive": "panss-pos",
        "panss-negative": "panss-neg",
    }.get(key, key)
    a, b = SCALES[key]
    if key in ("spo2", "lvef"):
        if "%" not in label:
            return
    elif (
        "%" in label or re.search(r"\b0\s*(?:-|to)\s*100\b|/100\b", label) and b != 100
    ):
        return
    if key in ("vas", "nrs") and (
        not re.search(r"\bpain\b", label)
        or not (
            re.search(r"\b0\s*(?:-|to)\s*10\b|/10\b", label)
            or re.search(rf"\b{key}\b[^.;]{{0,40}}\b0\s*(?:-|to)\s*10\b", context)
        )
        or "mm" in label
    ):
        return
    if (
        key == "mrs"
        and "rankin" not in context + " " + label
        and "mrs score" not in label
    ):
        return
    if (
        key == "gcs"
        and "glasgow" not in context + " " + label
        and "gcs score" not in label
        and label != "gcs"
    ):
        return
    if re.search(
        r"\b(?:scaled|converted|normalized|normalised|rescaled)\b.{0,30}\b100\b",
        context,
    ):
        return
    if b < 100 and re.search(
        rf"\b{re.escape(hits[0])}\b[^.;]{{0,60}}(?:0\s*(?:-|to)\s*100\b|/100\b)",
        context,
    ):
        return
    return key, a, b


def summary_kind(local, note):
    for text in (local, note):
        if AMBIG.search(text):
            return
        med = bool(MEDIAN.search(text))
        mean = bool(MEAN.search(text))
        iqr = bool(IQR.search(text))
        sd = bool(SD.search(text))
        if med and mean:
            return
        if med or iqr:
            if not mean and not sd:
                return "median"
            return
        if sd or mean:
            if sd:
                return "sd"
            if RANGE.search(text):
                return "range"
            return "mean"


def header_order(headers):
    fields = []
    for c, h in enumerate(headers):
        m = re.fullmatch(
            r"(min(?:imum)?|q1|25th(?: percentile)?|median|q2|50th(?: percentile)?|q3|75th(?: percentile)?|max(?:imum)?|mean|sd)",
            h,
        )
        if m:
            fields.append((m[0], c))
    ranks = {
        "min": 0,
        "minimum": 0,
        "q1": 1,
        "25th": 1,
        "median": 2,
        "q2": 2,
        "50th": 2,
        "q3": 3,
        "75th": 3,
        "max": 4,
        "maximum": 4,
        "mean": 5,
        "sd": 6,
    }
    idx = {ranks[h.split()[0]]: c for h, c in fields}
    if (
        not any(re.fullmatch(r"q[4-9]\d*", h) for h in headers)
        and len(idx) == len(fields)
        and len(idx) >= 2
    ):
        return idx
    return {}


def scan_table(table, methods="", ages=None, stats=None):
    if stats is None:
        stats = Counter()
    key, tid, title, note, headers, rows = table
    headers = list(map(norm, headers))
    note = norm(note)
    fields = header_order(headers)
    out = []
    failures = defaultdict(list)
    modeled = re.search(
        r"\b(?:ancova|analysis of covariance|least[- ]squares?|ls[- ]means?|weighted means?|item[- ]averaged)\b",
        methods,
    )
    raw_table = not (
        (
            modeled
            and not re.search(
                r"\bbaseline (?:characteristics|data|demographics)\b", note
            )
        )
        or any(MISSING.search(h) for h in headers)
        or EXCLUDE.search(note)
        or MISSING.search(note)
        or any(MISSING.search(norm(" ".join(row))) for row in rows)
    )
    sizes = [set(map(int, N.findall(h))) for h in headers]

    def emit(detector, proof):
        stats[detector] += 1
        if proof:
            out.append(dict(cell, detector=detector, **proof))

    section = ""
    for i, row in enumerate(rows, 1):
        if not row:
            continue
        label = norm(row[0])
        if label and not any(row[1:]):
            section = label
            continue
        if fields:
            vals = {
                k: norm(row[j])
                for k, j in fields.items()
                if PLAIN.fullmatch(norm(row[j]))
            }
            cell = {
                "table": key,
                "id": tid,
                "title": title,
                "row": i,
                "col": [j + 1 for j in fields.values()],
                "label": label,
                "header": headers,
                "value": row,
                "n": None,
            }
            seq = [
                (["min", "q1", "median", "q3", "max"][k], vals[k])
                for k in sorted(vals)
                if k <= 4
            ]
            if len(seq) >= 2:
                emit("G2.order", order(seq))
            if (
                {0, 4, 5} <= vals.keys()
                and not EXCLUDE.search(label + " " + note)
                and not AMBIG.search(note)
            ):
                emit(
                    "G2.range",
                    bounded(
                        vals[5],
                        vals.get(6),
                        None,
                        interval(vals[0])[0],
                        interval(vals[4])[1],
                    ),
                )
        for j, val in enumerate(row[1:], 1):
            if not val or not any(ch in val for ch in "±([0123456789"):
                continue
            s = norm(val).rstrip("*†‡ ")
            if not s or len(s) > 100:
                continue
            pair = PAIR.fullmatch(s)
            med = MED.fullmatch(s) if not pair else None
            if (
                not pair
                and not med
                and not (
                    PLAIN.fullmatch(s)
                    and (
                        MEAN.search(headers[j] + " " + label)
                        or note in ("mean", "means")
                    )
                )
            ):
                continue
            local = label + " " + headers[j]
            kind = summary_kind(local, note)
            if not kind or EXCLUDE.search(local) or AMBIG.search(local):
                continue
            if re.search(
                r"^(?:p(?:[- ]?value)?|sig\.?|t|f|z|n|r|rho)(?:$|\s*\()|\b(?:spacing|encounter|frequency|h-1|correlation|dyad|odds ratio)\b",
                headers[j],
            ):
                continue
            n = next(iter(sizes[j])) if len(sizes[j]) == 1 else None
            cell = {
                "table": key,
                "id": tid,
                "title": title,
                "row": i,
                "col": j + 1,
                "label": label,
                "header": headers[j],
                "value": val,
                "n": n,
            }
            if med:
                center, lo, hi, mn, mx = med.groups()
                if kind == "median":
                    if re.search(r"max(?:imum)?\s*-\s*min(?:imum)?", local):
                        continue
                    if not re.search(
                        r"quartile|iqr|range|q1|25th|p25|min\s*[-, ]+\s*max",
                        local + " " + note,
                    ):
                        continue
                    if (
                        any(
                            re.fullmatch(r"\d{1,3}\.\d{3}", v)
                            and F(v) < F(center) / 100
                            for v in (lo, hi)
                        )
                        and F(center) > 100
                    ):
                        continue
                    names = (
                        ("min", "max")
                        if RANGE.search(local + " " + note)
                        and not IQR.search(local + " " + note)
                        else ("q1", "q3")
                    )
                    seq = [(names[0], lo), ("median", center), (names[1], hi)]
                    if mn is not None:
                        if not re.search(
                            r"min\s*[-, ]+\s*max|(?<!interquartile )\brange\b",
                            local + " " + note,
                        ) or not IQR.search(local + " " + note):
                            continue
                        seq = [("min", mn), *seq, ("max", mx)]
                    emit("G2.order", order(seq))
                elif kind == "range":
                    emit(
                        "G2.range",
                        bounded(center, None, n, interval(lo)[0], interval(hi)[1]),
                    )
                continue
            if (
                kind not in ("sd", "mean")
                or EXCLUDE.search(note + " " + section)
                or AMBIG.search(note + " " + section)
            ):
                continue
            if pair:
                if kind != "sd" or (
                    "±" in local and re.search(r"±\s*(?:2|two)\b", local)
                ):
                    continue
                mean, pm, par, lo, hi = pair.groups()
                sd = pm or par
                if sd.startswith("-"):
                    continue
                if lo is not None:
                    if not RANGE.search(local + " " + note) or IQR.search(
                        local + " " + note
                    ):
                        continue
                    emit(
                        "G2.range",
                        bounded(mean, sd, n, interval(lo)[0], interval(hi)[1]),
                    )
            else:
                if kind != "mean":
                    continue
                mean, sd = s, None
            if re.search(r"\b(?:median|iqr|interquartile)\b", local):
                continue
            if re.search(r"\b(?:median|iqr|interquartile)\b", note) and not SD.search(
                local
            ):
                continue
            if (
                pair
                and par is not None
                and not SD.search(local)
                and not re.search(
                    r"means?\s*(?:±|\(|and|with|\[|,)?\s*(?:sd|standard deviation)",
                    note,
                )
            ):
                continue
            if (
                pair
                and par is not None
                and re.search(
                    r"\bn\s*\(?%|\bnumber\s*\(%|[<>≤≥]|^(mild|moderate|severe)$",
                    headers[j],
                )
            ):
                continue
            if j >= 2 and (
                headers[1] in ("subgroup", "group", "category")
                or re.search(r"\b(?:mean|sd)\b", headers[j])
                and not N.search(headers[j])
                and re.search(r"\b(age|anxiety|depression)\b", headers[j])
            ):
                continue
            if (
                j
                and re.search(r"\bn$", headers[j - 1])
                and row[j - 1].isdigit()
                and headers[j].endswith(" value")
            ):
                n = int(row[j - 1])
            if not (SCALE.search(label) or COUNT.search(label) or NONNEG.search(label)):
                continue
            domain = scale(label, note + " " + methods, ages)
            if domain is None:
                continue
            name, a, b = domain
            if name == "age" and re.search(
                r"followed up at ages|at ages [0-9]+ and", methods
            ):
                continue
            cell.update(scale=name, mean=mean, sd=sd, n=n)
            if b is not None:
                emit("G1", bounded(mean, sd, n, a, b))
            if n and sd:
                emit("G2.nonnegative", nonnegative(mean, sd, n))
            if (
                name in INTEGER
                and raw_table
                and not MISSING.search(local)
                and n
                and 2 <= n <= 99
                and re.fullmatch(r"\d{1,5}\.\d\d", mean)
                and (not sd or F(sd) <= 1000)
                and F(mean) <= 1000
                and not re.search(
                    r"\b(?:per|rate|average|average[d]?|monthly|weekly|daily|estimated|marginal)\b|/",
                    label,
                )
            ):
                stats["G3"] += 1
                if proof := grim(mean, sd, n, a, b):
                    failures[j].append(dict(cell, detector="G3", **proof))
    for group in failures.values():
        independent = len(
            {v["scale"] if v["scale"] != "count" else v["label"] for v in group}
        )
        for v in group:
            if independent >= 3 or v["reason"] == "GRIMMER":
                out.append(dict(v, independent=independent))
            else:
                stats["suppressed"] += 1
    return out


def scan_article(item):
    stats = Counter()
    hits = []
    if item["tables"]:
        methods, tables = json.loads(
            gzip.decompress((D / "tables" / item["sha"]).read_bytes())
        )
        methods = norm(methods)
        ages = age_bounds(methods)
        for table in tables:
            stats["tables"] += 1
            for h in scan_table(table, methods, ages, stats):
                hits.append(dict(pid=item["pid"], sha=item["sha"], **h))
    return stats, hits


def run(keys, output):
    start = time.monotonic()
    data = [
        a
        for key in keys
        for a in json.loads((D / (key + ".index")).read_text())
        if "pid" in a
    ]
    ids = {a["doi"]: a["pid"] for a in data if a["doi"] and a["pid"].startswith("PMC")}
    for a in data:
        if not a["pid"].startswith("PMC"):
            a["pid"] = ids.get(a["doi"], a["pid"])
    unique = {a["sha"]: a for a in data}
    counts = Counter()
    flags = []
    with ProcessPoolExecutor(6) as ex:
        for stats, hits in ex.map(scan_article, unique.values(), chunksize=20):
            counts.update(stats)
            flags.extend(hits)
    result = {
        "papers": len({a["pid"] for a in data}),
        "versions": len(unique),
        "stats": dict(counts),
        "hits": flags,
    }
    (D / output).write_text(
        json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False)
    )
    print(
        output,
        result["papers"],
        len(unique),
        counts,
        len(flags),
        time.monotonic() - start,
    )


if __name__ == "__main__":
    run(sys.argv[1:-1], sys.argv[-1])
