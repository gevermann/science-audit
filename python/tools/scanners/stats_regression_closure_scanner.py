"""Conservative JATS consistency checks. Run as a module after the wave 8 indexer.

Output is for review, never an attribution. Counts are integers. Every other
number includes half a unit in its final displayed place. Bounds enclose all
roundings, including ties, and can be deliberately wider than the attainable set.
"""

import gzip
import json
import math
import re
import time
from collections import Counter
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

from scipy.special import erfc, fdtrc, stdtr
from scipy.stats import fisher_exact, hypergeom

from tools.scanners.tabhash_impossibility_scanner import clean, grid

OUT = Path("data/sweeps/stats_regression_w8")
NUMBER = r"-?(?:\d+(?:\.\d+)?|\.\d+)"
P_HEAD = r"(?:unadjusted |between[- ]groups? )?p(?:[ -]?values?)?"
P_VAL = rf"([<>=≤≥]?)\s*({NUMBER})"
ADJUST = r"\badjust|\ba(?:or|rr|irr|ve)\b|covariate|multivari|stratif|mantel|bonferroni|weighted|propensity|log[- ]?rank|kaplan|cox\b|survival|hazard|trend|mixed[- ]|multiple compar|interaction|cluster|\bgee\b|repeated|matched|conditional|corrected for|regression model|logistic regression|generalized linear|generalised linear|ancova|analysis of covariance|within[- ]group|\bpaired\b|mcnemar|cross[- ]?over|non[- ]?inferior|equivalence"
NONPARAM = r"mann[- ]|whitney|wilcoxon|kruskal|non[- ]?parametric|rank[- ]?sum|permutation|signed[- ]rank|friedman"
SD = r"\bmeans?\s*(?:±|and|\(|\[|,|with)\s*(?:s\.?d\.?|standard deviations?)\b"
BAD_SD = (
    NONPARAM
    + r"|median|interquartile|\biqr\b|range\b|\bse[m]?\b|standard error|geometric|least squares|log[- ]transform|two[- ]way|factorial"
)
NOT_PEARSON = r"spearman|partial|kendall|rank correlation|multiple (?:linear )?regression|one[- ]tailed"
SIZE = r"\bn\s*[=:]\s*(\d+)\b(?![.,\s]\d)"
EVENT = rf"(\d+)\s*\(\s*({NUMBER})\s*%?\s*\)"
MEAN = rf"({NUMBER})\s*(?:±\s*({NUMBER})|\(\s*({NUMBER})\s*\))"
CRUDE = r"\b(?:crude|unadjusted|univariate|univariable)\b"
PERSON = r"\b(?:person|patient|participant)[- ]?(year|yr|month|day)s?\b|\b(py|pm)\b"


def norm(s):
    s = re.sub(
        r"(\bn\s*[=:]\s*)(\d{1,3}(?:\s\d{3})+)\b",
        lambda m: m[1] + "".join(m[2].split()),
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(?<![\d.])([1-9]\d{0,2}(?:,\d{3})+)(?!\d)", lambda m: m[1].replace(",", ""), s
    )
    return re.sub("[−‐‑‒–—]", "-", " ".join(s.lower().replace("²", "2").split())).strip(
        " *†‡:"
    )


def interval(token):
    v = float(token)
    e = 0.5 * 10 ** -len(token.partition(".")[2])
    return v - e, v + e


def apart(a, b):
    return max(a[0], b[0]) > min(a[1], b[1]) + 1e-12


def p_interval(s):
    m = re.fullmatch(rf"(?:{P_HEAD}\s*)?{P_VAL}", s)
    if not m:
        return
    op, x = m.groups()
    v = float(x)
    if 0 <= v <= 1:
        if op in ("<", "≤"):
            return 0.0, v
        if op in (">", "≥"):
            return v, 1.0
        lo, hi = interval(x)
        return max(0.0, lo), min(1.0, hi)


def point(s):
    m = re.fullmatch(rf"({NUMBER})\s*%?(?:\s*[\[(][^()\[\]]+[\])])?", s)
    if m:
        return interval(m[1])


