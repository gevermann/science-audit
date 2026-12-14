"""Deterministic review screens for survival reports. Run from repository root."""

import argparse
import gzip
import hashlib
import json
import math
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from fractions import Fraction as F
from itertools import combinations, pairwise
from pathlib import Path

import pymupdf
from lxml import etree as ET

OUT = Path("data/sweeps/survival_km_ledger_w14")
XML = (".xml", ".xml.gz", ".nxml", ".nxml.gz", ".jats", ".jats.gz")


def read(path):
    p = Path(path)
    return (
        gzip.decompress(p.read_bytes()) if p.suffix.lower() == ".gz" else p.read_bytes()
    )


def sha(b):
    return hashlib.sha256(b).hexdigest()


def dump(name, obj):
    (OUT / name).write_text(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=1, default=str)
        + "\n"
    )


def load(name):
    return json.loads((OUT / name).read_bytes())


def inventory(paths):
    files = defaultdict(list)
    for path in paths:
        files[sha(read(path))].append(str(path))
    return files


def cached():
    return sorted(
        p
        for p in Path("data").rglob("*")
        if OUT not in p.parents
        and p.name.lower().endswith(XML + (".pdf",))
        and p.is_file()
    )


def stairs(page):
    """Continuous, stroked, rightward non-increasing survival traces only."""
    for path in page.get_cdrawings():
        items = path["items"]
        if (
            path["type"] != "s"
            or len(items) < 4
            or path["rect"][2] - path["rect"][0] < 35
        ):
            continue
        points = []
        for item in items:
            if item[0] != "l":
                break
            _, a, b = item
            if points and points[-1] != a:
                break
            dx, dy = b[0] - a[0], b[1] - a[1]
            if dx < -0.02 or dy < -0.02 or min(dx, dy) > 0.05:
                break
            if not points:
                points.append(a)
            points.append(b)
        else:
            if points[-1][1] - points[0][1] >= 3:
                yield {"xy": points, "width": path["width"], "color": path["color"]}


def extract_pdf(b):
    pages = []
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(stream=b, filetype="pdf") as doc:
        if not len(doc) or doc.needs_pass:
            raise ValueError("empty/encrypted")
        for page in doc:
            text = page.get_text()
            if not re.search(
                r"(?:at|under)\s*risk\b|no\.\s*risk\b", text, re.IGNORECASE
            ):
                continue
            words = [w[:5] for w in page.get_text("words") if len(w[4]) < 50]
            if sum(w[4].isdigit() for w in words) < 5:
                continue
            pages.append(
                {"page": page.number + 1, "words": words, "curves": list(stairs(page))}
            )
    return pages


def prep(pair):
    digest, path = pair
    try:
        data = read(path)
        assert sha(data) == digest
        pages = extract_pdf(data)
        if pages:
            (OUT / "features" / digest).write_bytes(
                gzip.compress(json.dumps(pages).encode(), mtime=0)
            )
        return len(pages)
    except (ValueError, RuntimeError, OSError, pymupdf.FileDataError) as exc:
        return repr(exc)


# Closed intervals, including ties at the last printed digit.
def printed(token, scale=1):
    s = str(token)
    half = F(1, 2 * 10 ** len(s.partition(".")[2]))
    return ((F(s) - half) * scale, (F(s) + half) * scale)


def pct(token):
    l, u = printed(token, F(1, 100))
    return max(0, l), min(1, u)


def outside(x, y):
    return x[1] < y[0] or x[0] > y[1]


def km1(points, median=None, ci=None):
    """One curve, fixed population, origin, data cutoff and estimator."""
    flags = []
    for (t, a), (v, b) in combinations(sorted(points.items()), 2):
        if a[1] < b[0]:
            flags.append(("increase", t, a, v, b))
    if median:
        if ci and outside(median, (ci[0][0], ci[1][1])):
            flags.append(("median_ci", median, ci))
        for t, (lo, hi) in points.items():
            if (lo > F(1, 2) and median[1] < t) or (hi < F(1, 2) and median[0] > t):
                flags.append(("median_landmark", median, t, (lo, hi)))
    return flags


def dominance(a, b, *, same_population, nested, complete):
    """a=PFS/DFS/RFS and b=OS. Separately censored KM estimates can cross."""
    if not (same_population and nested and complete):
        return []
    flags = []
    for t in sorted(a["points"].keys() & b["points"].keys()):
        if a["points"][t][0] > b["points"][t][1]:
            flags.append(("dominance", t, a["points"][t], b["points"][t]))
    if a.get("median") and b.get("median") and a["median"][0] > b["median"][1]:
        flags.append(("median_dominance", a["median"], b["median"]))
    return flags


def event_check(arms, total=None):
    """Exhaustive disjoint arms (N, unique events, complete landmark S or None)."""
    flags = []
    for i, (n, e, s) in enumerate(arms):
        if e > n:
            flags.append(("events_n", i, e, n))
        elif s and n and not s[0] <= F(n - e, n) <= s[1]:
            flags.append(("complete", i, n, e, s))
    if total is not None and sum(a[1] for a in arms) != total:
        flags.append(("events_total", total, [a[1] for a in arms]))
    return flags


