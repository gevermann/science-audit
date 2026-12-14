"""K1–K3 conservative arithmetic screens. No automated publication or database writes.

Replay from repository root with .venv/bin/python -m tools.scanners.pk_blot_deg_closure_scanner.
See data/sweeps/pk_blot_deg_w6/README.md for inventory and review protocol.
"""

from __future__ import annotations

import gzip
import json
import math
import re
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parents[2] / "data/sweeps/pk_blot_deg_w6"


@dataclass(frozen=True)
class Interval:
    lo: float
    hi: float

    def scale(self, k):
        assert k >= 0
        return Interval(self.lo * k, self.hi * k)

    def __add__(self, b):
        return Interval(self.lo + b.lo, self.hi + b.hi)

    def __truediv__(self, b):
        assert b.lo > 0 and self.lo >= 0
        return Interval(self.lo / b.hi, self.hi / b.lo)

    def below(self, b):
        return self.hi < b.lo and not math.isclose(
            self.hi, b.lo, rel_tol=1e-10, abs_tol=1e-300
        )

    def outside(self, b):
        return self.below(b) or b.below(self)

    def bounds(self):
        return [self.lo, self.hi]


def exact(x):
    return Interval(x, x)


def number(v):
    """Use workbook stored numbers, or a half-unit at the last printed decimal for text."""
    if isinstance(v, (int, float, np.number)):
        return exact(float(v)) if math.isfinite(v) else None
    s = (
        str(v)
        .strip()
        .replace("−", "-")
        .replace("–", "-")
        .replace("‐", "-")
        .replace("→", "-")
    )
    s = re.sub(r"\s*[×x]\s*10\s*\^?\s*([+-]?\d+)$", r"e\1", s)
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d{1,3})?", s):
        return None
    d = Decimal(s)
    x = float(d)
    if not math.isfinite(x):
        return None
    step = float(Decimal("0.5").scaleb(d.as_tuple().exponent))
    return Interval(x - step, x + step)


def positive(v):
    if (x := number(v)) and x.hi >= 0:
        return Interval(max(0, x.lo), x.hi)


def mean(xs):
    return sum(xs, exact(0)).scale(1 / len(xs))


def issue(law, row, obs, expected):
    return {
        "law": law,
        "row": row,
        "observed": obs.bounds(),
        "expected": expected.bounds(),
        "gap": max(expected.lo - obs.hi, obs.lo - expected.hi),
    }


def profile(times, concentrations, reported):
    """One complete individual profile, exact scheduled hours or actual time intervals.
    Concentrations in mg/L, AUC in mg h/L. No interpolation of a missing observation.
    """
    if len(times) != len(concentrations) or len(times) < 2 or times[0] != exact(0):
        return []
    if any(c is None or c.lo < 0 for c in concentrations):
        return []

    def logdown(a, b):
        if b <= 0 or a <= b:
            return (a + b) / 2
        return (a - b) / math.log1p((a - b) / b)

    low = high = 0
    for (s, a), (t, b) in pairwise(zip(times, concentrations)):
        if s.hi >= t.lo:
            return []
        # When the lower endpoint is zero, an arbitrarily small positive value
        # can make the log mean approach zero. Exact zero uses linear integration.
        lower = 0 if b.lo == 0 < b.hi else logdown(a.lo, b.lo)
        low += (t.lo - s.hi) * lower
        high += (t.hi - s.lo) * (a.hi + b.hi) / 2
    peak = Interval(
        max(c.lo for c in concentrations), max(c.hi for c in concentrations)
    )
    possible = [t for t, c in zip(times, concentrations) if not c.below(peak)]
    hits = []
    for key, expected in [
        ("last", Interval(low, high)),
        ("cmax", peak),
        ("tmax", Interval(possible[0].lo, possible[-1].hi)),
    ]:
        if key in reported and reported[key].outside(expected):
            hits.append(issue("K1.profile." + key, 0, reported[key], expected))
    return hits


