"""Within-paper geometry closure. Run as a module with extract, analyze or replay.

Raw signals require visual and source review. No automatic writes to audit.db.
All PDF coordinates are unrotated points, pages one-based.
"""

import gzip
import hashlib
import json
import multiprocessing as mp
import re
import sys
import time
from collections import Counter
from itertools import combinations
from pathlib import Path

import cv2 as cv
import numpy as np
import pymupdf as fitz
from scipy.sparse.csgraph import maximum_bipartite_matching
from scipy.spatial import cKDTree

from tools.scanners.plot_vector_bar_scatter_clone_scanner import subpaths
from tools.scanners.vector_km_scatter_scanner import markers, plot_boxes

ROOT = Path("data/sweeps/pdf_vector_roc_km_scatter_w27")
cv.setNumThreads(1)
fitz.TOOLS.mupdf_display_errors(False)
fitz.TOOLS.mupdf_display_warnings(False)
CONTEXT = re.compile(
    r"scatter|correlat|volcano|principal component|\bPCA\b|PLS[ -]?DA|metabolom|score plot|ordination",
    re.IGNORECASE,
)


def inside(points, box, margin=0):
    return (
        (points >= np.array(box[:2]) - margin) & (points <= np.array(box[2:]) + margin)
    ).all(axis=1)


def vector_data(page):
    # Materializing millions of Point objects in flow cytometry figures
    # is expensive. On dense pages retain MuPDF's tuple representation.
    quick = page.get_cdrawings()
    if not any(len(p["items"]) >= 2 for p in quick) and len(quick) < 15:
        return []
    dense = len(quick) > 1200 or sum(len(p["items"]) for p in quick) > 6000
    if dense:
        paths = quick
        axes = []
        for p in paths:
            a, b, c, d = p["rect"]
            if max(c - a, d - b) < 32 or len(p["items"]) > 150:
                continue
            items = []
            for i in p["items"]:
                if i[0] == "l":
                    items.append(("l", fitz.Point(i[1]), fitz.Point(i[2])))
                if i[0] == "re":
                    items.append(("re", fitz.Rect(i[1])))
            if items:
                axes.append({"rect": fitz.Rect(p["rect"]), "items": items})
    else:
        paths = page.get_drawings()
        axes = [
            p
            for p in paths
            if len(p["items"]) <= 150 and (p["type"] != "f" or len(p["items"]) == 1)
        ]
    boxes = []
    for b in plot_boxes(axes):
        x, y, r, t = b
        if (
            0.3 < (r - x) / (t - y) < 5
            and (r - x) * (t - y) < page.rect.get_area() * 0.88
            and not any(max(abs(u - v) for u, v in zip(b, c)) < 2 for c in boxes)
        ):
            boxes.append(b)
    if not boxes:
        return []
    symbols = []
    traces = []
    for p in paths:
        l, top, right, bottom = p["rect"]
        if len(p["items"]) >= 2 and p["type"] != "f" and right - l > 15:
            for seg in subpaths(p["items"]):
                if len(seg) >= 2 and all(i[0] == "l" for i in seg):
                    a = np.array([seg[0][1], *(i[2] for i in seg)])
                    if np.ptp(a[:, 0]) >= 8 and np.ptp(a[:, 1]) >= 0.8:
                        traces.append((p.get("width") or 0.5, a))
        if dense:
            if (
                0.4 <= min(right - l, bottom - top)
                and max(right - l, bottom - top) <= 11
                and (
                    p.get("fill")
                    or p.get("closePath")
                    or p["items"][0][0] in ("re", "qu")
                    or p["items"][0][1] == p["items"][-1][-1]
                )
            ):
                symbols.append(
                    (
                        (round((right - l) * 4), round((bottom - top) * 4)),
                        ((l + right) / 2, (top + bottom) / 2),
                    )
                )
            elif len(p["items"]) > 4:
                for piece in subpaths(p["items"]):
                    if piece[0][0] == "re":
                        a, b, c, d = piece[0][1]
                    elif 3 <= len(piece) <= 24 and (
                        p.get("fill") or piece[0][1] == piece[-1][-1]
                    ):
                        xx, yy = zip(piece[0][1], *(i[-1] for i in piece))
                        a, b, c, d = min(xx), min(yy), max(xx), max(yy)
                    else:
                        continue
                    if 0.4 <= min(c - a, d - b) and max(c - a, d - b) <= 11:
                        symbols.append(
                            (
                                (round((c - a) * 4), round((d - b) * 4)),
                                ((a + c) / 2, (b + d) / 2),
                            )
                        )
        elif len(p["items"]) > 4 or max(right - l, bottom - top) <= 11:
            symbols.extend(markers(p))
    if not traces and len(symbols) < 15:
        return []
    words = page.get_text("words")
    xy = np.array([s[1] for s in symbols]).reshape(-1, 2)
    output = []
    for b in boxes:
        x, y, r, t = b
        lines = [
            [w, a.tolist()]
            for w, a in traces
            if np.ptp(a[:, 0]) > 0.18 * (r - x)
            and np.ptp(a[:, 1]) > 0.025 * (t - y)
            and inside(a, b, 2).all()
        ]
        idx = np.flatnonzero(inside(xy, b, 0.1))
        freq = Counter(symbols[i][0] for i in idx)
        pts = sorted({symbols[i][1] for i in idx if freq[symbols[i][0]] >= 3})
        if not lines and len(pts) < 15:
            continue
        local = [
            w[:5]
            for w in words
            if x - 65 < w[2] and w[0] < r + 25 and y - 38 < w[3] and w[1] < t + 50
        ]
        output.append({"box": b, "lines": lines, "points": pts, "words": local})
    return output