def attainable(n, m, lo, hi):
    """Each departure at risk r multiplies S by 1 or (r−1)/r.
    Simultaneous deaths telescope. Return None when enumeration is too large.
    """
    if not n or m > n:
        return None
    if hi < F(m, n) or lo > 1:
        return False
    if hi >= 1 or lo <= F(m, n):
        return True
    if lo > F(n - 1, n):
        return False
    if n - m > 16:
        return None

    def visit(r, x):
        if lo <= x <= hi:
            return True
        if r == m or x < lo or x * m > hi * r:
            return False
        return visit(r - 1, x * (r - 1) / r) or visit(r - 1, x)

    return visit(n, F(1))


def km2(risk, curve=None, events=None, *, closed):
    """Use left/right and calibration envelopes for uncertain tick placement."""
    if not closed:
        return []
    flags = [
        ("risk_increase", i, n, m) for i, (n, m) in enumerate(pairwise(risk)) if m > n
    ]
    if flags or curve is None:
        return flags
    if len(curve) != len(risk):
        raise ValueError("tick count")
    least = 0
    for i, ((n, m), (a, b)) in enumerate(zip(pairwise(risk), pairwise(curve))):
        if not n or not a[0]:
            continue
        lo, hi = F(b[0]) / a[1], F(b[1]) / a[0]
        if hi < F(m, n):
            flags.append(("risk_ratio", i, hi, F(m, n)))
        elif attainable(n, m, lo, hi) is False:
            flags.append(("integer_gap", i, n, m, lo, hi))
        least += max(0, math.ceil(m * (1 - hi)))
    if least > risk[0] - risk[-1]:
        flags.append(("loss_budget", least, risk[0] - risk[-1]))
    if events is not None and least > events:
        flags.append(("event_budget", least, events))
    return flags


def bounds(points, tau):
    """Sharp infimum/supremum, including an unknown tail until tau."""
    if tau <= 0 or not any(0 < t <= tau for t in points):
        return None
    data = {tau: (0, 1), **{t: s for t, s in points.items() if 0 < t <= tau}, 0: (1, 1)}
    grid = sorted(data)
    lower = [max(data[k][0] for k in grid[i:]) for i in range(len(grid))]
    upper = [min(data[k][1] for k in grid[: i + 1]) for i in range(len(grid))]
    if any(l > u for l, u in zip(lower, upper)):
        return None
    dt = [b - a for a, b in pairwise(grid)]
    return sum(d * l for d, l in zip(dt, lower[1:])), sum(
        d * u for d, u in zip(dt, upper)
    )


def km3(points, tau, rmst, control=None):
    b = bounds(points, tau)
    if control is not None:
        c = bounds(control, tau)
        if not b or not c:
            return []
        b = (b[0] - c[1], b[1] - c[0])
    if b and outside(rmst, b):
        return [("delta_rmst" if control is not None else "rmst", tau, rmst, b)]
    return []


def km4(e1, e2, hr, l, u, *, unadjusted_wald):
    """At the binary Cox score root sum p_i=E1. Jensen bounds information
    sum p_i(1-p_i) <= E1*E2/(E1+E2) for ordinary model-based partial likelihood.
    """
    if (
        not unadjusted_wald
        or min(e1, e2) <= 0
        or not 0 < l[0] < hr[1]
        or not hr[0] < u[1]
        or l[0] >= u[1]
    ):
        return []
    se = math.log(u[1] / l[0]) / 3.92
    floor = math.sqrt(1 / e1 + 1 / e2)
    if se < 0.65 * floor - 1e-12:
        return [("hr_precision", e1, e2, hr, l, u, se, floor)]
    return []


NUM = r"\d+(?:\.\d+)?"
UNIT = r"(?:years?|yrs?|months?|mos?|weeks?|wks?|days?)"
ENDPOINTS = {
    "OS": "overall",
    "PFS": "progression.free",
    "DFS": "disease.free",
    "RFS": "relapse.free|recurrence.free",
    "CSS": "cancer.specific|cause.specific",
    "EFS": "event.free",
}
EP = r"\b(?:" + "|".join(f"{k}|(?:{v}) survival" for k, v in ENDPOINTS.items()) + r")\b"
EPR = re.compile(EP, re.IGNORECASE)
DURATION = re.compile(rf"({NUM})[ -]*({UNIT})\b", re.IGNORECASE)
BAD = re.compile(
    r"\b(?:adjusted|weighted|ip[t]?[cw]w|delayed entry|left.truncat\w*|time.varying|competing risks?|conditional survival|landmark analysis|extrapolat\w*|modeled|modelled|smoothed|open cohort|staggered entry|time.dependent)\b",
    re.IGNORECASE,
)
POP = re.compile(
    r"\b(?:ITT|intention.to.treat|modified ITT|per.protocol|evaluable|responders?|subgroup|among|subset|stratum|cohort|arm|group)\b",
    re.IGNORECASE,
)
COMPLETE = re.compile(
    r"\b(?:no (?:patients? (?:were |was )?)?censor(?:ing|ed)|without censoring|complete follow.up (?:for all|with no losses))\b",
    re.IGNORECASE,
)
RANGE = rf"({NUM})\s*(?:-|to|,)\s*({NUM})"