def pk(v, *, iv=False, apparent=False, individual=False):
    """Canonical inputs mg, L, h. Caller must match dose and clearance weight basis."""
    hits = []
    if "inf" in v and "last" in v and v["inf"].below(v["last"]):
        hits.append(issue("K1.AUC", 0, v["inf"], Interval(v["last"].lo, math.inf)))
        hits[-1]["expected"][1] = None
    if not individual:
        return hits
    if (iv or apparent) and {"cl", "dose", "inf"} <= v.keys() and v["inf"].lo > 0:
        expected = v["dose"] / v["inf"]
        if v["cl"].scale(3).below(expected) or expected.scale(3).below(v["cl"]):
            hits.append(issue("K1.clearance", 0, v["cl"], expected))
    if "ke" in v and v["ke"].lo > 0:
        if "half" in v:
            expected = exact(math.log(2)) / v["ke"]
            if v["half"].outside(expected):
                hits.append(issue("K1.half", 0, v["half"], expected))
        if {"inf", "last", "clast"} <= v.keys():
            expected = v["last"] + v["clast"] / v["ke"]
            if v["inf"].outside(expected):
                hits.append(issue("K1.tail", 0, v["inf"], expected))
    return hits


def norm(s):
    return (
        unicodedata.normalize("NFKC", str(s))
        .lower()
        .replace("μ", "u")
        .replace("−", "-")
        .replace("–", "-")
        .replace("‐", "-")
        .replace("→", "-")
        .strip()
    )


MASS = {"pg": 1e-9, "ng": 1e-6, "ug": 0.001, "mg": 1, "g": 1000}
HOUR = {"h": 1, "min": 1 / 60, "d": 24, "s": 1 / 3600}


def unit(key, label):
    """Return scale to mg, L, h and /kg basis, or abstain on an unknown unit."""
    u = (
        norm(label)
        .replace("hours", "h")
        .replace("hour", "h")
        .replace("hrs", "h")
        .replace("hr", "h")
        .replace("minutes", "min")
        .replace("days", "d")
        .replace("day", "d")
    )
    u = re.sub(r"[ .×●∙·⋅*^()]", "", u).replace("kg-1", "/kg")
    kg = u.endswith("/kg")
    if kg:
        u = u[:-3]
    if key == "dose" and u in MASS:
        return MASS[u], kg
    if (
        key == "cl"
        and (m := re.fullmatch(r"(ml|l)/?(h|min|d|s)(-1)?", u))
        and ("/" in u or m[3])
    ):
        return (0.001 if m[1] == "ml" else 1) / HOUR[m[2]], kg
    if kg:
        return None
    if key in ("time", "tmax", "half") and u in HOUR:
        return HOUR[u], False
    if (
        key == "ke"
        and (m := re.fullmatch(r"(?:1/|/)?(h|min|d|s)(?:-1)?", u))
        and ("/" in u or "-1" in u)
    ):
        return 1 / HOUR[m[1]], False
    if key in ("inf", "last", "cmax", "clast", "conc"):
        for mass, f in MASS.items():
            for vol, g in [("ml", 1000), ("l", 1)]:
                for conc in (mass + "/" + vol, mass + vol + "-1"):
                    if key in ("inf", "last"):
                        for h, k in HOUR.items():
                            if u in (
                                h + conc,
                                conc + h,
                                conc.replace(mass, mass + h, 1),
                            ):
                                return f * g * k, False
                    elif u == conc:
                        return f * g, False
    return None


PK_LABELS = {
    "inf": r"auc(?:0[-,]?)?(?:∞|inf(?:inity)?)",
    "last": r"auc(?:0[-,]?)?(?:last|tn(?!g)|t)",
    "clast": "clast",
    "cmax": "cmax",
    "tmax": "tmax",
    "half": r"t1/2|half-?life",
    "ke": r"kel?|λz|lambdaz|eliminationrate",
    "dose": "dose",
    "cl": r"cl/f|cl|clearance",
    "time": "time",
    "conc": r"(?:plasma)?concentration|conc",
}


def pk_label(s):
    s = re.sub(r"[\s_\[\]()]", "", norm(s))
    for key, pattern in PK_LABELS.items():
        if m := re.match(pattern, s):
            rest = s[m.end() :].lstrip(",:")
            if not rest:
                return key, None
            if factor := unit(key, rest):
                return key, factor
    return None


