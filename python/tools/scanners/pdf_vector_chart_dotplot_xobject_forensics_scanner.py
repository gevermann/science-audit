"""Within-paper vector geometry screening. Raw correspondences require manual review.
Run from project root with extract, scan, or replay and a worker count.
Coordinates in unrotated PDF points, one-based pages.
"""

import json
import marshal
import multiprocessing as mp
import os
import re
import resource
import signal
import sys
import time
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import combinations
from math import hypot, sqrt
from pathlib import Path
from statistics import correlation, mean, median, quantiles, stdev

import pymupdf as pdf

D = Path("data/sweeps/pdf_vector_chart_xobject_w35")
CACHE = D / "paths"
PDF_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    IndexError,
    TypeError,
    EOFError,
    MemoryError,
    ArithmeticError,
)
pdf.TOOLS.mupdf_display_errors(False)
pdf.TOOLS.mupdf_display_warnings(False)


def timeout(*_):
    raise TimeoutError("page budget")


def limit():
    signal.signal(signal.SIGALRM, timeout)
    resource.setrlimit(resource.RLIMIT_AS, (1600 << 20, resource.RLIM_INFINITY))


def compact(page):
    paths = page.get_cdrawings()
    if len(paths) > 80000 or sum(len(p["items"]) for p in paths) > 250000:
        raise ValueError("path cap")
    if len(paths) < 2:
        return []
    out = []
    for p in paths:
        a, b, c, d = p["rect"]
        if c - a < 0.25 and d - b < 0.25:
            continue
        items = p["items"]
        if (
            len(items) == 4
            and items[0][0] == "c"
            and max(c - a, d - b) <= 12
            and all(i[0] == "c" for i in items)
            and items[0][1] == items[-1][-1]
        ):
            items = [("dot",)]
        out.append((p["rect"], p.get("fill") is not None, p["type"] != "f", items))
    if len(out) < 4 and not any(len(x[-1]) >= 5 for x in out):
        return []
    return out


def extract(row):
    dest = CACHE / row["sha"]
    if dest.exists():
        return json.loads(dest.with_suffix(".json").read_text())
    report = {"sha": row["sha"], "pages": 0, "errors": [], "vectors": 0}
    try:
        signal.alarm(10)
        with pdf.open(row["path"]) as doc, dest.with_suffix(".part").open("wb") as f:
            report["pages"] = len(doc)
            for i in range(len(doc)):
                try:
                    signal.alarm(5)
                    q = compact(doc[i])
                    if q:
                        buf = marshal.dumps((i + 1, q))
                        f.write(buf)
                        report["vectors"] += 1
                except PDF_ERRORS as e:
                    report["errors"].append([i + 1, type(e).__name__, str(e)[:90]])
                finally:
                    signal.alarm(0)
                if len(report["errors"]) >= 10:
                    report["stopped"] = i + 1
                    break
        dest.with_suffix(".json").write_text(json.dumps(report))
        dest.with_suffix(".part").replace(dest)
    except PDF_ERRORS as e:
        report["error"] = str(e)[:140]
    finally:
        signal.alarm(0)
    return report


def isolated_extract(row):
    """Keep a native failure from stranding an outstanding Pool result forever."""
    dest = CACHE / row["sha"]
    if dest.exists():
        return extract(row)
    child = os.fork()
    if child == 0:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        try:
            report = extract(row)
            if not dest.exists():
                dest.with_suffix(".json").write_text(json.dumps(report))
        finally:
            os._exit(0)
    try:
        signal.alarm(120)
        _, status = os.waitpid(child, 0)
    except TimeoutError:
        os.kill(child, signal.SIGKILL)
        _, status = os.waitpid(child, 0)
    finally:
        signal.alarm(0)
    meta = dest.with_suffix(".json")
    if status or not meta.exists():
        return {
            "sha": row["sha"],
            "pages": 0,
            "vectors": 0,
            "errors": [],
            "error": f"native process status {status}",
        }
    return json.loads(meta.read_text())


