"""Candidate-only clinical arithmetic screen. Run from project root with
.venv/bin/python -m tools.scanners.effect_ci_table_closure_scanner

Run collect.py in OUT first for fresh papers. Never writes to the audit database.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from lxml import etree

from tools.scanners.tabhash_impossibility_scanner import clean, grid

OUT = Path("data/sweeps/effect_ci_closure_w7")
NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
PAIR = rf"(-?{NUM})\s*(?:-|to|,|;)\s*(-?{NUM})"
CI = r"(?<![\d.])95\s*%\s*(?:CIs?|confidence intervals?)\b"
METRIC = (
    r"\b(?:[ac]?(?:HR|OR|RR)|(?i:hazard ratio|odds ratio|risk ratio|relative risk))\b"
)
PVAL = rf"([=<>≤≥]?)\s*({NUM})(?![\d%]|\.\d|\s*[×x]|[eE][+-]?\d)"
CLAIM = re.compile(
    rf"{METRIC}\s*(?:(?:was|is|of)\s+|[,:=]\s*)?({NUM})\s*[,;(\[]+\s*(?i:{CI})\s*[:,=]?\s*[\[(]?\s*{PAIR}(?![\d%]|\.\d)"
)
AMBIG = r"bonferroni|multiplic|multiple (?:testing|comparisons)|\badjusted (?:p\b|confidence|ci\b)|\bp[- ]?values? (?:were )?(?:corrected|adjusted)|one[- ](?:sided|tailed)|profile|likelihood ratio|bootstrap|exact|bayesian|firth|log[- ]?rank|interaction|trend|non[- ]?inferior|simultaneous|holm|hochberg|false discovery|\bfdr\b|permutation|chi[- ]?square|score test|\b(?:90|98|99|97\.5)\s*%\s*(?:ci|confidence)"
TWO = r"\b(?:2|two)[- ](?:sided|tailed)\b"
SIZE = r"\bn\s*=\s*(\d+)\b"
MISSING = r"missing|available (?:cases|data)|denominators? (?:differ|var)|incomplete|imput|unknown (?:status|values)|not (?:available|recorded)|weighted|adjusted mean|least[- ]squares"


def norm(s):
    s = s.translate(str.maketrans("−‐‑‒–—₂", "------2"))
    return re.sub(
        r"(?<=\d),(?=\d{3}\b)", "", re.sub(r"(?<=\d)·(?=\d)", ".", " ".join(s.split()))
    )


def interval(token, scale=1):
    x = float(token)
    e = 0.5 * 10 ** (-len(token.partition(".")[2]))
    return ((x - e) / scale, (x + e) / scale)


def apart(x, y):
    return max(x[0], y[0]) > min(x[1], y[1]) + 1e-10


def divide(x, y):
    return x[0] / y[1], x[1] / y[0]


@dataclass
class Audit:
    checks: Counter = field(default_factory=Counter)
    hits: list = field(default_factory=list)
    seconds: Counter = field(default_factory=Counter)
    examples: dict = field(default_factory=dict)

    def check(self, rule, bad, source, **evidence):
        self.checks[rule] += 1
        item = {"rule": rule, "source": source, "proof": evidence}
        self.examples.setdefault(rule, item)
        if bad:
            self.hits.append(item)


def effect(a, src, tokens, p, ctx, methods):
    theta, lo, hi = map(interval, tokens)
    proof = {"display": tokens, "theta": theta, "lower": lo, "upper": hi}
    outside = (
        lo[0] > hi[1] + 1e-10 or theta[1] < lo[0] - 1e-10 or theta[0] > hi[1] + 1e-10
    )
    a.check("E1.containment", outside, src, **proof)
    if outside or min(theta[0], lo[0], hi[0]) <= 0 or hi[0] <= lo[1]:
        return
    if re.search(AMBIG, ctx) or re.search(AMBIG, methods):
        return
    # No universal symmetry bound for exact/profile intervals. Require
    # local Wald attribution for a midpoint proof, even if methods mention Wald.
    mid = tuple(math.sqrt(l * u) for l, u in zip(lo, hi))
    gap = math.log(max(theta[0] / mid[1], mid[0] / theta[1]))
    width = math.log(hi[1] / lo[0])
    wald = re.search(r"\bwald\b", ctx)
    if wald:
        a.check(
            "E1.log",
            gap > max(0.1, 0.30 * width),
            src,
            midpoint=mid,
            min_log_gap=gap,
            **proof,
        )
    if (
        not p
        or not re.search(TWO, ctx + " " + methods)
        or not (
            wald or re.search(r"\b(?:unadjusted|crude|univariable|univariate)\b", ctx)
        )
    ):
        return
    op, value = p.groups()
    if float(value) > 1:
        return
    pmin, pmax = interval(value)
    if op in ("<", "≤"):
        pmin, pmax = 0, float(value)
    if op in (">", "≥"):
        pmin, pmax = float(value), 1
    zmax = 3.919928 * max(abs(math.log(v)) for v in theta) / math.log(hi[0] / lo[1])
    excludes = lo[0] >= 1.05 or hi[1] <= 0.95
    includes = lo[1] < 1 < hi[0] and zmax < 1.5 and not apart(theta, mid)
    a.check(
        "E1.null",
        (excludes and pmin > 0.10)
        or (includes and (pmax < 0.01 or (op == "<" and pmax == 0.01))),
        src,
        p=[pmin, pmax],
        max_abs_z=zmax,
        **proof,
    )


def prose(a, paragraphs, methods):
    for i, t in enumerate(paragraphs, 1):
        if "95" not in t:
            continue
        for m in CLAIM.finditer(t):
            if "--" in m[0]:
                continue
            end = t[m.end() :]
            p = re.match(
                rf"\s*[\])]{{0,2}}\s*[,;]?\s*(?:{TWO}\s+)?p(?:[- ]value)?\s*{PVAL}",
                end,
                re.IGNORECASE,
            )
            context = t[max(0, m.start() - 140) : m.end() + 90]
            effect(
                a,
                {"paragraph": i, "text": context},
                m.groups(),
                p,
                context.lower(),
                methods,
            )


def effect_table(a, key, h, rows, note, methods):
    metrics = [j for j, c in enumerate(h) if re.search(METRIC, c)]
    ps = [
        j
        for j, c in enumerate(h)
        if re.fullmatch(
            r"(?:(?:two-sided|wald|unadjusted) )?p(?:[- ]?value)?", c, re.IGNORECASE
        )
    ]
    for j in metrics:
        # Do not borrow a CI or p from a neighbouring model.
        if re.search(
            r"\b(?:difference|rate|duration|mean|heart rate|bpm|respiratory|ranges?|change)\b|%",
            re.sub(CI, "", h[j], flags=re.IGNORECASE),
            re.IGNORECASE,
        ):
            continue
        combined = re.search(CI, h[j], re.IGNORECASE)
        split = j + 1 < len(h) and re.fullmatch(CI, h[j + 1], re.IGNORECASE)
        bounds = j + 2 < len(h) and all(
            re.search(CI, h[k], re.IGNORECASE) and re.search(name, h[k], re.IGNORECASE)
            for k, name in ((j + 1, "lower"), (j + 2, "upper"))
        )
        if not (combined or split or bounds):
            continue
        for i, r in enumerate(rows, 1):
            if combined:
                m = re.fullmatch(rf"({NUM})\s*[(\[]\s*{PAIR}\s*[])]", r[j])
            elif bounds:
                m = re.fullmatch(
                    rf"({NUM}) (-?{NUM}) (-?{NUM})", " ".join(r[j : j + 3])
                )
            else:
                m = re.fullmatch(
                    rf"({NUM}) [([]?\s*{PAIR}\s*[])]?", r[j] + " " + r[j + 1]
                )
            if not m or "--" in m[0]:
                continue
            p = (
                re.fullmatch(PVAL, r[ps[0]])
                if len(ps) == len(metrics) == 1
                and ps[0] == j + (1 if combined else 3 if bounds else 2)
                else None
            )
            ctx = " ".join([note, *h, r[0]]).lower()
            effect(
                a,
                {"table": key, "row": i, "headers": h, "cells": r, "column": j + 1},
                m.groups(),
                p,
                ctx,
                methods,
            )


def partition(a, key, h, rows, note):
    groups = {}
    total = []
    for j, c in enumerate(h):
        ns = re.findall(SIZE, c, re.IGNORECASE)
        if not ns and re.fullmatch(r".+\(\d+\)", c):
            ns = [re.search(r"(\d+)\)$", c)[1]]
        if len(ns) == 1:
            groups[j] = int(ns[0])
            if re.search(r"^(?:overall|total|all)\b", c, re.IGNORECASE):
                total.append(j)
        elif (
            j
            and c
            and not re.search(
                r"^(?:p\b|p[- ]?value|statistic|test|χ|t\b|z\b|f\b|difference|smd|[a-z]?or\b|[a-z]?hr\b|95%)",
                c,
                re.IGNORECASE,
            )
        ):
            return
    if len(total) != 1 or len(groups) < 3 or not all(groups.values()):
        return
    idx = total[0]
    n = groups.pop(idx)
    if sum(groups.values()) != n or len({h[j] for j in groups}) != len(groups):
        return
    ctx = " ".join([note, *h]).lower()
    if re.search(MISSING + r"|overlap|multiple responses|not mutually exclusive", ctx):
        return
    for i, r in enumerate(rows, 1):
        # A new in-body panel can replace all the column denominators.
        if sum(bool(re.search(SIZE, cell, re.IGNORECASE)) for cell in r) >= 2:
            break
        label = " ".join(r[: min(idx, *groups)]).lower()
        if re.search(SIZE, label) or re.search(
            MISSING
            + r"|median|iqr|quartile|range|\bci\b|geometric|least square|\bse\b",
            label,
        ):
            continue
        vals = [r[j] for j in [idx, *groups]]
        src = {"table": key, "row": i, "headers": h, "cells": r}
        counts = [re.fullmatch(rf"(\d+)\s*[(]\s*({NUM})\s*(%?)\s*[)]", v) for v in vals]
        if (
            all(counts)
            and not re.search(r"\b(?:mean|sd)\b", label)
            and (
                all(m[3] for m in counts)
                or ("%" in label and re.search(r"[([]\s*%\s*[])]", label))
                or (
                    re.search(r"\bn\s*\(\s*%\s*\)", ctx)
                    and sum(
                        not apart(interval(m[2]), (100 * int(m[1]) / size,) * 2)
                        for size, m in zip([n, *groups.values()], counts)
                    )
                    >= len(groups)
                )
                or re.search(
                    r"(?:\bn|no\.|number|count|frequency)\s*\(\s*%\s*\)", label
                )
            )
        ):
            events = [int(m[1]) for m in counts]
            if all(
                e <= size and float(m[2]) <= 100
                for e, size, m in zip(events, [n, *groups.values()], counts)
            ):
                a.check(
                    "E2.count",
                    events[0] != sum(events[1:]),
                    src,
                    events=events,
                    sizes=[n, *groups.values()],
                )
            continue
        means = [
            re.fullmatch(rf"(-?{NUM})\s*(?:±\s*{NUM}|\(\s*{NUM}\s*\))?", v)
            for v in vals
        ]
        if (
            not all(means)
            or re.search(r"median|iqr|geometric", " ".join(h).lower())
            or re.search(r"median\s*±|geometric means?", note.lower())
        ):
            continue
        if not (
            all("±" in v for v in vals)
            or re.search(r"\bmean\b", label)
            or (
                "mean" in ctx
                and not re.search("median|iqr|range|geometric|%", ctx)
                and not all(counts)
                and all("(" in v for v in vals)
            )
        ):
            continue
        observed, *parts = [interval(m[1]) for m in means]
        expected = tuple(
            sum(x[b] * size for x, size in zip(parts, groups.values())) / n
            for b in (0, 1)
        )
        hull = (min(x[0] for x in parts), max(x[1] for x in parts))
        a.check(
            "E2.mean",
            apart(expected, observed),
            src,
            sizes=[n, *groups.values()],
            means=parts,
            expected=expected,
            observed=observed,
            outside_hull=apart(hull, observed),
        )


def unique(headers, pattern):
    matched = [j for j, c in enumerate(headers) if re.search(pattern, c)]
    return matched[0] if len(matched) == 1 else None


def value(header, cell):
    m = re.fullmatch(rf"({NUM})\s*(%?)(?:\s*(?:±\s*{NUM}|\([\d., %to-]+\)))?", cell)
    if not m:
        return
    return interval(
        m[1], 100 if m[2] or "%" in re.sub(CI, "", header, flags=re.IGNORECASE) else 1
    )


def rates(h, r, a, src):
    ctrl = unique(
        h,
        r"^(?!.*(?:\bOR\b|\bor\b|vs\.|versus|95%)).*\b(?:placebo|control|usual care)\b",
    )
    tx = unique(
        h,
        r"^(?!.*(?:\bor\b|vs\.|versus|95%)).*\b(?:experimental|treatment|intervention|treated|vaccine|active)\b",
    )
    # A merged header can span an empty spacer and one populated arm.
    fractions = [
        j for j, x in enumerate(r) if re.fullmatch(r"\d+/\d+\s*\([\d.]+%?\)", x)
    ]
    if len(fractions) == 2:
        controls = [
            j
            for j in fractions
            if re.search(r"\b(?:control|placebo|usual care)\b", h[j])
        ]
        if len(controls) == 1:
            ctrl = controls[0]
            tx = next(j for j in fractions if j != ctrl)
    if None in (ctrl, tx) or tx == ctrl:
        return

    def risk(j):
        if j in fractions:
            num, den = map(int, r[j].split("(")[0].split("/"))
            if den and 0 <= num <= den:
                # Allow arithmetic on displayed arm percentages as well.
                shown = interval(re.search(r"\(([\d.]+)", r[j])[1], 100)
                if not apart(shown, (num / den,) * 2):
                    return shown
            return
        m = re.fullmatch(rf"(?:\d+\s*\(\s*)?({NUM})\s*(%?)\)?", r[j])
        if m and (m[2] or "%" in h[j] or "rate" in h[j] or "risk" in h[j]):
            return interval(m[1], 100 if m[2] or "%" in h[j] else 1)

    c, t = risk(ctrl), risk(tx)
    if not (
        c and t and apart(c, t) and c[0] <= 1 and t[0] <= 1 and min(c[1], t[1]) >= 0
    ):
        return
    higher, lower = sorted([c, t], reverse=True)
    arr = (higher[0] - lower[1], higher[1] - lower[0])
    rrr = (
        (1 - t[1] / c[0], 1 - t[0] / c[1])
        if c == higher
        else (t[0] / c[1] - 1, t[1] / c[0] - 1)
        if c[0] > 0
        else None
    )
    nnt = divide((1, 1), arr)
    for name, pattern, expected in [
        ("ARR", r"\b(?:arr|absolute risk reduction)\b", arr),
        ("RRR", r"\b(?:rrr|relative risk reduction)\b", rrr),
        ("NNT", r"\b(?:nnt|number needed to treat)\b", nnt),
    ]:
        j = unique(h, pattern)
        if j is None or j in (ctrl, tx) or expected is None:
            continue
        obs = value(h[j], r[j])
        if (
            not obs
            or (name == "ARR" and obs[0] > 1)
            or (
                name == "RRR"
                and obs[0] > 1
                and "%" not in r[j]
                and "%" not in re.sub(CI, "", h[j], flags=re.IGNORECASE)
            )
        ):
            continue
        if name == "NNT" and re.match(r"^\d+(?:$|\s*\()", r[j]):
            # Accept both nearest-integer and conventional ceiling.
            expected = (expected[0], max(expected[1], math.ceil(expected[1])))
        a.check(
            "E3." + name,
            apart(obs, expected),
            src,
            control=c,
            treatment=t,
            expected=expected,
            observed=obs,
        )


def titers(h, r, a, src, ctx):
    if not re.search(
        r"\bpaired\b|same participants|matched (?:sera|samples)", ctx
    ) or re.search(
        r"adjust|censor|substitut|imput|weighted|quantification|below|different assay",
        ctx,
    ):
        return
    cols = []
    for visit in (r"\bpre|baseline|day 0\b", r"\bpost|follow[- ]up"):
        j = unique(
            h, rf"^(?=.*(?:{visit}))(?=.*\b(?:gmt|geometric mean tit(?:er|re))\b)"
        )
        if j is None:
            return
        cols.append(j)
    fold = unique(h, r"\bgmfr\b|geometric mean fold")
    if fold is None or len({*cols, fold}) < 3:
        return
    ns = re.findall(SIZE, ctx)
    n = unique(h, r"^n$")
    if n is not None and r[n].isdigit():
        ns.append(r[n])
    if len(set(ns)) != 1 or int(ns[0]) <= 0:
        return
    pre, post, obs = [value(h[j], r[j]) for j in [*cols, fold]]
    if pre and post and obs and min(pre[0], post[0]) > 0:
        expected = divide(post, pre)
        a.check(
            "E3.GMFR",
            apart(obs, expected),
            src,
            n=ns[0],
            expected=expected,
            observed=obs,
        )


def oxygen(h, r, a, src, ctx):
    pa = unique(h, r"^pao2\b(?!\s*/)")
    fi = unique(h, r"^fio2\b")
    pf = unique(h, r"^(?:pao2\s*/\s*fio2|p\s*/\s*f|pf ratio)\b")
    oi = unique(h, r"^(?:oi|oxygenation index)\b")
    airway = unique(h, r"^(?:mean airway pressure|map)\b")
    if (
        None in (pa, fi)
        or not re.search(r"mm\s*hg", h[pa])
        or re.search(
            r"asynchron|different times|non.simultaneous|kpa|median|range|iqr|maximum|minimum|worst|peak|daily|baseline.*follow|spo2",
            ctx,
        )
    ):
        return
    p, f = value(h[pa], r[pa]), value(h[fi], r[fi])
    if not p or not f or p[0] <= 0 or apart(f, (0.21, 1)):
        return
    f = max(0.21, f[0]), min(1, f[1])
    single = (
        bool(
            re.search(
                r"\b(?:patient|case|subject) (?:id|no\.?|number)\b|\bn\s*=\s*1\b", ctx
            )
            or any(x in {"patient", "case", "subject"} for x in h)
        )
        and not re.search(
            r"cohort|average|\bsd\b|\bmean\b|\bn\s*=\s*(?:[2-9]|\d{2})",
            ctx.replace("mean airway pressure", ""),
        )
        and all(re.fullmatch(rf"{NUM}\s*%?", r[j]) for j in (pa, fi))
    )
    if pf is not None and (obs := value(h[pf], r[pf])):
        if single:
            expected = divide(p, f)
        elif re.search(r"\bmeans?\b|average", ctx.replace("mean airway pressure", "")):
            # Pointwise P <= P/F <= P/0.21 survives averaging unchanged.
            expected = divide(p, (0.21, 1))
        else:
            return
        a.check(
            "E3.PF",
            apart(obs, expected),
            src,
            individual=single,
            expected=expected,
            observed=obs,
        )
    if (
        single
        and oi is not None
        and airway is not None
        and "mean airway pressure" in ctx
        and re.search(r"cm\s*h2o", h[airway])
        and re.search(r"simultaneous|synchron|same time|concurrent", ctx)
    ):
        m, obs = value(h[airway], r[airway]), value(h[oi], r[oi])
        if m and m[0] > 0 and obs:
            expected = divide((100 * m[0] * f[0], 100 * m[1] * f[1]), p)
            a.check("E3.OI", apart(obs, expected), src, expected=expected, observed=obs)


def ratios(a, key, h, rows, note):
    if not rows or not h:
        return
    for axis, headers, data in [
        ("row", h, rows),
        ("column", [r[0] for r in rows], list(zip(*rows))[1:]),
    ]:
        headers = [s.lower() for s in headers]
        ctx = " ".join([note.lower(), *headers])
        # A separate adjusted continuous contrast does not adjust binary rates.
        risk_context = re.sub(
            r"\b(?:\w+-)?adjusted (?:mean difference|continuous (?:endpoint|outcome))\b",
            "",
            ctx,
        )
        if re.search(
            MISSING
            + r"|hazard|\badjusted|kaplan|survival model|time.to.event|person.years",
            risk_context,
        ):
            continue
        risk = re.search(
            r"\b(?:arr|rrr|nnt|number needed to treat|(?:absolute|relative) risk reduction)\b",
            ctx,
        )
        gmt = re.search(r"gmfr|geometric mean fold", ctx)
        gas = "pao2" in ctx
        if not (risk or gmt or gas):
            continue
        for i, r in enumerate(data, 1):
            src = {
                "table": key,
                "axis": axis,
                "index": i if axis == "row" else i + 1,
                "headers": headers,
                "cells": r,
            }
            if risk and not re.search(r"relative risk ratio|adjusted risk ratio", ctx):
                rates(headers, r, a, src)
            if gmt:
                titers(headers, r, a, src, ctx)
            if gas:
                oxygen(headers, r, a, src, ctx)


def scan(root):
    a = Audit()
    paras = [
        norm(clean(p))
        for p in root.xpath(".//abstract//p|.//body//p[not(ancestor::table-wrap)]")
    ]
    methods = " ".join(
        t.lower()
        for t in paras
        if re.search(
            TWO + "|wald|bonferroni|one-sided|profile likelihood|multiplicity",
            t,
            re.IGNORECASE,
        )
    )
    start = perf_counter()
    prose(a, paras, methods)
    a.seconds["E1"] += perf_counter() - start
    for k, table in enumerate(root.iter("table"), 1):
        wrap = next(table.iterancestors("table-wrap"), table)
        note = norm(
            clean(wrap.find("caption"))
            + " "
            + clean(wrap.find("table-wrap-foot"))
            + " "
            + clean(table.find("tfoot"))
        )
        key = clean(wrap.find("label")) or wrap.get("id") or f"table {k}"
        h, rows = grid(table)
        if not h:
            continue
        h = list(map(norm, h))
        rows = [list(map(norm, row)) for row in rows if row]
        for family, fn, args in [
            ("E1", effect_table, [methods]),
            ("E2", partition, []),
            ("E3", ratios, []),
        ]:
            start = perf_counter()
            fn(a, key, h, rows, note, *args)
            a.seconds[family] += perf_counter() - start
    return a


def read(path):
    raw = path.read_bytes()
    return gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw


def parse(path):
    root = etree.fromstring(
        read(path),
        etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True),
    )
    if root.tag.startswith("{"):
        for el in root.iter("*"):
            el.tag = etree.QName(el).localname
    return root


def process(path):
    try:
        root = parse(path)
    except (etree.XMLSyntaxError, OSError) as e:
        return None, str(e), None
    if root.tag != "article":
        return None, "non-article " + root.tag, None
    ids = root.findall("front/article-meta/article-id")
    pmc = next(
        (i.text for i in ids if i.get("pub-id-type", "").startswith("pmc") and i.text),
        None,
    )
    doi = root.findtext('front/article-meta/article-id[@pub-id-type="doi"]', "").lower()
    return (
        ("PMC" + pmc.removeprefix("PMC") if pmc else doi or str(path)),
        scan(root),
        doi,
    )


def inventory(fresh):
    files = defaultdict(list)
    for folder in ("corpus_cache", "papers", "sweeps"):
        for p in sorted((Path("data") / folder).rglob("*")):
            if (
                OUT in p.parents
                or not p.is_file()
                or not p.name.lower().endswith(
                    (".xml", ".xml.gz", ".nxml", ".nxml.gz", ".jats", ".jats.gz")
                )
            ):
                continue
            files[hashlib.sha256(read(p)).hexdigest()].append(str(p))
    for pid in sorted(fresh):
        p = OUT / "xml" / (pid + ".xml.gz")
        digest = hashlib.sha256(read(p)).hexdigest()
        assert digest not in files
        files[digest].append(str(p))
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--replay",
        action="store_true",
        help="verify frozen SHA-256 inventory, checks and candidate evidence without overwriting",
    )
    replay = parser.parse_args().replay
    started = datetime.now(UTC)
    tic = perf_counter()
    fresh = {r["pmcid"] for r in json.loads((OUT / "fresh.json").read_text())}
    files = (
        json.loads((OUT / "inventory.json").read_text()) if replay else inventory(fresh)
    )
    if replay:
        for digest, locations in files.items():
            if hashlib.sha256(read(Path(locations[0]))).hexdigest() != digest:
                raise ValueError("Changed XML: " + locations[0])
    hits = []
    checks = Counter()
    by_paper = defaultdict(set)
    seconds = Counter()
    report = {}
    examples = {}
    errors = {}
    papers = set()
    new = set()
    paths = [Path(paths[0]) for paths in files.values()]
    with ProcessPoolExecutor(6) as pool:
        results = list(pool.map(process, paths, chunksize=8))
    pmc_by_doi = {doi: pid for pid, _, doi in results if doi and pid.startswith("PMC")}
    for digest, (pid, audit, doi) in zip(files, results, strict=True):
        if pid == doi and doi:
            pid = pmc_by_doi.get(doi, pid)
        if not pid:
            errors[files[digest][0]] = audit
            continue
        if OUT in Path(files[digest][0]).parents:
            new.add(pid)
        else:
            papers.add(pid)
        checks.update(audit.checks)
        for k in audit.checks:
            by_paper[k].add(pid)
        seconds.update(audit.seconds)
        report[digest] = {"paper": pid, "checks": audit.checks}
        if audit.examples:
            examples[digest] = audit.examples
        hits.extend(
            dict(paper=pid, path=files[digest][0], **item) for item in audit.hits
        )
    assert new == fresh and not papers & fresh
    metrics = {
        "started": started.isoformat(),
        "finished": datetime.now(UTC).isoformat(),
        "duration": perf_counter() - tic,
        "xml_files": sum(map(len, files.values())),
        "articles": len(report),
        "cached": len(papers),
        "fresh": len(new),
        "checks": checks,
        "eligible": {k: len(v) for k, v in by_paper.items()},
        "fresh_checks": sum(
            (Counter(r["checks"]) for r in report.values() if r["paper"] in fresh),
            Counter(),
        ),
        "seconds": seconds,
        "candidates": len(hits),
        "excluded": errors,
    }
    if replay:
        previous = json.loads((OUT / "metrics.json").read_text())
        for k in ("checks", "eligible", "cached", "fresh", "excluded", "fresh_checks"):
            assert metrics[k] == previous[k], k
        for name, data in [("candidates", hits), ("papers", report)]:
            assert json.loads(json.dumps(data)) == json.loads(
                (OUT / (name + ".json")).read_text()
            ), name
        print("Replay matches frozen XML, checks, paper ledger and candidates.")
        return
    for name, data in [
        ("inventory", files),
        ("papers", report),
        ("examples", examples),
        ("candidates", hits),
        ("metrics", metrics),
    ]:
        (OUT / (name + ".json")).write_text(
            json.dumps(data, indent=2, ensure_ascii=False)
        )
    print(json.dumps(metrics, indent=2)[:2400])


if __name__ == "__main__":
    main()
