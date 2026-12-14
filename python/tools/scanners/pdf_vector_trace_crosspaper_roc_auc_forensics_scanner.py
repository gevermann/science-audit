"""Published PDF vector geometry. Candidate generator only, no database writes.

Coordinates are unrotated PDF points, one-based pages. Always inspect PDF and JATS.
The sweep driver uses the Wave 35 compact path representation with stroke colors.
"""

import hashlib
import itertools
import re
from collections import defaultdict
from math import fsum

import numpy as np

from tools.scanners import pdf_vector_chart_dotplot_xobject_forensics_scanner as w35

EXCLUDE = {
    "PMC6318225",
    "PMC10657428",
    "PMC4403443",
    "PMC11156895",
    "PMC6661302",
    "PMC9033787",
    "PMC6981194",
}
TOL = 0.002


def normalize(a):
    spans = np.ptp(a, axis=0)
    return (a - a.min(axis=0)) / np.where(spans, spans, 1)


def changes(v):
    v = v[np.abs(v) > 1e-5]
    return np.count_nonzero(v[1:] * v[:-1] < 0)


def irregular(p):
    """Require repeated reversals, changing slopes or a nonuniform staircase."""
    if len(p) < 10 or min(np.ptp(p, axis=0)) <= 0:
        return False
    x, y = np.diff(normalize(p), axis=0).T
    vertical = np.abs(x) < 1e-6
    horizontal = np.abs(y) < 1e-6
    if (vertical | horizontal).mean() > 0.93:
        steps = x[~vertical]
        jumps = y[~horizontal]
        return (
            len(jumps) >= 4
            and len(steps) >= 4
            and (
                np.std(steps) > 0.05 * np.mean(steps)
                or np.std(jumps) > 0.05 * np.mean(abs(jumps))
            )
        )
    if changes(y) >= 3:
        return True
    # Require oscillation in dy/dx even for a steadily rising time series.
    slopes = y[~vertical] / x[~vertical]
    if len(slopes) < 8:
        return False
    delta = np.diff(slopes)
    return changes(delta[abs(delta) > 0.04 * max(abs(slopes))]) >= 4


def paths(q):
    """Split at every pen lift. Cubic knots are measured separately from controls."""
    for rect, filled, color, items in q:
        if (
            not color
            or len(items) < 2
            or rect[2] - rect[0] < 12
            or rect[3] - rect[1] < 2
        ):
            continue
        knots = []
        controls = []
        for seg in items:
            valid = seg[0] in ("l", "c")
            if knots and (not valid or knots[-1] != seg[1]):
                yield knots, controls, color
                knots, controls = [], []
            if not valid:
                continue
            if not knots:
                knots.append(seg[1])
            if knots[-1] != seg[-1]:
                knots.append(seg[-1])
                controls.append(seg[2:-1])
        if knots:
            yield knots, controls, color


def series(q):
    for pts, controls, color in paths(q):
        if len(pts) < 3 or abs(pts[-1][0] - pts[0][0]) < 12:
            continue
        if pts[0][0] > pts[-1][0]:
            pts.reverse()
            controls = [s[::-1] for s in controls[::-1]]
        if any(b[0] < a[0] - 0.001 for a, b in itertools.pairwise(pts)):
            continue
        p = np.asarray(pts)
        lo = p.min(axis=0)
        hi = p.max(axis=0)
        if hi[1] - lo[1] < 2:
            continue
        yield {
            "kind": "trace",
            "p": p,
            "box": (*lo, *hi),
            "color": color,
            "controls": controls if any(controls) else None,
        }


def chart_series(frames, dots, rects, h, v, bar_min=5):
    for box in frames:
        a, b, c, d = box
        for group in dots.values():
            if len(group) < 10:
                continue
            ps = sorted(p for p in group.values() if w35.inside(box, *p))
            if len(ps) < 10:
                continue
            cols = [[]]
            for x, y in ps:
                if cols[-1] and x - cols[-1][-1][0] > 0.07 * (c - a):
                    cols.append([])
                cols[-1].append((x, y))
            for sub in [ps] + (cols if len(cols) > 1 else []):
                if len(sub) >= 10 and w35.continuous([y for x, y in sub]):
                    yield {"kind": "dots", "box": box, "p": np.asarray(sub)}
        bars = []
        for r in rects:
            if (
                abs(r[3] - d) < 1
                and r[0] > a + 0.3
                and r[2] < c - 0.3
                and b <= r[1] < d
                and (not bars or r[0] - bars[-1][0] > 0.5)
            ):
                e = w35.error_length(r, h, v)
                if e and e > 0:
                    bars.append((*r, e))
        if len(bars) >= bar_min and len({round(r[1], 2) for r in bars}) >= 3:
            yield {
                "kind": "bars",
                "box": box,
                "p": np.array([(d - r[1], r[4]) for r in bars]),
                "rects": bars,
            }


