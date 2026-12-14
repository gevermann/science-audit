"""Offline Wave 13 JATS screen. Run as a module to replay the frozen inventory.

Every output is conditional on the model and study set. In particular REML-based
I² need not be Higgins' Q-based statistic. Never promote a candidate automatically.
"""

from __future__ import annotations

import gzip
import hashlib
import itertools
import json
import math
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from lxml import etree as ET
from scipy.optimize import brentq
from scipy.special import chdtrc

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/sweeps/meta_heterogeneity_w13"
NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
SIGNED = "-?" + NUM
Z = 1.959963984540054
AMBIG = r"between[ -](?:sub)?groups?|subgroup (?:test|differences?|interactions?)|meta.regression|moderator test|Q[ _-]?(?:between|within|betw|inter|intra)\b|residual heterogeneity|test for interaction"
PAIR = re.compile(
    rf"""(?<!\w)(?:
 (?:Q|χ\s*2|Chi\s*2)\s*(?:\(\s*(?P<inner>\d+)\s*\))?\s*[=:]\s*(?P<q>{NUM})
 |(?:df|d\.f\.)\s*[=:]\s*(?P<df>\d+)
 |(?P<post>\d+)\s*(?:df|degrees\s+of\s+freedom)
 |k\s*[=:]\s*(?P<k>\d+)(?:\s+studies)?
 |(?P<count>\d+)\s+(?:studies|trials)
 |I\s*2\s*[=:]\s*(?P<i>{NUM})\s*%?
 |p(?:[ -]?value|_?Q|\s*\(Q\))?\s*(?P<p>[=<>≤≥]\s*{NUM})
 )(?!\w|\.\d|\s*[×/]\s*\d)""",
    re.IGNORECASE | re.VERBOSE,
)


def normal(s):
    return " ".join(s.translate(str.maketrans("²−–·", "2--.")).split())


def text(el):
    return normal("".join(el.itertext())) if el is not None else ""


def interval(s):
    step = 10 ** -len(s.partition(".")[2])
    return float(s) - step / 2, float(s) + step / 2


def disjoint(a, b):
    return a[1] + 1e-12 < b[0] or b[1] + 1e-12 < a[0]


def heterogeneity(q, *, df=None, k=None, i=None, p=None):
    """Use closed display intervals, including for threshold endpoints."""
    if not q or not re.fullmatch(NUM, q) or not (df or k):
        return
    if df and k and int(df) != int(k) - 1:
        return
    d = int(df) if df else int(k) - 1
    if d < 1:
        return
    lo, hi = interval(q)
    lo = max(lo, 0.0)
    result = {
        "q": q,
        "q_bounds": [lo, hi],
        "df": d,
        "df_source": "explicit" if df else "k-1",
        "k": k,
        "flags": [],
    }
    if i and re.fullmatch(NUM, i) and 0 <= float(i) <= 100:
        bounds = [100 * (v - d) / v if v > d else 0.0 for v in [lo, hi]]
        printed = interval(i)
        result.update(i=i, i_bounds=printed, higgins=bounds)
        if disjoint(printed, bounds):
            result["flags"].append("H1")
    if p and (m := re.fullmatch(rf"([=<>≤≥]?)\s*({NUM})", p)) and float(m[2]) <= 1:
        a, b = interval(m[2])
        if m[1] in ("<", "≤"):
            a, b = 0, float(m[2])
        if m[1] in (">", "≥"):
            a, b = float(m[2]), 1
        a, b = max(a, 0), min(b, 1)
        low, high = float(chdtrc(d, hi)), float(chdtrc(d, lo))
        result.update(p=p, p_bounds=[a, b], tail=[low, high])
        if not high:
            result["tail"] = [0.0, 1e-300]
        if disjoint([a, b], [low, high]) and (
            b < 0.05 <= low or high < 0.05 <= a or high * 10 < a or b * 10 < low
        ):
            result["flags"].append("H2")
    if "i" in result and printed[0] > 0:
        result["implied_df_bounds"] = [
            max(0, lo * (1 - printed[1] / 100)),
            hi * (1 - printed[0] / 100),
        ]
    if "i" in result or "p" in result:
        return result


