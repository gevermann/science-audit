"""Conservative Source Data screens. Run from the repository root with -m.

All outputs are leads. No inference of independence, provenance or intent.
Use frozen sparse OOXML records by SHA-256 when available. Never evaluate macros.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import time
import warnings
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from itertools import combinations, pairwise
from pathlib import Path

import numpy as np
from scipy import stats

from tools.scanners.ooxml_formula_hidden_forensics_scanner import (
    CACHE,
    extract,
    read_sheets,
    ref,
    xy,
)

OUT = Path("data/sweeps/workbook_recompute_w10")
SUMMARY = {
    "mean": "mean",
    "avg": "mean",
    "average": "mean",
    "sd": "spread",
    "stdev": "spread",
    "stddev": "spread",
    "stdv": "spread",
    "std": "spread",
    "standarddeviation": "spread",
    "sem": "spread",
    "se": "spread",
    "standarderror": "spread",
    "sum": "sum",
    "total": "sum",
}
REP = re.compile(
    r"(?:(.*?)\s+)?((?:biological\s*)?(?:rep(?:licate)?|n|mouse|animal|donor|subject|sample|patient|rat|r))\s*[.#_-]?\s*(\d+)$",
    re.IGNORECASE,
)
PVAL = re.compile(
    r"p[\s_.-]*value\s*[:=]?\s*([<>]?\s*(?:\d*\.)?\d+(?:e[+-]?\d+)?)?$", re.IGNORECASE
)
INVALID_P = re.compile(
    r"adjust|anova|post[ -]?hoc|tukey|dunnett|bonferroni|multiple comparison|fdr|holm|šidák|sidak|kruskal|q[ -]?value|corrected|benjamini|dunn.s",
    re.IGNORECASE,
)
INVALID_MEAN = re.compile(
    r"geomet|geo[ ._-]*mean|median|weighted|trimmed|log[ -]?mean|harmonic",
    re.IGNORECASE,
)
INVALID_REPS = re.compile(
    r"ΔΔ|background|\b(?:lwr|upr)\b|p adj|z.score|eigengene|calibrat|standard (?:curve|series|solution)|wavelength|frequency \(|simulation|theoretic|\bgrid\b|normaliz|normalis|relative to|fold change|baseline|conversion|standard \d|\btime \((?:s|sec|min|ms)\)",
    re.IGNORECASE,
)
BIO = re.compile(
    r"\b(?:group|arm|control|ctrl|vehicle|placebo|treated|treatment|drug|wt|ko|mutant|disease|patient|mouse|mice|donor|sample|subject|replicate|dose|sham|saline|healthy|tumou?r|cohort|serum|experiment)\b",
    re.IGNORECASE,
)
CHANGES = re.compile(
    r"^(?:(.+?)[ _-]+)?(pre|baseline|post|follow[ -]?up|change|delta|m?diff(?:erence)?|Δ)(?:[ _-]+(.+))?$",
    re.IGNORECASE,
)
ID = re.compile(
    r"(?:(?:subject|sample|participant|patient|animal|mouse|donor)[ _-]*)?id$",
    re.IGNORECASE,
)
INTEREST = re.compile(
    r"mean|avg|average|^s[ ._]?([ed]|um|t)|^total|change|delta|diff|Δ|rep|mouse|animal|donor|subject|sample|patient|^rat|^[nr]\W*\d|^p[\s_.-]*value|id$|^group|^arm",
    re.IGNORECASE,
)


def norm(s):
    return re.sub(r"[\s_.:-]", "", s.casefold())


def step(x):
    # Excel General has no fixed last place. Use the coarsest decimal
    # consistent with the stored value, stripping binary serialization noise.
    return (
        10.0 ** Decimal(format(x, ".14g")).normalize().as_tuple().exponent if x else 1.0
    )


def estimates(x):
    mean = math.fsum(x) / len(x)
    ss = math.fsum((v - mean) ** 2 for v in x)
    out = {"mean": mean, "sum": math.fsum(x)}
    for ddof in (0, 1):
        sd = math.sqrt(ss / (len(x) - ddof))
        out[f"sd{ddof}"] = sd
        out[f"sem{ddof}"] = sd / math.sqrt(len(x))
    return out


def contradicts(actual, expected, inputs, kind, display=None):
    precision = display or [step(v) for v in [*inputs, actual]]
    radii = [v / 2 for v in precision[:-1]]
    uncertainty = sum(radii)
    if kind == "mean":
        uncertainty /= len(inputs)
    if kind == "spread":
        uncertainty = math.hypot(*radii) / math.sqrt(len(inputs) - 1)
    return all(
        abs(actual - y)
        > max(0.05 * max(abs(y), abs(actual)), 3 * precision[-1] + uncertainty)
        for y in expected
    )


def tests(a, b):
    """Include both one-sided tails. Matching either direction vetoes low-p leads."""
    if min(len(a), len(b)) < 3 or min(len(set(a)), len(set(b))) < 2:
        return {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        p = {
            "student": stats.ttest_ind(a, b, equal_var=True).pvalue,
            "welch": stats.ttest_ind(a, b, equal_var=False).pvalue,
            "mann_whitney": stats.mannwhitneyu(a, b, alternative="two-sided").pvalue,
        }
        if len(a) == len(b):
            d = np.array(a) - b
            if not d.any():
                return {}
            p.update(
                paired=stats.ttest_rel(a, b).pvalue,
                wilcoxon=stats.wilcoxon(d, alternative="two-sided").pvalue,
            )
    return (
        {k: float(v) for k, v in p.items()}
        if all(map(math.isfinite, p.values()))
        else {}
    )


def p_conflict(raw, a, b):
    s = str(raw).replace(" ", "")
    try:
        p = float(s.lstrip("<>"))
    except ValueError:
        return
    if not 0 <= p <= 1:
        return
    low = not s.startswith(">") and (p < 0.01 or s.startswith("<") and p == 0.01)
    high = not s.startswith("<") and (p > 0.25 or s.startswith(">") and p == 0.25)
    if not (low or high):
        return
    ps = tests(a, b)
    if ps and (
        (low and min(ps.values()) / 2 > 0.10) or (high and max(ps.values()) < 0.005)
    ):
        return {"two_sided": ps, "half_p": {k: v / 2 for k, v in ps.items()}}


@dataclass
class Vector:
    label: str
    cells: list[str]
    x: list[float]

    def evidence(self):
        return {
            "label": self.label,
            "span": self.cells[0] + ":" + self.cells[-1],
            "values": self.x,
        }


def nontrivial(x):
    return (
        len(x) >= 3
        and len(set(x)) >= 3
        and all(
            v not in (0, 1, 100)
            and not v.is_integer()
            and len(Decimal(format(v, ".12g")).normalize().as_tuple().digits) >= 3
            for v in x
        )
    )


def transforms(a, b):
    x, y = np.array(a), np.array(b)
    if np.allclose(x, y, rtol=1e-12, atol=0):
        return
    d = y - x
    with np.errstate(over="ignore"):
        r = y / x
    if np.max(np.abs(r)) > 1e140:
        return
    ratio = float(r.mean())
    if (
        any(math.isclose(abs(ratio), 10.0**i, rel_tol=1e-6) for i in range(-12, 13))
        and r.std() < 1e-6
    ):
        return
    if d.std() < 1e-6 * abs(d.mean()):
        return {"kind": "offset", "value": float(d.mean()), "sd": float(d.std())}
    if r.std() < min(1e-6, 1e-6 * abs(ratio)) and abs(ratio - 1) > 1e-6:
        return {"kind": "ratio", "value": ratio, "sd": float(r.std())}


def candidate_pairs(block):
    # A small bound on the residual SD also bounds the difference of
    # the first two residuals (Cauchy-Schwarz). Index both affine invariants.
    if len(block) < 32:
        yield from combinations(block, 2)
        return
    n = len(block[0].x)
    bound = math.sqrt(2 * n) * 1e-6
    max_abs = max(abs(v) for g in block for v in g.x)
    diffs = [g.x[1] - g.x[0] for g in block]
    logs = [math.log(abs(g.x[1])) - math.log(abs(g.x[0])) for g in block]
    for keys, tol in ((diffs, 2 * max_abs * bound), (logs, 2 * bound)):
        order = sorted(range(len(block)), key=keys.__getitem__)
        for pos, i in enumerate(order):
            for k in range(pos + 1, len(order)):
                j = order[k]
                if keys[j] - keys[i] > tol:
                    break
                if keys is logs and abs(diffs[i] - diffs[j]) <= 2 * max_abs * bound:
                    continue
                yield block[min(i, j)], block[max(i, j)]


def spacing(groups):
    valid = []
    seen = set()
    labels = set()
    for g in groups:
        if (
            not nontrivial(g.x)
            or tuple(sorted(g.x)) in seen
            or g.label.casefold() in labels
            or (
                len(g.x) >= 5
                and (
                    all(a < b for a, b in pairwise(g.x))
                    or all(a > b for a, b in pairwise(g.x))
                )
            )
        ):
            continue
        seen.add(tuple(sorted(g.x)))
        labels.add(g.label.casefold())
        valid.append(g)
    symmetric = []
    sds = []
    for i, g in enumerate(valid):
        if len(g.x) == 3:
            a, b, c = sorted(g.x)
            if abs((c - b) - (b - a)) < 1e-5 * max(c - b, b - a):
                symmetric.append(g.evidence())
        moments = estimates(g.x)
        if (
            not math.isclose(moments["sd1"], 1, abs_tol=1e-6)
            or abs(moments["mean"]) > 1e-6
        ):
            sds.append((moments["sd1"], i))
    if len(symmetric) >= 4:
        yield {"kind": "symmetric", "groups": symmetric}
    sds.sort()
    i = 0
    while i + 3 < len(sds):
        sd = sds[i][0]
        j = i + 1
        while j < len(sds) and sds[j][0] - sd < 1e-5 * sd:
            j += 1
        if j - i >= 4:
            yield {
                "kind": "identical_sd",
                "groups": [dict(**valid[k].evidence(), sd1=v) for v, k in sds[i:j]],
            }
            i = j
        else:
            i += 1
    by_size = defaultdict(list)
    for g in valid:
        if len(g.x) >= 5:
            by_size[len(g.x)].append(g)
    for block in by_size.values():
        for a, b in candidate_pairs(block):
            # Same analyte restated with a different parenthesized unit.
            if a.label.split("(")[0].strip() == b.label.split("(")[0].strip():
                continue
            if relation := transforms(a.x, b.x):
                yield dict(**relation, groups=[a.evidence(), b.evidence()])


def seeded(a, b):
    """Idea 3 subset: linked, ID-aligned additive N(0,1) streams, offset zero.
    Fit location and positive scale on first half, validate every held-out cell.
    """
    if len(a) < 64 or len(set(a)) < 32:
        return
    d = np.subtract(b, a)
    n = len(d) // 2
    if np.ptp(d[n:]) == 0:
        return
    for engine in (np.random.Philox, np.random.PCG64, np.random.SFC64):
        for seed in (7, 42, 2025, 20251021):
            z = np.random.Generator(engine(seed)).standard_normal(len(a))
            scale, shift = np.polyfit(z[:n], d[:n], 1)
            if scale <= 0:
                continue
            # Freeze six-decimal parameters on training rows before validation.
            scale, shift = round(float(scale), 6), round(float(shift), 6)
            if not scale:
                continue
            fitted = np.round(np.array(a) + scale * z + shift, 6)
            if not np.allclose(fitted[:n], b[:n], atol=1e-12, rtol=0):
                continue
            if np.ptp(d[n:]) >= 1e-4 and np.allclose(fitted, b, atol=1e-12, rtol=0):
                return {
                    "kind": "seed_replay",
                    "engine": engine.__name__,
                    "seed": seed,
                    "scale": float(scale),
                    "shift": float(shift),
                    "split": n,
                    "predicted": fitted.tolist(),
                    "numpy": np.__version__,
                }


def blocks(header):
    """Only consecutive series beginning at one. A missing member ends eligibility."""
    run = []
    key = None
    for c, s in sorted(header.items()):
        m = REP.fullmatch(s)
        if not m:
            continue
        k = (m[1] or "", m[2].casefold())
        if not run or k != key or c != run[-1] + 1 or int(m[3]) != len(run) + 1:
            if len(run) >= 3:
                yield run, key[0]
            run = []
        if int(m[3]) == len(run) + 1:
            run.append(c)
        key = k
    if len(run) >= 3:
        yield run, key[0]


def endpoints(h):
    labels = defaultdict(lambda: defaultdict(list))
    for c, s in h.items():
        if re.search(r"(?:^|[_ ])vs(?:[_ ]|$)|%|percent|relative", s, re.IGNORECASE):
            continue
        if m := CHANGES.fullmatch(s):
            name = norm((m[1] or "") + (m[3] or ""))
            role = norm(m[2])
            labels[name][
                0
                if role in ("pre", "baseline")
                else 1
                if role in ("post", "followup")
                else 2
            ].append(c)
    for name, cols in labels.items():
        if len(cols) == 3 and all(len(x) == 1 for x in cols.values()):
            yield [cols[i][0] for i in range(3)]


class Table:
    """Rows after a header, transposed for vertical replicate labels."""

    def __init__(self, s, vertical, row, h, count):
        self.s, self.vertical, self.row, self.h, self.count = s, vertical, row, h, count
        self.blocks = list(blocks(h))

    def addr(self, r, c):
        return ref(r, c) if self.vertical else ref(c, r)

    def value(self, r, c):
        v = self.s.values.get(self.addr(r, c))
        if v is not None:
            try:
                x = float(v)
            except ValueError:
                return
            if math.isfinite(x) and abs(x) < 1e100:
                return x

    def row_vector(self, r, cols):
        x = [self.value(r, c) for c in cols]
        if None in x:
            return
        left = self.addr(r, cols[0] - 1) if cols[0] > 1 else ""
        label = self.s.labels.get(left) or self.s.values.get(left) or ""
        return Vector(label, [self.addr(r, c) for c in cols], x)

    def column(self, c, end=None):
        cells = []
        x = []
        r = self.row + 1
        while (end is None or r < end) and (v := self.value(r, c)) is not None:
            cells.append(self.addr(r, c))
            x.append(v)
            r += 1
        return Vector(self.h[c], cells, x)

    def changes(self):
        for cols in endpoints(self.h):
            bad = []
            r = self.row + 1
            while g := self.row_vector(r, cols):
                a, b, z = g.x
                self.count["change_rows"] += 1
                if contradicts(z, [a - b, b - a], [a, b], "change"):
                    bad.append(
                        {
                            "cells": g.cells,
                            "values": g.x,
                            "post_pre": b - a,
                            "pre_post": a - b,
                        }
                    )
                r += 1
            if len(bad) >= 2:
                yield {
                    "kind": "change",
                    "headers": [self.h[c] for c in cols],
                    "rows": bad,
                }

    def summaries(self):
        summary = {c: SUMMARY[norm(s)] for c, s in self.h.items() if norm(s) in SUMMARY}
        for c, kind in summary.items():
            start = c
            while start - 1 in summary:
                start -= 1
            cols = next((cs for cs, _ in self.blocks if cs[-1] == start - 1), None)
            implicit = not cols
            if implicit:
                # A contiguous blank header band ending at an explicit statistic.
                # Require an independent confirming summary before trusting the join.
                j = start - 1
                while (
                    j > 0
                    and j not in self.h
                    and self.value(self.row, j) is None
                    and self.value(self.row + 1, j) is not None
                ):
                    j -= 1
                # A group label over the first observation often spans the band.
                # Never silently drop the first numeric observation under it.
                if (
                    j in self.h
                    and j not in summary
                    and self.value(self.row + 1, j) is not None
                ):
                    if re.search(
                        "time|day|week|dose|conc|index|^id$|^x$",
                        self.h[j],
                        re.IGNORECASE,
                    ):
                        continue
                    j -= 1
                cols = list(range(j + 1, start))
                if summary.get(c - 1) == kind or summary.get(c + 1) == kind:
                    continue
                if len(cols) < 3:
                    continue
            r = self.row + 1
            bad = []
            matched = 0
            variable_match = False
            while (v := self.value(r, c)) is not None and (
                g := self.row_vector(r, cols)
            ):
                if g.label and norm(g.label) in SUMMARY:
                    break
                self.count["summary_cells"] += 1
                est = estimates(g.x)
                expected = (
                    [est[k] for k in est if k.startswith(("sd", "sem"))]
                    if kind == "spread"
                    else [est[kind]]
                )
                if contradicts(v, expected, g.x, kind):
                    bad.append(
                        {
                            "group": g.evidence(),
                            "cell": self.addr(r, c),
                            "reported": v,
                            "estimates": est,
                        }
                    )
                elif any(abs(v - y) <= max(1e-10, 0.51 * step(v)) for y in expected):
                    matched += 1
                    variable_match |= len(set(g.x)) > 1
                r += 1
            if bad and (not implicit or (matched >= 2 and variable_match)):
                yield {
                    "kind": "summary",
                    "header": self.h[c],
                    "header_cell": self.addr(self.row, c),
                    "implicit": implicit,
                    "rows": bad,
                }

    def comparisons(self):
        for c, s in self.h.items():
            m = PVAL.fullmatch(s)
            if not m:
                continue

            def compare(raw, addr, a, b):
                if min(len(a.x), len(b.x)) < 3:
                    return
                self.count["p_pairs"] += 1
                if res := p_conflict(raw, a.x, b.x):
                    yield dict(
                        kind="p_flip",
                        cell=addr,
                        reported=raw,
                        groups=[a.evidence(), b.evidence()],
                        **res,
                    )

            pair = [(cs, label) for cs, label in self.blocks if cs[-1] < c]
            if (
                len(pair) == 2
                and pair[0][0][-1] + 1 == pair[1][0][0]
                and pair[1][0][-1] == c - 1
            ):
                r = self.row + 1
                while (raw := self.value(r, c)) is not None:
                    groups = [self.row_vector(r, cs) for cs, _ in pair]
                    if all(groups):
                        for g, (cs, label) in zip(groups, pair):
                            g.label = (
                                label
                                or self.s.labels.get(self.addr(self.row - 1, cs[0]), "")
                                if self.row > 1
                                else label
                            )
                        if (
                            all(g.label for g in groups)
                            and groups[0].label != groups[1].label
                        ):
                            yield from compare(raw, self.addr(r, c), *groups)
                    r += 1
            elif c - 2 in self.h and c - 1 in self.h and self.h[c - 2] != self.h[c - 1]:
                if any(
                    norm(self.h[j]) in SUMMARY or REP.fullmatch(self.h[j])
                    for j in (c - 2, c - 1)
                ):
                    continue
                if any(
                    j in self.h and self.value(self.row + 1, j) is not None
                    for j in (c - 3, c + 1)
                    if j > 0
                ):
                    continue
                a, b = self.column(c - 2), self.column(c - 1)
                rows = [
                    r
                    for r in range(self.row + 1, self.row + 1 + max(len(a.x), len(b.x)))
                    if self.value(r, c) is not None or self.addr(r, c) in self.s.labels
                ]
                if m[1] and not rows:
                    yield from compare(m[1], self.addr(self.row, c), a, b)
                if not m[1] and len(rows) == 1:
                    addr = self.addr(rows[0], c)
                    yield from compare(
                        self.s.values.get(addr, self.s.labels.get(addr)), addr, a, b
                    )

    def footer(self):
        # An isolated two-column table with a p-value immediately below.
        if len(self.h) != 2:
            return
        i, j = sorted(self.h)
        if (
            j != i + 1
            or self.h[i] == self.h[j]
            or any(
                norm(s) in SUMMARY or REP.fullmatch(s) or PVAL.fullmatch(s)
                for s in self.h.values()
            )
        ):
            return
        a = self.column(i)
        r = self.row + 1 + len(a.x)
        m = PVAL.fullmatch(self.s.labels.get(self.addr(r, i), ""))
        if not m:
            return
        b = self.column(j, end=r)
        if min(len(a.x), len(b.x)) < 3:
            return
        addr = self.addr(r, i if m[1] else j)
        raw = m[1] or self.s.values.get(addr, self.s.labels.get(addr))
        if raw is not None:
            self.count["p_pairs"] += 1
            if res := p_conflict(raw, a.x, b.x):
                yield dict(
                    kind="p_flip",
                    cell=addr,
                    reported=raw,
                    groups=[a.evidence(), b.evidence()],
                    **res,
                )

    def vectors(self):
        for cols, _ in self.blocks:
            r = self.row + 1
            while g := self.row_vector(r, cols):
                if (
                    g.label
                    and norm(g.label) not in SUMMARY
                    and not any(k in self.s.formulas for k in g.cells)
                ):
                    self.count["rep_vectors"] += 1
                    yield g
                r += 1
        if self.blocks:
            return
        for c, s in self.h.items():
            if (
                norm(s) in SUMMARY
                or re.search(
                    r"\b(?:sd|sem|percentage|counts?|lwr|upr|diff)\b|[ACTG]{10,}|^ME[0-9]+$",
                    s,
                    re.IGNORECASE,
                )
                or ID.fullmatch(s)
                or PVAL.fullmatch(s)
                or re.search(
                    "time|date|day|week|dose|index|conc|hours|^x$|^y$", s, re.IGNORECASE
                )
            ):
                continue
            if len(self.h) > 32 and not BIO.search(s):
                continue
            if self.value(self.row + 3, c) is None:
                continue
            g = self.column(c)
            if 3 <= len(g.x) and not any(k in self.s.formulas for k in g.cells):
                self.count["group_vectors"] += 1
                yield g

    def replays(self):
        for c, s in self.h.items():
            if not ID.fullmatch(s) or self.value(self.row + 64, c + 1) is None:
                continue
            cols = []
            for j in range(c + 1, c + 6):
                if j not in self.h:
                    break
                if norm(self.h[j]) not in SUMMARY:
                    cols.append(j)
            for i, j in list(combinations(cols, 2))[:4]:
                a, b = self.column(i), self.column(j)
                if len(a.x) != len(b.x) or len(a.x) < 64:
                    continue
                keys = [
                    self.addr(r, c)
                    for r in range(self.row + 1, self.row + 1 + len(a.x))
                ]
                ids = [self.s.values.get(k) or self.s.labels.get(k) for k in keys]
                if not all(ids) or len(set(ids)) != len(ids):
                    continue
                self.count["seed_pairs"] += 1
                if hit := seeded(a.x, b.x):
                    yield dict(**hit, ids=ids, groups=[a.evidence(), b.evidence()])


def analyze(s, count):
    count.update(sheets=1, numeric=len(s.values))
    if len(s.values) < 3 or not s.labels:
        return
    context = s.meta["name"] + "\n" + "\n".join(set(s.labels.values()))
    do_p = not INVALID_P.search(context) and re.search(
        r"p[\s_.-]*value", context, re.IGNORECASE
    )
    do_summary = not INVALID_MEAN.search(context)
    do_rep = not INVALID_REPS.search(context)
    lines = set()
    for addr, label in s.labels.items():
        if len(label) > 100:
            continue
        if INTEREST.search(label) or ((do_p or do_rep) and BIO.search(label)):
            c, r = xy(addr)
            lines.update(((False, r), (True, c)))
    if do_p:
        for addr, label in s.labels.items():
            if PVAL.fullmatch(label):
                c, r = xy(addr)
                for vertical, row, col in ((False, r, c), (True, c, r)):
                    while (
                        row > 1
                        and (ref(row - 1, col) if vertical else ref(col, row - 1))
                        in s.values
                    ):
                        row -= 1
                    if row > 1:
                        lines.add((vertical, row - 1))
    if not lines:
        return
    headers = defaultdict(dict)
    for addr, label in s.labels.items():
        if not label:
            continue
        c, r = xy(addr)
        if (False, r) in lines:
            headers[False, r][c] = label
        if (True, c) in lines:
            headers[True, c][r] = label
    found = set()
    for (vertical, row), h in headers.items():
        if len(h) == 1 and norm(next(iter(h.values()))) not in SUMMARY:
            continue
        table = Table(s, vertical, row, h, count)
        if len(h) >= 3:
            yield from table.changes()
        if do_summary:
            yield from table.summaries()
        if do_p:
            yield from table.comparisons()
            yield from table.footer()
        if len(h) >= 3:
            yield from table.replays()
        if do_rep and (
            table.blocks
            or (
                len(h) >= 2
                and any(BIO.search(t) and not ID.fullmatch(t) for t in h.values())
            )
        ):
            for result in spacing(table.vectors()):
                key = result["kind"], tuple(sorted(g["span"] for g in result["groups"]))
                if key not in found:
                    found.add(key)
                    yield result


def display_step(cell):
    # General has no display precision. Explicit decimal places and percentages
    # supply a lower bound on the step. Abstain on complex display formats.
    value = float(cell.value)
    # Excel's underscore and asterisk consume the following character as
    # padding or fill, including in the built-in red-negative styles.
    fmt = re.sub(r"[_*].", "", cell.number_format.split(";")[0]).strip()
    if fmt in ("General", "@"):
        return step(value)
    if not re.fullmatch(r"[#,0]+(?:\.[0#]+)?%?", fmt):
        return math.inf
    places = len(fmt.rstrip("%").partition(".")[2]) + 2 * fmt.endswith("%")
    return max(step(value), 10.0**-places)


def display_review(path, hits):
    """Inspect formatted cells only for preliminary contradictions."""
    from openpyxl import load_workbook
    from openpyxl.utils import range_boundaries

    sheets = defaultdict(list)
    for h in hits:
        if "rows" in h:
            sheets[h["sheet"]].append(h)
    if not sheets:
        return hits
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        for name, leads in sheets.items():
            need = set()
            for h in leads:
                for row in h["rows"]:
                    if h["kind"] == "summary":
                        c, r, x, y = range_boundaries(row["group"]["span"])
                        row["cells"] = [
                            ref(j, i) for i in range(r, y + 1) for j in range(c, x + 1)
                        ] + [row["cell"]]
                    need.update(row["cells"])
            sizes = {}
            sheet = book[name]
            for cells in sheet.iter_rows(
                max_row=max(xy(a)[1] for a in need), max_col=max(xy(a)[0] for a in need)
            ):
                for cell in cells:
                    if getattr(cell, "coordinate", None) in need and isinstance(
                        cell.value, (int, float)
                    ):
                        sizes[cell.coordinate] = display_step(cell)
            for h in leads:
                keep = []
                for row in h["rows"]:
                    steps = [sizes.get(k, math.inf) for k in row["cells"]]
                    if h["kind"] == "change":
                        x = row["values"][:2]
                        v = row["values"][-1]
                        kind = "change"
                        expected = [row["pre_post"], row["post_pre"]]
                    else:
                        x, v = row["group"]["values"], row["reported"]
                        kind = SUMMARY[norm(h["header"])]
                        est = row["estimates"]
                        expected = (
                            [est[k] for k in est if k.startswith(("sd", "sem"))]
                            if kind == "spread"
                            else [est[kind]]
                        )
                    if contradicts(v, expected, x, kind, steps):
                        row["display_steps"] = steps
                        keep.append(row)
                h["rows"] = keep
    finally:
        book.close()
    return [
        h
        for h in hits
        if "rows" not in h or len(h["rows"]) >= (2 if h["kind"] == "change" else 1)
    ]


def scan(records, path):
    count = Counter()
    hits = []
    for s in read_sheets(records):
        hits.extend(dict(sheet=s.meta["name"], **h) for h in analyze(s, count))
    return {"counts": count, "hits": display_review(path, hits)}


def scan_book(path):
    return scan(extract(path), path)["hits"]


def worker(item):
    sha, paths = item
    try:
        cache = CACHE / (sha + ".gz")
        if cache.exists():
            with gzip.open(cache, "rt") as f:
                return scan(map(json.loads, f), paths[0])
        return scan(extract(paths[0]), paths[0])
    except Exception:  # noqa: BLE001 - retain traceback for each unreadable file
        import traceback

        return {"error": traceback.format_exc()}


def inventory():
    result = defaultdict(list)
    for p in sorted(Path(".").rglob("*.[xX][lL][sS][xX]")):
        if p.is_file():
            with p.open("rb") as f:
                result[hashlib.file_digest(f, "sha256").hexdigest()].append(str(p))
    return result


def sweep():
    OUT.mkdir(parents=True, exist_ok=True)
    start = datetime.now(UTC).isoformat()
    tic = time.perf_counter()
    books = inventory()
    (OUT / "books.json").write_text(json.dumps(books, indent=1))
    counts = Counter()
    hits = {}
    errors = {}
    with ProcessPoolExecutor(6) as pool, (OUT / "progress.jsonl").open("w") as log:
        jobs = {
            pool.submit(worker, item): item[0]
            for item in sorted(
                books.items(), key=lambda i: -Path(i[1][0]).stat().st_size
            )
        }
        for job in as_completed(jobs):
            sha = jobs[job]
            res = job.result()
            print(json.dumps([sha, res], allow_nan=False), file=log, flush=True)
            if "error" in res:
                errors[sha] = res["error"]
            else:
                counts.update(res["counts"])
                if res["hits"]:
                    hits[sha] = res["hits"]
    summary = {
        "start": start,
        "seconds": time.perf_counter() - tic,
        "books": len(books),
        "counts": counts,
        "errors": errors,
        "hits": Counter(h["kind"] for hh in hits.values() for h in hh),
    }
    for file, data in [("metrics", summary), ("hits", hits)]:
        (OUT / (file + ".json")).write_text(json.dumps(data, indent=1, allow_nan=False))
    print(summary)


if __name__ == "__main__":
    sweep()
