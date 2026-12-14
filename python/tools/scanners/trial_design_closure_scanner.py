"""Offline JATS triage. Run .venv/bin/python -m tools.scanners.trial_design_closure_scanner.

Every proof is a candidate for source review. Unmatched contexts are abstentions.
Numeric tokens retain their display precision. Counts and denominators are exact.
"""

from __future__ import annotations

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
from scipy.special import stdtrit

from tools.scanners.tabhash_impossibility_scanner import clean, grid

OUT = Path("data/sweeps/trial_design_closure_w6")
NUM = r"-?(?:\d+(?:\.\d+)?|\.\d+)"
PAIR = rf"({NUM})\s*%?\s*(?:to|,|-)\s*({NUM})\s*%?"
N = r"\bn\s*=\s*(\d+)"
NI = r"non[ -]?inferior"
SCALE = r"\b(hazard ratio|odds ratio|risk ratio|relative risk|geometric mean ratio|risk difference|absolute difference|mean difference|difference|hr|or|rr|irr|gmr|rd|md)\b"
MARGIN = rf"(?:{NI}ity (?:margin|limit|boundary)|margin (?:of|for) {NI}ity)(?: (?:was|is|of|set at|was set at|was defined as|for|a))*\s*[:=]?\s*(?:{SCALE}(?: \(\w+\))?\s*(?:of|=|was)?\s*)?({NUM})\s*(%|percentage points?)?"
CI = rf"(?:one-sided |two-sided )?(95|97\.5)\s*%\s*(?:ci|confidence interval)(?:\s*(?:upper|lower)(?: bound| limit)?)?\s*[:,=]?\s*[\[(]?\s*({NUM})\s*%?(?:\s*(?:to|,|-)\s*({NUM}|∞)\s*%?)?"
EFFECT = rf"{SCALE}(?: \(\w+\))?\s*(?:of|was|=|:|,)?\s*({NUM})\s*(%|percentage points?)?[^.;\d]{{0,18}}?{CI}"
CLAIM = rf"(?:{NI}ity (?:criterion |criteria |margin )?(?:was |were |has been )?(?:met|achieved|established|demonstrated|shown|confirmed)|(?:met|demonstrated|showed|established|achieved|meeting) (?:the )?{NI}ity|(?:is|was|were|proved) {NI}\b)"
ALIASES = {
    "hazard ratio": "hr",
    "odds ratio": "or",
    "risk ratio": "rr",
    "relative risk": "rr",
    "geometric mean ratio": "gmr",
    "risk difference": "rd",
    "absolute difference": "rd",
    "mean difference": "md",
}
RATIOS = {"hr", "rr", "irr", "or", "gmr"}


def norm(s):
    s = re.sub(r"(?<=\d)·(?=\d)", ".", s.lower())
    return re.sub("[−‐‑‒–—]", "-", " ".join(s.split()))


def rounded(s):
    v = float(s)
    err = 0.5 * 10 ** (-len(s.partition(".")[2]))
    return v - err, v + err


def above(a, b):
    return a > b and not math.isclose(a, b, abs_tol=1e-10, rel_tol=1e-12)


@dataclass
class Audit:
    checks: Counter = field(default_factory=Counter)
    hits: list = field(default_factory=list)
    examples: dict = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)

    def check(self, rule, bad, source, **proof):
        self.checks[rule] += 1
        item = {"rule": rule, "source": source, "proof": proof}
        self.examples.setdefault(rule, item)
        if bad:
            self.hits.append(item)


def unique(values):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else None


def orientation(text, scale, margin):
    """A positive difference margin may be a magnitude. Never infer its sign from a CI."""
    upper = bool(
        re.search(
            r"upper (?:bound|limit)|higher (?:is|was) worse|larger (?:is|was) worse",
            text,
        )
    )
    lower = bool(
        re.search(
            r"lower (?:bound|limit)|higher (?:is|was) better|lower (?:is|was) worse",
            text,
        )
    )
    if upper and lower:
        return
    if scale in RATIOS:
        if (
            margin <= 0
            or margin == 1
            or (lower and margin > 1)
            or (upper and margin < 1)
        ):
            return
        return margin > 1
    if margin < 0 and not upper:
        return False
    if margin > 0 and (upper or lower):
        return upper