def flip(p, bounds):
    return (p[1] <= 0.005 and all(lo > 0.20 for lo, hi in bounds)) or (
        p[0] >= 0.30 and all(hi < 0.001 for lo, hi in bounds)
    )


def contingency(a, b, n, m):
    """Uncorrected and corrected normal scores squared have chi-square(1) law."""
    total = n + m
    events = a + b
    denom = math.sqrt(n * m * events * (total - events) / total)
    d = abs(a * m - b * n)
    pearson = float(erfc(d / denom / math.sqrt(2)))
    yates = float(erfc(max(0, d - total / 2) / denom / math.sqrt(2)))
    fisher = float(fisher_exact([[a, n - a], [b, m - b]]).pvalue)
    one = min(
        float(hypergeom.cdf(a, total, events, n)),
        float(hypergeom.sf(a - 1, total, events, n)),
        pearson / 2,
    )
    return {"fisher": fisher, "pearson": pearson, "yates": yates, "min_one_sided": one}


def summary_bounds(groups):
    """Enclose SSB by sum_{i<j} n_i*n_j*(mean_i-mean_j)^2 / N.
    Welch df is bounded by min(n_i-1) and N-2 by Cauchy-Schwarz.
    """
    k = len(groups)
    total = sum(n for n, _, _ in groups)
    between = [0.0, 0.0]
    for (n, (l, h), _), (m, (u, v), _) in combinations(groups, 2):
        between[0] += n * m * max(0, l - v, u - h) ** 2 / total
        between[1] += n * m * max(abs(l - v), abs(u - h)) ** 2 / total
    result = {}
    for sem in (False, True):
        label = "SEM" if sem else "SD"
        var = [(n, [s * s * (n if sem else 1) for s in sd]) for n, _, sd in groups]
        pooled = [sum((n - 1) * ss[i] for n, ss in var) / (total - k) for i in (0, 1)]
        ratios = [between[i] / (k - 1) / pooled[1 - i] for i in (0, 1)]
        if k > 2:
            result[label + "_anova"] = tuple(
                float(fdtrc(k - 1, total - k, f)) for f in reversed(ratios)
            )
        else:
            result[label + "_student"] = tuple(
                float(2 * stdtr(total - 2, -math.sqrt(f))) for f in reversed(ratios)
            )
            # The largest contrast, smallest SE and largest df minimize p.
            df = [min(n - 1 for n, _ in var), total - 2]
            diff_sq = [ssb * sum(1 / n for n, _ in var) for ssb in between]
            se_sq = [sum(ss[i] / n for n, ss in var) for i in (0, 1)]
            result[label + "_welch"] = tuple(
                float(2 * stdtr(df[i], -math.sqrt(diff_sq[i] / se_sq[1 - i])))
                for i in (1, 0)
            )
    return result


def unique(indices):
    values = list(indices)
    if len(values) == 1:
        return values[0]