def pk_table(headers, rows, context, stats):
    if re.search(
        r"\bgmrs?\b|geometric mean ratios?|bioequivalence ratios?",
        context,
        re.IGNORECASE,
    ):
        return []
    tags = {}
    for c, s in headers.items():
        if parsed := pk_label(s):
            k, u = parsed
            tags.setdefault(k, []).append((c, u))
    fields = {k: v[0] for k, v in tags.items() if len(v) == 1}
    if len(fields) < 2:
        return []
    individual = bool(
        re.search(
            r"\b(subject|patient|animal|participant|individual|rat|mouse|dog|volunteer)(?:\s*(?:id|no|#|\d+))?\b",
            context,
            re.IGNORECASE,
        )
    ) and not re.search(
        r"\b(mean|median|pooled|model|steady.state|summary|geometric|average|multiple.dose)\b",
        context,
        re.IGNORECASE,
    )
    iv = bool(
        re.search(r"\b(?:i\.?v\b|intravenous)", context, re.IGNORECASE)
    ) and not re.search(r"oral|subcutaneous|extravascular", context, re.IGNORECASE)
    apparent = "cl" in fields and "cl/f" in norm(headers[fields["cl"][0]]).replace(
        " ", ""
    )
    hits = []
    curve = []
    summary = defaultdict(list)
    comparable = True
    for i, row in rows:
        if "inf" in fields and "last" in fields:
            pair = [str(row.get(fields[k][0], "")) for k in ("inf", "last")]
            if any(
                re.fullmatch(r"n|count|number of subjects", norm(x))
                for x in row.values()
            ):
                comparable = pair[0] == pair[1]
                continue
            if not comparable or any(
                re.fullmatch(r"sd|se|sem|cv%?|%cv|p.value|ratio", norm(x))
                for x in row.values()
            ):
                continue
            counts = [re.findall(r"n\s*=\s*(\d+)", x, re.IGNORECASE) for x in pair]
            if counts[0] != counts[1]:
                continue
        values = {}
        aggregate = False
        for key, (col, u) in fields.items():
            x = row.get(col)
            if isinstance(x, str) and ("±" in x or "(" in x):
                x = re.split("[±(]", x)[0]
                aggregate = True
            if isinstance(x, str) and re.fullmatch(r"\s*\d{1,3}(?:,\d{3})+\.\d+\s*", x):
                x = x.replace(",", "")
            if (a := positive(x)) is None:
                continue
            if u:
                values[key] = (
                    exact(0)
                    if key == "time"
                    and a.lo == 0
                    and re.fullmatch(r"0+(?:\.0+)?", str(x).strip())
                    else a.scale(u[0])
                )
                if key in ("last", "cmax", "tmax"):
                    summary[key].append((i, values[key]))
            elif key in ("inf", "last") and all(
                fields.get(k, (0, 1))[1] is None for k in ("inf", "last")
            ):
                values[key] = a
        if (
            "cl" in values
            and "dose" in values
            and fields["cl"][1][1] != fields["dose"][1][1]
        ):
            del values["cl"]
        if {"inf", "last"} <= values.keys():
            stats["K1.AUC pairs"] += 1
        person = individual and not aggregate
        if person and (iv or apparent) and {"dose", "cl", "inf"} <= values.keys():
            stats["K1.clearance rows"] += 1
        if person and {"half", "ke"} <= values.keys():
            stats["K1.half rows"] += 1
        if person and {"clast", "last", "inf", "ke"} <= values.keys():
            stats["K1.tail rows"] += 1
        for hit in pk(values, iv=iv, apparent=apparent, individual=person):
            hits.append(dict(hit, row=i))
        if {"time", "conc"} <= fields.keys():
            curve.append((values.get("time"), values.get("conc")))
    if (
        individual
        and all(j == i + 1 for (i, _), (j, _) in pairwise(rows))
        and curve
        and summary
        and all(t and c for t, c in curve)
        and not re.search("blq|below quantification|predicted", context, re.IGNORECASE)
    ):
        ts, cs = zip(*curve)
        reported = {k: x[0][1] for k, x in summary.items() if len(x) == 1}
        if reported and ts[0] == exact(0) and all(a.hi < b.lo for a, b in pairwise(ts)):
            stats["K1.profiles"] += 1
            for h in profile(ts, cs, reported):
                hits.append(dict(h, row=summary[h["law"].split(".")[-1]][0][0]))
    return hits


