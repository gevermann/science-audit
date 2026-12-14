"""Candidate screen for JATS tables. No automatic audit writes.

Use extract.py to freeze XML inputs. Coordinates include header rows and
expanded column spans. P reversals are conditional on test identity.
"""

import gzip
import json
import math
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal as D
from fractions import Fraction as F
from pathlib import Path

from scipy.special import erfc, stdtr
from scipy.stats import fisher_exact, hypergeom

from tools.scanners.tabhash_impossibility_scanner import clean, grid

OUT = Path("data/sweeps/reg_cat_closure_w17")
NUM = r"(?:\d{1,10}(?:\.\d{1,10})?|\.\d{1,10})"
PAIR = rf"({NUM})\s*(?:-|to|,|;)\s*({NUM})"
EFFECT = r"^(?:a?(?:hr|or|rr)|irr|odds ratio|hazard ratio|relative risk|risk ratio|exp\s*\([bβ]\))(?=$|[\s(,:\[])"
CI = r"95\s*%\s*(?:ci|confidence interval)"
PHEAD = r"\bp(?:[ -]?value)?$|^sig\.?$"
BADTEST = r"trend|interaction|omnibus|global|log[- ]?rank|one[- ](?:tailed|sided)|multiplic|bonferroni|fdr\b|holm\b|adjusted p\b|p[- ]?values? (?:were )?adjusted|likelihood[- ]ratio|score test|bootstrap|profile|firth|exact (?:ci|confidence|logistic|regression)|bayesian|permutation"
SCALE = r"(?<!un)standardi[sz]ed|per (?:\d|sd\b|standard)|rescal|scaled|per[- ]unit|unit increase|interquartile"
SIZE = r"\bn\s*[=:]\s*(\d+)\b(?!\.\d)"
MISSING = r"missing|available (?:cases|data)|incomplete|imput|denominator|unknown|subset|subgroup|not (?:available|reported|recorded)|excluded|non.missing|lost to follow"
RATES = r"person[- ]|patient[- ](?:years?|months?|days?)|per \d|incidence rate|event rates?|episodes|number of events|(?:mean|median) \(|row (?:percent|%)|weighted|multiple responses|sample means|cumulative|(?:number|no\.?) of (?:adverse )?events|recurrent events|incidence density|subject count|patient.days|mean ± sd \w+ group"
ADJUST = r"adjust|regression|model|stratif|propensity|matched|paired|mcnemar|cluster|repeated|mantel|kaplan|(?<!score )survival|hazard|time.to|cox\b|within[- ]|ancova|covariate|gee\b|generalized|mixed effects|standardiz"
BINARY = r"\b(?:males?|females?|men|women|death|deaths|died|mortality|alive|dead|yes|no|diabetes|hypertension|smoker|smoking|obesity|stroke|infection|sepsis|pneumonia|bleeding|recurrence|readmission|response|remission|cure|complications?|intubation|ventilation|dialysis|heart failure|infarction|hospitalization|transfusion|admission|events?|positive|negative|outcome)\b"
EXCLUSIVE = [
    {"male", "female"},
    {"men", "women"},
    {"alive", "dead"},
    {"yes", "no"},
    {"survived", "died"},
    {"positive", "negative"},
]


def source_grid(table):
    """A merged body p is a block statistic, never an individual contrast."""
    selector = (
        './tbody/tr/*[@rowspan and @rowspan!="1"]|./tr/*[@rowspan and @rowspan!="1"]'
    )
    if table.xpath(selector):
        table = deepcopy(table)
        for cell in table.xpath(selector):
            if pval(norm(clean(cell))) is not None:
                cell.text = ""
                for child in list(cell):
                    cell.remove(child)
    return grid(table)


def norm(s):
    s = " ".join(s.lower().translate(str.maketrans("−‐‑‒–—²", "------2")).split())
    s = re.sub(
        r"(?<![\d.])\d{1,3}(?:[ ,]\d{3})+\b(?!\.\d)",
        lambda m: re.sub("[ ,]", "", m[0]),
        s,
    )
    return s.replace("c.i.", "ci").strip(" *†‡:")


def bounds(token):
    """Exact rational interval, inclusive of both rounding ties."""
    return (
        F(token) - F(1, 2 * 10 ** len(token.partition(".")[2])),
        F(token) + F(1, 2 * 10 ** len(token.partition(".")[2])),
    )