def noninferiority(sections, a):
    # Single decision only. Do not pair an efficacy CI with another arm or estimand.
    methods = sections["methods"]
    summary = sections["abstract"] + " " + sections["conclusion"]
    if not re.search(CLAIM, summary + " " + sections["results"]):
        return
    alltext = methods + " " + summary
    if re.search(
        r"amend|co-primary|multiple margins|(?:did not|failed to|not) (?:meet|demonstrate|establish|show) (?:the )?non",
        alltext,
    ):
        return

    def get_margin(s):
        found = []
        for m in re.finditer(MARGIN, s):
            kind, token, unit = m.groups()
            kind = ALIASES.get(kind, kind)
            found.append(
                (kind, token, bool(unit), s[max(0, m.start() - 55) : m.end() + 45])
            )
        if unique((k, float(t), u) for k, t, u, _ in found):
            return found[0]

    m = get_margin(methods)
    abstract = get_margin(summary)
    if not m and re.search(MARGIN, methods):
        return
    if not (m or abstract):
        return
    kind, delta, pct, context = m or abstract
    if m and abstract and pct == abstract[2] and kind == abstract[0]:
        l, h = rounded(delta)
        x, y = rounded(abstract[1])
        if float(delta) * float(abstract[1]) > 0:
            a.check(
                "T1.margin",
                above(l, y) or above(x, h),
                [context, abstract[3]],
                methods=[l, h],
                summary=[x, y],
            )
    for where in ["abstract", "results", "conclusion", "primary_table"]:
        s = sections[where]
        if not re.search(CLAIM, summary + " " + s) or re.search(
            r"\b(?:per.protocol and|both doses)\b", s
        ):
            continue
        effects = list(re.finditer(EFFECT, s))
        if len(effects) > 1:
            effects = [
                e
                for e in effects
                if re.search(
                    r"primary (?:composite )?(?:outcome|end ?point|analysis)[^.]{0,210}$",
                    re.sub(
                        r"(?<=\d)\.(?=\d)", ",", s[max(0, e.start() - 220) : e.start()]
                    ),
                )
            ]
        if len(effects) != 1:
            continue
        effect = effects[0]
        scale, point, unit, level, lo, hi = effect.groups()
        scale = ALIASES.get(scale, scale)
        if (kind and kind != scale) or pct != bool(unit) or (pct and scale in RATIOS):
            continue
        if not re.search(
            r"primary (?:efficacy |study |composite )?(?:outcome|end ?point|analysis|effect)",
            s + " " + methods,
        ):
            continue
        local = s[max(0, effect.start() - 120) : effect.end() + 155]
        lead = s[max(0, effect.start() - 250) : effect.start()]
        if re.search(
            r"\b(?:secondary|safety|sensitivity|subgroup)\b", lead
        ) or not re.search(r"primary|" + CLAIM, lead):
            continue
        if re.search(r"\b(?:itt|mitt)\b", local) and re.search(
            r"per.protocol|\bpp\b", local
        ):
            continue
        if scale in RATIOS and (
            float(point) <= 0
            or (not kind and re.search(r"\b(?:cm|mm|points?|days?)\b", context))
        ):
            continue
        upper = orientation(methods + " " + s, scale, float(delta))
        if upper is None:
            continue
        one = "one-sided" in effect[0]
        if one and level != "97.5":
            continue
        if not one and level == "97.5" and not re.search(r"two-sided 97\.5%", methods):
            continue
        if not one and (not hi or hi == "∞"):
            continue
        if one and not hi:
            if ("upper" if upper else "lower") not in effect[0]:
                continue
            bound = lo
        else:
            bound = hi if upper else lo
        if not bound or bound == "∞":
            continue
        dl, dh = rounded(delta)
        if not upper and float(delta) > 0 and scale not in RATIOS:
            dl, dh = -dh, -dl
        bl, bh = rounded(bound)
        pl, ph = rounded(point)
        crossed = above(bl, dh) if upper else above(dl, bh)
        src = [context, where + " " + local]
        if where == "primary_table":
            src.append(sections["table_ref"])
        a.check(
            "T1.bound",
            crossed,
            src,
            upper=upper,
            margin=[dl, dh],
            ci_bound=[bl, bh],
            estimate=[pl, ph],
            level=level,
        )
        outside = above(pl, bh) if upper else above(bl, ph)
        if hi and hi != "∞":
            outside |= above(rounded(lo)[0], ph) or above(pl, rounded(hi)[1])
        if "wald" in local or "wald" in methods:
            a.check("T1.point", outside, src, estimate=[pl, ph], interval=[lo, hi])
            if level == "95" or one:
                # Invert the same Wald test, never a superiority p value.
                p = re.search(
                    rf"(?:p\s*(?:for |[- ]?)non[ -]?inferiority|non[ -]?inferiority p|p_?ni)\s*([=<>])\s*({NUM})",
                    local,
                )
                if p:
                    x, y = rounded(p[2])
                    significant = (p[1] == "<" and float(p[2]) <= 0.025) or (
                        p[1] == "=" and y < 0.025
                    )
                    failed = (p[1] == ">" and float(p[2]) >= 0.025) or (
                        p[1] == "=" and x > 0.025
                    )
                    passed = above(dl, bh) if upper else above(bl, dh)
                    a.check(
                        "T1.p",
                        crossed and significant or passed and failed,
                        src,
                        p=p[0],
                        alpha=0.025,
                        margin=[dl, dh],
                        ci_bound=[bl, bh],
                    )
                other = re.search(
                    rf"one-sided 97\.5% (?:ci )?(upper|lower) (?:bound|limit)\s*(?:was|of|=|:)?\s*({NUM})",
                    local,
                )
                if level == "95" and other and upper == (other[1] == "upper"):
                    x, y = rounded(other[2])
                    a.check(
                        "T1.duality",
                        above(bl, y) or above(x, bh),
                        src,
                        two_sided=[bl, bh],
                        one_sided=[x, y],
                    )
        if (
            upper
            and scale in RATIOS
            and re.search(r"log[- ](?:ratio|hazard|risk|hr)", methods)
        ):
            rule = re.search(
                rf"historical (?:active (?:vs\.?|versus) placebo )?upper (?:bound|limit) (?:of |was )?({NUM}).{{0,120}}?preserv\w* (?:at least )?({NUM})%",
                methods,
            )
            if rule and "placebo" in rule[0]:
                u, _ = rounded(rule[1])
                f, _ = rounded(rule[2])
                if 0 < u < 1 and 0 < f < 100:
                    cap = u ** (-(1 - f / 100))
                    a.check(
                        "T1.preservation",
                        above(dl, cap),
                        src + [rule[0]],
                        max_margin=cap,
                        margin=[dl, dh],
                    )
        break