def batch(stage, worker, n):
    CACHE.mkdir(exist_ok=True)
    rows = json.loads((D / "manifest.json").read_text())
    rows = list({r["sha"]: r for r in rows}.values())
    start = time.time()
    with (
        mp.get_context("fork").Pool(n, initializer=limit, maxtasksperchild=100) as pool,
        (D / (stage + ".jsonl")).open("w") as f,
    ):
        for j, result in enumerate(pool.imap_unordered(worker, rows), 1):
            f.write(json.dumps(result) + "\n")
            if j % 100 == 0:
                f.flush()
                print(
                    j,
                    round(time.time() - start, 2),
                    round(j / (time.time() - start), 2),
                    flush=True,
                )
    print("done", j, start, time.time(), flush=True)


def norm(values):
    a = min(values)
    s = max(values) - a
    return [(v - a) / s if s else 0.0 for v in values]


def continuous(y):
    if (
        len(y) < 8
        or max(y) - min(y) < 3
        or len({round(z, 2) for z in y}) < max(8, 0.65 * len(y))
    ):
        return False
    a = norm(y)
    # Reject values lying on a small common integer lattice in any affine units.
    return not any(
        all(abs(v * k - round(v * k)) < 0.006 for v in a) for k in range(7, 151)
    )


def inside(box, x, y, t=0.8):
    a, b, c, d = box
    return a - t <= x <= c + t and b - t <= y <= d + t


def area(b):
    return (b[2] - b[0]) * (b[3] - b[1])


def geometry(q):
    boxes, rects, h, v = set(), set(), set(), set()
    dots = defaultdict(dict)
    traces = []

    def addrect(r):
        a, b, c, d = r
        if c - a >= 32 and d - b >= 25:
            boxes.add(r)
        if 4 < c - a < 100 and d - b > 4:
            rects.add(r)

    for r, filled, stroke, items in q:
        a, b, c, d = r
        w, t = c - a, d - b
        if not items:
            continue
        op = items[0][0]
        if op in ("qu", "re") and len(items) == 1:
            addrect(r)
        if (
            0.7 <= min(w, t)
            and max(w, t) <= 11
            and 0.77 < w / t < 1.3
            and (
                op == "dot"
                or (op in ("re", "qu") and filled)
                or (
                    3 <= len(items) <= 8
                    and op in ("c", "l")
                    and (filled or items[0][1] == items[-1][-1])
                )
            )
        ):
            x, y = (a + c) / 2, (b + d) / 2
            dots[round((w + t) * 2)][round(x, 3), round(y, 3)] = (x, y)
            continue
        if (
            op == "l"
            and 3 <= len(items) <= 4
            and min(w, t) > 4
            and all(
                i[0] == "l" and (i[1][0] == i[2][0] or i[1][1] == i[2][1])
                for i in items
            )
        ):
            addrect(r)
        if (
            len(items) >= 5
            and w >= 12
            and t >= 2
            and stroke
            and op == "l"
            and all(i[0] == "l" for i in items)
        ):
            points = [items[0][1]] + [i[2] for i in items]
            if (
                all(i[1] == p and i[2][0] >= p[0] for i, p in zip(items, points))
                and len({round(z[1], 2) for z in points}) >= 4
            ):
                xs, ys = zip(*points)
                if (
                    max(abs(u - z) for u, z in zip(norm(ys), norm(xs))) > 0.015
                    and max(abs(1 - u - z) for u, z in zip(norm(ys), norm(xs))) > 0.015
                ):
                    traces.append(points)
                    continue
        if len(items) > 5000:
            continue
        for i in items:
            if i[0] == "re":
                addrect(i[1])
            if i[0] != "l":
                continue
            (x, y), (u, z) = i[1:]
            if abs(y - z) < 0.12 and abs(u - x) > 1:
                h.add((min(x, u), y, max(x, u)))
            if abs(x - u) < 0.12 and abs(z - y) > 1:
                v.add((x, min(y, z), max(y, z)))
    index = defaultdict(list)
    for x, y, u in h:
        if u - x >= 32:
            index[round(x / 2), round(y / 2)].append((x, y, u))
    for x, b, d in v:
        if d - b >= 25:
            for l in range(round(x / 2) - 1, round(x / 2) + 2):
                for j in range(round(d / 2) - 1, round(d / 2) + 2):
                    for a, y, c in index[l, j]:
                        if abs(a - x) < 2 and abs(y - d) < 2:
                            boxes.add((x, b, c, y))
    kept = []
    for r in sorted(boxes, key=lambda x: (area(x), x)):
        if 0.25 < (r[2] - r[0]) / (r[3] - r[1]) < 6 and not any(
            max(abs(x - y) for x, y in zip(r, o)) < 2 for o in kept
        ):
            kept.append(r)
        if len(kept) > 180:
            raise ValueError("frame cap")
    return kept, dots, traces, sorted(rects), sorted(h), sorted(v)