def clean(node):
    if node is None:
        return ""
    s = "".join(node.itertext()).translate(str.maketrans("–—−‐‑", "-----"))
    return " ".join(s.split())


def endpoint(s):
    for k, v in ENDPOINTS.items():
        if re.fullmatch(f"{k}|(?:{v}) survival", s, re.IGNORECASE):
            return k


def scale(u):
    u = u.lower()[0]
    return (
        ("month", 12 if u == "y" else 1) if u in "ym" else ("day", 7 if u == "w" else 1)
    )


def duration(t, u):
    return F(t) * scale(u)[1]


def inspect_claims(claims, context, nesting, metrics):
    """Claims never join across source blocks, table columns, or time units."""
    flags = []
    axes = defaultdict(dict)
    for ep, axis, kind, key, value in claims:
        data = axes[axis].setdefault(ep, {"points": {}, "rmst": {}})
        if kind == "median":
            if "median" in data:
                data["ambiguous"] = True
            data["median"], data["ci"] = value
        elif key in data[kind]:
            data["ambiguous"] = True
        else:
            data[kind][key] = value
    for axis, groups in axes.items():
        for ep, x in groups.items():
            if x.get("ambiguous"):
                continue
            p, m = x["points"], x.get("median")
            if len(p) > 1 or (m and (p or x.get("ci"))):
                metrics["KM1_curve"] += 1
                flags.extend((ep, axis, f) for f in km1(p, m, x.get("ci")))
            if (
                ep in nesting
                and "OS" in groups
                and not groups["OS"].get("ambiguous")
                and COMPLETE.search(context)
                and (
                    p.keys() & groups["OS"]["points"].keys()
                    or (m and groups["OS"].get("median"))
                )
            ):
                metrics["KM1_dominance"] += 1
                flags.extend(
                    (ep, axis, f)
                    for f in dominance(
                        x,
                        groups["OS"],
                        same_population=True,
                        nested=True,
                        complete=True,
                    )
                )
            for tau, r in x["rmst"].items():
                if bounds(p, tau):
                    metrics["KM3_arm"] += 1
                    flags.extend((ep, axis, f) for f in km3(p, tau, r))
    return flags, axes


def prose(s, nesting, metrics):
    if BAD.search(s) or len(POP.findall(s)) > 1:
        return []
    if re.search(
        r"other study|another (?:recent )?study|previous stud|external cohort|separate cohort|different cohort|in contrast|respectively.+(?:group|arm)",
        s,
        re.IGNORECASE,
    ):
        return []
    flags = []
    claims = []
    # Require explicit event counts, estimator and 95% Wald interval in this block.
    if (
        re.search(r"unadjusted|univariable|univariate", s, re.IGNORECASE)
        and re.search("Cox", s, re.IGNORECASE)
        and re.search("Wald", s, re.IGNORECASE)
        and not re.search(
            "robust|cluster|sandwich|bootstrap|multivariable", s, re.IGNORECASE
        )
    ):
        e = re.search(
            r"\b(\d+) (?:deaths |events )?(?:vs\.?|versus|and) (\d+) (?:deaths|events)\b",
            s,
            re.IGNORECASE,
        )
        h = re.search(
            rf"\b(?:HR|hazard ratio)\s*[=:,]?\s*({NUM})\s*[,;( ]+95% (?:CI|confidence interval)[,: ]+{RANGE}",
            s,
            re.IGNORECASE,
        )
        if e and h and len(re.findall(r"\bHR\b|hazard ratio", s, re.IGNORECASE)) == 1:
            metrics["KM4"] += 1
            flags += km4(
                *map(int, e.groups()), *map(printed, h.groups()), unadjusted_wald=True
            )
    if "respectively" in s.lower() and not re.search(
        r"and [0-9]+[ -]*(?:months?|years?)", s, re.IGNORECASE
    ):
        return flags
    if re.search(
        r"\b(?:versus|vs\.?|compared|subgroup|among|whereas|patients with|men|women|control|experimental)\b",
        s,
        re.IGNORECASE,
    ):
        return flags
    for m in re.finditer(
        r"\b(\d+) (?:of|/) (\d+) (?:patients|participants|subjects) (?:died|experienced (?:the |an )?event)\b",
        s,
        re.IGNORECASE,
    ):
        e, n = map(int, m.groups())
        metrics["KM1_events"] += 1
        flags += event_check([(n, e, None)])
    for m in re.finditer(
        rf"\bmedian (?:duration of )?({EP})\s*(?:was|is|of|=|:)?\s*({NUM})\s*({UNIT})\b(?:\s*[,;( ]+95% (?:CI|confidence interval)[,: ]+{RANGE})?",
        s,
        re.IGNORECASE,
    ):
        ep, v, u, l, h = m.groups()
        axis, f = scale(u)
        claims.append(
            (
                endpoint(ep),
                axis,
                "median",
                None,
                (printed(v, f), (printed(l, f), printed(h, f)) if l else None),
            )
        )
    for pattern, order in [
        (
            rf"\b({NUM})[ -]*({UNIT}) ({EP})(?: rate| probability| estimate)?\s*(?:was|is|of|=|:)?\s*({NUM})\s*%",
            (3, 1, 2, 4),
        ),
        (
            rf"({EP})(?: rate)? at ({NUM})[ -]*({UNIT})\s*(?:was|is|of|=|:)?\s*({NUM})\s*%",
            (1, 2, 3, 4),
        ),
    ]:
        for m in re.finditer(pattern, s, re.IGNORECASE):
            ep, t, u, v = m.group(*order)
            if F(v) <= 100:
                claims.append(
                    (endpoint(ep), scale(u)[0], "points", duration(t, u), pct(v))
                )
    for m in re.finditer(
        rf"\b({NUM})(?:, ({NUM}))?,? and ({NUM})[ -]*({UNIT}) ({EP})(?: rates| probabilities)? (?:were|of) ({NUM})%(?:, ({NUM})%)?,? and ({NUM})%",
        s,
        re.IGNORECASE,
    ):
        t1, t2, t3, u, ep, a, b, c = m.groups()
        if bool(t2) == bool(b):
            for t, v in [(t1, a), (t2, b), (t3, c)]:
                if t and F(v) <= 100:
                    claims.append(
                        (endpoint(ep), scale(u)[0], "points", duration(t, u), pct(v))
                    )
    for m in re.finditer(
        rf"\b(?:RMST|restricted mean survival time) (?:for )?({EP}) (?:at|to|through) ({NUM})[ -]*({UNIT}) (?:was|of) ({NUM}) ({UNIT})",
        s,
        re.IGNORECASE,
    ):
        ep, t, u, v, w = m.groups()
        if scale(w)[0] == scale(u)[0]:
            claims.append(
                (
                    endpoint(ep),
                    scale(u)[0],
                    "rmst",
                    duration(t, u),
                    printed(v, scale(w)[1]),
                )
            )
    return flags + inspect_claims(claims, s, nesting, metrics)[0]