def abs_range(lo, hi):
    return (0 if lo <= 0 <= hi else min(abs(lo), abs(hi))), max(abs(lo), abs(hi))


def paired(a, source, n, arms, mode, value):
    if n < 2:
        return
    (ma, sa), (mb, sb) = arms
    al, ah = rounded(sa)
    bl, bh = rounded(sb)
    if min(al, bl) <= 0:
        return
    if mode == "se":
        if float(value) < 0:
            return
        low, high = rounded(value)
    elif mode == "ci":
        left, right = value
        if float(left) >= float(right):
            return
        q = 2 * stdtrit(n - 1, 0.975)
        low = (rounded(right)[0] - rounded(left)[1]) / q
        high = (rounded(right)[1] - rounded(left)[0]) / q
    else:
        tl, th = abs_range(*rounded(value))
        if tl == 0:
            return
        x, y = rounded(ma)
        u, v = rounded(mb)
        dl, dh = abs_range(x - v, y - u)
        low, high = dl / th, dh / tl
    low = max(0, low) * math.sqrt(n)
    high *= math.sqrt(n)
    floor = max(0, al - bh, bl - ah)
    cap = ah + bh
    # r = 1 + ((a-b)^2 - d^2)/(2ab) = -1 + ((a+b)^2 - d^2)/(2ab).
    # Pick the identity whose numerator remains strictly signed on violation.
    if low > cap:
        rho = [
            -1 + ((al + bl) ** 2 - high**2) / (2 * al * bl),
            -1 + (cap**2 - low**2) / (2 * ah * bh),
        ]
    elif high < floor:
        rho = [
            1 + (floor**2 - high**2) / (2 * ah * bh),
            1 + (max(abs(al - bh), abs(ah - bl)) ** 2 - low**2) / (2 * al * bl),
        ]
    else:
        nums = (al**2 + bl**2 - high**2, ah**2 + bh**2 - low**2)
        bounds = [x / y for x in nums for y in (2 * al * bl, 2 * ah * bh)]
        rho = [min(bounds), max(bounds)]
    a.check(
        "T2." + mode,
        above(floor, high) or above(low, cap),
        source,
        n=n,
        arms=arms,
        reported=value,
        sd_difference=[low, high],
        implied_r=rho,
        allowed=[floor, cap],
    )


