"""Offline clinical consistency triage. Run with .venv/bin/python -m tools.scanners.clinical_harm_scanner [--log].

One comparison is one eligible scalar bound or one matched testing gate.
An abstention means insufficient supported evidence, never a clean bill of health.
Review candidates are not verified findings. No external protocol adjudication.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction as F
from itertools import combinations
from pathlib import Path
from time import perf_counter

from tools import corpus_prep as cache
from tools import db

NAME = "clinical_harm"
NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
EP = r"(?:overall survival|progression[- ]free survival|OS|PFS)"
UNIT = r"(?:days?|weeks?|months?|years?)"
HALF = F(1, 2)


def clean(s):
    return " ".join(re.sub("[−‐‑–—]", "-", s).split())


@dataclass(frozen=True)
class Interval:
    lo: F
    hi: F

    def outside(self, lo, hi):
        return self.hi < lo or self.lo > hi

    def __str__(self):
        return f"[{self.lo}, {self.hi}]"


def rounded(token):
    x = F(token)
    error = HALF / 10 ** len(token.partition(".")[2])
    return Interval(x - error, x + error)


@dataclass
class Audit:
    counts: Counter = field(default_factory=Counter)
    hits: list = field(default_factory=list)

    def check(self, rule, fails, source, proof):
        self.counts[rule] += 1
        if fails:
            self.hits.append({"rule": rule, "source": source, "proof": proof})


@dataclass
class Curve:
    # One endpoint, arm, analysis, time unit and origin. Rates are percentages.
    rates: dict[int, str] = field(default_factory=dict)
    risk: dict[int, int] = field(default_factory=dict)
    median: str | None = None

    def check(self, audit, source, horizon=None):
        rates = {}
        for t, token in sorted(self.rates.items()):
            iv = rounded(token)
            if iv.outside(0, 100):
                return
            rates[t] = Interval(max(0, iv.lo), min(100, iv.hi))
        if self.median is not None:
            m = rounded(self.median)
            for t, s in rates.items():
                # The first time S <= 50% cannot precede a later S > 50%.
                bad = (m.hi <= t and s.lo > 50) or (m.lo > t and s.hi <= 50)
                audit.check("16.median", bad, source, f"median {m}, S({t}) in {s}%")
        inconsistent = False
        for (t, a), (u, b) in combinations(rates.items(), 2):
            proof = f"S({t}) in {a}%, S({u}) in {b}%"
            audit.check("16.monotonicity", b.lo > a.hi, source, proof)
            inconsistent |= b.lo > a.hi
            # Requires closed cohort and post-event risk counts, not n(t-).
            n, k = self.risk.get(t), self.risk.get(u)
            if n and k is not None and a.lo > 0:
                audit.check(
                    "16.risk",
                    k > n or b.hi * n < a.lo * k,
                    source,
                    f"{proof}, require {k} <= {n} and {b.hi} * {n} >= {a.lo} * {k}",
                )
        if inconsistent or not horizon or not rates:
            return None
        rates.setdefault(horizon, Interval(F(0), F(100)))
        low = high = prev = 0
        upper = 100
        for t in sorted(rates):
            if t > horizon:
                break
            lower = max(v.lo for u, v in rates.items() if u >= t)
            low += (t - prev) * lower
            high += (t - prev) * upper
            upper = min(upper, rates[t].hi)
            prev = t
        return Interval(F(low, 100), F(high, 100))


def wald(audit, source, hr, lower, upper, p=None):
    """Conservative outer bounds for a common two-sided 95% log-Wald test."""
    h, l, u = map(rounded, (hr, lower, upper))
    if min(h.lo, l.lo, u.lo) <= 0 or u.lo <= l.hi:
        return
    bad = h.hi**2 < l.lo * u.lo or h.lo**2 > l.hi * u.hi
    audit.check("16.wald_ci", bad, source, f"HR² must equal L*U: HR {h}, L {l}, U {u}")
    if bad or p is None:
        return
    lo, hi = math.log(h.lo), math.log(h.hi)
    abs_min = max(0, lo, -hi)
    abs_max = max(-lo, hi)
    scale = 2 * 1.959963984540054 / math.sqrt(2)
    width_min = math.log(u.lo / l.hi)
    if width_min < 1e-9:
        return
    pmin = math.erfc(scale * abs_max / width_min)
    pmax = math.erfc(scale * abs_min / math.log(u.hi / l.lo))
    audit.check(
        "16.wald_p",
        rounded(p).outside(pmin - 1e-10, pmax + 1e-10),
        source,
        f"two-sided Wald p in [{pmin}, {pmax}], reported {rounded(p)}",
    )


def endpoint(ep):
    return "OS" if ep.lower().startswith("o") else "PFS"


def risk_ok(context):
    return (
        re.search(r"closed cohort|no (?:delayed|late) entry", context, re.IGNORECASE)
        and re.search(r"post[- ]event|after (?:all )?events", context, re.IGNORECASE)
        and not re.search(r"weighted|left.truncat|staggered|landmark analysis", context, re.IGNORECASE)
    )


def survival_table(audit, source):
    headers, rows, note = source["headers"], source["rows"], source["note"]
    context = " ".join([note, *headers])
    if re.search(
        r"\b(?:adjusted|conditional|modeled|modelled|extrapolated|relative survival|subgroup analysis)\b",
        context,
        re.IGNORECASE,
    ):
        return
    if re.search(r"\bwald\b", context, re.IGNORECASE) and not re.search(
        r"log.rank|one.sided|profile|bootstrap|adjusted p|exact CI|non.wald", context, re.IGNORECASE
    ):
        ci = [
            j
            for j, h in enumerate(headers)
            if re.fullmatch(r"(?:HR|hazard ratio)\s*\(95%\s*(?:Wald )?CI\)", h, re.IGNORECASE)
        ]
        ps = [
            j
            for j, h in enumerate(headers)
            if re.fullmatch(r"(?:two.sided )?Wald p(?:.value)?", h, re.IGNORECASE)
        ]
        if len(ci) == 1:
            for row in rows:
                m = re.fullmatch(rf"({NUM})\s*\(({NUM})\s*(?:-|to|,)\s*({NUM})\)", row[ci[0]])
                if m and re.search(rf"\b{EP}\b", note + " " + row[0], re.IGNORECASE):
                    p = row[ps[0]] if len(ps) == 1 and re.fullmatch(NUM, row[ps[0]]) else None
                    wald(audit, source, *m.groups(), p)
    if not re.search(rf"\b{EP}\b", context + " " + " ".join(r[0] for r in rows), re.IGNORECASE):
        return
    # Orient either arm columns or arm rows. Never combine two columns.
    for labels, series in (
        ([r[0] for r in rows], zip(headers[1:], zip(*(r[1:] for r in rows)))),
        (headers[1:], ((r[0], r[1:]) for r in rows)),
    ):
        for arm, cells in series:
            if not arm or re.search(r"\bp\b|difference|ratio|confidence|95%|\bCI\b", arm, re.IGNORECASE):
                continue
            curves = defaultdict(Curve)
            seen = set()
            for label, cell in zip(labels, cells):
                rate = re.fullmatch(
                    rf"(\d+)[ -]({UNIT}) {EP}(?: rate)?(?:,? ?\(?%\)?)?", label, re.IGNORECASE
                )
                med = re.fullmatch(rf"median ({EP})[, ]+\(?({UNIT})\)?", label, re.IGNORECASE)
                risk = re.fullmatch(rf"({EP}) (?:n|number) at risk at (\d+) ({UNIT})", label, re.IGNORECASE)
                if rate and re.fullmatch(NUM + r"\s*%?", cell) and "%" in label + cell:
                    ep = re.search(EP, label, re.IGNORECASE)[0]
                    key = endpoint(ep), rate[2].lower().rstrip("s")
                    t = int(rate[1])
                    curves[key].rates[t] = cell.rstrip("% ")
                    item = key, "rate", t
                elif med and re.fullmatch(NUM, cell):
                    key = endpoint(med[1]), med[2].lower().rstrip("s")
                    curves[key].median = cell
                    item = key, "median", 0
                elif risk and cell.isdigit() and cell.isascii() and risk_ok(context):
                    key = endpoint(risk[1]), risk[3].lower().rstrip("s")
                    t = int(risk[2])
                    curves[key].risk[t] = int(cell)
                    item = key, "risk", t
                else:
                    continue
                if item in seen:
                    return
                seen.add(item)
            for key, curve in curves.items():
                curve.check(audit, dict(source, arm=arm, endpoint=key))
    # One time column and explicitly named survival columns. RMST is
    # admissible only for the two labeled curves in a signed comparison.
    time = re.fullmatch(rf"Time \(({UNIT})\)", headers[0], re.IGNORECASE)
    if not time or not all(re.fullmatch(r"\d+", r[0]) for r in rows):
        return
    times = [int(r[0]) for r in rows]
    if len(set(times)) != len(times) or len(set(headers)) != len(headers):
        return
    unit = time[1].lower().rstrip("s")
    gain = re.search(
        rf"RMST difference \(treatment - control\) at (\d+) {unit}s? (?:was |[=:] )?(-?{NUM}) {unit}s?\b",
        note,
        re.IGNORECASE,
    )
    areas = {}
    for j, h in enumerate(headers):
        m = re.fullmatch(rf"(?:(.+) )?({EP})(?: rate)?\s*\(?%\)?", h, re.IGNORECASE)
        if not m or not all(re.fullmatch(NUM + r"%?", r[j]) for r in rows):
            continue
        arm = (m[1] or "").lower()
        prefix = arm + " " if arm else ""
        curve = Curve({t: r[j].rstrip("%") for t, r in zip(times, rows)})
        risk = [
            i for i, v in enumerate(headers) if v.lower() in {prefix + "n at risk", prefix + "number at risk"}
        ]
        linked = sum(
            bool(re.fullmatch(rf"{re.escape(prefix)}{EP}(?: rate)?\s*\(?%\)?", column, re.IGNORECASE))
            for column in headers
        )
        if (
            linked == 1
            and risk_ok(note)
            and len(risk) == 1
            and all(re.fullmatch(r"\d+", r[risk[0]]) for r in rows)
        ):
            curve.risk = {t: int(r[risk[0]]) for t, r in zip(times, rows)}
        area = curve.check(audit, dict(source, column=h), int(gain[1]) if gain else None)
        if area:
            areas[arm, endpoint(m[2])] = area
    if (
        gain
        and len(areas) == 2
        and re.search(r"area under (?:these|the same) (?:Kaplan-Meier )?curves", note, re.IGNORECASE)
    ):
        for ep in ("OS", "PFS"):
            a, b = areas.get(("treatment", ep)), areas.get(("control", ep))
            if a and b:
                audit.check(
                    "16.rmst",
                    rounded(gain[2]).outside(a.lo - b.hi, a.hi - b.lo),
                    source,
                    f"Treatment {a}, control {b}, difference {rounded(gain[2])}",
                )


def survival_text(audit, sentence):
    if re.search(
        r"\b(?:versus|vs|adjusted|conditional|subgroup|compared|whereas|modelled|predicted|controls|treated|among|respectively in)\b",
        sentence,
        re.IGNORECASE,
    ):
        return
    if re.search(r"two.sided (?:log.)?Wald", sentence, re.IGNORECASE) and not re.search(
        r"log.rank|profile|bootstrap", sentence, re.IGNORECASE
    ):
        m = re.search(
            rf"\bHR\s*(?:[=:]|of)?\s*({NUM})\s*\(95% (?:Wald )?CI[:,]?\s*({NUM})\s*(?:-|to)\s*({NUM})(?:[,;] (?:Wald )?p\s*=\s*({NUM}))?\)",
            sentence,
            re.IGNORECASE,
        )
        if m:
            wald(audit, sentence, *m.groups())
    if (
        len(
            re.findall(
                r"\b(?:arm|group|cohort|patients receiving|patients with|placebo)\b", sentence, re.IGNORECASE
            )
        )
        > 1
    ):
        return
    curves = defaultdict(Curve)
    for m in re.finditer(
        rf"\bmedian ({EP})(?: \((?:OS|PFS)\))? (?:was|of|=) ({NUM}) ({UNIT})\b", sentence, re.IGNORECASE
    ):
        c = curves[endpoint(m[1]), m[3].lower().rstrip("s")]
        if c.median:
            return
        c.median = m[2]
    pair = re.compile(
        rf"\b(\d+)-? and (\d+)[ -]({UNIT}) ({EP})(?: rates?)? (?:was|were|of) ({NUM})\s*% and ({NUM})\s*%,? respectively",
        re.IGNORECASE,
    )
    for m in pair.finditer(sentence):
        c = curves[endpoint(m[4]), m[3].lower().rstrip("s")]
        if c.rates or m[1] == m[2]:
            return
        c.rates = {int(m[1]): m[5], int(m[2]): m[6]}
    if "respectively" not in sentence.lower():
        if (
            len(curves) == 1
            and re.search(r"median overall survival (?:was|of)", sentence, re.IGNORECASE)
            and not re.search(r"free survival|specific survival|\bPFS\b", sentence, re.IGNORECASE)
        ):
            sentence_rates = re.sub(
                r"(\d+[ -](?:months?|years?) )survival rate",
                r"\1overall survival rate",
                sentence,
                flags=re.IGNORECASE,
            )
        else:
            sentence_rates = sentence
        for m in re.finditer(
            rf"\b(\d+)[ -]({UNIT}) ({EP})(?: rate)? (?:was|of|=) ({NUM})\s*%", sentence_rates, re.IGNORECASE
        ):
            c = curves[endpoint(m[3]), m[2].lower().rstrip("s")]
            if int(m[1]) in c.rates:
                return
            c.rates[int(m[1])] = m[4]
        for m in re.finditer(
            rf"\b({EP}) (?:rate )?at (\d+) ({UNIT}) (?:was|of|=) ({NUM})\s*%", sentence, re.IGNORECASE
        ):
            c = curves[endpoint(m[1]), m[3].lower().rstrip("s")]
            if int(m[2]) in c.rates:
                return
            c.rates[int(m[2])] = m[4]
    for key, c in curves.items():
        c.check(audit, {"sentence": sentence, "endpoint": key})


# Only conventional raw forms. Variant-dependent ranges need a version or
# a printed scale range. A change may span the entire range in either direction.
SCALES = {
    "cdr-sb": (0, 18),
    "mmse": (0, 30),
    "moca": (0, 30),
    "panss": (30, 210),
    "madrs": (0, 60),
    "ham-d-17": (0, 52),
    "adas-cog-11": (0, 70),
    "ham-d": None,
    "adas-cog": None,
}
DOMAINS = {
    "panss": {"positive": (7, 49), "negative": (7, 49), "general psychopathology": (16, 112)},
    "cdr-sb": {
        k: (0, 3)
        for k in (
            "memory",
            "orientation",
            "judgment and problem solving",
            "community affairs",
            "home and hobbies",
            "personal care",
        )
    },
}
SCALE = re.compile(r"\b(?:" + "|".join(SCALES) + r")\b", re.IGNORECASE)
VALUE = re.compile(rf"([+-]?{NUM})(?:\s*(?:±\s*({NUM})|\(({NUM})\)))?")


def score_table(audit, source):
    headers, rows, note = source["headers"], source["rows"], source["note"]
    context = " ".join([note, *headers]).lower()
    if re.search(
        r"\b(?:adjusted|lsm|least.squares|ls.mean|standardized|transformed|modified|short.form|prorat\w*|imput\w*|median|percent change|weighted|truncat\w*)\b",
        context,
    ):
        return
    keys = [re.sub(r",?\s+mean\s*(?:±\s*sd|\(sd\))$", "", r[0].lower()) for r in rows]
    # Row labels sometimes carry the only measurement definition.
    row_means = {label for label, row in zip(keys, rows) if label != row[0].lower()}
    scales = {m.group().lower() for m in SCALE.finditer(context + " " + " ".join(keys))}
    complete = re.search(
        r"complete[ -]cases?|same (?:participants|patients|subjects) (?:for|across) all", context
    )
    has_sd = re.search(r"\bsd\b|standard deviation", context) and not re.search(
        r"\b(?:se|sem|ci|iqr)\b", context
    )
    for scale in scales:
        domains = DOMAINS.get(scale, {})
        weights = dict.fromkeys(domains, F(1))
        # Parse the entire printed equation or abstain. Never infer that a
        # "composite" is the total, e.g. PANSS positive minus negative.
        eq = re.search(rf"\b{scale} total\s*=\s*(.+?)(?:[.;](?:\s|$)|$)", note.lower())
        if eq:
            terms = re.split(r"\s+([+-])\s+", eq[1])
            weights = {}
            for sign, term in zip(["+", *terms[1::2]], terms[::2], strict=True):
                m = re.fullmatch(rf"(?:({NUM})\s*[*×]\s*)?([a-z]+(?: [a-z]+)*)", term)
                if not m or m[2] in weights or m[2] == "total":
                    break
                weights[m[2]] = F(m[1] or 1) * (-1 if sign == "-" else 1)
            if len(weights) < 2 or len(weights) != len(terms[::2]):
                continue
            domains = {name: domains.get(name) for name in weights}
        parts = {}
        for label, row in zip(keys, rows):
            s = label.removeprefix(scale + " ").removesuffix(" subscale")
            total = re.fullmatch(
                rf"(?:total )?{scale}(?: \(total\)| total(?: score)?| score| scale)?(?:(?: \((?:range(?: of instrument)?:? )?|, )(\d+)-(\d+)(?: points)?\)?)?",
                label,
            )
            if total:
                limits = SCALES[scale]
                if total[1]:
                    printed = (int(total[1]), int(total[2]))
                    if limits and printed != limits:
                        continue
                    limits = printed
                key = "total"
            elif s in domains and (len(scales) == 1 or label.startswith(scale + " ")):
                key, limits = s, domains[s]
            elif label == "total" and len(scales) == 1 and SCALE.search(context):
                key, limits = "total", SCALES[scale]
            else:
                continue
            if key in parts:
                break
            parts[key] = (limits, row, label in row_means)
        else:
            for j, h in enumerate(headers[1:], 1):
                if not h or re.search(
                    r"\b(?:p|t|f|z|df|se|sem|ci|difference|effect|ratio|correlation|coefficient|variance|range|or|hr|beta|r|statistic)\b|%|β|ΔΔ|^n$",
                    h,
                    re.IGNORECASE,
                ):
                    continue
                column_mean = re.search(r"\bmean\b|\bsd\b|standard deviation", note + " " + h, re.IGNORECASE)
                if re.fullmatch(r"SD|standard deviation", h, re.IGNORECASE):
                    continue
                change = bool(re.search(r"change|Δ|delta", note + " " + h, re.IGNORECASE))
                evidence = dict(source, column=h, scale=scale)
                means, sds = {}, {}
                for key, (limits, row, row_mean) in parts.items():
                    if not (column_mean or row_mean):
                        continue
                    m = VALUE.fullmatch(row[j])
                    if not m:
                        continue
                    mean = means[key] = rounded(m[1])
                    if (has_sd or row_mean) and (m[2] or m[3]):
                        sds[key] = rounded(m[2] or m[3])
                    if limits:
                        lo, hi = limits
                        if change:
                            lo, hi = lo - hi, hi - lo
                        audit.check(
                            "17.range", mean.outside(lo, hi), evidence, f"{key} {mean} vs [{lo}, {hi}]"
                        )
                        if key in sds and not mean.outside(lo, hi):
                            # Bhatia-Davis with sample correction n/(n-1) <= 2.
                            x = min(mean.hi, max(mean.lo, F(lo + hi, 2)))
                            bound = 2 * (hi - x) * (x - lo)
                            audit.check(
                                "17.variance",
                                sds[key].lo ** 2 > bound and sds[key].lo > 0,
                                evidence,
                                f"{key} SD {sds[key]}, sample variance <= {bound}",
                            )
                if not (
                    domains
                    and complete
                    and "total" in means
                    and domains.keys() <= means.keys()
                    and re.search(r"\bmean\b", context)
                ):
                    continue
                low = sum(w * (means[k].lo if w >= 0 else means[k].hi) for k, w in weights.items())
                high = sum(w * (means[k].hi if w >= 0 else means[k].lo) for k, w in weights.items())
                evidence["weights"] = {k: str(w) for k, w in weights.items()}
                audit.check(
                    "17.sum",
                    means["total"].outside(low, high),
                    evidence,
                    f"sum in [{low}, {high}], total {means['total']}",
                )
                if means.keys() == sds.keys():
                    # All centered vectors including the negative total form
                    # a closed polygon, so no length can exceed all others.
                    sds = {
                        k: Interval(max(0, sd.lo) * abs(weights.get(k, 1)), sd.hi * abs(weights.get(k, 1)))
                        for k, sd in sds.items()
                    }
                    upper = sum(sd.hi for sd in sds.values())
                    bad = any(sd.lo > upper - sd.hi for sd in sds.values())
                    audit.check("17.sd_triangle", bad, evidence, {k: str(v) for k, v in sds.items()})


PRIMARY = r"(?:the )?primary (?:end ?point|outcome)"
SECONDARY = r"(?:the )?(?:key )?secondary (?:end ?point|outcome)"
GATE = (
    r"hierarch\w* (?:testing|procedure|sequence|order|gatekeeping)|gatekeeping|fixed.sequence|serial testing"
)
DISCLOSURE = (
    r"nominal|exploratory|descriptive|hypothesis.generating|unadjusted for|"
    r"not (?:formally|statistically|significant|confirmatory|met|achieved|reach|meet)|"
    r"failed|failure|missed|unsuccessful|no significant|no statistically significant|non.significant|nonsignificant|did not|could not|preclud|"
    r"multiplicity (?:was )?not|gate (?:was )?(?:closed|blocked)|hierarchy (?:was )?(?:stopped|broken)"
)


def sentences(s):
    return re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", s)


def gate(audit, abstract, methods, results, conclusion):
    plan = (methods + " " + abstract).lower()
    claims = (abstract + " " + conclusion).lower()
    if not re.search(GATE, plan) or not re.search(r"randomi[sz]ed", plan):
        return
    if re.search(
        r"recycl|fallback|adaptive design|multiple primary|multiple secondary|parallel gate|bonferroni|holm\b|interim|spending|amend|reorder|co.primary|one.sided|subgroup|graphical|no hierarchical|secondary (?:end ?points|outcomes)|primary (?:end ?points|outcomes)",
        plan + " " + results.lower(),
    ):
        return
    # Only a single, binding primary -> secondary chain, with a stated level.
    clauses = [
        s
        for s in sentences(methods + " " + abstract)
        if re.search(
            rf"{SECONDARY}.{{0,95}}only (?:if|after).{{0,50}}{PRIMARY}.{{0,45}}(?:significant|met|rejected)|"
            rf"only if {PRIMARY}.{{0,40}}(?:significant|met|rejected).{{0,70}}{SECONDARY}",
            s,
            re.IGNORECASE,
        )
        and not re.search(
            r"not (?:statistically )?significant|not met|unless|would not|only if.{0,100}\bor\b",
            s,
            re.IGNORECASE,
        )
    ]
    levels = {
        F(m)
        for m in re.findall(
            rf"(?:\balpha|α|significance (?:threshold|level))\s*(?:=|of|was|:)?\s*({NUM})(?![\d%])", plan
        )
    }
    levels.update(F(m) / 100 for m in re.findall(rf"({NUM})% significance level", plan))
    if not clauses or len(levels) != 1:
        return
    alpha = levels.pop()
    if not 0 < alpha <= F(1, 10):
        return
    values = []
    for s in sentences(results + " " + abstract):
        if not re.search(PRIMARY, s, re.IGNORECASE):
            continue
        m = re.search(
            rf"{PRIMARY}(?:(?!secondary|\bp\s*[=<>]).){{0,140}}?\bp\s*(=|>=|≥|>)\s*({NUM})(?![\deE%])",
            s,
            re.IGNORECASE,
        )
        if (
            m
            and len(re.findall(r"\bp\s*[=<>≥≤]", s, re.IGNORECASE)) == 1
            and not re.search(r"sensitivity|interaction|post.hoc|per.protocol|trend", s, re.IGNORECASE)
        ):
            values.append((s, m[1], m[2]))
    if not values or len({v[1:] for v in values}) != 1:
        return
    sentence, op, p = values[0]
    if not 0 <= F(p) <= 1:
        return
    failed = rounded(p).lo > alpha if op == "=" else F(p) >= alpha
    # Require explicit confirmatory language, not an isolated significant p.
    claim = next(
        (
            s
            for s in sentences(abstract + " " + conclusion)
            if re.search(SECONDARY, s, re.IGNORECASE)
            and re.search(
                r"confirmatory|multiplicity.controlled|family.wise|after (?:multiplicity )?adjustment",
                s,
                re.IGNORECASE,
            )
            and re.search(r"statistically significant", s, re.IGNORECASE)
            and re.search(r"benefit|improv|reduc|superior|increas|favou?r", s, re.IGNORECASE)
            and not re.search(r"\b(?:not|no|without|would|could|if|primary|planned)\b", s, re.IGNORECASE)
        ),
        None,
    )
    if not claim:
        return
    disclosed = (
        re.search(DISCLOSURE, claims)
        or sentence.strip() in abstract
        or re.search(rf"{PRIMARY}[^;]{{0,100}}\bp\s*[=>≥]", claims)
    )
    audit.check(
        "15.gate",
        failed and not disclosed,
        {
            "plan": clauses,
            "primary": sentence,
            "claim": claim,
            "abstract": abstract,
            "conclusion": conclusion,
        },
        f"primary p {op} {p}, local alpha {alpha}, check plan history and analysis linkage",
    )


def sections(raw):
    root = cache.xml_root(raw)
    ns = "{*}"

    def content(node):
        return clean("".join(node.itertext()))

    parts = defaultdict(list)
    for a in root.findall(f"{ns}front/{ns}article-meta/{ns}abstract"):
        paragraphs = a.findall(f".//{ns}p")
        parts["abstract"].append(" ".join(content(p) for p in paragraphs) if paragraphs else content(a))
    section_types = {}
    for sec in root.findall(f"{ns}body//{ns}sec"):
        title = sec.find(f"{ns}title")
        label = (content(title) if title is not None else "") + " " + sec.get("sec-type", "")
        field_name = section_types.get(sec.getparent())
        for key, pattern in (
            ("methods", r"method|statistic|analysis plan|trial design|multiplicity"),
            ("results", r"result|finding|efficacy|outcome|survival"),
            ("conclusion", r"conclu|summary"),
        ):
            if re.search(pattern, label, re.IGNORECASE):
                field_name = key
                break
        if field_name:
            section_types[sec] = field_name
            for p in sec.findall(f"{ns}p"):
                if p.find(f".//{ns}table-wrap") is None:
                    parts[field_name].append(content(p))
    return {key: " ".join(parts[key]) for key in ("abstract", "methods", "results", "conclusion")}


def scan(bundle, raw):
    a = Audit()
    parts = sections(raw)
    gate(a, **parts)
    narrative = parts["abstract"] + " " + parts["results"]
    if re.search(rf"\b{EP}\b", narrative, re.IGNORECASE):
        for s in sentences(narrative):
            if re.search(rf"\b{EP}\b", s, re.IGNORECASE):
                survival_text(a, s)
    for t in bundle["xml_tables"]:
        if not t["rows"] or len(t["headers"]) < 2 or any(len(r) != len(t["headers"]) for r in t["rows"]):
            continue
        labels = " ".join([t["note"], *t["headers"], *(r[0] for r in t["rows"])])
        survival = re.search(rf"\b{EP}\b", labels, re.IGNORECASE)
        scale = SCALE.search(labels)
        if not (survival or scale):
            continue
        source = {
            "key": t["key"],
            "note": clean(t["note"]),
            "headers": list(map(clean, t["headers"])),
            "rows": [list(map(clean, r)) for r in t["rows"]],
        }
        if survival:
            survival_table(a, source)
        if scale:
            # A table may put scores across columns and arms down rows.
            if any(SCALE.match(h) for h in source["headers"][1:]) and not any(
                SCALE.search(r[0]) for r in source["rows"]
            ):
                columns = list(zip(source["headers"], *source["rows"], strict=True))
                source = dict(source, headers=columns[0], rows=columns[1:], transposed=True)
            score_table(a, source)
    return a


def sweep(log=False):
    start = perf_counter()
    counts, eligible = Counter(), Counter(dict.fromkeys(("15", "16", "17"), 0))
    papers = skipped = 0
    hits = []
    failures = {}
    ledger = {}
    for path in sorted((cache.CACHE / "bundles").glob("*.json.gz")):
        try:
            b = json.loads(gzip.decompress(path.read_bytes()))
            if not b.get("xml_path"):
                skipped += 1
                continue
            digest, raw = cache.source_hash(cache.DATA / b["xml_path"])
            if digest != b["xml_sha256"]:
                raise ValueError("XML digest mismatch")
            a = scan(b, raw)
        except (OSError, ValueError, SyntaxError) as exc:
            failures[path.name] = str(exc)
            continue
        papers += 1
        counts.update(a.counts)
        eligible.update({key.split(".")[0] for key in a.counts})
        ledger[b["pmcid"]] = {"sha256": digest, "checks": a.counts, "review": [h["rule"] for h in a.hits]}
        for hit in a.hits:
            hit.update({k: b.get(k) for k in ("xml_sha256", "xml_path", "version", "nct_ids")})
            hits.append(
                {
                    "paper_id": b["pmcid"],
                    "doi": b.get("doi"),
                    "title": b.get("title"),
                    "detector_type": hit["rule"],
                    "evidence": hit,
                }
            )
    elapsed = perf_counter() - start
    metrics = {
        "checks": counts,
        "eligible_by_idea": eligible,
        "non_xml": skipped,
        "failures": failures,
        "eligible_papers": sum(bool(r["checks"]) for r in ledger.values()),
        "scanner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    result = {
        "papers_scanned": papers,
        "items_scanned": sum(counts.values()),
        "raw_hits": len(hits),
        "duration_sec": elapsed,
        "metrics": metrics,
    }
    if log:
        if not papers:
            raise RuntimeError("No XML scanned")
        sid = db.log_sweep_run(
            NAME,
            "All cached XML bundles, SHA-256 checked against original JATS",
            status="partial" if failures else "completed",
            **result,
        )
        # Keep the per-document decisions out of the dashboard payload.
        target = cache.SWEEPS / NAME / f"sweep-{sid}.json.gz"
        target.parent.mkdir(parents=True, exist_ok=True)
        cache.atomic_write(target, gzip.compress(json.dumps(ledger).encode()))
        for h in hits:
            db.add_scanner_hit(
                NAME, sweep_id=sid, summary="Candidate requires source and analysis review", status="new", **h
            )
        bid = db.add_detector_benchmark(
            NAME,
            "xml_smoke",
            papers,
            sum(counts.values()),
            elapsed,
            len(hits),
            aux_dependencies=["xml_tables", "xml_path", "xml_sha256"],
            notes=f"Sweep {sid}. Wall time includes gzip, XML hashing and parsing. Checks are eligible bounds. No automatic verification. Decisions in {target.relative_to(cache.ROOT)}",
        )
        result.update(sweep_id=sid, benchmark_id=bid)
    return result, hits


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--log", action="store_true")
    result, hits = sweep(cli.parse_args().log)
    print(json.dumps(result, indent=2))
    for h in hits:
        print(json.dumps(h))
    if result["metrics"]["failures"]:
        raise SystemExit(1)