def cell_claim(label, cell):
    es = EPR.findall(label)
    val = re.match(rf"^(-?{NUM})(?=$|[ %([])", cell)
    if not val or len(es) != 1 or BAD.search(label) or POP.search(label):
        return
    ep = endpoint(es[0])
    v = val[1]
    ts = DURATION.findall(label)
    if len(ts) == 1 and not re.search(
        r"median|hazard|odds|ratio", label, re.IGNORECASE
    ):
        t, u = ts[0]
        axis, f = scale(u)
        if re.search(r"RMST|restricted mean survival", label, re.IGNORECASE):
            units = re.findall(
                rf"\b{UNIT}\b", DURATION.sub("", label) + " " + cell, re.IGNORECASE
            )
            if units and scale(units[-1])[0] == axis:
                return ep, axis, "rmst", duration(t, u), printed(v, scale(units[-1])[1])
        elif ("%" in cell or "%" in label.replace("95%", "")) and 0 <= F(v) <= 100:
            return ep, axis, "points", duration(t, u), pct(v)
    if (
        re.search(r"\bmedian\b", label, re.IGNORECASE)
        and not ts
        and "%" not in cell.replace("95%", "")
    ):
        units = re.findall(rf"\b{UNIT}\b", label + " " + cell, re.IGNORECASE)
        if len(set(map(scale, units))) != 1:
            return
        axis, f = scale(units[0])
        ci = (
            re.search(RANGE, cell[len(v) :])
            if re.search("95% ?CI|95% confidence", label + " " + cell, re.IGNORECASE)
            else None
        )
        return (
            ep,
            axis,
            "median",
            None,
            (printed(v, f), tuple(printed(q, f) for q in ci.groups()) if ci else None),
        )