def paired_table(a, key, ctx, h, rows, design):
    local_pair = re.search(r"\bpaired\b|cross[ -]?over|\d+ pairs\b", ctx)
    before_after = re.search(
        "within.group|pre.test|pre.intervention", ctx
    ) and re.search("post.test|post.intervention", ctx)
    if not (
        local_pair or (before_after and re.search(r"paired(?:.samples?)? t", design))
    ):
        return
    if re.search(
        r"independent.samples|between.group|\badjusted|model|mixed|imput|transformed|least.squares|median|period effect|carry.over",
        ctx,
    ):
        return
    if not re.search(r"\bs\.?d\b|standard deviation", ctx):
        return
    sizes = set(
        map(
            int,
            re.findall(N, ctx)
            + re.findall(r"(\d+) (?:matched |complete )?pairs\b", ctx),
        )
    )
    if len(sizes) > 1:
        return
    ncol = unique(i for i, c in enumerate(h) if c in ("n", "pairs", "n pairs"))
    for j, c in enumerate(h):
        if re.search(
            r"paired t(?:-test)?(?: \(p-value\))?$|^t(?: statistic)?$|test statistic, t",
            c,
        ):
            mode = "t"
        elif re.search(r"diff|paired|a[- ]b", c) and re.search(
            r"\bse\b|standard error", c
        ):
            mode = "se"
        elif (
            "95%" in c
            and "diff" in c
            and re.search("paired t|dependent samples", ctx + " " + design)
        ):
            mode = "ci"
        else:
            continue
        for i, r in enumerate(rows, 1):
            if re.search(r"mcnemar|chi.square|categories n", " ".join(r)):
                break
            n = (
                int(r[ncol])
                if ncol is not None and r[ncol].isdigit()
                else unique(sizes)
            )
            if not n or (sizes and n not in sizes):
                continue
            arms = []
            for k, cell in enumerate(r):
                if (
                    k == j
                    or not k
                    or re.search(
                        r"^difference|mean difference|test statistic|\bse\b", h[k]
                    )
                ):
                    continue
                match = re.fullmatch(
                    rf"({NUM})\s*(?:±|\()\s*({NUM})(?:,[^)]*)?\)?", cell
                )
                if match:
                    arms.append(match.groups())
            if len(arms) != 2:
                continue
            if mode == "ci":
                m = re.fullmatch(rf"(?:{NUM}\s*)?[(\[]?{PAIR}[)\]]?", r[j])
            elif "diff" in c and mode == "se":
                m = re.fullmatch(rf"(?:{NUM}\s*(?:±|\()\s*)?({NUM})\)?", r[j])
            else:
                m = re.fullmatch(rf"({NUM})(?:\s*\([<=>.\d ]+\))?", r[j])
            if m:
                paired(
                    a,
                    [key, i, h, r],
                    n,
                    arms,
                    mode,
                    m.groups() if mode == "ci" else m[1],
                )