def blot(lanes, mode="either"):
    """Matched unsaturated lanes. All lanes must share one normalization convention."""
    if not lanes or any(
        not a or not b or b.lo <= 0 or not y for _, a, b, y, _ in lanes
    ):
        return []
    ratios = [a / b for _, a, b, _, _ in lanes]
    ctrl = [x for x, (_, _, _, _, ref) in zip(ratios, lanes) if ref]
    options = []
    if mode in ("raw", "either"):
        options.append(ratios)
    if mode in ("normalized", "either"):
        if ctrl and mean(ctrl).lo > 0:
            reference = mean(ctrl)
            options.append([x / reference for x in ratios])
        elif mode == "normalized":
            return []
    hits = []
    for j, (i, _, _, y, _) in enumerate(lanes):
        possible = [x[j] for x in options]
        if possible and all(y.outside(x) for x in possible):
            h = issue(
                "K2.ratio",
                i,
                y,
                min(possible, key=lambda x: max(x.lo - y.hi, y.lo - x.hi)),
            )
            hits.append(dict(h, alternatives=[x.bounds() for x in possible]))
    return hits


def contrast(reference, treated, observed):
    if (
        not reference
        or not treated
        or any(a.lo < 0 or b.lo <= 0 for a, b in reference + treated)
    ):
        return []
    ref = mean([a / b for a, b in reference])
    if ref.lo <= 0:
        return []
    expected = mean([a / b for a, b in treated]) / ref
    return (
        [issue("K2.contrast", 0, observed, expected)]
        if observed.outside(expected)
        else []
    )


def fingerprint(data):
    if (
        len(data) >= 6
        and len(set(data)) >= 6
        and all(x > 0 and math.isfinite(x) for x in data)
        and sum(abs(x - round(x, 3)) > 1e-8 for x in data) >= 5
    ):
        return tuple(data)


def bh(values):
    n = len(values)
    running = 1
    q = [1.0] * n
    for rank, i in reversed(
        list(enumerate(sorted(range(n), key=values.__getitem__), 1))
    ):
        running = min(running, values[i] * n / rank)
        q[i] = running
    return q


def fdr(rows, method, *, complete=False):
    """One unweighted family, unique IDs. Each row is (coordinate,p,q).
    Only a declared complete family permits exact BH replay.
    """
    if method not in ("bh", "bonferroni", "holm", "by"):
        return []
    hits = [issue("K3.padj", i, q, Interval(p.lo, 1)) for i, p, q in rows if q.below(p)]
    if complete and method == "bh":
        lower = bh([p.lo for _, p, _ in rows])
        upper = bh([p.hi for _, p, _ in rows])
        for (i, p, q), a, b in zip(rows, lower, upper):
            if q.outside(Interval(a, b)) and not q.below(p):
                hits.append(issue("K3.BH", i, q, Interval(a, b)))
        return hits
    # Prior rows enter the eligible set only after the entire p interval is lower.
    by_hi = sorted(rows, key=lambda x: x[1].hi)
    cursor = 0
    best = None
    for i, p, q in sorted(rows, key=lambda x: x[1].lo):
        while cursor < len(rows) and by_hi[cursor][1].below(p):
            candidate = by_hi[cursor]
            if best is None or best[2].lo < candidate[2].lo:
                best = candidate
            cursor += 1
        if best and q.below(best[2]):
            hits.append(
                dict(
                    issue("K3.order", i, q, Interval(best[2].lo, 1)),
                    prior=best[0],
                    lower_p=best[1].bounds(),
                    higher_p=p.bounds(),
                )
            )
    return hits