def error_length(bar, h, v):
    a, y, c, _ = bar
    x = (a + c) / 2
    for u, b, d in v:
        if abs(u - x) > 0.65 or not b + 0.6 < y <= d + 0.35:
            continue
        if abs(d - y) > 0.35 and abs((b + d) / 2 - y) > 0.45:
            continue
        if any(
            abs(t - b) < 0.45 and abs((l + r) / 2 - u) < 0.5 and r - l <= c - a + 1
            for l, t, r in h
        ):
            # Two-sided whiskers may straddle a thick stroked bar top.
            # Their midpoint is independent of the fill rectangle edge.
            if d > y + 0.35:
                if not any(
                    abs(t - d) < 0.45
                    and abs((l + r) / 2 - u) < 0.5
                    and r - l <= c - a + 1
                    for l, t, r in h
                ):
                    continue
                return (d - b) / 2
            return y - b


def clean_scale(words, box):
    a, b, _c, d = box
    ticks = []
    for l, t, r, u, w, *_ in words:
        if (
            a - 32 < r <= a + 1
            and b - 4 < (t + u) / 2 < d + 4
            and re.fullmatch(r"\d+(?:\.\d+)?", w)
        ):
            ticks.append(((t + u) / 2, float(w)))
    ticks.sort(reverse=True)
    if (
        len(ticks) < 3
        or ticks[0][1] != 0
        or abs(ticks[0][0] - d) > 4
        or not ticks[-1][1]
    ):
        return False
    return all(
        abs(y - d + (d - ticks[-1][0]) * val / ticks[-1][1]) < 2 for y, val in ticks
    )


