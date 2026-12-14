"""Within-panel image triage. All boxes are native pixels, xywh relative to
the containing region. No database side effects or automatic adjudication.
"""

import argparse
import hashlib
import json
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image

from tools.scanners import blot_band_clone_v2_scanner as film

OUT = Path("data/sweeps/within_panel_clonestamp_w26")
MODES = ("same", "horizontal", "180", "vertical")


def orient(a, mode):
    if mode in ("180", "vertical"):
        a = a[::-1]
    if mode in ("180", "horizontal"):
        a = a[:, ::-1]
    return a


def corr(a, b):
    x = a.astype(np.float32).ravel()
    y = b.astype(np.float32).ravel()
    x -= x.mean()
    y -= y.mean()
    return float((x @ y) / max(1e-8, float(np.sqrt((x @ x) * (y @ y)))))


def evidence(a, b, threshold):
    # Recompute residuals inside each crop so exterior pixels cannot contribute.
    u, v = film.highpass(a), film.highpass(b)
    if min(u.std(), v.std()) < 1.7:
        return
    score = corr(u, v)
    if score < threshold:
        return
    shifts = []
    for k in (3, 6):
        if min(u.shape) < 2 * k:
            continue
        for x, y in ((u, v), (v, u)):
            shifts.extend([abs(corr(x[k:], y[:-k])), abs(corr(x[:, k:], y[:, :-k]))])
    null = max(shifts)
    if score - null >= 0.35:
        return {
            "hp": round(score, 6),
            "null": round(null, 6),
            "margin": round(score - null, 6),
        }


def lanes(a, peaks):
    h, w = a.shape
    if h < 12:
        return
    hp = film.highpass(a)
    for i, (l, r, c) in enumerate(peaks):
        for m, n, d in peaks[i + 1 :]:
            if abs((r - l) - (n - m)) > max(3, 0.2 * (r - l)):
                continue
            radius = int(min((d - c - 3) / 2, c, w - d - 2, max(r - l, n - m) * 0.72))
            if radius < 6:
                continue
            x = round(c) - radius
            j = round(d) - radius
            u = a[:, x : x + 2 * radius]
            if (u <= 5).mean() > 0.03 or np.percentile(u, 85) - np.percentile(
                u, 10
            ) < 30:
                continue
            for mode in MODES[:3]:
                p = orient(hp[:, x : x + 2 * radius], mode)
                q = hp[:, j - 2 : j + 2 * radius + 2]
                _, score, _, (offset, _) = cv.minMaxLoc(
                    cv.matchTemplate(q, p, cv.TM_CCOEFF_NORMED)
                )
                if score < 0.78:
                    continue
                y = j - 2 + offset
                v = orient(a[:, y : y + 2 * radius], mode)
                if corr(u, v) < 0.94 or (v <= 5).mean() > 0.03:
                    continue
                ev = evidence(u, v, 0.90)
                if not ev:
                    continue
                bg = (
                    (cv.GaussianBlur(u, (5, 5), 1) >= np.median(u) - 6)
                    & (cv.GaussianBlur(v, (5, 5), 1) >= np.median(v) - 6)
                    & (u < 250)
                    & (v < 250)
                )
                bg = cv.erode(bg.astype("uint8"), np.ones((3, 3), np.uint8)).astype(
                    bool
                )
                if bg.sum() < max(36, 0.12 * u.size):
                    continue
                gh, gk = film.highpass(u)[bg], film.highpass(v)[bg]
                noise = corr(gh, gk)
                if min(gh.std(), gk.std()) >= 1.7 and noise >= 0.90:
                    yield dict(
                        kind="W2a",
                        src=[x, 0, 2 * radius, h],
                        dst=[y, 0, 2 * radius, h],
                        mode=mode,
                        noise=round(noise, 6),
                        **ev,
                    )
                    break