def fold(a, b, y, *, log=True, pseudocount=None):
    """Explicit treatment/reference arithmetic means. Unknown common offset >=0
    contracts a positive ratio toward one. Admit both log bases when unspecified.
    """
    if not a or not b or not y or a.lo <= 0 or b.lo <= 0:
        return []
    k = exact(pseudocount or 0)
    ratio = (a + k) / (b + k)
    vals = [ratio.lo, ratio.hi]
    if pseudocount is None:
        vals.append(1)
    if log:
        vals = [math.log(x, base) for x in vals for base in (2, 10)]
    expected = Interval(min(vals), max(vals))
    return [issue("K3.fold", 0, y, expected)] if y.outside(expected) else []


def compact(s):
    return re.sub(r"[\s._()/-]", "", norm(s))


CONTROL = r"(?:gapdh|(?:beta|β|b|alpha|α)?actin|actb|(?:alpha|α|beta|β)?tubulin|vinculin|histoneh3|laminb1?)"


def control(s):
    return re.fullmatch(
        CONTROL, compact(s).removeprefix("raw").removesuffix("intensity")
    )


def blot_table(headers, rows, context, stats):
    controls = [c for c, s in headers.items() if control(s)]
    if len(controls) != 1:
        return []
    b = controls[0]
    marker = control(headers[b])[0]
    cols = {compact(s): c for c, s in headers.items()}
    group = next(
        (cols[k] for k in ("group", "condition", "treatment") if k in cols), None
    )
    if len(cols) != len(headers):
        return []
    for key, c in cols.items():
        target = key.removesuffix(marker)
        a = cols.get(target) if key.endswith(marker) and target else None
        if a is None and key in (
            "ratio",
            "normalizedratio",
            "relativeexpression",
            "normalized",
            "targetcontrol",
            "normalizedtarget",
            "meanofratiosfoldchange",
        ):
            a = next(
                (
                    cols[k]
                    for k in (
                        "rawtarget",
                        "target",
                        "targetintensity",
                        "rawtargetintensity",
                    )
                    if k in cols
                ),
                None,
            )
        if a is None or len({a, b, c}) < 3:
            continue
        if re.search(
            r"saturat|different exposure|pooled|background.subtracted ratio",
            context,
            re.IGNORECASE,
        ):
            continue
        lanes = [
            (
                i,
                positive(row.get(a)),
                positive(row.get(b)),
                positive(row.get(c)),
                compact(row.get(group)) in ("control", "ctrl", "vehicle", "untreated"),
            )
            for i, row in rows
        ]
        if key == "meanofratiosfoldchange" and group is not None:
            output = [(i, z) for i, _, _, z, _ in lanes if z]
            if len(output) != 1 or not all(
                x and y and y.lo > 0 for _, x, y, _, _ in lanes
            ):
                continue
            reference = [(x, y) for _, x, y, _, ref in lanes if ref]
            treated = [(x, y) for _, x, y, _, ref in lanes if not ref]
            if (
                not reference
                or not treated
                or len({compact(row.get(group)) for _, row in rows}) != 2
            ):
                continue
            stats["K2.contrasts"] += 1
            return [
                dict(h, row=output[0][0])
                for h in contrast(reference, treated, output[0][1])
            ]
        if not all(x and y and y.lo > 0 and z for _, x, y, z, _ in lanes):
            continue
        mode = "either" if any(r[-1] for r in lanes) else "raw"
        if mode == "either" and ("relative" in key or "normalized" in key):
            mode = "normalized"
        if mode == "raw" and ("relative" in key or "normalized" in key):
            continue
        stats["K2.lanes"] += len(lanes)
        return blot(lanes, mode)
    return []


def method_for(text):
    text = norm(text)
    if re.search(
        r"storey|weight(?:ed|ing)|\bihw\b|adaptive|permutation|local fdr|two.stage",
        text.replace("unweighted", ""),
    ):
        return None
    methods = [
        k
        for k, p in [
            ("bh", r"benjamini.{0,5}hochberg|(?<![a-z])bh(?![a-z])"),
            ("holm", r"\bholm\b"),
            ("bonferroni", "bonferroni"),
            ("by", "benjamini.{0,5}yekutieli"),
        ]
        if re.search(p, text)
    ]
    return methods[0] if len(methods) == 1 else None