def canonical(s):
    p = s["p"]
    return p / p[:, 0].max() if s["kind"] == "bars" else normalize(p)


def signatures(s):
    z = canonical(s)
    if s["kind"] == "dots":
        z = np.sort(z, axis=0)
    # Stagger bins to reduce boundary loss. Always verify unsampled coordinates.
    i = np.linspace(0, len(z) - 1, min(10, len(z)), dtype=int)
    for offset in (0, 0.5):
        key = np.floor(z[i] * 16 + offset).astype("<i4").tobytes()
        yield s["kind"], len(z), offset, hashlib.blake2b(key, digest_size=12).digest()


def trace_match(a, b, i=0, j=0, n=None):
    n = n or min(len(a["p"]) - i, len(b["p"]) - j)
    if n < 10:
        return
    p = a["p"][i : i + n]
    q = b["p"][j : j + n]
    x, y = normalize(p), normalize(q)
    gap = float(abs(x - y).max())
    if gap >= TOL or not irregular(p) or not irregular(q):
        return
    if a.get("controls") or b.get("controls"):

        def coords(s, t, z):
            segs = (s.get("controls") or [()] * (len(s["p"]) - 1))[t : t + n - 1]
            return [len(v) for v in segs], (
                np.array([c for v in segs for c in v]).reshape(-1, 2) - z.min(axis=0)
            ) / np.ptp(z, axis=0)

        f, u = coords(a, i, p)
        g, v = coords(b, j, q)
        if f != g:
            return
        gap = max(gap, float(abs(u - v).max(initial=0)))
        if gap >= TOL:
            return
    u, v = np.diff(x[:, 1]), np.diff(y[:, 1])
    u -= u.mean()
    v -= v.mean()
    den = np.linalg.norm(u) * np.linalg.norm(v)
    if den and (r := float(u @ v / den)) > 0.999:
        return {"n": n, "offsets": [i, j], "residual": gap, "r_diff": min(r, 1.0)}


def match(a, b):
    if a["kind"] != b["kind"] or len(a["p"]) != len(b["p"]):
        return
    if a["kind"] == "trace":
        return trace_match(a, b)
    if a["kind"] == "dots":
        z = w35.agree("dots", a["p"], b["p"])
        if z and z["mode"] == "xy":
            return {"n": len(a["p"]), "residual": float(z["dxy"])}
    else:
        g = abs(canonical(a) - canonical(b)).max(axis=0)
        if max(g) < TOL:
            return {
                "n": len(a["p"]),
                "residual": float(max(g)),
                "bar_gap": float(g[0]),
                "error_gap": float(g[1]),
            }


def windows(p):
    """All ten-knot seeds including internal crops. Hash both coordinates."""
    w = np.lib.stride_tricks.sliding_window_view(p, 10, axis=0)
    span = np.ptp(w, axis=2)
    valid = np.flatnonzero((span[:, 0] > 0) & (span[:, 1] > 0))
    z = (w[valid] - w[valid].min(axis=2, keepdims=True)) / span[valid, :, None]
    for offset in (0, 0.5):
        hashes = (
            np.floor(z * 20 + offset)
            .astype("u1")
            .reshape(len(valid), 20)
            .view("V20")
            .ravel()
        )
        for k, t in zip(hashes, valid):
            yield (offset, bytes(k)), int(t)


def within(traces):
    buckets = defaultdict(list)
    full = defaultdict(list)
    for j, b in enumerate(traces):
        done = set()
        for key in signatures(b):
            for i in full[key]:
                if i in done:
                    continue
                a = traces[i]
                if z := match(a, b):
                    done.add(i)
                    yield i, j, z
            full[key].append(j)
        # Consolidate overlapping seeds on each diagonal of the alignment.
        runs = {}
        for key, t in windows(b["p"]):
            for i, u in buckets[key]:
                if i == j or i in done:
                    continue
                pair = i, u - t
                if pair not in runs:
                    runs[pair] = [u, t, 10]
                elif t >= runs[pair][1]:
                    start = runs[pair]
                    if t <= start[1] + start[2]:
                        start[2] = max(start[2], t - start[1] + 10)
                    elif start[2] == 10:
                        runs[pair] = [u, t, 10]
            if len(buckets[key]) < 32:
                buckets[key].append((j, t))
        for (i, _), (u, t, n) in sorted(runs.items(), key=lambda r: -r[1][2]):
            if i in done:
                continue
            if z := trace_match(traces[i], b, u, t, n):
                done.add(i)
                yield i, j, z