def group_rows(headers, rows, note, methods, check):
    p = unique(i for i, h in enumerate(headers) if re.fullmatch(P_HEAD, h))
    if p is None:
        return
    groups = {}
    effects = {}
    for i, h in enumerate(headers):
        if i == 0 or i == p:
            continue
        ns = re.findall(SIZE, h)
        if len(ns) == 1 and 1 < int(ns[0]) <= 10**8:
            if not re.search(r"\b(?:overall|total|all patients|combined)\b", h):
                groups[i] = int(ns[0])
        elif (
            re.search(CRUDE, h)
            or re.search(
                r"\b(?:crude|unadjusted) (?:odds ratios?|relative risks?|risk ratios?|or|rr)\b",
                note,
            )
        ) and (x := re.search(r"\b(or|rr|odds ratio|risk ratio|relative risk)\b", h)):
            effects[i] = "OR" if x[1] in ("or", "odds ratio") else "RR"
        else:
            return  # Could be another arm without n.
    if len(groups) < 2:
        return
    ns = list(groups.values())
    for j, row in enumerate(rows, 1):
        context = note + " " + row[0]
        if len(groups) == 2 and re.search(
            r"omnibus|multi[- ]arm|three[- ](?:arm|group)|overall p\b|global p\b|multinomial",
            context,
        ):
            continue
        if re.search(ADJUST, context) or re.search(r"\bn\s*=", row[0]):
            continue
        pv = p_interval(row[p])
        values = [row[i] for i in groups]
        if len(groups) == 2 and all(re.fullmatch(EVENT, v) for v in values):
            if re.search(NONPARAM, context) or re.search(
                r"(?:categorical|binary) (?:variables|outcomes|data)[^.]{0,90}(?:mcnemar|logistic regression|adjusted for|mantel)",
                methods,
            ):
                continue
            ab = []
            for n, v in zip(ns, values):
                count, pct = re.fullmatch(EVENT, v).groups()
                a = int(count)
                if a > n or apart(interval(pct), (100 * a / n,) * 2):
                    break
                ab.append(a)
            if len(ab) != 2 or sum(ab) in (0, sum(ns)):
                continue
            a, b = ab
            n, m = ns
            if pv:
                tests = contingency(a, b, n, m)
                bad = (pv[1] <= 0.01 and min(tests.values()) > 0.15) or (
                    pv[0] >= 0.25 and max(tests.values()) < 0.005
                )
                check("S1_p", bad, j, reported=pv, counts=ab, n=ns, tests=tests)
            if 0 < a < n and 0 < b < m:
                for i, kind in effects.items():
                    estimate = point(row[i])
                    if estimate and estimate[1] > 0:
                        v = (
                            a * (m - b) / (b * (n - a))
                            if kind == "OR"
                            else a * m / (b * n)
                        )
                        check(
                            "S1_" + kind,
                            all(apart((x, x), estimate) for x in (v, 1 / v)),
                            j,
                            reported=estimate,
                            counts=ab,
                            n=ns,
                            either_direction=[v, 1 / v],
                        )
        elif (
            pv
            and re.search(SD, context)
            and not re.search(BAD_SD, context)
            and not re.search(
                NONPARAM + r"|ancova|repeated measures|\bpaired (?:t|student)", methods
            )
        ):
            parsed = []
            for n, v in zip(ns, values):
                match = re.fullmatch(MEAN, v)
                if not match:
                    break
                sd = interval(match[2] or match[3])
                if sd[0] <= 0:
                    break
                parsed.append((n, interval(match[1]), sd))
            if len(parsed) == len(groups):
                bounds = summary_bounds(parsed)
                check(
                    "S2_t" if len(groups) == 2 else "S2_anova",
                    flip(pv, bounds.values()),
                    j,
                    reported=pv,
                    groups=parsed,
                    p_bounds=bounds,
                )


def exposure_unit(h):
    m = re.search(PERSON, h)
    if m:
        unit = m[1] or {"py": "year", "pm": "month"}[m[2]]
        if unit == "yr":
            unit = "year"
        factor = re.search(r"(\d+)\s*$", h[: m.start()])
        return unit, int(factor[1]) if factor else 1