def extract(doc):
    pages = []
    for page in doc:
        text = page.get_text()
        images = []
        if CONTEXT.search(text):
            images = [
                i[0] for i in page.get_images() if min(i[2:4]) >= 180 and i[0] > 0
            ]
        panels = (
            vector_data(page)
            if CONTEXT.search(text)
            or re.search(
                r"survi|specificity|probability|proportion|sensitivity|positive rate|\b(?:FPR|TPR)\b|[RQ²r]\s*[²2Y]?\s*=|(?:\d+(?:\.\d+)?%?\s+){4}|component\s*1",
                text,
                re.IGNORECASE,
            )
            else []
        )
        pages.append(
            {"page": page.number + 1, "panels": panels, "images": images, "text": text}
        )
    return pages


def cache_file(row):
    return ROOT / "geo" / (row["id"] + ".json.gz")


def extract_job(row):
    target = cache_file(row)
    try:
        if not target.exists():
            with fitz.open(row["path"]) as doc:
                data = extract(doc)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(
                gzip.compress(
                    json.dumps(data, ensure_ascii=False).encode(),
                    compresslevel=1,
                    mtime=0,
                )
            )
            tmp.replace(target)
        return row["id"], None
    except (
        RuntimeError,
        ValueError,
        TypeError,
        IndexError,
        OSError,
        OverflowError,
    ) as e:
        return row["id"], repr(e)


def inventory():
    rows = json.loads((ROOT / "inventory.json").read_text())
    for item in (
        json.loads((ROOT / "fresh.json").read_text())
        if (ROOT / "fresh.json").exists()
        else []
    ):
        pmc = item["pmcid"]
        p = ROOT / "fresh" / pmc / (pmc + ".pdf")
        rows.append(
            {
                "path": str(p),
                "pmc": pmc,
                "id": hashlib.sha256(p.read_bytes()).hexdigest(),
                "group": "fresh",
            }
        )
    return rows


def batch(fn, rows, name, workers):
    start = time.monotonic()
    with (
        mp.get_context("spawn").Pool(workers, maxtasksperchild=400) as pool,
        (ROOT / (name + ".jsonl")).open("w") as f,
    ):
        for j, res in enumerate(pool.imap(fn, rows), 1):
            print(json.dumps(res, sort_keys=True), file=f, flush=True)
            if j % 200 == 0:
                print(j, round(time.monotonic() - start, 2), flush=True)
    print("done", len(rows), time.monotonic() - start, flush=True)


if __name__ == "__main__" and sys.argv[1] == "extract":
    (ROOT / "geo").mkdir(exist_ok=True)
    batch(
        extract_job,
        [r for r in inventory() if not cache_file(r).exists()],
        sys.argv[2],
        int(sys.argv[3]),
    )

NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
UNIT = r"(?:days?|weeks?|months?|years?)"
DAYS = {"day": 1, "week": 7, "month": 365.25 / 12, "year": 365.25}
METRIC = r"(?:[RQ]\s*\^?\s*[²2]\s*Y?|r|AUC|HR)"
ASSIGN = re.compile(
    r"(?<!\w)(" + METRIC + r")\s*[:=]\s*([−-]?" + NUMBER + r"\s*%?)", re.IGNORECASE
)
SHARED = re.compile(
    r"\b(?:zoom\w*|magnifi\w*|enlarg\w*|inset|shared|replot\w*|same (?:data|cohort|points|curve)|subgroup|replicated)\b",
    re.IGNORECASE,
)


def canonical(s):
    return re.sub(r"[\s^]", "", s.upper().replace("²", "2"))


def number(s):
    return float(s.strip().rstrip("%").replace("−", "-")) / (100 if "%" in s else 1)


def units(s):
    return DAYS[s.lower().rstrip("s")]


def calibration(ticks, start, end, probability):
    """Require endpoint or near-endpoint ticks and independently consistent scale."""
    if len(ticks) < 2:
        return
    candidates = []
    for (a, u), (b, v) in combinations(sorted(set(ticks)), 2):
        if b - a < 0.72 * (end - start) or u == v:
            continue
        slope = (v - u) / (b - a)
        if probability and not (max(u, v) <= 1 or 2 < max(u, v) <= 100):
            continue
        scale = (100 if max(u, v) > 1 else 1) if probability else max(u, v)
        if scale <= 0:
            continue
        bounds = np.array([u + (start - a) * slope, u + (end - a) * slope]) / scale
        if (
            min(bounds) < -0.08
            or min(bounds) > 0.08
            or max(bounds) > 1.15
            or max(bounds) < 0.92
        ):
            continue
        if not probability and slope < 0:
            continue
        support = sum(abs(y - u - (x - a) * slope) <= 0.018 * scale for x, y in ticks)
        candidates.append((support, b - a, a, u, slope, scale))
    if not candidates:
        return
    support, _, a, u, slope, scale = max(candidates)
    if support < max(2, 0.65 * len(ticks)):
        return
    return (a - u / slope, slope / (scale if probability else 1))


def panel_info(panel):
    x, y, r, t = panel["box"]
    ticks = [[], []]
    labels = [[], []]
    title = []
    inside_words = []
    for l, top, right, bottom, s in panel["words"]:
        a, b = (l + right) / 2, (top + bottom) / 2
        numeric = re.fullmatch(NUMBER + "%?", s)
        if x - 6 <= a <= r + 6 and t < b < t + 40:
            if numeric and b < t + 19:
                ticks[0].append((a, float(s.rstrip("%"))))
            else:
                labels[0].append(s)
        if x - 55 < a < x and y - 6 < b < t + 6:
            if numeric and right > x - 23:
                ticks[1].append((b, float(s.rstrip("%"))))
            elif not numeric:
                labels[1].append(s)
        if x - 3 <= a <= r + 3 and y - 23 < b < y and not numeric:
            title.append(s)
        if x <= a <= r and y <= b <= t:
            inside_words.append(s)
    xlabel, ylabel = (" ".join(z).lower() for z in labels)
    label = " ".join(title).strip()
    inset = " ".join(inside_words)
    info = {"label": label, "inset": inset, "xlabel": xlabel, "ylabel": ylabel}
    roc = re.search("specificity|false positive|\\bfpr\\b", xlabel) and re.search(
        "sensitivity|true positive|\\btpr\\b", ylabel
    )
    tm = re.search(r"\b(" + UNIT + r")\b", xlabel)
    km = tm and re.search("survi|probability|proportion|%", ylabel)
    if not (roc or km):
        return info
    cx = calibration(ticks[0], x, r, bool(roc))
    cy = calibration(ticks[1], y, t, True)
    if not cx or not cy or cy[1] >= 0:
        return info
    if (
        roc
        and "specificity" in xlabel
        and not re.search(r"(?:1(?:\.0+)?|100)\s*%?\s*[-−–]|false positive", xlabel)
    ):
        cx = (cx[0] + 1 / cx[1], -cx[1])
    info.update(
        kind="roc" if roc else "km",
        cx=cx,
        cy=cy,
        unit=None if roc else tm[1].rstrip("s"),
        ticks=ticks,
    )
    return info