def pval(s):
    m = re.fullmatch(rf"(?:p\s*)?([<≤>≥=]?)\s*({NUM})", s)
    if not m or re.match(r"0\d", m[2]) or F(m[2]) > 1:
        return None
    x = F(m[2])
    if m[1] in ("<", "≤"):
        return F(0), x
    if m[1] in (">", "≥"):
        return x, F(1)
    a, b = bounds(m[2])
    return max(F(0), a), min(F(1), b)


def absolute(pair):
    a, b = pair
    return max(0, a, -b), max(abs(a), abs(b))


def disjoint(x, y):
    return x[0] > y[1] or x[1] < y[0]


def exponential(x):
    # Decimal.exp is correctly rounded. Expand by one decimal ulp.
    a, b = ((D(v.numerator) / D(v.denominator)).exp() for v in x)
    return F(a.next_minus()), F(b.next_plus())


def regression_check(values, ctx, check):
    beta = values.get("beta")
    ratio = values.get("ratio")
    p = pval(values.get("p", ""))
    if re.search(BADTEST, ctx) or re.search(
        r"\bexact\b|post.hoc|tukey|dunnett|multiple comparisons", ctx
    ):
        p = None
    if beta and re.search(SCALE, ctx):
        beta = None
    if beta:
        b = bounds(beta)
        if ratio and abs(F(beta)) < 100:
            implied = exponential(b)
            obs = bounds(ratio)
            check("R1a", disjoint(implied, obs), beta=b, exp_beta=implied, ratio=obs)
        if "se" in values:
            se = bounds(values["se"])
            if se[0] > 0:
                low, high = absolute(b)
                z = (low / se[1], high / se[0])
                for k in ["wald", "z"]:
                    if k not in values:
                        continue
                    calc = tuple(v**2 for v in z) if k == "wald" else z
                    obs = bounds(values[k])
                    if k == "z":
                        obs = absolute(obs)
                    check(
                        "R1b." + k,
                        disjoint(calc, obs),
                        beta=b,
                        se=se,
                        implied=calc,
                        reported=obs,
                    )
                if p:
                    # Unknown residual df: normal lower, t(1) upper.
                    normal = bool(
                        {"z", "wald"} & values.keys()
                        or re.search(r"logistic|cox|poisson", ctx)
                    ) and not (
                        "t" in values
                        or re.search(
                            r"\bt[- ]?(?:distribution|tests?)|small sample|survey", ctx
                        )
                    )
                    df = int(values.get("df", "1")) or 1
                    lo = float(erfc(float(z[1]) / math.sqrt(2)))
                    hi = float(
                        erfc(float(z[0]) / math.sqrt(2))
                        if normal
                        else 2 * stdtr(df, -float(z[0]))
                    )
                    bad = (lo > 0.10 + 1e-12 and p[1] < F(".01")) or (
                        hi < 0.005 - 1e-12 and p[0] > F(".10")
                    )
                    check(
                        "R1b.p",
                        bad,
                        beta=b,
                        se=se,
                        z=z,
                        p=p,
                        implied=[lo, hi],
                        reference="normal" if normal else f"normal to t({df})",
                    )
    if not (ratio and "lo" in values and "hi" in values):
        return
    e, l, u = map(bounds, [ratio, values["lo"], values["hi"]])
    proof = {"estimate": e, "lower": l, "upper": u}
    outside = l[0] > u[1] or e[1] < l[0] or e[0] > u[1]
    check("R1c.range", outside, **proof)
    if outside or min(l[0], u[0], e[0]) <= 0:
        return
    if p:
        bad = (l[1] <= F(".95") and u[0] >= F("1.05") and p[1] <= F(".01")) or (
            (l[0] >= F("1.20") or u[1] <= F(".80")) and p[0] >= F(".15")
        )
        check("R1c.p", bad, **proof, p=p)
    if (
        re.search(r"\bwald\b", ctx)
        and not re.search(BADTEST + r"|\bexact\b|rare.event", ctx)
        and l[0] >= F(".05")
        and l[1] < e[0]
        and e[1] < u[0]
    ):
        # Compare twice one log-distance to five times the other without logs.
        left = (e[0] / l[1], e[1] / l[0])
        right = (u[0] / e[1], u[1] / e[0])
        check(
            "R1c.asym",
            left[0] ** 2 > right[1] ** 5 or right[0] ** 2 > left[1] ** 5,
            **proof,
            left_factor=left,
            right_factor=right,
        )