def comparator(a, key, ctx, h, rows, design):
    if not re.search(
        r"meta[ -]?analysis|systematic review|forest plot|pooled", ctx + " " + design
    ):
        return
    if re.search(
        r"distinct control|separate control|independent control|network meta|covariance|multivariate|robust variance|clustered|correlated contrasts|(?:split|divid\w*|partition\w*) (?:the )?(?:shared )?(?:control|placebo)|(?:control|placebo)[^.]{0,45}(?:split|divid\w*|partition\w*)",
        ctx + " " + design,
    ):
        return
    study = unique(i for i, x in enumerate(h) if re.search("study|author|trial", x))
    original_col = unique(
        i
        for i, x in enumerate(h)
        if re.search(
            r"(?:original|randomi[sz]ed|shared) (?:control|placebo) (?:n|total)$", x
        )
    )
    controls = [
        i
        for i, x in enumerate(h)
        if i != original_col and re.search(r"control|placebo|comparator", x)
    ]
    if study is None or not controls:
        return
    total = unique(i for i in controls if re.search(r"\btotal\b|\bn\b", h[i]))
    events = unique(i for i in controls if "event" in h[i])
    if len(controls) == 1:
        total = events = controls[0]
    if total is None or events is None:
        return
    groups = [
        i
        for i, x in enumerate(h)
        if re.search(r"outcome|subgroup|time point|follow.up|stratum", x)
    ]
    arm = unique(
        i
        for i, x in enumerate(h)
        if i not in controls
        and re.search(r"arm|dose|intervention|experimental|treatment", x)
    )
    block = []

    def count(r):
        x, y = r[events], r[total]
        if events == total:
            m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", y)
            if m:
                return tuple(map(int, m.groups()))
        elif x.isdigit() and y.isdigit():
            return int(x), int(y)

    for i, r in enumerate(rows, 1):
        label = r[study]
        if re.match(r"(?:sub)?total\b|pooled\b|overall\b", label):
            c = count(r)
            result = c[1] if c else int(r[total]) if r[total].isdigit() else None
            if (
                result
                and len(block) > 1
                and all(x[3] == tuple(r[g] for g in groups) for x in block)
            ):
                summed = sum(x[2][1] for x in block)
                repeats = defaultdict(list)
                for line, trial, counts, _, name in block:
                    repeats[trial, counts].append((line, name))
                for (trial, (ev, n)), items in repeats.items():
                    if len({name for _, name in items}) < 2:
                        continue
                    # Identical equal splits are indistinguishable without an independent original N.
                    full = re.findall(
                        r"(?:shared|original|full|randomi[sz]ed) (?:control|placebo)(?: arm| group)?\s*\(?n\s*=\s*(\d+)",
                        ctx,
                    )
                    if original_col is not None:
                        full.extend(
                            rows[line - 1][original_col]
                            for line, _ in items
                            if rows[line - 1][original_col].isdigit()
                        )
                    if not full and re.search(
                        r"(?:same|shared) (?:unsplit|full) control (?:arm|group)", ctx
                    ):
                        full = [n]
                    if not full:
                        continue
                    original = unique(map(int, full))
                    if original is None:
                        continue
                    a.check(
                        "T3.control",
                        original == n and summed == result,
                        [key, i, h, r, items, ctx],
                        study=trial,
                        events=ev,
                        n=n,
                        original=original,
                        control_sum=summed,
                        printed=result,
                        excess=(len(items) - 1) * n,
                    )
            block = []
            continue
        match = re.match(r"([a-z][\w .-]*?\s*\(?(?:19|20)\d\d\)?|nct\d{8})\b", label)
        c = count(r)
        name = (
            r[arm]
            if arm is not None
            else label[match.end() :].strip(" ()-")
            if match
            else ""
        )
        if not match or not c or not 0 <= c[0] <= c[1] or not c[1] or not name:
            block = []
            continue
        block.append((i, match[1].rstrip(")"), c, tuple(r[g] for g in groups), name))


def measure(cell, n, percent):
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)(?:\s*\([\d.]+%?\))?", cell)
    if m:
        if int(m[2]) != n:
            return
        cell = m[1]
        percent = False
    if (
        re.fullmatch(r"\d+(?:\.\d+)?%", cell)
        or (percent and re.fullmatch(r"\d+(?:\.\d+)?", cell))
    ) and float(cell.rstrip("%")) <= 100:
        return "percent", rounded(cell.rstrip("%"))
    m = re.fullmatch(r"(\d+)(?:\s*\([\d.]+%?\))?", cell)
    if m and int(m[1]) <= n:
        return "count", (int(m[1]), int(m[1]))