def contradictions(panel, words, h, v):
    box = panel["box"]
    bars = panel["bars"]
    if (
        len(bars) < 2
        or not clean_scale(words, box)
        or re.search(
            r"log|fold.change|geometric|inset|zoom", panel["label"], re.IGNORECASE
        )
    ):
        return []
    _a, b, _c, d = box
    samples = []
    hits = []
    for l, y, r, z in bars:
        dots = [(x, t, k) for x, t, k in panel["dots"] if l <= x <= r]
        if len(dots) < 4 or len(dots) > 60 or len({p[2] for p in dots}) != 1:
            return []
        radius = dots[0][2] / 8
        if any(not inside((l, b, r, d), x, t, -radius) for x, t, k in dots):
            return []
        if any(
            hypot(x - u, t - w) < 1.95 * radius
            for (x, t, _), (u, w, _) in combinations(dots, 2)
        ):
            return []
        vals = [d - t for x, t, k in dots]
        samples.append(vals)
        q1, _, q3 = quantiles(vals, n=4, method="inclusive")
        delta = min(abs(mean(vals) - (d - y)), abs(median(vals) - (d - y)))
        if delta > max(0.2 * (d - y), 0.1 * (d - b)):
            hits.append(
                {
                    "module": "V4",
                    "kind": "location",
                    "bar": l,
                    "height": d - y,
                    "mean": mean(vals),
                    "median": median(vals),
                    "sd": stdev(vals),
                    "sem": stdev(vals) / sqrt(len(vals)),
                    "iqr": q3 - q1,
                    "n": len(vals),
                    "delta": delta,
                }
            )
    if sum(map(len, samples)) != len(panel["dots"]):
        return []
    if len(bars) == 2:
        x1, x2 = [(l + r) / 2 for l, y, r, z in bars]
        for x, y, u in h:
            if (
                abs(x - x1) > 1
                or abs(u - x2) > 1
                or not b
                < y
                < min(min(t for _, t, _ in panel["dots"]), min(bar[1] for bar in bars))
                - 2
            ):
                continue
            if not all(
                any(
                    abs(t - y) < 1 and abs(k - l) < 1 and 1 < z - y < 10
                    for k, t, z in v
                )
                for l in (x1, x2)
            ):
                continue
            if not any(
                w in ("***", "p<0.001", "P<0.001")
                and abs((l + r - x1 - x2) / 2) < 4
                and 0 < y - (t + z) / 2 < 11
                for l, t, r, z, w, *_ in words
            ):
                continue
            from scipy.stats import mannwhitneyu, ttest_ind

            p = float(ttest_ind(*samples, equal_var=False).pvalue)
            m = float(mannwhitneyu(*samples, alternative="two-sided").pvalue)
            if p > 0.25 and m > 0.25:
                hits.append({"module": "V4", "kind": "bracket", "welch": p, "mwu": m})
            break
    return hits


def panels(page, q):
    frames, dots, lines, rects, h, v = geometry(q)
    if not frames or (
        not lines and len(rects) < 4 and sum(map(len, dots.values())) < 8
    ):
        return []
    out = []
    words = None
    for box in frames:
        if area(box) > 0.85 * page.rect.get_area() or any(
            inside(box, *p["box"][:2]) and inside(box, *p["box"][2:]) for p in out
        ):
            continue
        a, b, c, d = box
        groups = [
            [(x, y, k) for x, y in group.values() if inside(box, x, y)]
            for k, group in dots.items()
            if len(group) >= 4
        ]
        symbols = [p for g in groups for p in g]
        curves = [
            ps
            for ps in lines
            if inside(box, *ps[0])
            and inside(box, *ps[-1])
            and all(inside(box, *p) for p in ps)
        ]
        bars = []
        for r in rects:
            if (
                abs(r[3] - d) < 1
                and r[0] > a + 0.3
                and r[2] < c - 0.3
                and r[1] >= b
                and not any(abs(z[0] - r[0]) < 0.5 for z in bars)
            ):
                bars.append(r)
        if not curves and len(symbols) < 8 and len(bars) < 4:
            continue
        if words is None:
            words = page.get_text("words")
        local = [
            w
            for x, y, u, z, w, *_ in words
            if inside(box, (x + u) / 2, (y + z) / 2, 26) and re.search("[a-zA-Z]", w)
        ]
        label = " ".join(local)[:360]
        if not label or re.search(
            r"\b(?:inset|zoom|overview|legend|logo|watermark|schematic|enlarged)\b",
            label,
            re.IGNORECASE,
        ):
            continue
        ser = []
        for g in groups:
            if len(g) < 8 or len(g) > 8000:
                continue
            columns = []
            for x, y, k in sorted(g):
                if not columns or x - columns[-1][-1][0] > max(k * 0.5, 0.07 * (c - a)):
                    columns.append([])
                columns[-1].append((x, y))
            for ps in [sorted((x, y) for x, y, _ in g)] + (
                columns if len(columns) > 1 else []
            ):
                if continuous([p[1] for p in ps]):
                    ser.append(("dots", ps))
        for ps in curves:
            ser.append(("line", ps))
        errors = [error_length(r, h, v) for r in bars] if 4 <= len(bars) <= 100 else []
        if (
            errors
            and all(errors)
            and len({round(e, 2) for e in errors}) >= 3
            and len({round(r[1], 2) for r in bars}) >= 4
        ):
            ser.append(("bars", [(d - r[1], e) for r, e in zip(bars, errors)]))
        if len(bars) >= 12 and len({round(r[1], 2) for r in bars}) >= 8:
            ser.append(("profile", [((r[0] + r[2]) / 2, d - r[1]) for r in bars]))
        panel = {
            "page": page.number + 1,
            "box": box,
            "label": label,
            "dots": symbols,
            "bars": bars,
            "series": ser,
        }
        panel["flags"] = contradictions(panel, words, h, v)
        if ser or panel["flags"]:
            out.append(panel)
    return out