def point_distance(a, point):
    """Exact closest Euclidean and max-norm distances to the segments."""
    d = np.diff(a, axis=0)
    v = np.asarray(point) - a[:-1]

    def ratio(n, z):
        return np.clip(
            np.divide(n, z, out=np.zeros_like(n, dtype=float), where=z != 0), 0, 1
        )

    u = ratio((v * d).sum(1), (d * d).sum(1))
    euclidean = np.linalg.norm(v - u[:, None] * d, axis=1).min()
    # Breakpoints of max(|vx-u*dx|, |vy-u*dy|) plus endpoints.
    q = [np.zeros(len(d)), np.ones(len(d))]
    for direction in ([1, -1], [1, 1], [1, 0], [0, 1]):
        q.append(ratio(v @ direction, d @ direction))
    return float(euclidean), float(min(abs(v - u[:, None] * d).max(1).min() for u in q))


def curves(panel, info):
    x, _y, r, _t = panel["box"]
    roc = info["kind"] == "roc"
    (x0, sx), (y0, sy) = info["cx"], info["cy"]
    for width, points in panel["lines"]:
        a = (np.array(points) - [x0, y0]) * [sx, sy]
        if a[0, 0] > a[-1, 0]:
            a = a[::-1]
        if (
            abs(a[0, 0]) > (0.035 if roc else (r - x) * sx * 0.03)
            or min(a[:, 1]) < -0.025
            or max(a[:, 1]) > 1.025
        ):
            continue
        tol = np.maximum(0.003, np.abs([sx, sy]) * max(0.6, width))
        d = np.diff(a, axis=0)
        if roc:
            if len(a) < 4:
                continue
            if (
                abs(a[-1, 0] - 1) > 0.035
                or a[0, 1] > 0.035
                or a[-1, 1] < 0.965
                or max(abs(a[:, 0] - a[:, 1])) < 0.025
            ):
                continue
            a = np.clip(a, 0, 1)
            bad = (np.maximum.accumulate(a, axis=0) - a).max(0)
            if (bad > tol).any():
                yield {"backstep": bad.tolist()}
                continue
            area = float(np.trapezoid(a[:, 1], a[:, 0]))
            yield {"area": area, "xy": a}
        else:
            if (
                abs(a[0, 1] - 1) > 0.025
                or (d[:, 0] < -tol[0]).any()
                or (d[:, 1] > tol[1]).any()
            ):
                continue
            if ((abs(d) > tol).all(1)).any():
                continue
            drops = a[1:][d[:, 1] < -0.0001]
            if len(drops) < 3:
                continue
            crossing = drops[drops[:, 1] <= 0.5001]
            yield {
                "median": float(crossing[0, 0]) if len(crossing) else None,
                "xy": a,
                "drops": drops,
                "last_event": float(drops[-1, 0]),
                "horizon": float((r - x0) * sx),
            }


def roc_checks(curve, claims):
    if "backstep" in curve:
        yield dict(type="roc_reversal", **curve)
        return
    area = curve["area"]
    auc = claims.get("AUC")
    if auc is not None and 0 <= auc <= 1 and abs(auc - area) >= 0.04 - 1e-9:
        yield {
            "type": "roc_auc",
            "printed": auc,
            "area": area,
            "complement": 1 - area,
            "orientation_sensitive": bool(abs(auc - (1 - area)) < 0.04),
            "below": bool(area < 0.45 and auc > 0.6),
        }
    if "sensitivity" in claims and "specificity" in claims:
        p = [1 - claims["specificity"], claims["sensitivity"]]
        if min(p) < 0 or max(p) > 1:
            return
        dist, inf = point_distance(curve["xy"], p)
        if dist >= 0.07 or inf >= 0.08:
            yield {
                "type": "roc_point",
                "point": p,
                "distance": dist,
                "linf": inf,
                "area": area,
            }


