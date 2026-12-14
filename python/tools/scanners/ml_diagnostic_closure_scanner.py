"""JATS same-row clinical metric checks. Run with python -m tools.scanners.ml_diagnostic_closure_scanner paths...

All results are candidates. A confidence procedure need not contain the
estimate or respect parameter bounds. Confirm the method, score, endpoint,
threshold, split, averaging and printed cells in the primary sources.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import unicodedata
from collections import Counter
from fractions import Fraction as F
from functools import lru_cache
from pathlib import Path

from tools.corpus_prep import xml_root
from tools.scanners.tabhash_impossibility_scanner import clean, grid

NAMES = {
    "p": r"precision|ppv|positive predictive value",
    "s": r"recall|sensitivity|sens?\.?|tpr|true positive rate",
    "c": r"specificity|spe[c]?\.?|tnr|true negative rate",
    "f1": r"f[ -]?1(?:[ -]?(?:score|measure))?|dice(?: similarity)?(?: coefficient| score)?|f[ -]?measure",
    "lr+": r"\+lr|lr\s*\+(?:ve)?|lhr\+|plr|positive likelihood ratio|likelihood ratio \(\+\)",
    "lr-": r"-lr|lr\s*-(?:ve)?|lhr-|nlr|negative likelihood ratio|likelihood ratio \(-\)",
    "dor": r"dor|diagnostic odds ratio",
    "j": r"youden(?:'s|s)?(?:[ ']+j)?(?: index| statistic)?|j index",
    "ba": r"balanced accuracy|balanced acc\.?|bacc",
    "auc": r"auc(?:[ -]?roc)?|roc[ -]?auc|auroc|area under (?:the )?(?:roc )?curve",
    "ci": r"95% (?:ci|confidence interval)(?: (?:of|for) (?:the )?(?:auc|auroc))?",
    "low": r"(?:95% ci )?lower(?: bound| limit)?",
    "high": r"(?:95% ci )?upper(?: bound| limit)?",
    "pi": r"prevalence|event rate|π",
    "pt": r"threshold probability|probability threshold|p[_ ]?t|risk threshold",
    "nb": r"net benefit|nb",
    "snb": r"standardi[sz]ed (?:net benefit|nb)|snb",
    "tp": r"true positives?|tp",
    "fp": r"false positives?|fp",
    "n": r"n|sample size|total n",
}
AVERAGE = re.compile(
    r"\b(?:macro|micro|weighted|averag\w*|means?|pooled|cross[ -]?validat\w*|\d+[ -]?fold|multi[ -]?(?:class|label)\w*|meta[ -]?analys\w*|summary roc|smoothed|bootstrap\w*|partial auc|time[ -]?dependent)\b|±",
    re.IGNORECASE,
)
NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)\s*%?"
PAIR = rf"({NUM})\s*(?:-|to|,|~)\s*({NUM})"
CI = re.compile(rf"[\[(]?\s*{PAIR}\s*[\])]?%?", re.IGNORECASE)
CELL = re.compile(
    rf"({NUM})(?:\s*[\[(]\s*(?:95\s*%\s*CI\s*[:,]?\s*)?{PAIR}\s*[\])]%?)?",
    re.IGNORECASE,
)
CI_LABEL = re.compile(r"95\s*%\s*(?:ci|confidence interval)s?", re.IGNORECASE)


def norm(t):
    return (
        unicodedata.normalize("NFKC", t)
        .lower()
        .translate(str.maketrans("−–—’", "---'"))
        .strip()
    )


@lru_cache(maxsize=16384)
def kind(header):
    h = norm(header)
    h = CI_LABEL.sub("95% ci", h)
    h = re.sub(r"\s+", " ", h).strip(" *†‡.,")
    if h.startswith("95% ci"):
        if h == "95% ci":
            return "ci"
    else:
        h = re.sub(r"[ ,(\[]*95% ci[)\]]?$", "", h)
    h = re.sub(r"\s*(?:\(%\)|%|per 100)$", "", h).strip(" ,")
    for k, pattern in NAMES.items():
        if re.fullmatch(pattern, h):
            return k
    return None


def interval(token, unit=1):
    """Closed half-unit in the last printed place, with no floating-point tolerance."""
    x = token.strip(" %")
    half = F(1, 2 * 10 ** len(x.partition(".")[2]))
    return (F(x) - half) / unit, (F(x) + half) / unit


def complement(x):
    return 1 - x[1], 1 - x[0]


def ratio(x, y):
    return x[0] / y[1], x[1] / y[0] if y[0] else None


def harmonic(x, y):
    return 2 * x * y / (x + y) if x + y else F(0)


def evaluate(v, counts):
    """Interval endpoints are monotone extrema. None denotes an unbounded upper end."""
    hits = []

    def test(code, target, allowed):
        counts[code] += 1
        a, b = v[target]
        lo, hi = allowed
        if (lo is not None and b < lo) or (hi is not None and a > hi):
            hits.append(
                {
                    "check": code,
                    "target": target,
                    "allowed": [str(x) if x is not None else None for x in allowed],
                }
            )

    if {"p", "s", "f1"} <= v.keys():
        test("M1.F1", "f1", tuple(map(harmonic, v["p"], v["s"])))
    if {"lr+", "lr-", "dor"} <= v.keys() and v["lr-"][1] > 0:
        test("M2.DOR", "dor", ratio(v["lr+"], v["lr-"]))
    if {"s", "c"} <= v.keys():
        s, c = v["s"], v["c"]
        a, b = s
        d, e = c
        if "lr+" in v:
            test("M2.LR+", "lr+", ratio(s, complement(c)))
        if "lr-" in v:
            test("M2.LR-", "lr-", ratio(complement(s), c))
        if "dor" in v:
            test(
                "M2.DOR.sc",
                "dor",
                ratio((a * d, b * e), ((1 - b) * (1 - e), (1 - a) * (1 - d))),
            )
        if "j" in v:
            test("M2.J", "j", (a + d - 1, b + e - 1))
        if "ba" in v:
            test("M2.BA", "ba", ((a + d) / 2, (b + e) / 2))
        if "auc" in v:
            test("M3.ROC", "auc", (a * d, 1 - (1 - b) * (1 - e)))
    if {"auc", "low", "high"} <= v.keys():
        lower, upper = v["low"], v["high"]
        if lower[0] <= upper[1]:
            test("M3.CI", "auc", (lower[0], upper[1]))
        for k in ("low", "high"):
            test("M3.domain", k, (0, 1))
        test("M3.order", "low", (None, upper[1]))
    if "pt" in v and v["pt"][1] < 1:
        w = ratio(v["pt"], complement(v["pt"]))
        for k in ("nb", "snb"):
            if k not in v:
                continue
            std = k == "snb"
            if std and ("pi" not in v or v["pi"][0] <= 0):
                continue
            if "pi" in v:
                l, h = v["pi"]
                test(
                    "M4.ceiling",
                    k,
                    (None, 1 if std else h),
                )
                if {"s", "c"} <= v.keys():
                    lower = l * a - (1 - l) * (1 - d) * w[1]
                    upper = h * b - (1 - h) * (1 - e) * w[0]
                    test(
                        "M4.rates", k, (lower / l, upper / h) if std else (lower, upper)
                    )
            if {"tp", "fp", "n"} <= v.keys():
                tp, fp, n = (v[i][0] for i in ("tp", "fp", "n"))
                if n and tp + fp <= n:
                    lo, hi = (tp - fp * w[1]) / n, (tp - fp * w[0]) / n
                    if std:
                        lo, hi = min(lo / l, lo / h), max(hi / l, hi / h)
                    test("M4.counts", k, (lo, hi))
    return hits


def values(columns, row, context):
    v = {}
    auc_unit = 1
    for k, (i, h) in columns.items():
        token = norm(row[i])
        if k in ("ci", "low", "high"):
            continue
        if k in ("tp", "fp", "n"):
            if re.fullmatch(r"\d+", token):
                v[k] = (F(token),) * 2
            continue
        m = CELL.fullmatch(token)
        if not m:
            continue
        value = F(m[1].strip(" %"))
        pct = "%" in CI_LABEL.sub("", h) or "%" in m[1] or "per 100" in h.lower()
        if k in ("dor", "lr+", "lr-"):
            if pct or value < 0:
                continue
            unit = 1
        elif k in ("nb", "snb"):
            unit = 100 if pct else 1
        else:
            # Within a percentage column, a displayed 0.6 may mean 0.6%.
            pct |= k in ("s", "c", "p", "f1") and bool(
                re.search(r"data (?:are|presented as) %", context, re.IGNORECASE)
            )
            if k == "j" and not pct and 1 < abs(value) <= 2:
                continue  # Some tables explicitly use sensitivity + specificity.
            unit = 100 if pct or abs(value) > 1 else 1
            if not (-1 if k == "j" else 0) <= value / unit <= 1:
                continue
        x, y = interval(m[1], unit)
        if k in ("nb", "snb"):
            v[k] = (x, y)
        elif k in ("dor", "lr+", "lr-"):
            v[k] = (max(F(0), x), y)
        else:
            v[k] = (max(F(-1 if k == "j" else 0), x), min(F(1), y))
        if k == "auc":
            auc_unit = unit
            if m[2] and CI_LABEL.search(context + " " + token):
                bounds = m.groups()[1:]
                # Example of mixed units: 0.821 (78.0–86.1).
                ci_unit = 100 if all(F(t.strip(" %")) > 2 for t in bounds) else unit
                v["low"], v["high"] = [interval(t, ci_unit) for t in bounds]
    if "auc" in v and "low" not in v:
        if "ci" in columns and columns["ci"][0] == columns["auc"][0] + 1:
            m = CI.fullmatch(norm(row[columns["ci"][0]]))
            if m:
                v["low"], v["high"] = [interval(t, auc_unit) for t in m.groups()]
        elif (
            {"low", "high"} <= columns.keys()
            and columns["low"][0] > columns["auc"][0]
            and columns["high"][0] == columns["low"][0] + 1
            and all(CI_LABEL.search(columns[k][1]) for k in ("low", "high"))
        ):
            for k in ("low", "high"):
                t = norm(row[columns[k][0]])
                if re.fullmatch(NUM, t):
                    v[k] = interval(t, auc_unit)
    return v


def decision_columns(headers, row, columns, context, counts):
    """Invert unstandardized treat-all NB to bound prevalence on the same row.

    NB_all = (pi - pt)/(1 - pt), so pi = pt + (1 - pt) NB_all.
    Treat-none, differences and interventions avoided are not model benefits.
    """
    if "pt" not in columns or re.search(
        r"standardi[sz]ed|per 1000", context, re.IGNORECASE
    ):
        return []
    benefits = {
        norm(h): i
        for i, h in enumerate(headers)
        if re.match(r"net benefits? ", norm(h))
    }
    baseline = [i for h, i in benefits.items() if h.endswith(" treat all")]
    if len(baseline) != 1 or not any(h.endswith(" treat none") for h in benefits):
        return []
    i = baseline[0]
    v = values({"pt": columns["pt"], "nb": (i, headers[i])}, row, context)
    if "pt" not in v or "nb" not in v or v["pt"][1] >= 1 or v["nb"][1] > 1:
        return []
    pi = tuple(t + (1 - t) * nb for t, nb in zip(v["pt"], v["nb"], strict=True))
    if pi[1] < 0:
        return []
    hits = []
    for h, j in benefits.items():
        if re.search(
            r"treat (?:all|none)|advantage|difference|increment|change|gain|relative", h
        ):
            continue
        model = values({"nb": (j, headers[j])}, row, context)
        if "nb" not in model:
            continue
        counts["M4.treat_all"] += 1
        if model["nb"][0] > pi[1]:
            hits.append(
                {
                    "check": "M4.treat_all",
                    "target": headers[j],
                    "allowed": [None, str(pi[1])],
                    "derived": {
                        k: list(map(str, x))
                        for k, x in [
                            ("pt", v["pt"]),
                            ("all", v["nb"]),
                            ("pi", pi),
                            ("nb", model["nb"]),
                        ]
                    },
                }
            )
    return hits


def scan_table(headers, rows, note="", counts=None):
    if counts is None:
        counts = Counter()
    context = " ".join([note, *headers])
    if AVERAGE.search(context) or re.search(
        r"adjusted (?:sensitivity|specificity)|prevalence[ -]corrected|utility[ -]adjusted",
        context,
        re.IGNORECASE,
    ):
        return []
    columns = {}
    for i, h in enumerate(headers):
        k = kind(h)
        if not k:
            continue
        if k in columns:
            return []
        columns[k] = (i, h)
    if len(columns) < 2 and "auc" not in columns and "pt" not in columns:
        return []
    if "auc" in columns and re.search(
        r"precision[ -]recall|\bpr[ -]?auc|pharmacokinetic", context, re.IGNORECASE
    ):
        return []
    if "nb" in columns and re.search(
        r"standardi[sz]ed (?:net benefit|NB)", note, re.IGNORECASE
    ):
        if "snb" in columns:
            return []
        columns["snb"] = columns.pop("nb")
    hits = []
    for i, row in enumerate(rows, 1):
        if (
            len(row) != len(headers)
            or AVERAGE.search(" ".join(row))
            or any(
                re.fullmatch(
                    r"p[ -]?(?:value)?|differences?|SE|SD", cell, re.IGNORECASE
                )
                for cell in row
            )
        ):
            continue
        v = values(columns, row, context)
        results = evaluate(v, counts)
        if "pt" in columns:
            results.extend(decision_columns(headers, row, columns, context, counts))
        for hit in results:
            hits.append(
                dict(
                    row_number=i,
                    headers=headers,
                    row=row,
                    intervals={k: list(map(str, t)) for k, t in v.items()},
                    **hit,
                )
            )
    return hits


def tables(raw):
    root = xml_root(raw)
    for el in root.iter("*"):
        if el.tag.startswith("{"):
            el.tag = el.tag.split("}", 1)[1]
    if root.get("article-type") in ("review-article", "systematic-review"):
        return
    for wrap in root.iter("table-wrap"):
        for t in wrap.iter("table"):
            headers, rows = grid(t)
            yield {
                "label": clean(wrap.find("label")),
                "id": wrap.get("id"),
                "note": " ".join(
                    clean(wrap.find(tag)) for tag in ("caption", "table-wrap-foot")
                ),
                "headers": headers,
                "rows": rows,
            }


def scan_xml(raw, counts=None):
    return [
        dict(table=t["label"], table_id=t["id"], note=t["note"], **hit)
        for t in tables(raw)
        for hit in scan_table(t["headers"], t["rows"], t["note"], counts)
    ]


if __name__ == "__main__":
    counts = Counter()
    for arg in sys.argv[1:]:
        path = Path(arg)
        raw = path.read_bytes()
        for hit in scan_xml(
            gzip.decompress(raw) if path.suffix == ".gz" else raw, counts
        ):
            print(json.dumps(dict(path=arg, **hit)))
    print(dict(counts), file=sys.stderr)