def clauses(s):
    """Only punctuation may separate matched tokens. Never bridge a sentence or outcome."""
    s = normal(s)
    for sentence in re.split(r"\.(?=\s|$)|[!?]", s):
        if re.search(
            AMBIG + r"|Tukey|REML.based|generalized I2|variance.based I2",
            sentence,
            re.IGNORECASE,
        ):
            continue
        groups = []
        for token in PAIR.finditer(sentence):
            if not groups or not re.fullmatch(
                r"[\s,;:()\[\]]{0,12}", sentence[groups[-1][-1].end() : token.start()]
            ):
                groups.append([])
            groups[-1].append(token)
        for tokens in groups:
            fields = {}
            for t in tokens:
                for key, value in t.groupdict().items():
                    if value is not None:
                        fields.setdefault(
                            {"inner": "df", "post": "df", "count": "k"}.get(key, key),
                            [],
                        ).append(value)
            if "q" not in fields or any(len(v) > 1 for v in fields.values()):
                continue
            if "i" not in fields and not (
                re.search(r"heterogen|cochran", sentence, re.IGNORECASE)
                or re.search(r"\bQ\b", sentence)
            ):
                continue
            if (
                "p" in fields
                and tokens[0].group("p")
                and not re.search(r"p_?q", tokens[0][0], re.IGNORECASE)
            ):
                fields.pop("p")
            if r := heterogeneity(**{k: v[0] for k, v in fields.items()}):
                yield dict(r, clause=sentence[tokens[0].start() : tokens[-1].end()])


def grid(table):
    """Expand multi-tier headings. Body spans retain no value in covered cells."""
    rows = table.findall("./thead/tr")
    body = table.findall("./tbody/tr") or table.findall("tr")
    if not rows and body:
        rows, body = body[:1], body[1:]

    def expand(rows):
        occupied = {}
        for y, row in enumerate(rows):
            x = 0
            for cell in row:
                if cell.tag not in ("th", "td"):
                    continue
                while (x, y) in occupied:
                    x += 1
                a, b = cell.get("colspan", "1"), cell.get("rowspan", "1")
                if (
                    not a.isdigit()
                    or not b.isdigit()
                    or not 1 <= int(a) * int(b) <= 512
                ):
                    return []
                for dx in range(int(a)):
                    for dy in range(int(b)):
                        occupied[x + dx, y + dy] = text(cell) if not (dx or dy) else ""
                x += int(a)
        width = max((x + 1 for x, y in occupied), default=0)
        if width > 256:
            return []
        return [
            [occupied.get((x, y), "") for x in range(width)] for y in range(len(rows))
        ]

    heads = expand(rows)
    return (
        [next((v for v in reversed(col) if v), "") for col in zip(*heads)],
        expand(body),
    )


def table_stats(headers, rows):
    fields = {}
    for j, h in enumerate(headers):
        h = re.sub(r"[\s.,%()_-]", "", h.lower())
        if re.fullmatch(
            r"(?:cochran(?:e|[’\x27]s)?|heterogeneity)?(?:q|chi2|χ2)(?:value|statistic|test)?(?:df)?",
            h,
        ):
            fields[j] = "q"
        elif h in ("i2", "i2statistic"):
            fields[j] = "i"
        elif h in ("df", "degreesoffreedom"):
            fields[j] = "df"
        elif re.fullmatch(
            "k(?:value)?|(?:noof|numbers?of|n)?(?:analyzed)?(?:studies|trials|study)n?",
            h,
        ):
            fields[j] = "k"
        elif h in (
            "p",
            "pvalue",
            "pq",
            "pheterogeneity",
            "phet",
            "pvalueforcochran’sq",
        ):
            fields[j] = "p"
    if list(fields.values()).count("q") != 1:
        return
    qcol = next(j for j, v in fields.items() if v == "q")
    # Some headings called Cochran Q actually contain only p-values.
    if any(re.match("[<>≤≥]", r[qcol]) for r in rows if len(r) == len(headers)):
        return
    if any(list(fields.values()).count(x) > 1 for x in ("i", "k", "df")):
        return
    for idx, row in enumerate(rows, 1):
        if len(row) != len(headers) or re.search(AMBIG, " ".join(row), re.IGNORECASE):
            continue
        args = {v: row[j].rstrip("%").strip() for j, v in fields.items() if v != "p"}
        for key in ("df", "k"):
            if not args.get(key, "").isdigit():
                args.pop(key, None)
        for j, v in fields.items():
            if (
                v == "p"
                and j > qcol
                and all(fields.get(t) in ("i", "df") for t in range(qcol + 1, j))
            ):
                args["p"] = row[j]
        m = re.fullmatch(rf"({NUM})\s*\((\d+)\)", args["q"])
        if m and "df" in headers[qcol].lower():
            args.update(q=m[1], df=m[2])
        inline = re.fullmatch(
            rf"Q\s*\((\d+)\)\s*=\s*({NUM})(?:,\s*p\s*([=<>≤≥]\s*{NUM}))?",
            args["q"],
            re.IGNORECASE,
        )
        if inline:
            args.update(q=inline[2], df=inline[1], p=inline[3])
        if not any(v in fields.values() for v in ["i", "df"]) and not re.search(
            r"heterogen|cochran|p\s*\(Q\)", " ".join(headers), re.IGNORECASE
        ):
            continue
        if r := heterogeneity(**args):
            yield dict(r, row=idx, cells=row, headers=headers)