def groups(h):
    """Split by explicit model prefixes. Abstain if a role repeats."""
    blocks = defaultdict(lambda: defaultdict(list))
    for j, x in enumerate(h):
        x = x.strip(" *†‡:")
        prefix = re.match(
            r"^(.*?\b(?:univariable|multivariable|univariate|multivariate|adjusted|unadjusted|crude|model\s*\d+)(?: analysis| model)?)\s+(?=.+)",
            x,
        )
        key = prefix[1] if prefix else ""
        x = x[len(key) :].strip()
        roles = blocks[key]
        if re.fullmatch(
            r"(?:b|β|beta|coefficient|coef|estimate|regression coefficient)(?:\s*\(se\))?",
            x,
        ):
            roles["beta"].append(j)
            if "(se)" in x:
                roles["se"].append(j)
        elif re.fullmatch(r"s\.?\s*e\.?|standard error", x):
            roles["se"].append(j)
        elif re.fullmatch(r"walds?(?:\s*(?:χ2|chi[- ]?square|statistic|χ\^2))?", x):
            roles["wald"].append(j)
        elif re.fullmatch(r"[zt](?:[- ]?(?:statistic|value|score))?", x):
            roles[x[0]].append(j)
        elif x == "df":
            roles["df"].append(j)
        elif re.fullmatch(PHEAD, x):
            roles["p"].append(j)
        elif re.search(EFFECT, x):
            roles["ratio"].append(j)
            if re.search(CI, x):
                roles["ci"].append(j)
        elif re.search(CI, x):
            roles["lo" if "lower" in x else "hi" if "upper" in x else "ci"].append(j)
    for roles in blocks.values():
        if ("ratio" in roles or "beta" in roles) and all(
            len(cols) == 1 for cols in roles.values()
        ):
            yield {k: v[0] for k, v in roles.items()}


def parse_values(row, cols):
    values = {}
    for k, j in cols.items():
        x = row[j]
        if k == "p":
            values[k] = x
        elif k == "ci":
            m = (
                re.fullmatch(rf"(?:(?:{NUM})\s*[,;]?\s*)?[\[(]?\s*{PAIR}\s*[\])]?", x)
                if cols.get("ratio") == j
                else re.fullmatch(rf"[\[(]?\s*{PAIR}\s*[\])]?", x)
            )
            if m:
                values.update(lo=m[1], hi=m[2])
        elif k == "ratio":
            m = re.fullmatch(rf"({NUM})(?:\s*[,;]?\s*[\[(]\s*{PAIR}\s*[\])])?", x)
            if m:
                values[k] = m[1]
        elif k == "beta" and cols.get("se") == j:
            m = re.fullmatch(rf"(-?{NUM})\s*\(\s*({NUM})\s*\)", x)
            if m:
                values.update(beta=m[1], se=m[2])
        elif re.fullmatch(r"\d+" if k == "df" else rf"-?{NUM}", x) and not re.match(
            r"-?0\d", x
        ):
            values[k] = x
    return values


def tests(a, n, b, m):
    """Fisher probability ordering. Mid-p subtracts half the observed mass."""
    total = n + m
    events = a + b
    if not (0 <= a <= n and 0 <= b <= m and n * m > 0 and 0 < events < total):
        return {}
    d = abs(a * m - b * n)
    denom = math.sqrt(n * m * events * (total - events) / total)
    fisher = float(fisher_exact([[a, n - a], [b, m - b]]).pvalue)
    mass = float(hypergeom.pmf(a, total, events, n))
    g = 2 * math.fsum(
        x * math.log(x * total / (r * c))
        for x, r, c in [
            (a, n, events),
            (n - a, n, total - events),
            (b, m, events),
            (m - b, m, total - events),
        ]
        if x
    )
    return {
        "pearson": float(erfc(d / denom / math.sqrt(2))),
        "yates": float(erfc(max(0, d - total / 2) / denom / math.sqrt(2))),
        "fisher": fisher,
        "mid_p": max(0.0, fisher - mass / 2),
        "likelihood_ratio": float(erfc(math.sqrt(max(0, g) / 2))),
    }