NUMBER = rb"[-+]?(?:\d*\.\d+|\d+\.?\d*)"
OPS = re.compile(
    rb"(?<!\S)(?:q|Q)(?=\s|$)|(" + rb"(?:" + NUMBER + rb"\s+){6})cm|/([^/\s]+)\s+Do\b"
)


def placements(page):
    """Resolve actual Do operators, including repeated calls under wrapper Forms."""
    forms = {
        (parent, name.encode()): (ref, box)
        for ref, name, parent, box in page.get_xobjects()
    }
    doc = page.parent
    found = []

    def walk(parent, buf, ctm, chain):
        stack = []
        for m in OPS.finditer(buf):
            if m[0] == b"q":
                stack.append(ctm)
            elif m[0] == b"Q":
                if stack:
                    ctm = stack.pop()
            elif m[1]:
                ctm = pdf.Matrix(*map(float, m[1].split())) * ctm
            elif (parent, m[2]) in forms:
                ref, rect = forms[parent, m[2]]
                if ref in chain or len(chain) > 8:
                    continue
                found.append((ref, tuple(pdf.Rect(rect) * ctm)))
                if len(found) > 1500:
                    return
                if any(k == ref for k, name in forms):
                    mat = re.findall(
                        NUMBER, doc.xref_get_key(ref, "Matrix")[1].encode()
                    )
                    matrix = (
                        pdf.Matrix(*map(float, mat))
                        if len(mat) == 6
                        else pdf.Matrix(1, 1)
                    )
                    walk(ref, doc.xref_stream(ref), matrix * ctm, chain + [ref])

    if forms:
        walk(0, page.read_contents(), page.transformation_matrix, [])
    return found


def shared(forms, panel, other):
    def nearby(p):
        a, b, c, d = p["box"]
        return [
            (ref, r)
            for ref, r in forms[p["page"]]
            if 0.75 * area(p["box"]) <= area(r) < 6 * area(p["box"])
            and inside(r, a, b, 3)
            and inside(r, c, d, 3)
        ]

    return sorted(
        {
            u
            for u, r in nearby(panel)
            for v, s in nearby(other)
            if u == v and (panel["page"] != other["page"] or r != s)
        }
    )


def agree(kind, a, b):
    x, y = zip(*a)
    u, v = zip(*b)
    if kind == "bars":
        r = correlation(x, u)
        e = correlation(y, v)
        if min(r, e) > 0.9999:
            return {"module": "V3", "r_bar": r, "r_error": e}
        return
    ys, vs = norm(y), norm(v)
    xs, us = norm(x), norm(u)

    def gap(p, q):
        return max(abs(l - r) for l, r in zip(p, q))

    if kind == "dots":
        dy = gap(sorted(ys), sorted(vs))
        if dy >= 0.002:
            return
        dxy = max(gap(xs, us), gap(ys, vs))
        # Near-tied x values can change order in rounded PDF operands. Certify
        # a complete one-to-one pairing. Never reuse a nearest neighbor.
        if dxy >= 0.002 and gap(xs, us) < 0.002:
            target = sorted(zip(us, vs))
            axis = [x for x, y in target]
            used = set()
            residual = 0.0
            for x0, y0 in zip(xs, ys):
                lo = bisect_left(axis, x0 - 0.002)
                hi = bisect_right(axis, x0 + 0.002)
                if hi - lo > 256:
                    break
                dist, j = min(
                    (
                        (max(abs(x0 - axis[i]), abs(y0 - target[i][1])), i)
                        for i in range(lo, hi)
                        if i not in used
                    ),
                    default=(1.0, -1),
                )
                if dist >= 0.002:
                    break
                used.add(j)
                residual = max(residual, dist)
            else:
                dxy = residual
        return {
            "module": "V2",
            "dy": dy,
            "dxy": dxy,
            "mode": "xy" if dxy < 0.002 else "y",
        }
    delta = max(gap(xs, us), gap(ys, vs))
    if delta < 0.001:
        return {"module": "V1" if kind == "profile" else "V3", "dxy": delta}