def outcome_blocks(headers, rows, body, caption):
    """Recognize separate named outcomes only with independent narrative k and CI."""
    if not re.match(r"author|study|trial", headers[0], re.IGNORECASE) or not re.match(
        r"(OR|RR|HR|MD)\b", headers[-1]
    ):
        return
    if sum(row[0].lower().startswith("pooled") for row in rows) < 2:
        return
    if re.search(
        r"subgroup|stratif|subtotal|overall|interaction|sensitivity",
        " ".join([caption, *(row[0] for row in rows)]),
        re.IGNORECASE,
    ):
        return
    paragraphs = [
        text(p)
        for p in body.iter("p")
        if p.find(".//table-wrap") is None
        and next(p.iterancestors("table-wrap"), None) is None
    ]
    iv = any(
        re.search("inverse.variance", p, re.IGNORECASE)
        and re.search("DerSimonian", p, re.IGNORECASE)
        for p in paragraphs
    )
    words = [
        "zero",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
    ]
    block = []
    for row in rows:
        if not any(row):
            continue
        block.append(row)
        if not row[0].lower().startswith("pooled"):
            continue
        heading, *values = block
        block = []
        if any(heading[1:]) or len(values) < 3:
            continue
        summary = re.fullmatch(rf"({NUM})\s*\(({NUM})\s*[,-]\s*({NUM})\)", row[-1])
        if not summary:
            continue
        measure = headers[-1].split()[0]
        match = rf"pooled {measure}s?\b[^\d.]{{0,32}}{re.escape(summary[1])}\s*\(95% CI:?\s*{re.escape(summary[2])}\s*[,-]\s*{re.escape(summary[3])}\)"
        sources = [p for p in paragraphs if re.search(match, p, re.IGNORECASE)]
        if len(sources) != 1:
            continue
        counts = re.findall(
            r"\b(\d+|" + "|".join(words) + r") studies\b", sources[0].lower()
        )
        if not counts:
            continue
        k = int(counts[0]) if counts[0].isdigit() else words.index(counts[0])
        if k != len(values) - 1:
            continue
        label = heading[0]
        if result := forest(
            headers,
            values,
            f"{caption} {label} k={k}" + (" inverse variance" if iv else ""),
        ):
            yield dict(result, outcome=label, source=sources[0][:650])