def km_checks(curve, claims, unit):
    median = curve["median"]
    printed = claims.get("median")
    if (
        median is not None
        and printed
        and abs(median - printed) > max(0.15 * printed, 1.5)
    ):
        yield {"type": "km_median", "median": median, "printed": printed}
    a = curve["xy"]
    for yr in (1, 3, 5):
        t = yr * 365.25 / units(unit)
        if t > a[-1, 0] + 1e-4 or yr not in claims:
            continue
        s = float(a[a[:, 0] <= t + 1e-4][-1, 1])
        if abs(s - claims[yr]) >= 0.08 - 1e-9:
            yield {
                "type": "km_landmark",
                "year": yr,
                "survival": s,
                "printed": claims[yr],
            }
    limit = claims.get("maximum")
    if limit and curve["horizon"] > 1.25 * limit:
        yield {
            "type": "km_horizon",
            "limit": limit,
            "horizon": curve["horizon"],
            "last_event": curve["last_event"],
            "event_exceeds": bool(curve["last_event"] > limit),
        }


def cloud_ok(a):
    if len(a) < 15 or np.ptp(a, axis=0).min() < 5:
        return False
    # Stippled bar fills are dense Cartesian grids, occasionally clipped to
    # different bar heights. Their repeated motifs are not observations.
    if len(a) >= 100:
        nx, ny = (len(np.unique(np.round(x, 1))) for x in a.T)
        if nx * ny <= 3 * len(a):
            return False
    return all(
        len(np.unique(np.round((x - x.min()) / np.ptp(x) * 100)))
        >= min(12, len(a) * 0.6)
        for x in a.T
    )


def signature(a):
    q = np.rint(a * 125).astype("<i4")
    return hashlib.sha256(q[np.lexsort(q.T)].tobytes()).hexdigest()


def match_cloud(a, b):
    n = max(len(a), len(b))
    if min(len(a), len(b)) < 0.85 * n:
        return

    def normalize(z):
        return (z - z.min(0)) / np.ptp(z, axis=0)

    a, b = normalize(a), normalize(b)
    tree = cKDTree(a)
    key = signature(a)
    for swap in (False, True):
        for fx, fy in ((False, False), (True, False), (False, True), (True, True)):
            z = b[:, ::-1] if swap else b
            z = np.where([fx, fy], 1 - z, z)
            dist, idx = tree.query(z)
            if (dist <= 0.008).sum() < 0.85 * n:
                continue
            other = cKDTree(z)
            # Where chance neighbors saturate the radius, require a tighter
            # one-to-one nearest-neighbor certificate instead of a huge dense graph.
            if n > 2000:
                matched = len(np.unique(idx[dist <= min(0.008, 0.1 / np.sqrt(n))]))
            else:
                graph = tree.sparse_distance_matrix(
                    other, 0.008, output_type="coo_matrix"
                )
                matched = int(
                    (
                        maximum_bipartite_matching(graph.tocsr(), perm_type="column")
                        >= 0
                    ).sum()
                )
            if matched >= 0.85 * n:
                both = np.r_[dist, other.query(a)[0]]
                return {
                    "transform": [swap, fx, fy],
                    "fraction": matched / n,
                    "matched": matched,
                    "n": n,
                    "hausdorff": float(both.max()),
                    "chamfer": float(both.mean()),
                    "signature": key,
                    "hash_equal": key == signature(z),
                }