def incidence(headers, rows, note, methods, check):
    """Two rows (one per arm) or two sets of event/exposure columns."""
    if not re.search(PERSON, note):
        return
    effects = {
        i: ("VE" if re.search(r"\bve\b|vaccine efficacy", h) else "IRR")
        for i, h in enumerate(headers)
        if re.search(r"\b(?:ve|irr)\b|vaccine efficacy|incidence rate ratio", h)
    }
    if not effects:
        return
    # A surveillance-time CI correction alone is not a covariate-adjusted point estimate.
    context = re.sub(r"adjust(?:ed|ment) for (?:the )?surveillance time", "", note)
    if re.search(
        ADJUST + r"|recurrent|all episodes|cumulative risk|decimal proportion|bayesian",
        context,
    ):
        return
    rates = [
        i
        for i, h in enumerate(headers)
        if i not in effects and re.search(r"\bir\b|incidence rate|event rate", h)
    ]
    # Some headers give the exposure unit only in the surveillance footnote.
    headers = [
        h + " 1000 person-years"
        if "surveillance time" in h
        and not exposure_unit(h)
        and re.search(
            r"surveillance time is the total time in 1000 person-years", context
        )
        else h
        for h in headers
    ]
    times = [
        i
        for i, h in enumerate(headers)
        if exposure_unit(h)
        and i not in rates
        and i not in effects
        and not re.search(r"\bper\b|/", h)
    ]
    events = [
        i
        for i, h in enumerate(headers)
        if re.search(r"\b(?:events|cases|deaths|infections)\b", h)
        and i not in rates + times
        and i not in effects
    ]
    if (
        len(events) != len(times)
        or len(times) not in (1, 2)
        or (rates and len(rates) != len(times))
    ):
        return
    if len({exposure_unit(headers[i]) for i in times}) != 1:
        return
    if len(times) == 1 and len(rows) != 2:
        return
    if len(times) == 2 and not (events[0] < times[0] < events[1] < times[1]):
        return
    formula_text = context + " " + methods
    if re.search(
        r"(?:vaccine efficacy|\birr\b)[^.]{0,75}(?:adjusted for (?!surveillance time)|covariates|cox regression|multivari)",
        methods,
    ):
        return
    if not re.search(CRUDE, context) and (
        not re.search(r"1\s*-\s*irr\b", formula_text)
        or not re.search(r"ratio of (?:the )?(?:rate|confirmed cases)", formula_text)
    ):
        return
    for j, row in enumerate(rows, 1):
        if re.search(ADJUST, row[0]):
            continue
        if len(times) == 2:
            arms = [(row, i) for i in range(2)]
            labels = [headers[i] for i in events]
        else:
            arms = [(row, 0), (rows[2 - j], 0)]
            labels = [r[0] for r, i in arms]
        data = []
        for r, i in arms:
            e, t = r[events[i]], r[times[i]]
            if "surveillance time" in headers[times[i]]:
                t = re.sub(r"\s*\(\d+\)$", "", t)
            if not e.isdigit() or not re.fullmatch(NUMBER, t):
                break
            lo, hi = interval(t)
            if lo <= 0:
                break
            data.append((int(e), (lo, hi), (int(e) / hi, int(e) / lo)))
        if len(data) != 2:
            continue
        for col, kind in effects.items():
            est = point(row[col])
            if (
                not est
                or not data[1][0]
                or (kind == "IRR" and "%" in row[col].split("(")[0])
            ):
                continue
            if len(times) == 1 and arms[1][0][col] not in (
                "",
                "-",
                "ref",
                "reference",
                "1 (ref)",
                "1.00 (reference)",
            ):
                continue
            if kind == "VE" and not (
                (
                    "%" in re.split(r"[\[(]", row[col])[0]
                    or "%" in re.sub(r"\d+\s*%", "", headers[col])
                )
                or "percent" in headers[col]
                or re.search(r"100\s*[×*]", note + " " + methods)
            ):
                continue
            if rates:
                for (r, i), (_, _, ir) in zip(arms, data):
                    h = headers[rates[i]]
                    unit = exposure_unit(h)
                    reported = point(r[rates[i]])
                    timeunit, mult = exposure_unit(headers[times[i]])
                    if reported and unit and unit[0] == timeunit:
                        possible = tuple(x * unit[1] / mult for x in ir)
                        check(
                            "S3_IR",
                            apart(reported, possible),
                            j,
                            reported=reported,
                            possible=possible,
                            arms=data,
                            rate_column=rates[i] + 1,
                            arm=r[0],
                        )
            x, y = [d[2] for d in data]
            expected = [(x[0] / y[1], x[1] / y[0])]
            if (
                len(times) == 2
                and x[0] > 0
                and not (
                    kind == "VE"
                    and re.search(r"placebo|control|unvaccinated", labels[1])
                )
            ):
                expected.append((y[0] / x[1], y[1] / x[0]))
            if kind == "VE":
                expected = [(100 * (1 - hi), 100 * (1 - lo)) for lo, hi in expected]
            check(
                "S3_" + kind,
                all(apart(est, b) for b in expected),
                j,
                reported=est,
                arms=data,
                possible=expected,
                labels=labels,
            )