def linked_summary(headers, rows, body, loc, caption):
    """Allow a pooled point in prose with a unique table link, measure and k."""
    if not headers[0].lower().startswith(("study", "author", "ref")) or not any(
        "weight" in h.lower() for h in headers
    ):
        return
    if any(
        not row
        or not row[0]
        or re.search(r"total|pooled|overall|subgroup", row[0], re.IGNORECASE)
        for row in rows
    ):
        return
    matches = [
        (i, h) for i, h in enumerate(headers) if h in {"OR", "RR", "MD", "SMD", "HR"}
    ]
    if len(matches) != 1:
        return
    j, measure = matches[0]
    links = [
        x for x in body.iter("xref") if x.get("rid") == loc and x.getparent().tag == "p"
    ]
    if len(links) != 1:
        return
    p = links[0].getparent()
    if len(p.findall('.//xref[@ref-type="table"]')) != 1:
        return
    source = text(p)
    if re.search(
        r"subgroup|subset|sensitivity|excluded|stratif", source, re.IGNORECASE
    ):
        return
    sizes = re.findall(r"\b(\d+) studies\b", source, re.IGNORECASE)
    points = re.findall(
        rf"\b(?:summary|pooled) {measure}\s*=\s*({SIGNED})(?=,|\s|$)",
        source,
        re.IGNORECASE,
    )
    if sizes != [str(len(rows))] or len(points) != 1:
        return
    summary = [""] * len(headers)
    summary[0] = f"Pooled k={sizes[0]}"
    summary[j] = points[0]
    if result := forest(headers, [*rows, summary], caption):
        yield dict(result, source=source, summary_source="linked text")


def scan(tree):
    body = tree.find("body")
    if body is None:
        return
    for idx, table in enumerate(tree.iter("table"), 1):
        head = text(table.find("thead")) or text(table.find(".//tr"))
        if not re.search(
            "Q|χ|Chi|weight|study|author|trial|reference|I2|effect", head, re.IGNORECASE
        ):
            continue
        wrap = next(table.iterancestors("table-wrap"), table)
        caption = text(wrap.find("caption"))
        loc = wrap.get("id") or f"table{idx}"
        if re.search(
            AMBIG + r"|REML.based|generalized I2|variance.based I2",
            caption + " " + head,
            re.IGNORECASE,
        ):
            continue
        headers, rows = grid(table)
        if not headers or not rows:
            continue
        for r in table_stats(headers, rows):
            yield dict(r, location=loc)
        if not any(
            re.fullmatch(r"Q\s*(?:value|statistic)?\s*\(df\)", h, re.IGNORECASE)
            for h in headers
        ):
            for n, row in enumerate(rows, 1):
                for j, cell in enumerate(row, 1):
                    if "Q" in cell and re.search(
                        r"I\s*2|heterogen", cell, re.IGNORECASE
                    ):
                        for r in clauses(cell):
                            yield dict(r, location=loc, row=n, column=j)
        if (
            len(table.findall("./tbody")) <= 1
            and not any(
                c.get("colspan", "1") != "1" or c.get("rowspan", "1") != "1"
                for c in table.iter("td")
            )
            and (r := forest(headers, rows, caption))
        ):
            yield dict(r, location=loc)
        for pool in linked_summary(headers, rows, body, loc, caption):
            yield dict(pool, location=loc)
        for pool in outcome_blocks(headers, rows, body, caption):
            yield dict(pool, location=loc)
    for n, para in enumerate(body.iter("p"), 1):
        if (
            next(para.iterancestors("table-wrap", "table", "fig", "ref-list"), None)
            is not None
        ):
            continue
        sections = [text(sec.find("title")) for sec in para.iterancestors("sec")]
        if sections and not any(
            re.search(
                "result|finding|outcome|effect|heterogen|meta.analysis|synthesis",
                s,
                re.IGNORECASE,
            )
            for s in sections
        ):
            continue
        s = (
            "".join(
                para.xpath(
                    ".//text()[not(ancestor::fig or ancestor::table-wrap or ancestor::table or ancestor::ref-list)]"
                )
            )
            if para.find(".//fig") is not None or para.find(".//table-wrap") is not None
            else "".join(para.itertext())
        )
        if not re.search(r"\bQ\b|χ|Chi\s*[²2]", s, re.IGNORECASE):
            continue
        for r in clauses(s):
            yield dict(r, location=f"body p{n}", sections=sections)