def deg_table(headers, rows, context, stats):
    names = {i: compact(h) for i, h in headers.items()}

    def one(pattern):
        match = [i for i, s in names.items() if re.fullmatch(pattern, s)]
        return match[0] if len(match) == 1 else None

    raw = one(r"(?:raw|unadjusted|nominal)?p(?:val(?:ue)?)?")
    adj = one(
        r"(?:p(?:val(?:ue)?)?adj(?:usted)?|adj(?:usted)?p(?:val(?:ue)?)?.*|(?:bh|bonferroni|holm)?(?:fdr|qval(?:ue)?)|bhpvalue|pvaladj|pfdr)"
    )
    a = one(r"(?:mean(?:treatment|treated|case)|(?:treatment|treated|case)mean)")
    b = one(r"(?:mean(?:control|ctrl|reference)|(?:control|ctrl|reference)mean)")
    fc = one(r"(?:log2)?(?:fc|foldchange)(?:treated(?:vs)?control)?")
    hits = []
    if None not in (a, b, fc) and not re.search(
        "shrink|model.based|moderated|regression|control vs|control/treated",
        context,
        re.IGNORECASE,
    ):
        for i, row in rows:
            x, z, y = positive(row.get(a)), positive(row.get(b)), number(row.get(fc))
            if x and z and y and x.lo > 0 and z.lo > 0:
                stats["K3.fold rows"] += 1
                hits.extend(
                    dict(h, row=i)
                    for h in fold(x, z, y, log=names[fc].startswith("log"))
                )
    if raw is None or adj is None:
        return hits
    pairs = []
    for i, row in rows:
        # Excel files often store already rounded exports. Allow the entire
        # half-ULP of the shortest decimal representation as well as text rounding.
        p = positive(str(row.get(raw)))
        q = positive(str(row.get(adj)))
        if p and q and p.lo <= 1 and q.lo <= 1:
            pairs.append(
                (i, Interval(p.lo, min(1, p.hi)), Interval(q.lo, min(1, q.hi)))
            )
    if not pairs:
        return hits
    stats["K3.paired tables"] += 1
    stats["K3.paired rows"] += len(pairs)
    if any((x := number(row.get(adj))) and x.lo > 1 for _, row in rows):
        stats["K3.nonprobability tables"] += 1
        return hits
    method = method_for(context)
    if not method:
        return hits
    stats["K3.method rows"] += len(pairs)
    strata = [
        i
        for i, s in names.items()
        if s
        in (
            "cluster",
            "clusterid",
            "celltype",
            "contrast",
            "comparison",
            "tissue",
            "group",
            "sample",
            "experiment",
            "dataset",
            "condition",
            "cellcluster",
            "cellstate",
            "subpopulation",
            "subset",
            "level",
            "scfa",
            "ontology",
            "database",
            "category",
            "analysis",
            "state",
            "technology",
            "substrate",
            "tcga",
            "tf",
            "molecule",
            "direction",
        )
    ]
    families = defaultdict(list)
    values = dict(rows)
    for i, p, q in pairs:
        families[tuple(values[i].get(c) for c in strata)].append((i, p, q))
    for key, group in families.items():
        if None in key:
            continue
        complete = (
            bool(
                re.search(
                    r"\b(?:complete family|all tested genes|all tested proteins)\b",
                    context,
                    re.IGNORECASE,
                )
            )
            and len(pairs) == len(rows)
            and not strata
        )
        gene = one("gene|geneid|protein|proteinid")
        complete = (
            complete
            and gene is not None
            and len({r.get(gene) for _, r in rows if r.get(gene)}) == len(rows)
        )
        stats["K3.families"] += 1
        if complete:
            stats["K3.complete BH"] += int(method == "bh")
        hits.extend(
            dict(h, method=method, columns=[raw, adj])
            for h in fdr(group, method, complete=complete)
        )
    return hits