def correlation(r, n, p, r2, j, check):
    if not re.fullmatch(NUMBER, r) or abs(float(r)) > 1:
        return
    lo, hi = interval(r)
    a, b = max(0.0, lo, -hi), min(1.0, max(abs(lo), abs(hi)))
    if n.isdigit() and 3 <= int(n) <= 10**8 and (pv := p_interval(p)):
        df = int(n) - 2

        def t(x):
            return x * math.sqrt(df / (1 - x * x)) if x < 1 else math.inf

        bound = tuple(float(2 * stdtr(df, -t(x))) for x in (b, a))
        check(
            "S4_p",
            flip(pv, [bound]),
            j,
            reported=pv,
            abs_r=(a, b),
            n=int(n),
            p_bounds=bound,
            abs_t=[t(a), t(b) if b < 1 else "infinite"],
        )
    if re.fullmatch(NUMBER, r2):
        expected = a * a, b * b
        check(
            "S4_R2",
            apart(interval(r2), expected),
            j,
            reported=interval(r2),
            possible=expected,
            abs_r=(a, b),
        )


def corr_table(h, rows, note, check):
    if re.search(ADJUST + "|" + NOT_PEARSON, note):
        return
    simple = "simple linear regression" in note
    if not simple and "pearson" not in note:
        return
    r = unique(
        i
        for i, s in enumerate(h)
        if re.fullmatch(
            r"(?:pearson(?:'s|’s)?(?: correlation)? )?(?:r|correlation coefficient)", s
        )
    )
    if r is None:
        return
    p = unique(i for i, s in enumerate(h) if re.fullmatch(P_HEAD, s))
    n = unique(i for i, s in enumerate(h) if s in ("n", "sample size"))
    r2 = unique(i for i, s in enumerate(h) if s in ("r2", "r^2", "r squared"))
    for j, row in enumerate(rows, 1):
        if re.search(NOT_PEARSON + "|" + ADJUST, row[0]):
            continue
        size = (
            row[n] if n is not None else unique(re.findall(SIZE, note + " " + row[0]))
        )
        correlation(
            row[r],
            size or "",
            row[p] if p is not None and "pearson" in note else "",
            row[r2] if simple and r2 is not None else "",
            j,
            check,
        )


def prose(s, check):
    for clause in re.split(r";|(?<=[.!?])\s+", norm(s)):
        if re.search(ADJUST + "|" + NOT_PEARSON, clause):
            continue
        simple = "simple linear regression" in clause
        if not simple and "pearson" not in clause:
            continue
        r = unique(re.findall(rf"\br\s*=\s*({NUMBER})(?![\w.]\d)", clause))
        if not r:
            continue
        n = unique(re.findall(SIZE, clause))
        p = unique(re.findall(rf"\bp\s*([<>=≤≥]\s*{NUMBER})(?![\de])", clause))
        sq = unique(re.findall(rf"\br\^?2\s*=\s*({NUMBER})", clause))
        correlation(
            r,
            n or "",
            p if p and "pearson" in clause else "",
            sq if simple and sq else "",
            clause,
            check,
        )