def table(rows, caption, nesting, metrics):
    flags = []
    if (
        len(rows) < 2
        or len(rows[0]) < 2
        or BAD.search(caption)
        or re.search(
            "different (?:cohorts|populations)|subgroup analysis",
            caption,
            re.IGNORECASE,
        )
    ):
        return flags
    for orient, grid in [("column", rows), ("row", list(zip(*rows)))]:
        headers = grid[0]
        group = []
        delta = []
        if len(set(headers[1:])) != len(headers) - 1:
            continue
        for j, arm in enumerate(headers[1:], 1):
            if not arm or re.search(
                r"\bp\b|hazard|ratio|95%|adjusted", arm, re.IGNORECASE
            ):
                continue
            claims = []
            for row in grid[1:]:
                if j >= len(row):
                    continue
                label = row[0]
                claim = cell_claim(label, row[j])
                if claim:
                    claims.append(claim)
            if not claims:
                continue
            if re.search(r"difference|delta|Δ", arm, re.IGNORECASE):
                delta.extend([c for c in claims if c[2] == "rmst"])
                continue
            f, axes = inspect_claims(claims, caption, nesting, metrics)
            group.append((arm, axes))
            flags.extend((orient, j, arm, x) for x in f)
        if len(group) == 2:
            for ep, axis, _, tau, d in delta:
                a, b = (x.get(axis, {}).get(ep, {}) for _, x in group)
                if any(
                    x.get("ambiguous") or not bounds(x.get("points", {}), tau)
                    for x in [a, b]
                ):
                    continue
                metrics["KM3_delta"] += 1
                f = km3(a["points"], tau, d, b["points"])
                rev = km3(b["points"], tau, d, a["points"])
                if f and rev:
                    flags.append((orient, ep, "both orientations", f, rev))
    if len(set(map(len, rows))) == 1:
        # Two exhaustive treatment columns followed by a model-specific HR.
        if len(rows[0]) == 4:
            model = caption + " " + rows[0][-1]
            if (
                re.search(r"\bunadjusted\b", model, re.IGNORECASE)
                and re.search("Cox", model, re.IGNORECASE)
                and re.search("Wald", model, re.IGNORECASE)
                and re.search(r"95% ?CI", model, re.IGNORECASE)
                and re.search(r"\bHR\b|hazard ratio", rows[0][-1], re.IGNORECASE)
                and not re.search(
                    r"robust|cluster|sandwich|bootstrap|multivariable|penalized",
                    model,
                    re.IGNORECASE,
                )
            ):
                for i, (label, a, b, h) in enumerate(rows[1:], 1):
                    counts = [
                        re.fullmatch(r"(\d+)(?:/\d+| ?\([\d.]+%?\))?", v)
                        for v in (a, b)
                    ]
                    m = re.fullmatch(rf"({NUM}) ?\({RANGE}\)", h)
                    if (
                        m
                        and all(counts)
                        and re.search(r"\b(?:deaths|events)\b", label, re.IGNORECASE)
                    ):
                        metrics["KM4"] += 1
                        flags.extend(
                            ("row", i, f)
                            for f in km4(
                                *(int(c[1]) for c in counts),
                                *map(printed, m.groups()),
                                unadjusted_wald=True,
                            )
                        )
        ns = [re.search(r"\bn\s*=\s*(\d+)\b", s, re.IGNORECASE) for s in rows[0][1:]]
        for i, row in enumerate(rows[1:], 1):
            if not re.fullmatch(
                r"(?:all.cause )?(?:deaths|patients with (?:an )?event|patients who died)(?: at .+)?(?:,? n ?\(%\))?",
                row[0],
                re.IGNORECASE,
            ):
                continue
            counts = [re.fullmatch(r"(\d+)(?:\s*\([0-9.]+%?\))?", v) for v in row[1:]]
            if not all(ns + counts):
                continue
            arms = []
            ts = DURATION.findall(row[0])
            for j, (n, e) in enumerate(zip(ns, counts), 1):
                s = None
                if (
                    COMPLETE.search(caption)
                    and len(ts) == 1
                    and re.search("died|deaths", row[0], re.IGNORECASE)
                ):
                    t, u = ts[0]
                    match = [
                        c[-1]
                        for rr in rows[1:]
                        if (c := cell_claim(rr[0], rr[j]))
                        and c[:4] == ("OS", scale(u)[0], "points", duration(t, u))
                    ]
                    if len(match) == 1:
                        s = match[0]
                arms.append((int(n[1]), int(e[1]), s))
            total = None
            for k, h in enumerate(rows[0][1:]):
                if (
                    re.match(r"(total|overall|all patients)\b", h, re.IGNORECASE)
                    and sum(a[0] for a in arms) == 2 * arms[k][0]
                    and len(arms) > 2
                ):
                    total = arms.pop(k)[1]
                    break
            metrics["KM1_events"] += 1
            flags.extend(("row", i, x) for x in event_check(arms, total))
    return flags