def matches(doc, charts):
    buckets = defaultdict(list)
    forms = {}
    out = []

    def info(p, ps):
        return {k: p[k] for k in ["page", "box", "label"]} | {"points": ps}

    for panel in charts:
        for flag in panel["flags"]:
            out.append(
                flag | {"left": info(panel, panel["dots"]), "bars": panel["bars"]}
            )
        for kind, ps in panel["series"]:
            key = kind, len(ps)
            for other, qs in buckets[key]:
                same = other is panel
                if same:
                    if kind != "dots" or not (
                        ps[-1][0] < qs[0][0] or qs[-1][0] < ps[0][0]
                    ):
                        continue
                elif other["label"] == panel["label"]:
                    continue
                elif panel["page"] == other["page"]:
                    overlapping = pdf.Rect(panel["box"]) & pdf.Rect(other["box"])
                    if overlapping.get_area() > 0.2 * min(
                        area(panel["box"]), area(other["box"])
                    ):
                        continue
                result = agree(kind, ps, qs)
                if not result:
                    continue
                if not same and result.get("dxy", 1) < 0.001 and kind != "profile":
                    for p in [panel, other]:
                        if p["page"] not in forms:
                            forms[p["page"]] = placements(doc[p["page"] - 1])
                    xrefs = shared(forms, panel, other)
                    if xrefs or len(ps) - (kind == "line") >= 12:
                        result["path_repeat"] = True
                        if xrefs:
                            result["xref"] = xrefs
                        if xrefs or kind == "line" and len(ps) >= 13:
                            result["module"] = "V1"
                out.append(
                    dict(
                        kind=kind,
                        n=len(ps),
                        left=info(other, qs),
                        right=info(panel, ps),
                        **result,
                    )
                )
                if len(out) >= 300:
                    raise ValueError("match cap")
            buckets[key].append((panel, ps))
    return out


def records(stream):
    while stream.peek(1):
        yield marshal.load(stream)


def scan(row, reader=records):
    dest = CACHE / row["sha"]
    result = {"sha": row["sha"], "charts": 0, "series": {}, "errors": [], "hits": []}
    try:
        signal.alarm(10)
        with pdf.open(row["path"]) as doc, dest.open("rb") as f:
            charts = []
            counts = defaultdict(int)
            for number, q in reader(f):
                try:
                    signal.alarm(5)
                    charts.extend(panels(doc[number - 1], q))
                except PDF_ERRORS as e:
                    result["errors"].append([number, type(e).__name__, str(e)[:100]])
                finally:
                    signal.alarm(0)
            result["charts"] = len(charts)
            for p in charts:
                for k, ps in p["series"]:
                    counts[k] += 1
            result["series"] = dict(counts)
            signal.alarm(12)
            result["hits"] = matches(doc, charts)
    except PDF_ERRORS as e:
        result["error"] = type(e).__name__ + str(e)[:120]
    finally:
        signal.alarm(0)
    return result


if __name__ == "__main__":
    stage = sys.argv[1]
    if stage not in ("extract", "scan", "replay"):
        raise SystemExit("use extract, scan, or replay followed by the worker count")
    batch(stage, isolated_extract if stage == "extract" else scan, int(sys.argv[2]))