def run():
    start = datetime.now(UTC).isoformat()
    stamp = time.monotonic()
    inv = json.loads((OUT / "inventory.json").read_bytes())
    fresh = json.loads((OUT / "fresh.json").read_bytes())
    assert not fresh.keys() & inv.keys()
    inv.update(
        {pid: str((OUT / f"xml/{pid}.xml.gz").relative_to(ROOT)) for pid in fresh}
    )
    items = []
    hashes = {}
    failed = {}
    for pid, path in inv.items():
        try:
            raw = (ROOT / path).read_bytes()
            if path.endswith(".gz"):
                raw = gzip.decompress(raw)
            tree = ET.fromstring(
                raw, ET.XMLParser(resolve_entities=False, no_network=True)
            )
            if not any(
                text(x).removeprefix("PMC") == pid[3:]
                for x in tree.findall("front/article-meta/article-id")
                if x.get("pub-id-type") in ("pmcid", "pmc", "pmcaid")
            ):
                raise ValueError("identity")
            hashes[pid] = hashlib.sha256(raw).hexdigest()
            items.extend(dict(pid=pid, **r) for r in scan(tree))
        except (OSError, ET.XMLSyntaxError, ValueError) as e:
            failed[pid] = str(e)
    candidates = [r for r in items if r["flags"]]
    stats = {
        "start": start,
        "finish": datetime.now(UTC).isoformat(),
        "seconds": time.monotonic() - stamp,
        "papers": len(inv) - len(failed),
        "fresh": len(fresh),
        "failures": failed,
        "items": len(items),
        "tested_papers": len({r["pid"] for r in items}),
        "eligible": Counter(
            key
            for r in items
            for key in ("i", "p", "hull", "weights", "fits")
            if key in r
        ),
        "candidate_items": len(candidates),
        "flags": Counter(flag for r in candidates for flag in r["flags"]),
        "papers_flagged": Counter(r["pid"] for r in candidates),
    }
    for name, obj in [
        ("stats", stats),
        ("hashes", hashes),
        ("items", items),
        ("candidates", candidates),
    ]:
        (OUT / (name + ".json")).write_text(
            json.dumps(obj, indent=1, ensure_ascii=False, allow_nan=False)
        )
    print(stats)


def iv_fits(y, v):
    """Point refits. The impossibility certificate below does not depend on an optimizer."""
    y, v = np.array(y), np.array(v)

    def mean(w):
        return w @ y / w.sum()

    w = 1 / v
    q = w @ (y - mean(w)) ** 2
    dl = max(0.0, (q - len(y) + 1) / (w.sum() - w @ w / w.sum()))

    def score(t):
        w = 1 / (v + t)
        return (w**2) @ (y - mean(w)) ** 2 - w.sum() + w @ w / w.sum()

    def objective(t):
        w = 1 / (v + t)
        return np.log(v + t).sum() + np.log(w.sum()) + w @ (y - mean(w)) ** 2

    # Compare the boundary with interior local minima of -2 log L_R.
    ts = np.r_[0, np.geomspace(v.min() * 1e-10, 10 * (np.ptp(y) ** 2 + v.max()), 180)]
    roots = [
        brentq(score, a, b, xtol=1e-18)
        for a, b in itertools.pairwise(ts)
        if score(a) > 0 >= score(b)
    ]
    reml = min([0.0, *roots], key=objective)
    return {
        model: {
            "point": float(mean(1 / (v + t))),
            "se": float(1 / math.sqrt(sum(1 / (v + t)))),
            "tau2": float(t),
        }
        for model, t in [("FE", 0.0), ("DL", dl), ("REML", reml)]
    }


def event_fits(events, measure):
    """Uncorrected 2x2 tables. MH variance uses Robins–Breslow–Greenland for OR."""
    a, n, c, m = np.array(events, dtype=float).T
    b, d = n - a, m - c
    if min(a.min(), b.min(), c.min(), d.min()) <= 0:
        return
    total = n + m
    if measure == "OR":
        y = np.log(a * d / (b * c))
        v = 1 / a + 1 / b + 1 / c + 1 / d
        r, s = a * d / total, b * c / total
        p, h = (a + d) / total, (b + c) / total
        R, S = r.sum(), s.sum()
        var = (p @ r / R**2 + (p @ s + h @ r) / (R * S) + h @ s / S**2) / 2
    elif measure == "RR":
        y = np.log((a / n) / (c / m))
        v = 1 / a + 1 / c - 1 / n - 1 / m
        R, S = sum(a * m / total), sum(c * n / total)
        var = sum((n * m * (a + c) - a * c * total) / total**2) / (R * S)
    else:
        return
    mh = {"point": float(math.log(R / S)), "se": math.sqrt(var)}
    return y, v, mh