def stamps(a):
    """Dense native-grid 16x16 seeds. Hash inner high-pass signs, verify pixels."""
    h, w = a.shape
    if h < 16 or w < 32:
        return
    residual = film.highpass(a)
    # Keep only background windows. Reject quantized, clipped or band-like areas.
    kernel = np.ones((16, 16), np.uint8)
    lo = cv.erode(a, kernel, anchor=(0, 0))[: h - 15, : w - 15]
    hi = cv.dilate(a, kernel, anchor=(0, 0))[: h - 15, : w - 15]
    base = np.median(a)
    ok = (lo > base - 37) & (hi < 253) & (hi - lo >= 10) & (hi - lo < 63)
    yy, xx = np.where(ok)
    if len(xx) < 2:
        return
    # Two complementary signatures. Cap repetitive buckets to reject grids.
    signs = residual > 0
    done = set()
    for offset in (0, 1):
        sig = np.zeros(len(xx), np.uint32)
        for k in range(24):
            sig = (sig << 1) | signs[
                yy + 2 + (k * 5 + offset) % 12,
                xx + 2 + (k // 12) * 6 + (k * 7 + offset) % 6,
            ]
        idx = sig.argsort(kind="stable")
        dup = np.flatnonzero(np.diff(sig[idx]) == 0)
        for t in dup[:256]:
            i, j = idx[t : t + 2]
            x, y = int(xx[i]), int(yy[i])
            p, q = int(xx[j]), int(yy[j])
            if max(abs(x - p), abs(y - q)) < 16 or (p - x, q - y) in done:
                continue
            u, v = a[y : y + 16, x : x + 16], a[q : q + 16, p : p + 16]
            if cv.norm(u, v, cv.NORM_L1) > max(512, 128 * cv.meanStdDev(u)[1].item()):
                continue
            ev = evidence(u, v, 0.90)
            if ev and all(np.unique(b).size >= 9 and np.std(b) > 2 for b in (u, v)):
                # A full-height copy belongs to the band test, including its clipping veto.
                if (
                    y == q
                    and h > 18
                    and corr(residual[:, x : x + 16], residual[:, p : p + 16]) > 0.88
                ):
                    continue
                done.add((p - x, q - y))
                yield dict(
                    kind="W2b",
                    src=[x, y, 16, 16],
                    dst=[p, q, 16, 16],
                    mode="same",
                    **ev,
                )


def seams(a, peaks, origin=0):
    h, w = a.shape
    if h < 18 or len(peaks) < 3:
        return
    grad = np.diff(a.astype(np.float32), axis=1)
    energy = np.abs(grad).mean(axis=0)
    for cut in np.where(energy >= 15)[0] + 1:
        x = int(cut)
        if (x + origin) % 8 == 0 or x < 12 or w - x < 12:
            continue
        if not any(r + 3 < x for l, r, c in peaks) or not any(
            l - 3 > x for l, r, c in peaks
        ):
            continue
        if any(l - 2 <= x <= r + 2 for l, r, c in peaks):
            continue
        g = grad[:, x - 1]
        if max((g >= 10).mean(), (g <= -10).mean()) < 0.85:
            continue
        context = a[:, x - 5 : x + 5]
        if np.any((context < 9).mean(0) > 0.5) or np.any((context > 246).mean(0) > 0.5):
            continue
        if np.any(context.std(0) < 1.35):
            continue
        near = np.delete(energy[x - 5 : x + 4], 4)
        if energy[x - 1] < 3 * near.max():
            continue
        left, right = context[:, :5], context[:, 5:]
        step = float(np.median(right.astype(float).mean(1) - left.mean(1)))
        if min(np.median(left), np.median(right)) < 100 or abs(step) < 15:
            continue
        if abs(step - np.median(g)) > abs(step) * 0.3:
            continue
        if min(film.highpass(b).std() for b in (left, right)) < 1.6:
            continue
        yield {
            "kind": "W3",
            "x": x,
            "step": round(step, 4),
            "coverage": round(float((np.sign(step) * g >= 10).mean()), 4),
            "energy": round(float(energy[x - 1]), 4),
        }


def blot(a, peaks, origin=0):
    return [*lanes(a, peaks), *stamps(a), *seams(a, peaks, origin)]


def scan_blots(image, strips=None):
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY) if image.ndim == 3 else image
    if strips is None:
        strips = [vars(s) for s in film.extract(image)]
    boxes = []
    hits = []
    for s in strips:
        x, y, w, h = s["box"]
        a = gray[y : y + h, x : x + w]
        if s["inverted"]:
            a = 255 - a
        scale = w / (s["width"] if "width" in s else s["pixels"].shape[1])
        peaks = [tuple(k * scale for k in peak) for peak in s["peaks"]]
        boxes.append(s["box"])
        hits.extend(dict(region=s["box"], **hit) for hit in blot(a, peaks, x))
    return boxes, hits