def screen(headers, rows, note, stats, *, book=False):
    context = note + " " + " ".join(map(str, headers.values()))
    hits = []
    if re.search(r"auc|[ct]\s*max|t\s*1/2|half.life", context, re.IGNORECASE):
        hits.extend(pk_table(headers, rows, context, stats))
    if re.search(r"adj|fdr|q[ ._-]?val|fold|log2", context, re.IGNORECASE):
        # A paper may use BH for one endpoint and Storey for another.
        # Never transfer a method from an unrelated paragraph to a table.
        hits.extend(deg_table(headers, rows, context, stats))
    if (
        book
        and re.search(
            "blot|densit|intensit|band|relative expression|ratio|/|normalized",
            context,
            re.IGNORECASE,
        )
        and not re.search("qpcr|Δ|primer|[ .]ct\\b", context, re.IGNORECASE)
    ):
        hits.extend(blot_table(headers, rows, context, stats))
    return hits


def xml_scan(records, stats):
    for d in records:
        for t in d["tables"]:
            if not t["r"] or not t["h"]:
                continue
            headers = dict(enumerate(t["h"], 1))
            rows = [(i, dict(enumerate(r, 1))) for i, r in enumerate(t["r"], 1)]
            for h in screen(headers, rows, t["note"], stats):
                yield dict(
                    h,
                    pid=d["pid"],
                    sha=d["sha"],
                    table=t["name"],
                    axis="row",
                    headers=headers,
                )
            if any(
                r and re.search(r"auc|half.life|t\s*1/2|c\s*max", r[0], re.IGNORECASE)
                for r in t["r"]
            ):
                labels = {i: r[1] for i, r in rows}
                # Side-by-side parameter tables restart at the next label column.
                stop = next(
                    (
                        c
                        for c, v in headers.items()
                        if c > 1 and re.search(r"\bparameters?\b", v, re.IGNORECASE)
                    ),
                    len(headers) + 1,
                )
                data = [
                    (c, {i: r[c] for i, r in rows})
                    for c in headers
                    if 1 < c < stop
                    and not re.search(
                        r"\b(?:sd|cv|se|sem|ratio|p|day|n|vs)\b(?!\s*=)",
                        headers[c],
                        re.IGNORECASE,
                    )
                ]
                for h in pk_table(labels, data, t["note"] + " " + str(headers), stats):
                    yield dict(
                        h,
                        pid=d["pid"],
                        sha=d["sha"],
                        table=t["name"],
                        axis="column",
                        headers=labels,
                    )