def count(cell):
    m = re.fullmatch(rf"(\d{{1,9}})(?:\s*\(\s*({NUM})\s*%?\s*\))?", cell)
    if m:
        return int(m[1]), bounds(m[2]) if m[2] else None


def categorical(h, rows, ctx, methods, check):
    if re.search(MISSING + "|" + RATES, ctx):
        return
    sizes = {
        j: int(m[1])
        for j, x in enumerate(h)
        if (m := re.search(SIZE, x))
        and 0 < int(m[1]) < 10**9
        and len(re.findall(SIZE, x)) == 1
    }
    if not sizes or min(sizes) == 0:
        return
    total = [j for j in sizes if re.search(r"\b(?:total|all|overall|combined)\b", h[j])]
    arms = [j for j in sizes if j not in total]
    if len(total) > 1 or len(arms) > 2:
        return
    if total and arms and sum(sizes[j] for j in arms) != sizes[total[0]]:
        return
    pc = [j for j, x in enumerate(h) if re.fullmatch(PHEAD, x)]
    can_test = (
        len(arms) == 2
        and len(pc) == 1
        and not re.search(
            ADJUST + "|" + BADTEST + r"|multi.category|multi.level|r\s*[×x]\s*c", ctx
        )
        and not re.search(
            r"propensity|matched pairs|mcnemar|cluster random|inverse probability|weighted analyses|paired categorical",
            methods,
        )
    )
    if re.search(r"log[- ]rank test", methods) and not re.search(
        r"chi[- ]squared?.{0,170}categorical|categorical.{0,170}chi[- ]squared?",
        methods,
    ):
        can_test = False
    labels = [" ".join(x for x in row[: min(sizes)] if x) for row in rows]
    data = [{j: obs for j in sizes if (obs := count(row[j]))} for row in rows]
    # A column is anchored by independently agreeing count-percent pairs.
    anchors = Counter(
        j
        for d in data
        for j, (k, p) in d.items()
        if p and k and p[0] <= F(100 * k, sizes[j]) <= p[1]
    )
    for i, (row, d, label) in enumerate(zip(rows, data, labels)):
        if (
            not label
            or not d
            or re.search(
                MISSING
                + "|"
                + RATES
                + r"|median|mean|range|iqr|±|standard deviation|age,? years|follow.up|microorganism|total (?:adverse )?events|episodes|bacteria|laboratory|dosage|usage|transmissions|\bmg\b|time point|at randomization",
                label,
            )
        ):
            continue
        binary = bool(re.search(BINARY, label))
        explicit = bool(
            re.search(
                r"\bn\s*[,([]\s*%|\bno\.?\s*\(%|number of (?:patients|participants)|\bcounts?\b",
                label,
            )
        )
        raw = all(p is None for _, p in d.values())
        if raw:
            # Without parentheses a column of percentages can look like counts.
            if (
                "%" in label
                or re.search(r"\bpercent|\bproportion", label)
                or not (re.fullmatch(BINARY, label) or explicit)
            ):
                continue
            if (
                not explicit
                and any(
                    "%" in other and not re.search(r"n\s*\(%", other)
                    for other in labels
                )
                and not any(anchors.values())
            ):
                continue
        else:
            # A table can contain both mean (SD) and n (%). Do not let a
            # general table footnote alone turn an arbitrary row into counts.
            if not (binary or explicit or any("%" in row[j] for j in d)):
                continue
            if any(p and p[0] > 100 for _, p in d.values()):
                continue
        if re.search(
            r"number of (?:adverse |treatment|events|aes|teaes)|hospital days|length of stay|duration|time to|units|laboratory|biopsy cores|per patient",
            label,
        ):
            continue
        if len(arms) == 2 and all(j in d and d[j][1] for j in arms):
            denom = sum(d[j][0] for j in arms)
            if (
                denom
                and any(denom != sizes[j] for j in arms)
                and all(
                    d[j][1][0] <= F(100 * d[j][0], denom) <= d[j][1][1] for j in arms
                )
            ):
                continue
        if (
            total
            and len(arms) == 2
            and len(d) == 3
            and (binary or explicit or all(anchors[j] >= 2 for j in d))
        ):
            k = sum(d[j][0] for j in arms)
            check(
                i,
                "R2a",
                k != d[total[0]][0],
                counts=d,
                sizes=sizes,
                arm_sum=k,
                total_column=total[0] + 1,
            )
        valid = True
        for j, (k, p) in d.items():
            n = sizes[j]
            if binary or explicit or anchors[j] >= 2:
                check(i, "R2b.count", k > n, count=k, N=n, column=j + 1)
            if k > n or p is None:
                valid = valid and k <= n and (explicit or binary)
                continue
            pct = F(100 * k, n)
            if not p[0] <= pct <= p[1]:
                valid = False
            # A smaller unreported available N can only raise the percentage.
            # Rule it out by intersecting integer N' with [k, N].
            possible = (k == 0 and p[0] <= 0) or (
                k > 0
                and p[1] > 0
                and max(k, math.ceil(100 * k / p[1]))
                <= min(n, math.floor(100 * k / p[0]) if p[0] > 0 else n)
            )
            if (explicit or binary or anchors[j] >= 2) and p[1] <= F("100.5"):
                check(
                    i,
                    "R2b.percent",
                    not possible and max(p[0] - pct, pct - p[1]) > 2,
                    count=k,
                    N=n,
                    column=j + 1,
                    display=p,
                    actual=pct,
                )
        if i:
            pair = {
                re.sub(r"[, ]*(?:n\s*)?\(%\)$", "", s).strip()
                for s in labels[i - 1 : i + 1]
            }
            if pair in EXCLUSIVE and not (
                i >= 2
                and data[i - 2]
                and re.search(r"without |not applicable|indeterminate", labels[i - 2])
            ):
                for j in d.keys() & data[i - 1].keys():
                    k = d[j][0] + data[i - 1][j][0]
                    check(
                        i,
                        "R2c",
                        k > sizes[j],
                        column=j + 1,
                        N=sizes[j],
                        sum=k,
                        previous=rows[i - 1],
                    )
        if not (
            can_test and (binary or explicit) and valid and all(j in d for j in arms)
        ):
            continue
        if re.search(
            BADTEST
            + "|"
            + ADJUST
            + r"|stage|grade|class|group|level|category|type [123]|former|current|never|mild|moderate|severe|race|ethnicity",
            label,
        ):
            continue
        # Omit section blocks with one shared p, including multi-level factors.
        if any(
            data[q] and not rows[q][pc[0]] for q in (i - 1, i + 1) if 0 <= q < len(rows)
        ):
            continue
        if (
            i
            and not data[i - 1]
            and not rows[i - 1][pc[0]]
            and labels[i - 1]
            and not re.search(
                r"^(?:sex|gender|comorbidities|outcomes|complications)", labels[i - 1]
            )
        ):
            continue
        p = pval(row[pc[0]])
        if not p or (p[1] > F(".01") and p[0] < F(".15")):
            continue
        a, b = arms
        ps = tests(d[a][0], sizes[a], d[b][0], sizes[b])
        if ps:
            bad = (min(ps.values()) >= 0.15 + 1e-12 and p[1] <= F(".01")) or (
                max(ps.values()) <= 0.005 - 1e-12 and p[0] >= F(".15")
            )
            check(i, "R3", bad, p=p, tests=ps, sizes=sizes, counts=d)