def distinct(a, b):
    def norm(s):
        return re.sub("[^a-z0-9]", "", (s or "").lower())

    if not a.get("pmc") or not b.get("pmc") or a["pmc"] == b["pmc"]:
        return False
    return not any(
        norm(a.get(k)) and norm(a.get(k)) == norm(b.get(k))
        for k in ("sha", "doi", "title")
    )


def cross(records):
    """Input (paper, series, locator) triples. Missing identity must be resolved in review."""
    index = defaultdict(list)
    for paper, b, loc in records:
        if (
            not paper.get("pmc")
            or len(b["p"]) < {"trace": 12, "dots": 10, "bars": 5}[b["kind"]]
        ):
            continue
        seen = set()
        for k in signatures(b):
            for other, a, ref in index[k]:
                if ref in seen or not distinct(paper, other):
                    continue
                seen.add(ref)
                if z := match(a, b):
                    yield ref, loc, z
            index[k].append((paper, b, loc))


CLAIM = re.compile(
    r"\b(?:AU(?:ROC|C)(?:\s*ROC)?|C[- ]?index)\b\s*(?:(?:of|was|is)\s*|[=:]\s*)?(?!\(\s*\d{2}(?:\.\d+)?\s*%)\(?\s*(0?\.\d{2,}|1\.0+|\d{2}(?:\.\d+)?\s*%)(?!\s*(?:c[il]\b|confidence))",
    re.IGNORECASE,
)


def claims(text):
    return [
        float(v.rstrip("%")) / (100 if "%" in v else 1) for v in CLAIM.findall(text)
    ]


def axis(ticks, lo, hi):
    """Resolve scale and direction from printed endpoints. Map by vector frame."""
    options = []
    for scale in (1, 100):
        for reverse in (False, True):
            support = []
            for pos, num in ticks:
                f = (pos - lo) / (hi - lo)
                if abs(num / scale - (1 - f if reverse else f)) < 0.12:
                    support.append(num / scale)
            if 0 in support and 1 in support:
                options.append((len(support), scale, reverse))
    options.sort(reverse=True)
    if options and (len(options) == 1 or options[0][0] > options[1][0]):
        return options[0][1:]


def tick_bounds(ticks, marks, bounds):
    """Use tick strokes only when the printed endpoint labels corroborate them."""
    lo, hi = bounds
    result = axis(ticks, lo, hi)
    if result is None:
        return
    scale, reverse = result
    anchors = []
    for bound, num in zip(bounds, (scale, 0) if reverse else (0, scale)):
        choices = [(abs(x - bound), x) for x, y in ticks if y == num]
        if not choices:
            return
        label = min(choices)[1]
        near = [
            (abs(x - label), x)
            for x in marks
            if abs(x - label) < 3 and abs(x - bound) < 0.125 * (hi - lo)
        ]
        anchors.append(min(near)[1] if near else bound)
    return (*result, *anchors)


def calibration(words, box, h=(), v=()):
    a, b, c, d = box
    xt, yt, xl, yl = [], [], [], []
    local = defaultdict(list)
    for l, t, r, bottom, s, block, line, *_ in words:
        x, y = (l + r) / 2, (t + bottom) / 2
        num = (
            float(s.rstrip("%")) if re.fullmatch(r"(?:\d+\.?\d*|\.\d+)%?", s) else None
        )
        if a - 6 <= x <= c + 6 and d < y < d + 42:
            if num is not None and y < d + 20:
                xt.append((x, num))
            xl.append(s)
        if a - 55 < x < a and b - 6 < y < d + 6:
            if num is not None and r > a - 24:
                yt.append((y, num))
            else:
                yl.append(s)
        if a - 4 < x < c + 8 and b - 14 < y < d + 4:
            local[block, line].append((l, y, s))
    xlab, ylab = (" ".join(z).lower().replace("ﬁ", "fi") for z in (xl, yl))
    if re.search(
        r"precision|recall|cumulative|incidence|failure|1\s*[-−]\s*s\(",
        xlab + " " + ylab,
    ):
        return
    if (
        not (
            sy := tick_bounds(
                yt, [y for l, y, r in h if abs(r - a) < 1 and r - l < 12], (b, d)
            )
        )
        or not sy[1]
    ):
        return
    info = {
        "box": box,
        "xlabel": xlab,
        "ylabel": ylab,
        "yscale": sy[0],
        "ticks": [xt, yt],
    }
    if re.search(r"\bsurvival\b", ylab) and re.search(
        r"time|days?|months?|years?|weeks?", xlab
    ):
        return info | {"kind": "km", "reverse": False}
    if not (
        0.68 < (c - a) / (d - b) < 1.47
        and re.search(r"specificity|false positive|\bfpr\b", xlab)
        and re.search(r"sensitivity|true positive|\btpr\b", ylab)
    ):
        return
    if not (
        sx := tick_bounds(
            xt, [x for x, t, u in v if abs(t - d) < 1 and u - t < 12], (a, c)
        )
    ):
        return
    spec = "specificity" in xlab and not re.search(
        r"(?:1(?:\.0+)?|100)\s*%?\s*[-–−]|false positive", xlab
    )
    legend = []
    for row in local.values():
        text = " ".join(t[2] for t in row)
        for value in claims(text):
            legend.append((value, row[0][0], row[0][1], text))
    return info | {
        "kind": "roc",
        "frame": box,
        "box": (sx[2], sy[2], sx[3], sy[3]),
        "reverse": bool(spec) ^ sx[1],
        "xscale": sx[0],
        "legend": legend,
    }


