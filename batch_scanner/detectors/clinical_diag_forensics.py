"""Conservative single-cohort consistency checks on structured table rows."""

import math
import re

import pymupdf
from defusedxml import ElementTree as ET

METRICS = ("sensitivity", "specificity", "ppv", "npv")
NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
DASHES = str.maketrans({c: "-" for c in "−–—‐"})
GROUPED = re.compile(r"\b\d{1,3}(?:,\d{3})+\b")
ESTIMATE = re.compile(
    rf"({NUMBER})\s*%?\s*(?:([\[(])\s*({NUMBER})\s*%?\s*(?:-|,|to)\s*({NUMBER})\s*%?\s*([\])]))?",
    re.IGNORECASE,
)


def numeric_text(text):
    return GROUPED.sub(lambda m: m[0].replace(",", ""), text.translate(DASHES)).strip()


def estimate(text):
    m = ESTIMATE.fullmatch(numeric_text(text))
    if not m:
        return []
    if not m[2]:
        return [m[1]]
    if (m[2], m[5]) not in (("(", ")"), ("[", "]")) or float(m[3]) == float(m[4]):
        return []
    return [m[1], m[3], m[4]]


def ci(p, n, method):
    z = 1.959963984540054
    if method == "wald":
        d = z * math.sqrt(p * (1 - p) / n)
        return max(0, p - d), min(1, p + d)
    center = (p + z * z / (2 * n)) / (1 + z * z / n)
    d = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return center - d, center + d


def without_level(value):
    return re.sub(
        r"95\s*%\s*(?:ci|confidence interval)\s*[:,]?",
        "",
        numeric_text(value),
        flags=re.IGNORECASE,
    )


def metric(value):
    text = re.sub(r"\d+\s*/\s*\d+", "", without_level(value))
    nums = estimate(text)
    if len(nums) not in (1, 3):
        return
    scale = 100 if "%" in text or float(nums[0]) > 1 else 1
    values = [float(s) / scale for s in nums]
    tol = [0.500001 * 10 ** -len(s.partition(".")[2]) / scale for s in nums]
    if all(0 <= v <= 1 for v in values) and tol[0] < 0.1:
        return values, tol


def check(row):
    rates = {k: m for k in METRICS if (m := metric(row.get(k, "")))}
    if not rates:
        return

    def integer(k):
        s = numeric_text(row.get(k, ""))
        return int(s) if s.isdigit() and len(s) < 10 else None

    n = integer("n")
    cases = integer("cases")
    if n and not cases and integer("controls"):
        cases = n - integer("controls")
    if cases and not n and integer("controls"):
        n = cases + integer("controls")
    if "sensitivity" in rates and "specificity" in rates:
        (a, _), (b, _) = rates["sensitivity"], rates["specificity"]
        if len(a) == len(b) == 3 and a[1:] == b[1:] and abs(a[0] - b[0]) > 0.01:
            yield "copied_diagnostic_ci"
    for k, (values, tol) in rates.items():
        p = values[0]
        den = integer(k + " n")
        ratio = re.search(r"(\d+)\s*/\s*(\d+)", numeric_text(row[k]))
        if ratio and int(ratio[2]) and abs(int(ratio[1]) / int(ratio[2]) - p) <= tol[0]:
            den = int(ratio[2])
        if n and cases and 0 < cases < n:
            if k == "sensitivity":
                den = cases
            if k == "specificity":
                den = n - cases
        if not den or not n or den >= n or len(values) != 3:
            continue
        lo, hi = values[1:]
        if not 0 < lo < p < hi < 1 or max(tol[1:]) > 0.0051:
            continue
        q = round(den * p) / den
        if abs(q - p) > tol[0]:
            continue
        for method in ("wald", "wilson"):
            l, u = ci(q, n, method)
            left, right = ci(q, den, method)
            if (
                abs(lo - l) <= tol[1]
                and abs(hi - u) <= tol[2]
                and right - left >= 1.5 * (hi - lo)
            ):
                yield f"{k}_full_cohort_{method}"
                break
    if n and cases and 0 < cases < n and len(rates) == 4:
        controls = n - cases

        def possible(k, size):
            (p, *_), (t, *_) = rates[k]
            return range(
                max(0, math.ceil((p - t) * size)),
                min(size, math.floor((p + t) * size)) + 1,
            )

        def matches(k, a, b):
            (p, *_), (t, *_) = rates[k]
            return b > 0 and abs(a / b - p) <= t

        tp, tn = possible("sensitivity", cases), possible("specificity", controls)
        if len(tp) * len(tn) <= 200000 and not any(
            matches("ppv", x, x + controls - y) and matches("npv", y, y + cases - x)
            for x in tp
            for y in tn
        ):
            yield "infeasible_confusion_matrix"
    # Only use explicit case quantiles, test direction and cutoff.
    quantiles = list(map(float, estimate(row.get("case iqr", ""))))
    cutoff = re.fullmatch(
        r"(>=|≤|≥|<=|>|<)\s*(" + NUMBER + ")", numeric_text(row.get("cutoff", ""))
    )
    if (
        cutoff
        and "sensitivity" in rates
        and len(quantiles) == 3
        and cases
        and cases >= 20
    ):
        med, q1, q3 = quantiles
        if not q1 <= med <= q3:
            return
        p, t = (x[0] for x in rates["sensitivity"])
        threshold = float(cutoff[2])
        above = cutoff[1][0] in ">≥"
        for q, bound in zip((q1, med, q3), (0.25, 0.5, 0.75)):
            if (threshold > q if above else threshold < q) and p - t > (
                1 - bound if above else bound
            ) + 1 / cases:
                yield "case_quantile_sensitivity_bound"
                break


def header(s):
    s = " ".join((s or "").lower().split())
    s = re.sub(r"\s*[\[(]?(?:95\s*%|%).*", "", s).strip()
    return {
        "total": "n",
        "total n": "n",
        "n total": "n",
        "n positive": "cases",
        "positive": "cases",
        "n negative": "controls",
        "negative": "controls",
        "positive predictive value": "ppv",
        "negative predictive value": "npv",
        "case median (iqr)": "case iqr",
        "cases median (iqr)": "case iqr",
        "threshold": "cutoff",
        "cut-off": "cutoff",
    }.get(s, s)


def tables(path):
    if path.suffix.lower() == ".pdf":
        with pymupdf.open(path) as doc:
            for i, page in enumerate(doc):
                if not re.search(
                    "sensitivity|specificity|PPV|NPV", page.get_text(), re.IGNORECASE
                ):
                    continue
                for table in page.find_tables().tables:
                    yield i + 1, table.extract()
    else:
        root = ET.parse(path).getroot()
        for i, table in enumerate(root.findall(".//{*}table"), 1):
            yield (
                i,
                [
                    [
                        " ".join("".join(c.itertext()).split())
                        for c in tr
                        if c.tag.split("}")[-1] in ("td", "th")
                    ]
                    for tr in table.findall(".//{*}tr")
                ],
            )


def scan(path):
    hits = []
    for idx, rows in tables(path):
        if not rows:
            continue
        if not set(map(header, rows[0])).intersection(METRICS):
            rows = list(zip(*rows))
        if not rows:
            continue
        keys = list(map(header, rows[0]))
        if any(keys.count(k) > 1 for k in (*METRICS, "n", "cases", "controls")):
            continue
        for values in rows[1:]:
            if len(values) != len(keys):
                continue
            row = {k: (v or "").strip() for k, v in zip(keys, values)}
            for rule in check(row):
                hits.append(
                    {"rule": rule, "asset": path.name, "table_or_page": idx, "row": row}
                )
    return hits