def load_gz(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def scan_book(job):
    book, sheets = job
    stats = Counter()
    hits = []
    controls = []
    path = BASE / "numeric" / (book["pid"] + "-" + book["sha"])
    all_labels = None
    with np.load(path.with_suffix(".npz"), allow_pickle=False) as z:
        for idx, sheet, marks in sheets:
            stats["sheets"] += 1
            if not marks:
                continue
            markers = [
                (r, c, s)
                for r, c, s in marks
                if control(s)
                or re.search(
                    r"(?i)^(?:auc|[ct][ _]?max|half.life|t[ _]?1/2)|adj|fdr|q[ ._-]?val|fold|log2",
                    s,
                )
            ]
            if not markers:
                continue
            if all_labels is None:
                all_labels = load_gz(path.with_suffix(".json.gz"))
            labels = all_labels[sheet]
            rr, cc, xx = [z[str(idx) + k] for k in ("rows", "cols", "values")]
            if not len(rr):
                continue
            meta = {"pid": book["pid"], "sha": book["sha"], "table": sheet}
            # Look for a shared header line, including transposed PK and blot blocks.
            for transpose in (False, True):
                anchors = defaultdict(set)
                for r, c, s in markers:
                    if transpose and not (control(s) or pk_label(s)):
                        continue
                    anchors[c if transpose else r].add(r if transpose else c)
                if not anchors:
                    continue
                rows, cols = (cc, rr) if transpose else (rr, cc)
                header_lines = defaultdict(dict)
                for r, c, s in labels:
                    i, j = (c, r) if transpose else (r, c)
                    if i in anchors:
                        header_lines[i][j] = s
                locs = []
                for i, line in header_lines.items():
                    if any(control(line[c]) for c in anchors[i]) or (
                        len(line) > 1
                        and (
                            any(pk_label(line[c]) for c in anchors[i])
                            or any(
                                re.fullmatch(
                                    r"(raw|unadjusted|nominal)?p(val(ue)?)?|mean(treated|treatment|case)|(treated|treatment|case)mean",
                                    compact(s),
                                )
                                for s in line.values()
                            )
                        )
                    ):
                        locs.append(i)
                if not locs:
                    continue
                locs = sorted(locs)
                for i, end in pairwise(locs + [int(rows.max()) + 1]):
                    line = header_lines[i]
                    axis = "column" if transpose else "row"
                    note = (
                        sheet
                        + " "
                        + " ".join(
                            s
                            for r, c, s in labels
                            if not transpose and 0 < i - r <= 2 and len(s) < 500
                        )
                    )
                    blot_context = bool(
                        re.search(
                            r"blot|densit|intensit|band|fig(?:ure)?[ ._-]*\d",
                            note,
                            re.IGNORECASE,
                        )
                    ) and not re.search(
                        "qpcr|Δ|primer|ddct|[ .]ct\\b", note + str(line), re.IGNORECASE
                    )
                    # Restrict loading-control comparisons to contiguous numeric runs.
                    if blot_context:
                        for j in anchors[i]:
                            if not control(line[j]):
                                continue
                            mask = (cols == j) & (rows > i) & (rows < end)
                            vals = dict(zip(rows[mask].tolist(), xx[mask].tolist()))
                            block = []
                            while i + 1 + len(block) in vals:
                                block.append(vals[i + 1 + len(block)])
                            if fp := fingerprint(block):
                                controls.append(
                                    (
                                        fp,
                                        dict(
                                            meta,
                                            axis=axis,
                                            header=i,
                                            index=j,
                                            marker=line[j],
                                        ),
                                    )
                                )
                            if block:
                                stats["K2.control runs"] += 1
                    if len(line) < 2:
                        continue
                    mask = (rows > i) & (rows < end) & np.isin(cols, list(line))
                    if not mask.any():
                        continue
                    data = defaultdict(dict)
                    for r, c, v in zip(
                        rows[mask].tolist(), cols[mask].tolist(), xx[mask].tolist()
                    ):
                        data[r][c] = v
                    for r, c, s in labels:
                        r, c = (c, r) if transpose else (r, c)
                        if r in data and (c in line or c == min(line) - 1):
                            data[r][c] = s
                    for hit in screen(
                        line,
                        sorted(data.items()),
                        note,
                        stats,
                        book=True,
                    ):
                        hits.append(
                            dict(hit, **meta, axis=axis, header=i, headers=line)
                        )
    return stats, hits, controls


def reuse(controls):
    seen = defaultdict(list)
    for vals, loc in controls:
        for prior in seen[vals]:
            if prior["table"] == loc["table"] and prior["pid"] == loc["pid"]:
                continue
            yield dict(loc, law="K2.reuse", prior=prior, values=vals)
        seen[vals].append(loc)


def main():
    start = time.monotonic()
    records = load_gz(BASE / "xml.json.gz")
    books = json.loads((BASE / "inventory.json").read_text())
    marks = load_gz(BASE / "markers.json.gz")
    stats = Counter()
    hits = list(xml_scan(records, stats))
    print("XML", stats, len(hits), flush=True)
    (BASE / "xml_hits.json").write_text(json.dumps(hits, indent=1, ensure_ascii=False))
    controls = []
    jobs = [(b, s) for b, s in zip(books, marks, strict=True)]
    with ProcessPoolExecutor(4) as pool:
        for j, (counts, leads, arrays) in enumerate(
            pool.map(scan_book, jobs, chunksize=5)
        ):
            stats.update(counts)
            hits.extend(leads)
            controls.extend(arrays)
            if j % 200 == 0:
                print(j, len(hits), flush=True)
    stats["K2.fingerprints"] = len(controls)
    hits.extend(reuse(controls))
    stats["seconds"] = time.monotonic() - start
    print(stats, Counter(h["law"] for h in hits))
    (BASE / "hits.json").write_text(
        json.dumps(hits, indent=1, allow_nan=False, ensure_ascii=False)
    )
    (BASE / "stats.json").write_text(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