def trapezoid(p):
    return fsum(
        (float(y) + float(v)) * (float(u) - float(x)) * 0.5
        for (x, y), (u, v) in itertools.pairwise(p)
    )


def closure(info, traces, swatches=(), caption=""):
    a, b, c, d = info["box"]
    roc = info["kind"] == "roc"
    curves = []
    for i, s in enumerate(traces):
        if s.get("controls"):
            continue
        x, y = ((s["p"] - [a, d]) / [c - a, b - d]).T
        if info["reverse"]:
            x, y = 1 - x[::-1], y[::-1]
        if min(x.min(), y.min()) < -0.01 or max(x.max(), y.max()) > 1.01:
            continue
        if abs(x[0]) > 0.025 or abs(y[0] - (0 if roc else 1)) > 0.025:
            continue
        if roc:
            if (
                abs(x[-1] - 1) > 0.025
                or abs(y[-1] - 1) > 0.025
                or max(abs(x - y)) < 0.01
            ):
                continue
        elif (
            x[-1] < 0.35
            or y[-1] > 0.95
            or np.mean((abs(np.diff(x)) < 0.0001) | (abs(np.diff(y)) < 0.0001)) < 0.95
        ):
            continue
        curves.append((i, x, y, s["color"]))
    for i, x, y, color in curves:
        row = info | {"index": i, "curves": len(curves), "color": color, "flags": []}
        dy = np.diff(y)
        if roc:
            k = int(dy.argmin())
            auc = trapezoid(np.column_stack([x, y]))
            row.update(
                auc=auc,
                opposite_area=trapezoid(np.column_stack([1 - x[::-1], y[::-1]])),
            )
            if dy[k] < -0.02:
                row["flags"].append("ROC decrease")
            legend = info["legend"]
            source = None
            if len(curves) == 1 and len(legend) == 1:
                source = legend[0]
            elif len(curves) == 1 and not legend and len(vals := claims(caption)) == 1:
                source = (vals[0], None, None, caption)
            elif len(legend) == len(curves) and len({c[-1] for c in curves}) == len(
                curves
            ):
                paired = []
                for val, l, t, txt in legend:
                    colors = {
                        rgb
                        for r, h, rgb in swatches
                        if 0 <= l - r < 22 and abs(h - t) < 3
                    }
                    if len(colors) == 1:
                        paired.append((colors.pop(), (val, l, t, txt)))
                if len(paired) == len(curves) and set(dict(paired)) == {
                    c[-1] for c in curves
                }:
                    source = dict(paired)[color]
            if source:
                gap = abs(auc - source[0])
                row.update(printed=source[0], claim=source, delta=gap)
                if gap > 0.05 and not row["flags"]:
                    row["flags"].append("AUC gap")
        else:
            k = int(dy.argmax())
            if dy[k] > 0.03 and abs(x[k + 1] - x[k]) < 0.0001:
                row["flags"].append("KM increase")
        row.update(step=k, dy=float(dy[k]))
        yield row


def measure(page, q, bar_min=5):
    curves = list(series(q))
    entries = [s for s in curves if irregular(s["p"])]
    frames, dots, _, rects, h, v = w35.geometry(q)
    if frames:
        entries.extend(chart_series(frames, dots, rects, h, v, bar_min))
    checks = []
    if frames and curves:
        words = page.get_text("words")
        for box in frames:
            info = calibration(words, box, h, v)
            if not info:
                continue
            swatches = [
                (r[2], r[1], rgb)
                for r, _, rgb, items in q
                if rgb and 3 < r[2] - r[0] < 35 and r[3] - r[1] < 1 and len(items) == 1
            ]
            for z in closure(info, curves, swatches):
                s = curves[z["index"]]
                z.update(page=page.number + 1, p=s["p"])
                checks.append(z)
    for s in entries:
        s["page"] = page.number + 1
    return entries, checks