def endpoint(s):
    s = s.strip(" ()*†‡.:")
    s = re.sub(r"\bmi\b", "myocardial infarction", s.replace("non-fatal", "nonfatal"))
    return {
        "cv death": "cardiovascular death",
        "death from any cause": "death",
        "all-cause mortality": "death",
    }.get(s, s)


def composite(a, key, ctx, h, rows):
    if not re.search(
        r"composite|\bmace\b|first[- ]event|competing risk",
        ctx + " " + " ".join(r[0] for r in rows),
    ):
        return
    if re.search(
        r"recurrent|patient.years|person.years|kaplan.meier|adjusted (?:risk|incidence)|event rate per|multiple events per",
        ctx,
    ):
        return
    labels = defaultdict(list)
    for i, r in enumerate(rows):
        labels[endpoint(r[0])].append(i)
    for j, col in enumerate(h[1:], 1):
        ns = re.findall(N, col)
        if not ns or re.search(r"ratio|p.value|\bhr\b|\brr\b", col):
            continue
        n = int(ns[-1])
        pct = "%" in col and not re.search(r"(?:n|no\.)\s*\(%\)", col)
        values = [measure(r[j], n, pct) for r in rows]
        if (
            re.search("mutually exclusive|competing first[- ]event", ctx)
            and not re.search(
                r"not mutually exclusive|non.mutually exclusive|overlap|different (?:times|landmarks)",
                ctx,
            )
            and re.search("first[- ]event", ctx)
            and re.search("cumulative incidence|aalen.johansen", ctx)
            and len(values) >= 2
            and all(v and v[0] == "percent" for v in values)
            and not any(
                re.search(
                    r"total|overall|composite|any event|\bmace\b|\d+ (?:years?|months?|days?)",
                    r[0],
                )
                for r in rows
            )
        ):
            low = sum(v[1][0] for v in values)
            high = sum(v[1][1] for v in values)
            closed = (
                "aalen-johansen" in ctx
                and re.search("exhaustive", ctx)
                and any("free survival" in r[0] for r in rows)
            )
            a.check(
                "T4.first",
                above(low, 100) or bool(closed and above(100, high)),
                [key, col, [(r[0], r[j]) for r in rows]],
                sum_interval=[low, high],
            )
        for i, r in enumerate(rows):
            if not values[i] or not re.search(
                r"composite|\bmace\b|primary (?:outcome|end ?point)", r[0]
            ):
                continue
            definition = re.search(
                r"(?:composite (?:of|=)|(?:mace|composite|components)\s*[:=]|(?:mace|composite) (?:defined as|consists of))\s*([^.;)]+)",
                r[0] + "; " + ctx,
            )
            if not definition:
                continue
            names = [
                endpoint(x)
                for x in re.split(
                    r"\s*(?:,\s*(?:(?:and|or) )?|\+|\band/or\b|\bor\b|\band\b)\s*",
                    definition[1],
                )
                if x
            ]
            if len(set(names)) != len(names) or len(names) < 2:
                continue
            indexes = [unique(labels[name]) for name in names]
            if i in indexes or any(
                k is not None and (not values[k] or values[k][0] != values[i][0])
                for k in indexes
            ):
                continue
            matched = [k for k in indexes if k is not None]
            if not matched:
                continue
            lo, hi = values[i][1]
            parts = [values[k][1] for k in matched]
            source = [
                key,
                col,
                definition[0],
                [(k + 1, rows[k][0], rows[k][j]) for k in [i, *matched]],
            ]
            floor = max(x for x, y in parts)
            a.check(
                "T4.component",
                above(floor, hi),
                source,
                composite=[lo, hi],
                minimum=floor,
                n=n,
            )
            if len(matched) == len(names):
                cap = sum(y for x, y in parts)
                a.check(
                    "T4.union",
                    above(lo, cap),
                    source,
                    composite=[lo, hi],
                    maximum=cap,
                    n=n,
                )