def extract(root):
    """Extract a normalized JATS root in place, retaining text for review."""
    d = {"tables": [], "prose": [], "methods": []}
    for i, t in enumerate(root.iter("table"), 1):
        w = next(t.iterancestors("table-wrap"), t)
        # A body cell spanning multiple categories is not a row-specific test.
        # Keep its position for alignment but suppress all inferred copies.
        for cell in t.xpath("./tbody/tr/td[@rowspan>1]|./tr/td[@rowspan>1]"):
            if re.search(r"\d", clean(cell)):
                for child in list(cell):
                    cell.remove(child)
                cell.text = ""
        h, r = grid(t)
        note = " ".join(
            clean(x) for x in w.xpath("./caption|./table-wrap-foot|./table/tfoot")
        )
        d["tables"].append(
            {
                "table": f"{w.get('id', '')} {clean(w.find('label'))} #{i}",
                "note": note,
                "h": h,
                "r": r,
            }
        )
    for p in root.xpath(
        "./body//p[not(ancestor::table-wrap)]|./front/article-meta/abstract//p"
    ):
        s = clean(p)
        if re.search(r"pearson|simple linear|\br\s*=", s, re.IGNORECASE):
            d["prose"].append(s)
        if re.search(
            r"t.est\b|test\b|tests\b|anova|ancova|mann|wilcoxon|rank.sum|regression|parametric|model|spearman|paired|kruskal|student|welch",
            s,
            re.IGNORECASE,
        ) and any(
            re.search(
                r"method|statistic|analysis|analyses|study design",
                clean(x.find("title")),
                re.IGNORECASE,
            )
            for x in p.iterancestors("sec")
        ):
            d["methods"].append(s)
    return d


def scan(record):
    checks = Counter()
    hits = []
    methods = norm(" ".join(record.get("methods", [])))

    def check(rule, bad, j, **proof):
        checks[rule] += 1
        if bad:
            source = (
                {"clause": j}
                if isinstance(j, str)
                else dict(
                    table=t["table"],
                    headers=t["h"],
                    note=t["note"],
                    body_row=j,
                    row=t["r"][j - 1],
                    **(
                        {"all_rows": t["r"]}
                        if rule.startswith("S3") and len(t["r"]) == 2
                        else {}
                    ),
                )
            )
            hits.append({"rule": rule, "source": source, "proof": proof})

    for t in record["tables"]:
        h = list(map(norm, t["h"]))
        if not h:
            continue
        note = norm(t["note"]) + " " + " ".join(h)
        if not re.search(
            r"\bp(?:values?)?\b|pearson|simple linear|irr\b|incidence rate ratio|vaccine efficacy|\bve\b",
            note,
        ):
            continue
        rows = [list(map(norm, r)) for r in t["r"]]
        group_rows(h, rows, note, methods, check)
        incidence(h, rows, note, methods, check)
        corr_table(h, rows, note, check)
    for s in record.get("prose", []):
        prose(s, check)
    return checks, hits


def main():
    fresh = {r["pmcid"] for r in json.loads((OUT / "fresh.json").read_text())}
    records = json.loads(gzip.decompress((OUT / "index.json.gz").read_bytes()))
    papers = set()
    checks = {"fresh": Counter(), "cached": Counter()}
    hits = []
    eligible = {}
    started = datetime.now(UTC).isoformat()
    start = time.perf_counter()
    tables = 0
    for d in records:
        if "pid" not in d:
            continue
        pid = d["pid"]
        papers.add(pid)
        tables += len(d["tables"])
        counts, findings = scan(d)
        checks["fresh" if pid in fresh else "cached"].update(counts)
        for key in counts:
            eligible.setdefault(key[:2], set()).add(pid)
        for hit in findings:
            hits.append(
                dict(hit, pid=pid, doi=d["doi"], sha=d["sha"], path=d["paths"][0])
            )
    metrics = {
        "started": started,
        "seconds": time.perf_counter() - start,
        "papers": len(papers),
        "fresh": len(papers & fresh),
        "tables": tables,
        "paths": sum(len(r["paths"]) for r in records),
        "kinds": Counter(r["kind"] for r in records),
        "checks": checks,
        "eligible": {k: len(v) for k, v in eligible.items()},
        "hits": Counter(h["rule"] for h in hits),
    }
    for name, value in [("hits", hits), ("metrics", metrics)]:
        (OUT / (name + ".json")).write_text(
            json.dumps(value, indent=1, ensure_ascii=False, allow_nan=False)
        )
    print(metrics)


if __name__ == "__main__":
    main()