def read(r):
    raw = Path(r["path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != r["sha"]:
        raise ValueError(r["path"])
    if Path(r["path"]).suffix.lower() in (".tif", ".tiff", ".gif"):
        with Image.open(r["path"]) as im:
            return cv.cvtColor(np.asarray(im.convert("RGB")), cv.COLOR_RGB2BGR)
    image = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_COLOR)
    if image is None:
        raise ValueError(r["path"])
    return image


def job(task):
    r, stage, cache = task
    im = read(r)
    if stage == "blot":
        boxes, hits = scan_blots(im, cache)
    else:
        boxes, hits = scan_photos(im)
    return {"sha": r["sha"], "boxes": boxes, "hits": hits}


def run(stage, workers=6, sample=0):
    started = time.time()
    records = json.loads((OUT / "inventory.json").read_bytes())
    if sample:
        records = records[:: max(1, len(records) // sample)][:sample]
    strips = {}
    if stage == "blot":
        base = OUT.parent / "blot_v3_and_unscreened982_w19"
        index = {
            r["path"]: r["sha"]
            for r in json.loads((base / "inventory.json").read_bytes())
        }
        strips = {sha: [] for sha in index.values()}
        for s in json.loads((base / "strips.json").read_bytes()):
            strips[index[s["path"]]].append(s)
    counts = Counter()
    prefix = stage + ("-sample" if sample else "")
    tasks = ((r, stage, strips.get(r["sha"])) for r in records)
    with (
        ProcessPoolExecutor(workers, initializer=film.setup) as pool,
        (OUT / (prefix + ".jsonl")).open("w") as out,
    ):
        for i, result in enumerate(pool.map(job, tasks, chunksize=6), 1):
            print(json.dumps(result, sort_keys=True), file=out)
            counts["regions"] += len(result["boxes"])
            counts.update(r["kind"] for r in result["hits"])
            if i % 500 == 0 or i == len(records):
                out.flush()
                print(i, counts, round(time.time() - started, 2), flush=True)
    (OUT / (prefix + "-metrics.json")).write_text(
        json.dumps(
            {
                "start": started,
                "end": time.time(),
                "figures": i,
                "counts": counts,
                "workers": workers,
            },
            indent=2,
        )
    )


def regions(gray):
    """Texture-supported components with straight gutter cuts and object context."""
    h, w = gray.shape
    scale = max(1, max(h, w) / 1400)
    a = (
        cv.resize(
            gray, (round(w / scale), round(h / scale)), interpolation=cv.INTER_AREA
        )
        if scale > 1
        else gray
    )
    diff = cv.absdiff(a, cv.GaussianBlur(a, (5, 5), 1.1))
    mid = cv.inRange(a, 9, 246)
    texture = cv.bitwise_and(cv.inRange(diff, 2, 50), mid)
    core = cv.threshold(cv.blur(texture, (13, 13)), 60, 255, cv.THRESH_BINARY)[1]
    # Join isolated objects only over a continuous, non-paper backing.
    backing = cv.threshold(cv.blur(mid, (9, 9)), 224, 255, cv.THRESH_BINARY)[1]
    core = cv.bitwise_or(core, cv.erode(backing, np.ones((7, 7), np.uint8)))
    core = cv.morphologyEx(core, cv.MORPH_OPEN, np.ones((9, 9), np.uint8))
    core[mid == 0] = 0
    core = cv.morphologyEx(core, cv.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    for contour in cv.findContours(core, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        x, y, u, v = cv.boundingRect(contour)
        if min(u, v) < 28 or max(u, v) < 52 or u > 4.8 * v or v > 5 * u:
            continue
        if cv.contourArea(contour) < 0.5 * u * v:
            continue
        if cv.mean(texture[y : y + v, x : x + u])[0] < 31:
            continue
        roi = mid[y : y + v, x : x + u]
        rows = np.flatnonzero(cv.reduce(roi, 1, cv.REDUCE_AVG).ravel() < 7)
        cols = np.flatnonzero(cv.reduce(roi, 0, cv.REDUCE_AVG).ravel() < 7)
        for l, r in zip([-1, *cols], [*cols, u]):
            if r - l < 29:
                continue
            for t, b in zip([-1, *rows], [*rows, v]):
                if b - t < 29 or max(r - l, b - t) < 53:
                    continue
                left, top = round((x + l + 1) * scale), round((y + t + 1) * scale)
                yield (
                    left,
                    top,
                    round((x + r) * scale) - left,
                    round((y + b) * scale) - top,
                )


def textured(a):
    hist = np.bincount(a.ravel(), minlength=256) / a.size
    p = hist[hist > 0]
    if hist.max() > 0.18 or -p @ np.log2(p) < 4.6:
        return False
    if ((a <= 6) | (a >= 249)).mean() > 0.14:
        return False
    # Every quadrant must contain grain. Reject linear edges and sparse marks.
    hp = film.highpass(a)
    if min(z.std() for row in np.vsplit(hp, 2) for z in np.hsplit(row, 2)) < 2.4:
        return False
    if (np.abs(hp) > 2).mean() < 0.38:
        return False
    dx = cv.Sobel(a, cv.CV_32F, 1, 0)
    dy = cv.Sobel(a, cv.CV_32F, 0, 1)
    xx, yy, xy = (dx * dx).sum(), (dy * dy).sum(), (dx * dy).sum()
    return xx * yy - xy * xy > 0.09 * (xx + yy) ** 2


def keypoints(a):
    hp = cv.addWeighted(a, 1.7, cv.GaussianBlur(a, (7, 7), 1.4), -1.7, 128)
    high = cv.createCLAHE(
        2, (max(2, a.shape[1] // 48), max(2, a.shape[0] // 48))
    ).apply(hp)
    # Fixed orientation gives an exact coordinate transform for each reflection.
    pts = cv.FastFeatureDetector_create(18).detect(high)
    h, w = a.shape
    corners = [
        (int(p.pt[0]), int(p.pt[1]))
        for p in sorted(pts, key=lambda p: -p.response)[:320]
    ]
    step = max(6, int(np.sqrt(h * w / 140)))
    grid = [(x, y) for y in range(10, h - 10, step) for x in range(10, w - 10, step)]
    # Include connected object centroids even when their boundaries lack corners.
    blurred = cv.GaussianBlur(a, (5, 5), 1)
    binary = cv.threshold(blurred, 0, 255, cv.THRESH_BINARY_INV + cv.THRESH_OTSU)[1]
    obj = []
    for c in cv.findContours(binary, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        x, y, u, v = cv.boundingRect(c)
        if (
            min(u, v) >= 23
            and max(u, v) < 0.8 * w
            and 0.5 < u / v < 2
            and cv.contourArea(c) > 0.4 * u * v
        ):
            obj.append((x + u // 2, y + v // 2))
    points = list(dict.fromkeys(corners + grid + obj))
    return (
        high,
        np.asarray(
            [(x, y) for x, y in points if 10 <= x < w - 10 and 10 <= y < h - 10],
            dtype=np.int32,
        ),
        set(obj),
    )


def models(a):
    """Exhaustive minimal-sample RANSAC over integer translations per orientation."""
    high, points, objects = keypoints(a)
    if len(points) < 6:
        return
    h, w = high.shape
    orb = cv.ORB_create(edgeThreshold=9, patchSize=15, nlevels=1)

    for mode in MODES:
        flipx = mode in ("horizontal", "180")
        flipy = mode in ("vertical", "180")
        sign = np.array([-1 if flipx else 1, -1 if flipy else 1])
        bias = np.array([w - 1 if flipx else 0, h - 1 if flipy else 0])
        target = points * sign + bias
        kp = [cv.KeyPoint(float(x), float(y), 15, 0) for x, y in target.tolist()]
        desc = orb.compute(np.ascontiguousarray(orient(high, mode)), kp)[1]
        if mode == "same":
            query = desc
        dist, idx = cv.batchDistance(
            query,
            desc,
            cv.CV_32S,
            normType=cv.NORM_HAMMING,
            K=3 if mode == "same" else 2,
        )
        votes = {}
        for i in np.flatnonzero(
            (dist[:, -2] <= 49) & (dist[:, -2] < 0.76 * dist[:, -1])
        ):
            j = idx[i, -2]
            if i == j:
                continue
            x, y = points[i]
            p, q = points[j]
            if (p - x) ** 2 + (q - y) ** 2 < max(24, 0.06 * w) ** 2:
                continue
            shift = tuple(target[j] - points[i])
            votes.setdefault(shift, []).append((int(x), int(y)))
        for shift, group in votes.items():
            if len(group) < 3 or len(set(group)) < 3:
                continue
            # Each inlier must support the same transform locally, not just
            # agree with distant points across periodic structures.
            if len(group) > 100:
                group = group[:100]
            for x, y in group:
                local = [
                    (p, q) for p, q in group if abs(x - p) <= 14 and abs(y - q) <= 14
                ]
                if len(local) < 3:
                    continue
                u, v = np.rint(np.mean(local, axis=0)).astype(int)
                p, q = sign * (np.array([u, v]) + shift - bias)
                if max(abs(u - p), abs(v - q)) < 24:
                    continue
                if min(u, v, p, q, w - u - 1, w - p - 1, h - v - 1, h - q - 1) < 12:
                    continue
                src = [int(u - 12), int(v - 12), 24, 24]
                dst = [int(p - 12 + flipx), int(q - 12 + flipy), 24, 24]
                left, top = src[:2]
                right, bottom = dst[:2]
                if max(abs(left - right), abs(top - bottom)) < 24:
                    continue
                if np.hypot(left - right, top - bottom) < max(24, 0.06 * w):
                    continue
                first = a[top : top + 24, left : left + 24]
                second = orient(a[bottom : bottom + 24, right : right + 24], mode)
                if not textured(first) or not textured(second):
                    continue
                ev = evidence(first, second, 0.88)
                if not ev:
                    continue
                obj = any(abs(u - cx) < 16 and abs(v - cy) < 16 for cx, cy in objects)
                yield dict(
                    kind="W1",
                    mode=mode,
                    src=src,
                    dst=dst,
                    inliers=len(local),
                    object=obj,
                    **ev,
                )
                break


def scan_photos(image):
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY) if image.ndim == 3 else image
    boxes = list(regions(gray))
    hits = []
    for box in boxes:
        x, y, w, h = box
        a = gray[y : y + h, x : x + w]
        if max(w, h) > 900:
            scale = max(w, h) / 900
            small = cv.resize(
                a, (round(w / scale), round(h / scale)), interpolation=cv.INTER_AREA
            )
        else:
            small = a
        for hit in models(small):
            if small is not a:
                for key in ("src", "dst"):
                    l, t, _, _ = hit[key]
                    hit[key] = [
                        round(l * w / small.shape[1]),
                        round(t * h / small.shape[0]),
                        round(24 * w / small.shape[1]),
                        round(24 * h / small.shape[0]),
                    ]
            if any(
                r["region"] == box
                and r["mode"] == hit["mode"]
                and sorted([r["src"], r["dst"]]) == sorted([hit["src"], hit["dst"]])
                for r in hits
            ):
                continue
            hits.append(dict(region=box, **hit))
    return boxes, hits


def independent_grain(u, v, kind):
    """Check fine residuals away from dominant edges, on the native pixel grid."""

    def planes(a):
        b = cv.GaussianBlur(a, (5, 5), 1)
        strength = cv.magnitude(
            cv.Sobel(b, cv.CV_32F, 1, 0), cv.Sobel(b, cv.CV_32F, 0, 1)
        )
        # Mixed second differences annihilate horizontal and vertical lines.
        grain = cv.Sobel(a, cv.CV_32F, 1, 1, ksize=3) * 0.5
        return strength[1:-1, 1:-1], grain[1:-1, 1:-1]

    dx, x = planes(u)
    dy, y = planes(v)
    mask = (dx <= np.percentile(dx, 60)) & (dy <= np.percentile(dy, 60))
    if kind == "W2a":
        h, _w = u.shape
        mask[h // 4 : -h // 4] = False
    if mask.sum() < max(40, 0.15 * u.size):
        return
    a, b = x[mask], y[mask]
    if min(np.median(abs(a)), np.median(abs(b))) < 1.5:
        return
    grain = corr(np.clip(a, -8, 8), np.clip(b, -8, 8))
    if grain < (0.80 if kind == "W1" else 0.90):
        return
    if kind == "W1":
        # Local support must survive removal of the strongest edge and be
        # distributed across the patch, not just a shared glyph or corner.
        for pa, pb in zip(
            np.vsplit(film.highpass(u), 2), np.vsplit(film.highpass(v), 2)
        ):
            for qa, qb in zip(np.hsplit(pa, 2), np.hsplit(pb, 2)):
                if corr(qa, qb) < 0.78:
                    return
    return round(grain, 6)


def local_support(a, hit):
    """Reject bilateral templates, repeated fields, and periodic third copies."""
    x, y, w, h = hit["src"]
    l, t, _, _ = hit["dst"]
    gray = cv.cvtColor(a, cv.COLOR_BGR2GRAY) if a.ndim == 3 else a
    hp = film.highpass(gray)
    u = hp[y : y + h, x : x + w]
    v = orient(hp[t : t + h, l : l + w], hit["mode"])
    for p in (u, v):
        if max(abs(corr(p[:, d:], p[:, :-d])) for d in range(2, w // 2 + 1)) > 0.6:
            return False
        if max(abs(corr(p[d:], p[:-d])) for d in range(2, h // 2 + 1)) > 0.6:
            return False
    for template in (u, orient(u, hit["mode"])):
        scores = cv.matchTemplate(
            hp, np.ascontiguousarray(template), cv.TM_CCOEFF_NORMED
        )
        for i, j in ((x, y), (l, t)):
            scores[max(0, j - h) : j + h, max(0, i - w) : i + w] = 0
        if scores.max() > 0.78:
            return False
    # A match extending to most of the overlapping field belongs to the
    # cross-panel review, not a bounded stamp. Exclude the matched object core.
    H, W = gray.shape
    target = orient(hp, hit["mode"])
    dx = (W - l - w if hit["mode"] in ("horizontal", "180") else l) - x
    dy = (H - t - h if hit["mode"] in ("vertical", "180") else t) - y
    left, top = max(0, -dx), max(0, -dy)
    right, bottom = min(W, W - dx), min(H, H - dy)
    first = hp[top:bottom, left:right].copy()
    second = target[top + dy : bottom + dy, left + dx : right + dx].copy()
    if min(first.shape) >= 2 * min(w, h):
        for b in (first, second):
            b[
                max(0, y - top - h) : y - top + 2 * h,
                max(0, x - left - w) : x - left + 2 * w,
            ] = 0
        if corr(first, second) > 0.66:
            return False
    return True


def photographic_context(a, hit):
    """Reject gutters, merged channels, low-palette graphics, borders and glyphs."""
    left, top, w, h = hit["src"]
    right, bottom, _, _ = hit["dst"]
    if a.ndim == 2:
        a = a[:, :, None]
    src = a[top : top + h, left : left + w]
    dst = orient(a[bottom : bottom + h, right : right + w], hit["mode"])
    if src.shape != dst.shape or np.abs(src.astype(float) - dst).mean() > 10:
        return False
    if src.shape[2] == 3:
        # Strong chromatic mismatch under a luminance correspondence is typical
        # of channel merges, even when a dominant channel is the same.
        if np.abs(src.astype(float) - dst).mean((0, 1)).max() > 14:
            return False
        a = cv.cvtColor(a, cv.COLOR_BGR2GRAY)
    else:
        a = a[:, :, 0]
    between = a[
        min(top, bottom) : max(top, bottom) + h, min(left, right) : max(left, right) + w
    ]
    for axis in (0, 1):
        if np.min(between.std(axis=axis)) < 1:
            return False
        if np.max((between >= 247).mean(axis=axis)) > 0.90:
            return False
    for x, y in ((left, top), (right, bottom)):
        patch = a[y : y + h, x : x + w]
        hist = np.bincount(patch.ravel()) / patch.size
        p = hist[hist > 0]
        if -p @ np.log2(p) < 5.5 or hist.max() > 0.12:
            return False
        # Natural texture must extend beyond the common edge. A thin line or
        # colored lettering on a flat background cannot supply this support.
        outer = a[max(0, y - 8) : y + h + 8, max(0, x - 8) : x + w + 8]
        residual = np.abs(film.highpass(outer))
        if (residual > 2).mean() < 0.55:
            return False
        if ((outer < 9) | (outer > 246)).mean() > 0.12:
            return False
        if np.median(abs(cv.Laplacian(patch, cv.CV_32F))) < 9:
            return False
        if np.median(abs(cv.Sobel(patch, cv.CV_32F, 1, 1))) * 0.5 < 3:
            return False
        for axis in (0, 1):
            if np.median(patch.std(axis=axis)) < 8:
                return False
    return local_support(a, hit)


def matched_object(a, hit):
    """Test whether the supported transform also carries a whole compact object."""
    x, y, w, h = hit["src"]
    l, t, _, _ = hit["dst"]
    mode = hit["mode"]
    flip_x = mode in ("horizontal", "180")
    flip_y = mode in ("vertical", "180")
    smooth = cv.GaussianBlur(a, (5, 5), 1)
    edges = cv.Canny(smooth, 35, 80)
    edges = cv.morphologyEx(edges, cv.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    for c in cv.findContours(edges, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        u, v, s, b = cv.boundingRect(c)
        if not (
            0.5 < s / b < 2 and min(s, b) >= 24 and cv.contourArea(c) > 0.45 * s * b
        ):
            continue
        if not (u <= x + w // 2 < u + s and v <= y + h // 2 < v + b):
            continue
        p = l + (x + w - u - s if flip_x else u - x)
        q = t + (y + h - v - b if flip_y else v - y)
        if p < 0 or q < 0 or p + s > a.shape[1] or q + b > a.shape[0]:
            continue
        if abs(p - u) < s and abs(q - v) < b:
            continue
        first = a[v : v + b, u : u + s]
        second = orient(a[q : q + b, p : p + s], mode)
        ev = evidence(first, second, 0.88)
        if ev and corr(first, second) >= 0.94:
            return {"src": [u, v, s, b], "dst": [p, q, s, b], **ev}


def verify(image, hit):
    if hit["kind"] == "W3":
        return hit
    if hit["kind"].startswith("W2") and hit["region"][2] < 2.25 * hit["region"][3]:
        return
    x, y, w, h = hit["region"]
    a = image[y : y + h, x : x + w]
    if hit["kind"] == "W1" and not photographic_context(a, hit):
        return
    if a.ndim == 3:
        a = cv.cvtColor(a, cv.COLOR_BGR2GRAY)
    patches = []
    for key in ("src", "dst"):
        l, t, u, v = hit[key]
        if l < 0 or t < 0 or l + u > w or t + v > h:
            return
        patches.append(a[t : t + v, l : l + u])
    p, q = patches
    q = orient(q, hit["mode"])
    if hit["kind"] == "W1":
        if min(p.shape) < 24 or min(h, w) < 48:
            return
        if any(n % 2 for n in p.shape):
            p, q = (
                p[: p.shape[0] // 2 * 2, : p.shape[1] // 2 * 2],
                q[: q.shape[0] // 2 * 2, : q.shape[1] // 2 * 2],
            )
        if not textured(p) or not textured(q):
            return
        if corr(p, q) < 0.90:
            return
        ev = evidence(p, q, 0.88)
        if not ev:
            return
        hit = {**hit, **ev}
    grain = independent_grain(p, q, hit["kind"])
    if grain is not None:
        if hit["kind"] == "W1":
            hit = {**hit, "whole_object": matched_object(a, hit)}
        return dict(hit, grain=grain)


def scan(image):
    """Return only leads passing native-resolution verification."""
    regions, photo = scan_photos(image)
    strips, blots = scan_blots(image)
    return {
        "panels": regions,
        "strips": strips,
        "hits": [v for r in photo + blots if (v := verify(image, r))],
    }


def check_row(task):
    r, row = task
    im = read(r)
    return [{**r, **v} for hit in row["hits"] if (v := verify(im, hit))]


def screen(stage, workers=4):
    start = time.time()
    inventory = {r["sha"]: r for r in json.loads((OUT / "inventory.json").read_bytes())}
    tasks = []
    with (OUT / (stage + ".jsonl")).open() as f:
        for line, sha in zip(f, inventory, strict=True):
            row = json.loads(line)
            assert row["sha"] == sha
            if row["hits"] and "/overlays/" not in inventory[sha]["path"]:
                tasks.append((inventory[sha], row))
    with ProcessPoolExecutor(workers, initializer=film.setup) as pool:
        survivors = [
            hit for hits in pool.map(check_row, tasks, chunksize=4) for hit in hits
        ]
    (OUT / (stage + "-candidates.json")).write_text(json.dumps(survivors, indent=1))
    (OUT / (stage + "-screen-metrics.json")).write_text(
        json.dumps({"start": start, "end": time.time(), "workers": workers})
    )
    print(len(survivors), len({r["paper"] for r in survivors}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["photo", "blot", "screen"])
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--sample", type=int, default=0)
    args = parser.parse_args()
    if args.stage == "screen":
        for stage in ("blot", "photo"):
            screen(stage, args.workers)
    else:
        run(args.stage, args.workers, args.sample)