def envelope(ylo, yhi, vlo, vhi):
    """Enclose every IV mean for every tau² >= 0, not just FE/DL/REML.

    Set u=tau²/(scale+tau²). Scaled weights are reciprocal affine in u.
    Bound each on each slab, then bound the ratio after centering at min y.
    """
    scale = np.median(vlo)
    u = np.linspace(0, 1, 257)[:, None]
    a = 1 / (vhi * (1 - u) + u * scale)
    b = 1 / (vlo * (1 - u) + u * scale)
    low, high = np.minimum(a[1:], a[:-1]), np.maximum(b[1:], b[:-1])
    base = ylo.min()
    return [
        float(base + min((low @ (ylo - base)) / high.sum(1))),
        float(base + max((high @ (yhi - base)) / low.sum(1))),
    ]


def reconstruct(measure, studies, pooled, events=None, wald=False, iv_only=False):
    ratio = measure in ("OR", "RR", "HR")

    def bounds(s):
        l, h = interval(s)
        if ratio and l <= 0:
            raise ValueError
        return (math.log(l), math.log(h)) if ratio else (l, h)

    try:
        target = bounds(pooled[0])
        if events:
            data = event_fits(events, measure)
            if data is None:
                return
            y, v, mh = data
            ylo = yhi = y
            vlo = vhi = v
        else:
            if any(len(row) != 3 for row in studies):
                return
            # Without the 2x2 tables MH cannot be excluded for binary ratios.
            if measure in ("OR", "RR") and not iv_only:
                return
            ylo, yhi = np.array([bounds(row[0]) for row in studies]).T
            a, b = np.array([bounds(row[1]) for row in studies]).T
            c, d = np.array([bounds(row[2]) for row in studies]).T
            if (
                np.any(c <= b)
                or np.any(yhi < (a + c) / 2 - 1e-12)
                or np.any(ylo > (b + d) / 2 + 1e-12)
            ):
                return
            # Include the conventional rounded critical value as well as the exact quantile.
            vlo, vhi = ((c - b) / 3.92) ** 2, ((d - a) / (2 * Z)) ** 2
            pts = np.array(studies, dtype=float)
            y, l, h = (np.log(pts) if ratio else pts).T
            v = ((h - l) / (2 * Z)) ** 2
            mh = None
        fits = iv_fits(y, v)
        if mh:
            fits["MH"] = mh
        iv = envelope(ylo, yhi, vlo, vhi)
        bad = disjoint(target, iv) and (not mh or disjoint(target, [mh["point"]] * 2))
        sig = False
        if wald and len(pooled) == 3:
            # Even the smallest possible IV SE (fixed effects) cannot support this direction.
            cutoff = 1.959 / math.sqrt(sum(1 / vlo))
            for sign in (1, -1):
                limit = bounds(pooled[1] if sign == 1 else pooled[2])
                if (
                    min(sign * x for x in limit) > 0
                    and max(sign * x for x in iv) < cutoff - 1e-12
                    and (not mh or sign * mh["point"] < 1.959 * mh["se"] - 1e-12)
                ):
                    sig = True
        return {
            "fits": fits,
            "iv_bounds": iv,
            "scale": "log" if ratio else "natural",
            "point_disjoint": bad,
            "significance_disjoint": sig,
        }
    except (ValueError, OverflowError, ZeroDivisionError):
        return