def scan(root):
    a = Audit()
    for el in root.iter("*"):
        if el.tag.startswith("{"):
            el.tag = el.tag.split("}", 1)[1]
    sections = defaultdict(str)
    sections["abstract"] = norm(clean(root.find(".//abstract")))
    for sec in root.findall("./body//sec"):
        title = norm(sec.get("sec-type", "") + " " + clean(sec.find("title")))
        for pattern, where in [
            ("method|statistic|design|sample size", "methods"),
            ("conclusion|interpretation", "conclusion"),
            ("result|finding", "results"),
        ]:
            if re.search(pattern, title):
                sections[where] += " " + " ".join(
                    norm(clean(p)) for p in sec.findall("p")
                )
                break
    design = sections["abstract"] + " " + sections["methods"]
    ni_trial = re.search(NI, design)
    primary_rows = []
    for t, tab in enumerate(root.iter("table"), 1):
        wrap = next(tab.iterancestors("table-wrap"), tab)
        key = wrap.get("id") or clean(wrap.find("label")) or f"table {t}"
        note = norm(
            clean(wrap.find("caption")) + " " + clean(wrap.find("table-wrap-foot"))
        )
        h, rows = grid(tab)
        if not h or not rows:
            continue

        def cell(x):
            return re.sub(r"(?<=\d),(?=\d{3}\b)", "", norm(x))

        h = list(map(cell, h))
        rows = [list(map(cell, r)) for r in rows]
        ctx = note + "; " + " ".join(h)
        if ni_trial:
            start = perf_counter()
            for j, header in enumerate(h):
                scale = re.search(SCALE, header)
                level = re.search(r"(95|97\.5)% (?:ci|confidence interval)", header)
                if not scale or not level or "one-sided" in header:
                    continue
                for i, row in enumerate(rows, 1):
                    if not re.search(
                        r"primary (?:efficacy |composite )?(?:outcome|end ?point)",
                        row[0],
                    ):
                        continue
                    if re.search(
                        r"per.protocol|\bpp\b|sensitivity|subgroup",
                        row[0] + " " + header,
                    ):
                        continue
                    m = re.fullmatch(rf"({NUM})(%?)\s*[\[(]{PAIR}[)\]]", row[j])
                    if m:
                        statement = f"primary outcome {scale[0]} {m[1]}{m[2]} ({level[1]}% ci {m[3]} to {m[4]})"
                        primary_rows.append((statement, [key, i, header, row]))
            a.seconds["T1"] += perf_counter() - start
        for rule, fn, args in [
            ("T2", paired_table, [design]),
            ("T3", comparator, [design]),
            ("T4", composite, []),
        ]:
            start = perf_counter()
            fn(a, key, ctx, h, rows, *args)
            a.seconds[rule] += perf_counter() - start
    start = perf_counter()
    if ni_trial:
        if len(primary_rows) == 1:
            sections["primary_table"], sections["table_ref"] = primary_rows[0]
        noninferiority(sections, a)
    a.seconds["T1"] += perf_counter() - start
    return a


def read(path):
    raw = path.read_bytes()
    return gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw


def process(path):
    try:
        root = etree.fromstring(
            read(path),
            etree.XMLParser(
                resolve_entities=False, no_network=True, remove_comments=True
            ),
        )
        if etree.QName(root).localname != "article":
            return None, "non-article " + root.tag
        pmc = root.xpath(
            '//*[local-name()="article-id" and starts-with(@pub-id-type,"pmc")]/text()'
        )
        pid = "PMC" + pmc[0].removeprefix("PMC") if pmc else str(path)
        return pid, scan(root)
    except (etree.XMLSyntaxError, OSError) as e:
        return None, str(e)


def main():
    started = datetime.now(UTC)
    tic = perf_counter()
    fresh = {r["pmcid"] for r in json.loads((OUT / "fresh.json").read_text())}
    files = defaultdict(list)
    for folder in ("corpus_cache", "papers", "sweeps"):
        for p in sorted((Path("data") / folder).rglob("*")):
            if OUT in p.parents or not p.name.lower().endswith(
                (".xml", ".xml.gz", ".nxml", ".nxml.gz")
            ):
                continue
            files[hashlib.sha256(read(p)).hexdigest()].append(str(p))
    for pid in sorted(fresh):
        p = OUT / "xml" / (pid + ".xml.gz")
        digest = hashlib.sha256(read(p)).hexdigest()
        assert digest not in files
        files[digest].append(str(p))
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
        for digest, (pid, audit) in zip(
            files, pool.map(process, paths, chunksize=8), strict=True
        ):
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