def xml_scan(pair):
    digest, path = pair
    data = read(path)
    if sha(data) != digest:
        raise ValueError(path)
    try:
        root = ET.fromstring(
            data, parser=ET.XMLParser(resolve_entities=False, no_network=True)
        )
    except ET.XMLSyntaxError as exc:
        return {"error": str(exc)}
    if ET.QName(root).localname == "pmc-articleset" and len(root) == 1:
        root = root[0]
    if ET.QName(root).localname != "article":
        return {"skip": ET.QName(root).localname}
    if root.tag != "article":
        for el in root.iter("*"):
            el.tag = ET.QName(el).localname
    ids = {
        e.get("pub-id-type"): e.text
        for e in root.findall("front/article-meta/article-id")
    }
    pmc = ids.get("pmcid") or ids.get("pmc") or ""
    report = {
        "id": ("PMC" + pmc.removeprefix("PMC")) if pmc else ids.get("doi", path),
        "doi": ids.get("doi"),
        "metrics": Counter(),
        "flags": [],
    }
    body = root.find("body")
    if body is None:
        return report
    metrics = report["metrics"]
    metrics["body"] = 1
    if not re.search(
        rb"survival|\b(?:OS|PFS|DFS|EFS|RFS|CSS|RMST|HR)\b|deaths|patients died|hazard ratio|events",
        data,
        re.IGNORECASE,
    ):
        return report
    text = clean(body)
    if re.search(r"\bRMST\b|restricted mean survival", text, re.IGNORECASE):
        metrics["KM3_mentions"] = 1
    if re.search(
        r"\bunadjusted\b|univariable|univariate", text, re.IGNORECASE
    ) and re.search(r"\bHR\b|hazard ratio", text, re.IGNORECASE):
        metrics["KM4_mentions"] = 1
    nesting = {
        ep
        for ep in ("PFS", "DFS", "RFS")
        if re.search(
            rf"\b(?:{ep}|(?:{ENDPOINTS[ep]}) survival)\b[^.;]{{0,100}}(?:progression|recurrence|relapse)[^.;]{{0,35}}or death",
            text,
            re.IGNORECASE,
        )
    }
    report["open"] = bool(
        re.search(
            r"delayed entry|left.truncat\w*|time.varying|open cohort|staggered entry|inverse probability|weighted Kaplan",
            text,
            re.IGNORECASE,
        )
    )
    for i, p in enumerate(
        root.xpath(
            "front/article-meta/abstract//p | body//p[not(ancestor::table-wrap) and not(ancestor::fig)]"
        ),
        1,
    ):
        # Exclude nested block elements and citation digits from inline claims.
        s = " ".join(
            "".join(
                p.xpath(
                    ".//text()[not(ancestor::table-wrap or ancestor::fig or ancestor::xref)]"
                )
            ).split()
        ).translate(str.maketrans("–—−‐‑", "-----"))
        if not (
            EPR.search(s) or re.search(r"\bdied\b|\bevents?\b|deaths", s, re.IGNORECASE)
        ):
            continue
        for j, sentence in enumerate(re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", s), 1):
            if not re.search(r"\d", sentence) or len(sentence) > 1600:
                continue
            metrics["sentences"] += 1
            if flags := prose(sentence, nesting, metrics):
                report["flags"].append(
                    {
                        "location": root.getroottree().getpath(p),
                        "sentence": j,
                        "text": sentence,
                        "flags": flags,
                    }
                )
    for i, t in enumerate(root.iter("table-wrap"), 1):
        if not re.search(
            r"survival|\b(?:OS|PFS|DFS|EFS|RFS|CSS|RMST|HR)\b|deaths|patients who died|hazard ratio|patients with (?:an )?event",
            clean(t),
            re.IGNORECASE,
        ):
            continue
        metrics["tables"] += 1
        if len(t.findall(".//table")) != 1 or t.xpath(".//*[@rowspan>1 or @colspan>1]"):
            continue
        rows = [[clean(c) for c in tr if c.tag in ("th", "td")] for tr in t.iter("tr")]
        if not rows or len(set(map(len, rows))) != 1:
            continue
        cap = clean(t.find("caption")) + " " + clean(t.find("table-wrap-foot"))
        if flags := table(rows, cap, nesting, metrics):
            report["flags"].append(
                {
                    "location": root.getroottree().getpath(t),
                    "label": clean(t.find("label")),
                    "caption": cap,
                    "rows": rows,
                    "flags": flags,
                }
            )
    return report


def xml_batch(files):
    pairs = [(h, p[0]) for h, p in sorted(files.items()) if p[0].lower().endswith(XML)]
    with ProcessPoolExecutor(5) as pool:
        return dict(zip((h for h, _ in pairs), pool.map(xml_scan, pairs, chunksize=8)))


def grids(page):
    """Find zero-based linear time axes and integer rows registered to their ticks."""
    words = [((x + u) / 2, (y + v) / 2, s) for x, y, u, v, s in page["words"]]
    anchors = [
        (x, y) for x, y, s in words if re.fullmatch("risk[.:]?", s, re.IGNORECASE)
    ]
    nums = sorted((x, y, int(s)) for x, y, s in words if re.fullmatch(r"\d{1,6}", s))
    for x, y, z in nums:
        if z or not any(
            -5 <= ay - y <= 62 and -120 <= ax - x <= 80 for ax, ay in anchors
        ):
            continue
        line = [(a, n) for a, b, n in nums if abs(b - y) < 2 and a > x + 5]
        if not line:
            continue
        gap, step = line[0][0] - x, line[0][1]
        if gap < 8 or not step:
            continue
        ticks = [x]
        for a, n in line:
            if n != step * len(ticks) or abs(a - x - gap * len(ticks)) > max(
                2.5, len(ticks) * 0.85
            ):
                break
            ticks.append(a)
        if len(ticks) < 3:
            continue
        rows = []
        for a, b, n in sorted(nums, key=lambda t: t[1]):
            if not n or abs(x - a) > 4 or not 4 < b - y < 88:
                continue
            if any(
                0 < x - xx < 110
                and abs(yy - b) < 2.1
                and re.search(r"censor|events?|deaths?", label, re.IGNORECASE)
                for xx, yy, label in words
            ):
                continue
            if not any(
                abs(ax - x) < 120 and y - 5 < ay <= b + 3 and b - ay < 58
                for ax, ay in anchors
            ):
                continue
            row = []
            for tx in ticks:
                cells = [
                    v
                    for xx, yy, v in nums
                    if abs(xx - tx) <= min(gap * 0.35, 4) and abs(yy - b) < 2.1
                ]
                if len(cells) != 1:
                    break
                row.append(cells[0])
            if len(row) >= 3:
                rows.append((b, row))
        if rows:
            yield x, y, ticks, step, rows


def calibrated(page, x, y, ticks):
    """Top and intermediate y ticks must support the same linear scale."""
    numbers = [
        ((a + c) / 2, (b + d) / 2, float(s.rstrip("%")))
        for a, b, c, d, s in page["words"]
        if re.fullmatch(r"\d+(?:\.\d+)?%?", s)
        and 1 < x - (a + c) / 2 < 25
        and (b + d) / 2 < y
    ]
    for curve in page["curves"]:
        pts = curve["xy"]
        ox, oy = pts[0]
        if abs(ox - x) > 3 or not 30 < y - oy < 350 or pts[-1][0] > ticks[-1] + 15:
            continue
        tops = [v for _, a, v in numbers if abs(a - oy) <= 2.5 and v in (1, 100)]
        if len(tops) != 1:
            continue
        top = tops[0]
        heights = [
            (a - oy) / (1 - v / top)
            for _, a, v in numbers
            if 0 <= v <= 0.85 * top
            and a > oy
            and 2 < y - oy - (a - oy) / (1 - v / top) < 20
        ]
        if len(heights) < 2 or max(heights) - min(heights) > 6:
            continue
        height = sum(heights) / len(heights)
        # Allow for label centering, tick ties, stroke thickness and axis-fit error.
        error = 3 + max(heights) - min(heights) + (curve["width"] or 1)
        if height < 30 or pts[-1][1] > oy + height + error:
            continue
        envelope = []
        for t in ticks:
            if t > pts[-1][0] + 3:
                break
            ys = [
                yy
                for (a, b), (c, d) in pairwise(pts)
                if a <= t + 3 and c >= t - 3
                for yy in (b, d)
            ]
            if not ys:
                break
            envelope.append(
                (
                    max(
                        F(0),
                        F(
                            math.floor((1 - (max(ys) - oy + error) / height) * 10000),
                            10000,
                        ),
                    ),
                    min(
                        F(1),
                        F(
                            math.ceil((1 - (min(ys) - oy - error) / height) * 10000),
                            10000,
                        ),
                    ),
                )
            )
        if len(envelope) >= 2:
            yield envelope


def event_total(page, x, y, ticks):
    # Only use a single explicit, in-panel count on single-arm plots.
    spans = [
        (a, b, s)
        for a, b, c, d, s in page["words"]
        if x <= a <= ticks[-1] and y - 95 < b < y - 10
    ]
    counts = []
    for a, b, s in spans:
        if not re.fullmatch(r"(?:deaths|events):", s, re.IGNORECASE):
            continue
        vals = sorted((u, t) for u, v, t in spans if u > a and abs(v - b) < 2)
        if vals and vals[0][1].isdigit():
            counts.append(int(vals[0][1]))
    return counts[0] if len(counts) == 1 else None


def pdf_scan(pages, excluded=False):
    metrics = Counter(pages=len(pages))
    flags = []
    if excluded:
        return {"metrics": metrics, "flags": [], "excluded": True}
    for page in pages:
        for x, y, ticks, step, rows in grids(page):
            # Do not treat repeated symptom measurements as survival risk sets.
            line = " ".join(w[4] for w in page["words"] if y < w[1] < rows[-1][0] + 50)
            if re.search(
                r"mean change from baseline|error bars|least.squares mean",
                line,
                re.IGNORECASE,
            ):
                continue
            curves = list(calibrated(page, x, y, ticks))
            metrics["KM2_grids"] += 1
            for b, risk in rows:
                metrics["KM2_rows"] += 1
                evidence = {
                    "page": page["page"],
                    "axis_y": y,
                    "tick_x": ticks,
                    "step": step,
                    "row_y": b,
                    "risk": risk,
                }
                if f := km2(risk, closed=True):
                    flags.append(dict(evidence, flags=f))
                elif len(curves) == len(rows):
                    # Unknown colors: a row must fail against every possible curve.
                    metrics["KM2_paired_rows"] += 1
                    e = event_total(page, x, y, ticks) if len(rows) == 1 else None
                    if e is not None:
                        evidence["events"] = e
                        metrics["KM2_event_total"] += 1
                    alternatives = [
                        km2(risk[: len(c)], c[: len(risk)], events=e, closed=True)
                        for c in curves
                    ]
                    if all(alternatives):
                        flags.append(
                            dict(evidence, envelopes=curves, flags=alternatives)
                        )
    return {"metrics": metrics, "flags": flags}


def pdf_batch(files, xml, index):
    excluded = {x["id"] for x in xml.values() if x.get("open")}
    results = {}
    for h, count in sorted(index.items()):
        path = files[h][0]
        if isinstance(count, str):
            results[h] = {"error": count}
            continue
        pages = (
            json.loads(gzip.decompress((OUT / "features" / h).read_bytes()))
            if count
            else []
        )
        pid = re.search(r"PMC\d+", path)
        results[h] = pdf_scan(pages, bool(pid and pid[0] in excluded))
    return results


def freeze():
    """Extend the initial inventory to the current snapshot, plus 80 qualified pairs."""
    files = load("inventory.json") if (OUT / "inventory.json").exists() else {}
    existing = {p for ps in files.values() for p in ps}
    additions = [p for p in cached() if str(p) not in existing]
    for h, ps in inventory(additions).items():
        files.setdefault(h, []).extend(ps)
    selected = load("fresh.json")
    assert (
        len({x["doi"] for x in selected})
        == len({x["pmcid"] for x in selected})
        == len(selected)
        == 80
    )
    old = set(load("seen.json"))
    for row in selected:
        assert row["pmcid"] not in old and row["doi"] not in old
        meta = read(OUT / "api" / (row["pmcid"] + ".json"))
        assert (
            sha(meta) == row["crossref"]
            and json.loads(meta)["message"]["is-referenced-by-count"]
            == row["citations"]
            >= 50
        )
        for ext in ["pdf", "xml"]:
            name = OUT / (row["pmcid"] + "." + ext)
            h = sha(read(name))
            assert row[ext] == h and (h not in files or files[h] == [str(name)])
            files[h] = [str(name)]
    dump("inventory.json", files)
    index = load("pdf_index.json") if (OUT / "pdf_index.json").exists() else {}
    (OUT / "features").mkdir(exist_ok=True)
    pairs = [
        (h, p[0])
        for h, p in sorted(files.items())
        if p[0].lower().endswith(".pdf") and h not in index
    ]
    with ProcessPoolExecutor(5) as pool:
        for (h, _), n in zip(pairs, pool.map(prep, pairs)):
            index[h] = n
    dump("pdf_index.json", index)
    print("snapshot", len(files), len(index))


def pdf_replay(pair):
    h, path = pair
    data = read(path)
    assert sha(data) == h
    try:
        pages = extract_pdf(data)
    except (ValueError, RuntimeError, OSError, pymupdf.FileDataError) as exc:
        return repr(exc)
    if pages:
        assert json.dumps(pages).encode() == gzip.decompress(
            (OUT / "features" / h).read_bytes()
        ), h
    return len(pages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    start = datetime.now(UTC)
    tic = time.monotonic()
    if args.freeze:
        freeze()
    files = load("inventory.json")
    index = load("pdf_index.json")
    if args.replay:
        with ProcessPoolExecutor(5) as pool:
            for h, count in zip(
                sorted(index),
                pool.map(
                    pdf_replay, [(h, files[h][0]) for h in sorted(index)], chunksize=4
                ),
            ):
                assert count == index[h], (h, count, index[h])
        print("PDF features reproduced", flush=True)
    xml = xml_batch(files)
    pdf = pdf_batch(files, xml, index)
    records = {"xml": xml, "pdf": pdf}
    metrics = Counter()
    for row in [*xml.values(), *pdf.values()]:
        metrics.update(row.get("metrics", {}))
    fresh = load("fresh.json")
    for r in fresh:
        assert (
            xml[r["xml"]]["id"] == r["pmcid"]
            and xml[r["xml"]]["doi"].lower() == r["doi"]
        )
        assert not any(
            x.get("id") == r["pmcid"] or (x.get("doi") or "").lower() == r["doi"]
            for h, x in xml.items()
            if h != r["xml"]
        )
    print(metrics, flush=True)
    encoded = json.dumps(
        records, sort_keys=True, default=str, ensure_ascii=False, separators=(",", ":")
    ).encode()
    print(sha(encoded), flush=True)
    if args.replay:
        assert encoded == (OUT / "records.json").read_bytes()
        dump(
            "replay.json",
            {
                "seconds": time.monotonic() - tic,
                "records_sha256": sha(encoded),
                "pdf_count": len(index),
                "xml_count": len(xml),
            },
        )
        print("identical replay", flush=True)
    else:
        (OUT / "records.json").write_bytes(encoded)
        dump(
            "flags.json",
            {
                h: row
                for rows in records.values()
                for h, row in rows.items()
                if row.get("flags")
            },
        )
        dump(
            "timing.json",
            {
                "start": start.isoformat(),
                "finish": datetime.now(UTC).isoformat(),
                "seconds": time.monotonic() - tic,
                "metrics": metrics,
                "records_sha256": sha(encoded),
            },
        )


if __name__ == "__main__":
    main()