def scan_table(t, methods="", stats=None):
    if stats is None:
        stats = Counter()
    hits = []
    h = [norm(s) for s in t["h"]]
    if not h or not t["rows"]:
        return hits
    ctx = norm(" ".join([t.get("caption", ""), t.get("foot", ""), *h]))
    blocks = list(groups(h))
    if not blocks and not re.search(SIZE, ctx):
        return hits
    rows = [[norm(x) for x in r] for r in t["rows"]]

    def check(i, rule, bad, **proof):
        stats[rule] += 1
        if bad:
            hits.append(
                {
                    "rule": rule,
                    "table": t.get("id"),
                    "index": t.get("index"),
                    "label": t.get("label"),
                    "headers": t["h"],
                    "row": i + t.get("n", 1) + 1,
                    "cells": t["rows"][i],
                    "proof": proof,
                }
            )

    if re.search(
        r"\bgnotobiotic\b|\bmelanogaster\b|\bplant species\b|\bi2\b|heterogeneity|number of studies|meta.analysis|no\.? of study|forest plot|author, year|\bsnp\b|\bchromosome\b|\ballele\b|\bcpg\b|\bgwas\b",
        ctx,
    ):
        blocks = []
    if blocks:
        excluded = re.search(
            r"profile likelihood|firth|exact logistic|bootstrap confidence|exact confidence|penalized likelihood|(?<!un)standardi[sz]ed coefficients",
            methods,
        )
        for cols in blocks:
            for i, r in enumerate(rows):
                vals = parse_values(r, cols)
                if "p" in cols and "ratio" in cols:
                    # Neither a multi-level block p nor a test in a different comparison column.
                    a, b = sorted([cols["p"], cols["ratio"]])
                    if any(
                        re.search(r"χ2|chi.square|\bn\s*=|\bi2\b", head)
                        for head in h[a + 1 : b]
                    ) or (
                        i + 1 < len(rows)
                        and not rows[i + 1][cols["p"]]
                        and rows[i + 1][cols["ratio"]]
                    ):
                        vals.pop("p", None)
                if not vals:
                    continue
                local = ctx + " " + r[0] + (" " + excluded[0] if excluded else "")

                def report(rule, bad, i=i, cols=cols, **proof):
                    check(
                        i,
                        rule,
                        bad,
                        columns={k: j + 1 for k, j in cols.items()},
                        **proof,
                    )

                regression_check(vals, local, report)
    if any(re.search(SIZE, s) for s in h):
        categorical(h, rows, ctx, methods, check)
    return hits