def raster_panels(img):
    """Detect enclosed scatter frames and repeated compact components."""
    native = img
    ratio = min(1, 1800 / max(img.shape[:2]))
    if ratio < 1:
        img = cv.resize(img, None, fx=ratio, fy=ratio, interpolation=cv.INTER_AREA)
    gray = cv.cvtColor(img, cv.COLOR_BGR2GRAY)
    mask = (gray < 172).astype("uint8")
    h, w = gray.shape
    edges = np.zeros_like(mask)
    for k in [(max(45, w // 11), 1), (1, max(45, h // 11))]:
        edges |= cv.morphologyEx(mask, cv.MORPH_OPEN, np.ones(k[::-1], np.uint8))
    contours = cv.findContours(
        cv.dilate(edges, np.ones((3, 3), np.uint8)),
        cv.RETR_EXTERNAL,
        cv.CHAIN_APPROX_SIMPLE,
    )[0]
    for x, y, u, v in sorted(map(cv.boundingRect, contours)):
        if min(u, v) < 85 or not 0.32 < u / v < 4:
            continue
        left, top, right, bottom = [round(k / ratio) for k in (x, y, x + u, y + v)]
        pad = round(5 / ratio)
        crop = cv.cvtColor(
            native[top + pad : bottom - pad, left + pad : right - pad],
            cv.COLOR_BGR2GRAY,
        )
        contours = cv.findContours(
            (crop < 105).astype("uint8"), cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE
        )[0]
        compact = []
        for c in contours:
            a, b, w0, h0 = cv.boundingRect(c)
            if (
                3 <= min(w0, h0)
                and max(w0, h0) < 0.08 * min(u, v) / ratio
                and 0.82 < w0 / h0 < 1.22
                and cv.contourArea(c) > 0.54 * w0 * h0
            ):
                compact.append((a + w0 / 2, b + h0 / 2, (w0 + h0) / 2))
        if len(compact) >= 15:
            mode = Counter(round(s) for _, _, s in compact).most_common(1)[0][0]
            pts = np.array(
                [
                    (a + left + pad, b + top + pad)
                    for a, b, s in compact
                    if abs(s - mode) < max(1.1, 0.16 * mode)
                ]
            )
            if (
                cloud_ok(pts)
                and (np.ptp(pts, axis=0) > np.array([u, v]) * 0.23 / ratio).all()
            ):
                yield [left, top, right, bottom], pts
                continue
        region = mask[y + 4 : y + v - 4, x + 4 : x + u - 4]
        sat = cv.cvtColor(img[y + 4 : y + v - 4, x + 4 : x + u - 4], cv.COLOR_BGR2HSV)[
            :, :, 1
        ]
        for binary in [(sat > 85).astype("uint8"), region]:
            _, _, stats, centroids = cv.connectedComponentsWithStats(binary)
            widths, heights, area = stats[:, 2:].T
            ok = (
                (widths >= 3)
                & (heights >= 3)
                & (widths <= u * 0.075)
                & (heights <= v * 0.075)
                & (widths >= heights * 0.7)
                & (heights >= widths * 0.7)
                & (area >= widths * heights * 0.45)
            )
            if ok.sum() < 15:
                continue
            size = np.median(widths[ok] + heights[ok])
            pts = centroids[ok & (abs(widths + heights - size) <= 0.23 * size)]
            if cloud_ok(pts) and (np.ptp(pts, axis=0) > np.array([u, v]) * 0.23).all():
                yield (
                    [round(k / ratio) for k in (x, y, x + u, y + v)],
                    (pts + [x + 4, y + 4]) / ratio,
                )
                break


def image(doc, xref):
    source = doc.extract_image(xref)
    if source["colorspace"] == 4:
        pix = fitz.Pixmap(fitz.csRGB, fitz.Pixmap(doc, xref))
        return (
            np.frombuffer(pix.samples, np.uint8)
            .reshape(pix.height, pix.width, pix.n)[:, :, :3][:, :, ::-1]
            .copy()
        )
    buf = source["image"]
    return cv.imdecode(np.frombuffer(buf, np.uint8), cv.IMREAD_COLOR)


def values(text, unit=None):
    for m in ASSIGN.finditer(text):
        yield canonical(m[1]), number(m[2])
    for m in re.finditer(
        r"\b(sensitivity|specificity)\s*(?:of|was|=|:)?\s*(" + NUMBER + r"\s*%?)",
        text,
        re.IGNORECASE,
    ):
        yield m[1].lower(), number(m[2])
    if not unit:
        return
    for kind, pattern in [
        (
            "median",
            r"median (?:overall |progression.free |disease.free )?(?:survival(?: time)?|OS|PFS)",
        ),
        (
            "maximum",
            r"(?:maximum|maximal|longest|max\.?) (?:duration of )?follow[ -]?up(?: (?:period|time|duration))?",
        ),
    ]:
        for m in re.finditer(
            pattern + r"\s*(?:was|of|is|=|:)?\s*(" + NUMBER + r")\s*(" + UNIT + r")\b",
            text,
            re.IGNORECASE,
        ):
            yield kind, float(m[1]) * units(m[2]) / units(unit)
    for m in re.finditer(
        r"\b([135])[ -]years? (?:overall |progression.free |disease.free )?(?:survival|OS|PFS)(?: rate)?\s*(?:was|of|is|=|:)?\s*("
        + NUMBER
        + r"\s*%?)",
        text,
        re.IGNORECASE,
    ):
        yield int(m[1]), number(m[2])


def unique_values(items):
    vals = {}
    for k, v in items:
        vals.setdefault(k, set()).add(v)
    return {k: next(iter(v)) for k, v in vals.items() if len(v) == 1}


def table_entry(header, value):
    unit = re.search(r"\((" + UNIT + r"|%)\)", header, re.IGNORECASE)
    if unit and re.fullmatch(NUMBER, value):
        value += " " + unit[1]
        header = header[: unit.start()].strip()
    return header + " = " + value


def xml_rows(path):
    from xml.etree import ElementTree as ET

    if not path:
        return []
    try:
        with (gzip.open if path.suffix == ".gz" else open)(path, "rb") as f:
            tree = ET.parse(f)
    except (ET.ParseError, OSError):
        return []
    rows = []
    for table in tree.iter("table"):
        header = []
        for tr in table.iter("tr"):
            cells = [
                " ".join("".join(c.itertext()).split())
                for c in tr
                if c.tag in ("th", "td")
            ]
            if not cells:
                continue
            if (len(cells) > 1 and len(tr.findall("th")) == len(cells)) or any(
                re.fullmatch(METRIC + "|sensitivity|specificity", c, re.IGNORECASE)
                for c in cells
            ):
                header = cells
            elif len(header) == len(cells):
                rows.append(
                    cells[0]
                    + " "
                    + " ".join(table_entry(h, v) for h, v in zip(header[1:], cells[1:]))
                )
    return rows


def linked(info, body, rows):
    """Only accept explicit labels. Exclude ambiguous repeated measurements."""
    unit = info.get("unit")
    label = info["label"]
    evidence = []
    if (
        3 <= len(label) <= 60
        and re.search("[a-zA-Z]", label)
        and not re.fullmatch(
            r"(?:(?:graft|overall|disease.free|progression.free) )?survival|ROC curve|sensitivity",
            label,
            re.IGNORECASE,
        )
    ):
        pattern = re.compile(r"(?<!\w)" + re.escape(label) + r"(?!\w)", re.IGNORECASE)
        evidence = [line for line in rows if pattern.search(line)]
        evidence.extend(
            line
            for line in body.splitlines()
            if len(line) <= 240
            and pattern.match(line.strip())
            and line.strip() != label
        )
    external = unique_values(v for s in evidence for v in values(s, unit))
    local = unique_values(values(info["inset"], unit))
    return external, local


def caption(text):
    m = re.search(
        r"(?:^|\n)\s*Fig(?:ure)?\.?\s*\d+[.:\s|]+(.{15,300})",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    return " ".join(m[1].split()) if m else ""


def distinct(a, b):
    if a["page"] == b["page"]:
        if a.get("xref") != b.get("xref"):
            return False
        if fitz.Rect(a["box"]).intersects(fitz.Rect(b["box"])):
            return False
    labels = [s["label"].strip().lower() for s in (a, b)]
    return (
        all(labels)
        and labels[0] != labels[1]
        and not any(SHARED.search(t) for t in labels)
    )


def analyze(pages, doc=None, rows=()):
    counts = Counter()
    hits = []
    clouds = []
    steps = []
    body = "\n".join(p["text"] for p in pages)
    maximum = None
    for page in pages:
        pg = page["page"]
        cap = caption(page["text"])
        for panel in page["panels"]:
            info = panel_info(panel)
            label = info["label"] or cap
            ref = {"page": pg, "box": panel["box"], "label": label}
            scatter = cloud_ok(np.asarray(panel["points"]))
            if scatter:
                counts["scatter"] += 1
                clouds.append((ref, np.asarray(panel["points"])))
            if (
                not info.get("kind")
                and not scatter
                and not ASSIGN.search(info["inset"])
            ):
                continue
            external, local = (
                linked(info, body, rows)
                if info.get("kind") or ASSIGN.search(info["inset"])
                else ({}, {})
            )
            for key in sorted(set(external) & set(local), key=str):
                if (
                    key in ("R2", "Q2", "R2Y", "Q2Y", "R", "AUC", "HR")
                    and abs(external[key] - local[key]) >= 0.04 - 1e-9
                ):
                    hits.append(
                        {
                            "type": "metric",
                            "panel": ref,
                            "key": key,
                            "printed": local[key],
                            "linked": external[key],
                        }
                    )
            if not info.get("kind"):
                continue
            series = list(curves(panel, info))
            if not series:
                continue
            counts[info["kind"]] += 1
            unit = info["unit"]
            if unit and maximum is None:
                maximum = unique_values(
                    (k, v)
                    for k, v in values(" ".join(body.split()), "day")
                    if k == "maximum"
                ).get("maximum", 0)
            for curve in series:
                claims = external | local if len(series) == 1 else {}
                if unit:
                    if maximum:
                        claims["maximum"] = maximum / units(unit)
                    checks = km_checks(curve, claims, unit)
                    steps.append((ref, curve["drops"], unit))
                else:
                    checks = roc_checks(curve, claims)
                for hit in checks:
                    hits.append(dict(panel=ref, unit=unit, ticks=info["ticks"], **hit))
        if doc is not None and cap and not SHARED.search(cap) and CONTEXT.search(cap):
            pdf_page = doc[pg - 1]
            visible = set()
            for entry in pdf_page.get_images(full=True) if page["images"] else []:
                if entry[0] in page["images"]:
                    rect = pdf_page.get_image_bbox(entry)
                    if (
                        not rect.is_empty
                        and (rect & pdf_page.rect).get_area() >= 0.9 * rect.get_area()
                    ):
                        visible.add(entry[0])
            for xref in sorted(visible):
                im = image(doc, xref)
                if im is None:
                    continue
                for b, pts in raster_panels(im):
                    counts["raster"] += 1
                    clouds.append(
                        ({"page": pg, "box": b, "xref": xref, "label": cap}, pts)
                    )
    for (a, x), (b, y) in combinations(clouds, 2):
        if not distinct(a, b):
            continue
        match = match_cloud(x, y)
        if match:
            hits.append(dict(type="cloud", a=a, b=b, **match))
    for (a, x, u), (b, y, v) in combinations(steps, 2):
        if len(x) != len(y) or not distinct(a, b):
            continue
        if np.allclose(
            x * [units(u), 1], y * [units(v), 1], rtol=0.0002, atol=[0.01, 0.0003]
        ):
            hits.append({"type": "km_duplicate", "a": a, "b": b, "events": len(x)})
    return {"pages": len(pages), "counts": dict(counts), "hits": hits}


def scan(path, xml=None):
    with fitz.open(path) as doc:
        return analyze(extract(doc), doc, xml_rows(xml))


def find_xml(row):
    p = Path(row["path"])
    options = [p.with_suffix(".xml"), p.with_suffix(".xml.gz")]
    if row.get("pmc") and row["group"] != "auxiliary":
        for ext in [".xml", ".xml.gz"]:
            options.append(p.parent.parent / "xml" / (row["pmc"] + ext))
    return next((p for p in options if p.exists()), None)


def analyze_job(row):
    try:
        pages = json.loads(gzip.decompress(cache_file(row).read_bytes()))
        xml = find_xml(row) if any(p["panels"] for p in pages) else None
        if any(p["images"] and CONTEXT.search(caption(p["text"])) for p in pages):
            with fitz.open(row["path"]) as doc:
                result = analyze(pages, doc, xml_rows(xml))
        else:
            result = analyze(pages, rows=xml_rows(xml))
        return dict(**row, **result)
    except (
        RuntimeError,
        ValueError,
        TypeError,
        IndexError,
        OSError,
        OverflowError,
        cv.error,
    ) as exc:
        return dict(**row, error=repr(exc))


if __name__ == "__main__" and sys.argv[1] in ("analyze", "replay"):
    batch(
        analyze_job,
        [r for r in inventory() if cache_file(r).exists()],
        sys.argv[2],
        int(sys.argv[3]),
    )