def forest(headers, rows, caption):
    """One complete comparison with a terminal summary and independent count."""
    if len(rows) < 3 or any(len(row) != len(headers) for row in rows):
        return
    context = " ".join([caption, *headers, *(r[0] for r in rows)])
    if re.search(
        r"subgroup|subtotal|exclud|not estimable|partial|selected|adjusted|dose.response|network|bayes|sensitivity|indirect|leave.one|multilevel|prediction",
        context,
        re.IGNORECASE,
    ):
        return
    if not re.search(
        r"study|studies|author|trial|references?", headers[0], re.IGNORECASE
    ):
        return
    if not re.match(r"^(?:pooled|overall|total)\b", rows[-1][0], re.IGNORECASE):
        return
    labels = [r[0] for r in rows[:-1]]
    if (
        not all(labels)
        or len(set(labels)) != len(labels)
        or any(
            re.search(r"overall|total|pooled|combined|summary|^other", s, re.IGNORECASE)
            for s in labels
        )
    ):
        return
    counts = re.findall(
        r"\bk\s*=\s*(\d+)|\b(\d+)\s+(?:studies|trials)\b",
        caption + " " + rows[-1][0],
        re.IGNORECASE,
    )
    if not counts or any(int(a or b) != len(labels) for a, b in counts):
        return
    types = [
        (j, m[1].upper())
        for j, h in enumerate(headers)
        if (m := re.match(r"^(OR|RR|HR|MD|SMD|effect|estimate)\b", h, re.IGNORECASE))
    ]
    if len(types) != 1:
        return
    col, measure = types[0]
    ci = next(
        (
            i
            for i, h in enumerate(headers)
            if re.fullmatch(r"95\s*%\s*CI", h, re.IGNORECASE)
        ),
        None,
    )
    effects = []
    for row in rows:
        s = (row[col] + (" " + row[ci] if ci is not None else "")).strip()
        m = re.fullmatch(
            rf"({SIGNED})(?:\s*[\[(]?\s*({SIGNED})\s*(?:,|to|-)\s*({SIGNED})\s*[\])]?)?",
            s,
        )
        if not m and not s.strip():
            effects.append([])
            continue
        if not m:
            return
        effects.append([x for x in m.groups() if x is not None])
    events = []
    event_cols = [
        i
        for i, h in enumerate(headers)
        if re.search(r"events?\s*/\s*(?:total|n)|e[12]/n[12]", h, re.IGNORECASE)
    ]
    if event_cols:
        if len(event_cols) != 2:
            return
        for r in rows[:-1]:
            pair = [re.fullmatch(r"(\d+)\s*/\s*(\d+)", r[j]) for j in event_cols]
            if not all(pair):
                return
            events.append([int(n) for p in pair for n in p.groups()])
        data = event_fits(events, measure)
        if data is None:
            return
        for val, row in zip(data[0], effects):
            if not row:
                row.append(format(math.exp(val), ".14f"))
            if disjoint(interval(row[0]), [math.exp(val)] * 2):
                return
    if not all(effects):
        return
    studies, pooled = effects[:-1], effects[-1]
    limits = [interval(s[0]) for s in studies]
    hull = [min(x[0] for x in limits), max(x[1] for x in limits)]
    if measure in ("RR", "HR", "OR") and min(float(x[0]) for x in effects) <= 0:
        return
    flags = []
    if disjoint(hull, interval(pooled[0])):
        flags.append("H3-hull")
    result = {"headers": headers, "rows": rows, "hull": hull, "flags": flags}
    weights = [
        j
        for j, h in enumerate(headers)
        if re.fullmatch(r"(?:weight\s*\(?%\)?|%\s*weight)", h, re.IGNORECASE)
    ]
    if len(weights) == 1:
        vals = [row[weights[0]].rstrip("%").strip() for row in rows[:-1]]
        if all(re.fullmatch(NUM, s) and float(s) > 0 for s in vals):
            sums = [sum(c) for c in zip(*map(interval, vals))]
            result.update(weights=vals, sum_bounds=sums)
            if disjoint(sums, [100, 100]):
                flags.append("H3-weight")
    wald = bool(re.search(r"\bWald\b", context, re.IGNORECASE)) and not re.search(
        "HKSJ|Hartung|Knapp", context, re.IGNORECASE
    )
    if not events and not re.search(r"95\s*%\s*CI", context, re.IGNORECASE):
        return result
    if r := reconstruct(
        measure,
        studies,
        pooled,
        events,
        wald,
        bool(re.search(r"inverse.variance|\bIV\b", context, re.IGNORECASE)),
    ):
        result.update(r)
        if r["point_disjoint"] or r["significance_disjoint"]:
            flags.append("H3-refit")
    return result


if __name__ == "__main__":
    run()