def prior(c):
    return {
        x.lower()
        for row in c.execute(
            "select paper_id,doi from scanner_hits union select p.pmcid,p.doi from findings f join papers p on p.id=f.paper_id union select paper_id,null from findings"
        )
        for x in row
        if x
    }


def run(cache_only=False, replay=False):
    start = time.perf_counter()
    name = "pilot" if cache_only else "screen"
    if replay:
        known = set(json.loads((OUT / "logged.json").read_text()))
    else:
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as c:
            known = prior(c)
        if not cache_only:
            (OUT / "logged.json").write_text(json.dumps(sorted(known)))
    checks = Counter()
    hits = []
    seen = set()
    papers = set()
    tables = 0
    for src in ["cache"] if cache_only else ["cache", "fresh"]:
        with gzip.open(OUT / (src + ("-replay" if replay else "") + ".gz")) as stream:
            for line in stream:
                a = json.loads(line)
                pid = a["pmcid"] or a["doi"] or a["sha256"]
                papers.add(pid)
                methods = norm(a["methods"])
                for t in a["tables"]:
                    tables += 1
                    for h in scan_table(t, methods, checks):
                        key = (
                            pid,
                            h["index"],
                            h["row"],
                            h["rule"],
                            str(h["cells"]),
                            str(h["proof"]),
                        )
                        if key in seen:
                            continue
                        seen.add(key)
                        hits.append(
                            dict(
                                paper=pid,
                                doi=a["doi"],
                                path=a["path"],
                                sha256=a["sha256"],
                                logged=bool({pid.lower(), a["doi"]} & known),
                                **h,
                            )
                        )
    result = {"checks": checks, "papers": len(papers), "tables": tables, "hits": hits}
    raw = json.dumps(
        result,
        sort_keys=True,
        default=str,
        ensure_ascii=False,
        indent=1,
        allow_nan=False,
    )
    dest = OUT / (name + ".json")
    if replay:
        assert raw == dest.read_text()
    else:
        dest.write_text(raw)
    metrics = {
        "seconds": time.perf_counter() - start,
        "checks": checks,
        "papers": len(papers),
        "tables": tables,
        "raw": len(hits),
        "novel": Counter(h["rule"] for h in hits if not h["logged"]),
    }
    print(metrics)
    (OUT / (name + ("-replay" if replay else "") + "-stats.json")).write_text(
        json.dumps(metrics, indent=2)
    )


if __name__ == "__main__":
    run("--pilot" in sys.argv, "--replay" in sys.argv)
