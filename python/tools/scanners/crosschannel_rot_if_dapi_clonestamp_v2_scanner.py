"""Within-paper geometry proposals. All boxes are native xywh. A maps into B
in panel-local pixels. Angles clockwise in image coordinates after x reflection.
Scores alone never determine sample identity or trigger database writes.
"""

import hashlib
import json
import re
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import border_overlap_single_channel_fluorescence_scanner as fields
from tools.scanners import (
    multiscale_rotation_sift_microscopy_zoom_forensics_scanner as w34,
)

D = Path("data/sweeps/crosschannel_if_clonestamp_v2_w36")


def setup():
    cv.setNumThreads(1)
    cv.ocl.setUseOpenCL(False)
    cv.setRNGSeed(0)


def cut(image, box):
    x, y, w, h = box
    return image[y : y + h, x : x + w]


def segment(image, path=""):
    """Use white-gutter components, retaining wide strips and sparse IF."""
    h, w = image.shape[:2]
    s = max(1, int(np.ceil(max(h, w) / 1800)))
    thumb = (
        image
        if s == 1
        else cv.resize(image, (w // s, h // s), interpolation=cv.INTER_AREA)
    )
    ink = cv.bitwise_not(cv.inRange(thumb, (243,) * 3, (255,) * 3))
    opened = cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones((5, 5), np.uint8))
    for c in cv.findContours(opened, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        x, y, u, v = cv.boundingRect(c)
        if (
            min(u, v) * s < 26
            or max(u, v) * s < 50
            or cv.contourArea(c) < 0.53 * u * v
            or cv.mean(ink[y : y + v, x : x + u])[0] < 173
        ):
            continue
        box = tuple(t * s for t in (x, y, u, v))
        crop = cut(image, box)
        kind = fields.classify(crop)
        if not kind:
            gray = cv.cvtColor(crop, cv.COLOR_BGR2GRAY)
            b, g, r = cv.split(crop)
            peak = cv.max(b, cv.max(g, r))
            color = cv.subtract(peak, cv.min(b, cv.min(g, r)))
            fl = cv.mean(gray)[0] < 98 and cv.mean(color)[0] > 2
            if not fl and max(u, v) < 2.5 * min(u, v):
                continue
            signal = peak if fl else gray
            detail = cv.absdiff(signal, cv.GaussianBlur(signal, (7, 7), 1.6))
            if (
                cv.meanStdDev(signal)[1].item() < 8
                or cv.mean(cv.inRange(detail, 3, 70))[0] < 18
            ):
                continue
            ch = "".join(
                n
                for n, a in zip("BGR", (b, g, r))
                if cv.mean(
                    cv.inRange(a, 36, 255)
                    & cv.inRange(cv.subtract(peak, a), 0, 20)
                    & cv.inRange(color, 22, 255)
                )[0]
                > 2
            )
            if fl and not ch:
                continue
            kind = ch, fl
        yield fields.Panel(path, box, crop, *kind)


def describe(raw, mask, limit=150):
    h, w = raw.shape
    ratio = min(1, 360 / max(h, w))
    if ratio < 1:
        raw = cv.resize(raw, None, fx=ratio, fy=ratio, interpolation=cv.INTER_AREA)
        mask = cv.resize(mask, raw.shape[::-1], interpolation=cv.INTER_NEAREST)
    norm = cv.addWeighted(raw, 1.4, cv.GaussianBlur(raw, (0, 0), 4), -1.1, 80)
    keys, d = cv.SIFT_create(nfeatures=limit, contrastThreshold=0.024).detectAndCompute(
        norm, mask
    )
    xy = np.array([k.pt for k in keys[:limit]], np.float32).reshape(-1, 2)
    return (xy + 0.5) / ratio - 0.5, d[:limit].astype(
        "u1"
    ) if d is not None else np.empty((0, 128), "u1")


def extract(job):
    paper, rows = job
    cache = {}
    for folder in ["cached", "new"]:
        path = w34.OUT / folder / (paper + ".npz")
        if path.exists():
            for item in w34.read(path):
                cache[item.path, item.box] = item
    meta = []
    coords = []
    descriptors = []
    errors = []
    reused = 0
    for row in rows:
        path = row["path"]
        try:
            if hashlib.sha256(Path(path).read_bytes()).hexdigest() != row["sha"]:
                raise ValueError("digest mismatch")
            image = fields.decode(path)
            for p in segment(image, path):
                mask = fields.mask(p)
                for ch in p.channels if p.fluorescence else "Y":
                    feat = cache.get((path, p.box)) if ch == "Y" else None
                    if feat is None:
                        xy, d = describe(fields.plane(p, ch), mask)
                    else:
                        xy, d = feat.xy, feat.desc.astype("u1")
                        reused += 1
                    meta.append((path, p.box, ch, len(xy)))
                    coords.append(xy)
                    descriptors.append(d)
        except (OSError, ValueError, cv.error) as e:
            errors.append((path, repr(e)))
    if meta:
        np.savez(
            D / "features" / f"{paper}.npz",
            meta=json.dumps(meta),
            xy=np.vstack(coords),
            d=np.vstack(descriptors),
        )
    return {
        "paper": paper,
        "figures": len(rows),
        "planes": len(meta),
        "if_planes": sum(m[2] != "Y" for m in meta),
        "panels": len({m[:2] for m in meta}),
        "cached_descriptors": reused,
        "errors": errors,
    }


def run(fn, name, manifest, workers=6):
    jobs = defaultdict(list)
    for row in json.loads((D / (manifest + ".json")).read_bytes()):
        jobs[row["paper"]].append(row)
    (D / "features").mkdir(exist_ok=True)
    start = time.time()
    with (
        ProcessPoolExecutor(workers, initializer=setup) as pool,
        (D / (name + ".jsonl")).open("w") as out,
    ):
        for i, r in enumerate(pool.map(fn, jobs.items(), chunksize=2), 1):
            print(json.dumps(r), file=out, flush=True)
            if i % 200 == 0:
                print(i, time.time() - start, flush=True)
    (D / (name + ".time")).write_text(json.dumps([start, time.time()]))


@dataclass
class Plane:
    path: str
    box: tuple
    ch: str
    xy: np.ndarray
    root: np.ndarray


def roots(d):
    return np.sqrt(d.astype("f") / np.maximum(d.sum(1, keepdims=True, dtype="f"), 1))


def reflected(d):
    # Orientation normalization leaves a y reflection in the local SIFT frame.
    a = d.reshape(-1, 4, 4, 8)[:, ::-1, :, ::-1]
    return np.roll(a, 1, axis=-1).reshape(-1, 128).copy()


def read(paper):
    with np.load(D / "features" / (paper + ".npz"), allow_pickle=False) as f:
        i = 0
        xy = f["xy"]
        d = roots(f["d"])
        for path, box, ch, n in json.loads(str(f["meta"])):
            yield Plane(path, tuple(box), ch, xy[i : i + n], d[i : i + n])
            i += n


def geometry(src, dst, mirror, internal):
    if len(src) < 4:
        return
    a = src.copy()
    if mirror:
        a[:, 0] *= -1
    m, inliers = cv.estimateAffinePartial2D(
        a,
        dst,
        method=cv.RANSAC,
        ransacReprojThreshold=1.65,
        maxIters=350,
        confidence=0.995,
    )
    if m is None or inliers.sum() < 4:
        return
    pts = src[inliers.ravel() > 0]
    if cv.contourArea(cv.convexHull(pts)) < (18 if internal else 30):
        return
    scale = np.linalg.norm(m[:, 0])
    if not 0.48 <= scale <= 2.04 or internal and abs(1 - scale) > 0.08:
        return
    if mirror:
        m[:, 0] *= -1
    yield m, int(inliers.sum())


def models(planes, internal, load=None):
    """Threshold Hellinger affinities before fitting paper-local similarities."""
    if internal:
        for i, p in enumerate(planes):
            if len(p.root) < 4:
                continue
            for flip, d in enumerate((p.root, reflected(p.root))):
                score = d @ p.root.T
                np.fill_diagonal(score, 0)
                k = score.argmax(1)
                j = np.flatnonzero(score[np.arange(len(k)), k] > 0.962)
                if len(j) < 4:
                    # Interpolation weakens keypoint response in the pasted
                    # patch. Expand around an exceptionally close seed pair.
                    if (
                        load
                        and len(p.xy) >= 100
                        and len(j)
                        and np.any(
                            (score[j, k[j]] > 0.99)
                            & (np.linalg.norm(p.xy[j] - p.xy[k[j]], axis=1) > 30)
                        )
                    ):
                        xy, desc = describe(*load(i), limit=440)
                        deep = Plane(p.path, p.box, p.ch, xy, roots(desc))
                        for _, _, m, n in models([deep], True):
                            if (np.linalg.det(m[:, :2]) < 0) == bool(flip):
                                yield i, i, m, n
                    continue
                a, b = p.xy[j], p.xy[k[j]]
                ok = (np.linalg.norm(a - b, axis=1) > 26) & (
                    (a[:, 1] < b[:, 1]) | ((a[:, 1] == b[:, 1]) & (a[:, 0] < b[:, 0]))
                )
                for m, n in geometry(a[ok] - 0.25, b[ok] - 0.25, flip, True):
                    yield i, i, m, n
        return
    ids = [i for i, p in enumerate(planes) if p.ch != "Y" and len(p.xy) >= 4]
    if len(ids) < 2:
        return
    # Bounded blocks avoid quadratic memory even with large IF grids.
    sizes = [min(len(planes[i].xy), 72) for i in ids]
    owners = np.repeat(ids, sizes)
    xy = np.vstack([planes[i].xy[:72] for i in ids])
    d = np.vstack([planes[i].root[:72] for i in ids])
    for flip, query in enumerate((d, reflected(d))):
        for start in range(0, len(ids), 12):
            lo, hi = sum(sizes[:start]), sum(sizes[: start + 12])
            if len(d) > 4800:
                # Block by target too for large papers.
                step = 3000
            else:
                step = len(d)
            groups = defaultdict(list)
            for b in range(lo, len(d), step):
                scores = query[lo:hi] @ d[b : b + step].T
                # Ignore high-multiplicity matches such as repeated lettering.
                local = np.flatnonzero((scores > 0.965).ravel())
                left, right = np.divmod(local, scores.shape[1])
                keep = np.bincount(left)[left] <= 6
                left, right = left[keep], right[keep]
                left += lo
                right += b
                ok = owners[left] < owners[right]
                for j, k in zip(left[ok].tolist(), right[ok].tolist()):
                    groups[int(owners[j]), int(owners[k])].append((j, k))
            for (i, j), pairs in groups.items():
                if len(pairs) < 4:
                    continue
                p, q = planes[i], planes[j]
                if p.path == q.path and p.box == q.box:
                    continue
                a, c = np.array(pairs).T
                if len(pairs) > 120 or len(set(a)) < 4 or len(set(c)) < 4:
                    continue
                for m, n in geometry(xy[a] - 0.25, xy[c] - 0.25, flip, False):
                    yield i, j, m, n


def params(m):
    mirror = bool(np.linalg.det(m[:, :2]) < 0)
    x, y = m[:, 0] * (-1 if mirror else 1)
    return {
        "scale": float(np.hypot(x, y)),
        "angle": float(np.degrees(np.arctan2(y, x)) % 360),
        "mirror": mirror,
        "matrix": m.tolist(),
    }


def valid_pair(p, q, m, caption=""):
    if re.search(
        r"\binsets?|higher magnification|enlarged (view|area)|magnified (view|region)|time[- ]lapse",
        caption,
        re.IGNORECASE,
    ):
        return False
    if p.path != q.path:
        return True
    if p.box == q.box:
        return False
    x, y, w, h = p.box
    u, v, r, s = q.box
    row = abs(y + h / 2 - v - s / 2) < 0.36 * min(h, s)
    col = abs(x + w / 2 - u - r / 2) < 0.36 * min(w, r)
    aligned = np.linalg.norm(m[:, :2] - np.eye(2)) < 0.075 and np.linalg.norm(
        m[:, 2]
    ) < 0.12 * min(w, h, r, s)
    return not (row or col and aligned)


def raw_mask(p, image):
    im = cut(image, p.box)
    panel = fields.Panel(p.path, p.box, im, p.ch, p.ch != "Y")
    raw = fields.plane(panel, p.ch)
    return raw, fields.mask(panel) if p.ch != "Y" else cv.inRange(raw, 4, 251)


def align(a, b, m):
    raw, ma = a
    target, mb = b
    size = target.shape[::-1]
    x = cv.warpAffine(raw, m, size)
    mask = cv.warpAffine(ma, m, size, flags=cv.INTER_NEAREST) & mb
    mask = cv.erode(mask, np.ones((3, 3), "u1"))
    return fields.highpass(x), fields.highpass(target), mask


def entropy(a):
    h = cv.calcHist([a], [0], None, [64], [0, 256]).ravel() / a.size
    h = h[h > 0]
    return -h @ np.log2(h)


def patch(a, b, m):
    """Select the strongest disjoint, textured window with distributed support."""
    x, y, mask = align(a, b, m)
    size = 22

    def box(t):
        return cv.boxFilter(t, -1, (size, size), normalize=True)

    mx, my = box(x), box(y)
    sx = box(x * x) - mx * mx
    sy = box(y * y) - my * my
    score = (box(x * y) - mx * my) / np.sqrt(np.maximum(1, sx * sy))
    score[(box(mask) < 254) | (sx < 24) | (sy < 24)] = 0
    _, peak, _, (u, v) = cv.minMaxLoc(score)
    if u < 11 or v < 11 or u + 11 > x.shape[1] or v + 11 > x.shape[0] or peak < 0.905:
        return
    dst = (u - 11, v - 11, 22, 22)
    src = cv.transform(
        np.array(
            [[[u - 11, v - 11], [u + 10, v - 11], [u + 10, v + 10], [u - 11, v + 10]]],
            "f",
        ),
        cv.invertAffineTransform(m),
    )[0]
    origin = cv.boundingRect(src)
    if cv.rotatedRectangleIntersection(
        cv.minAreaRect(src), ((u - 0.5, v - 0.5), (24, 24), 0)
    )[0]:
        return
    z = cut(b[0], dst)
    if (
        entropy(z) < 3.6
        or min(
            cv.meanStdDev(z[i : i + 11, j : j + 11])[1].item()
            for i in (0, 11)
            for j in (0, 11)
        )
        < 7
    ):
        return
    # A third similar instance or strong short-period autocorrelation vetoes grids.
    autoc = cv.matchTemplate(y, cut(y, dst), cv.TM_CCOEFF_NORMED)
    for l, t, w, h in (origin, dst):
        autoc[max(0, t - 4) : t + h - 15, max(0, l - 4) : l + w - 15] = 0
    if cv.minMaxLoc(autoc)[1] > 0.78:
        return
    r = fields.zncc(cut(x, dst), cut(y, dst), cut(mask, dst))
    if r > 0.905:
        return {
            "zncc": r,
            "source": origin,
            "target": dst,
            "source_corners": src.tolist(),
            "valid": 484,
        }


def verify(a, b, m, internal=False):
    f = patch if internal else overlap
    if not internal and max(b[0].shape) > 540:
        # Avoid full-resolution warps of large uncorrelated montages.
        ratio = 360 / max(b[0].shape)
        small = [
            tuple(
                cv.resize(im, None, fx=ratio, fy=ratio, interpolation=cv.INTER_AREA)
                for im in pair
            )
            for pair in (a, b)
        ]
        reduced = m.copy()
        reduced[:, 2] *= ratio
        x, y, v = align(*small, reduced)
        if fields.zncc(x, y, v) < 0.42:
            return
    trials = [m]
    # Snap only genuinely near-integer rigid models to preserve pixel phase.
    if np.linalg.norm(m[:, :2] - m[:, :2].round()) < 0.018:
        z = m.round()
        center = np.array(a[0].shape[::-1]) / 2
        z[:, 2] = np.round(m[:, 2] + (m[:, :2] - z[:, :2]) @ center)
        trials.append(z)
    if not internal and max(b[0].shape) < 650:
        x, y, v = align(a, b, m)
        delta, rr = cv.phaseCorrelate(x * (v > 0), y * (v > 0))
        if rr > 0.08 and np.linalg.norm(delta) < 2:
            z = m.copy()
            z[:, 2] += delta
            trials.append(z)
    hits = [dict(**r, **params(t)) for t in trials if (r := f(a, b, t))]
    if hits:
        return max(hits, key=lambda h: h["zncc"])


def overlap(a, b, m):
    x, y, mask = align(a, b, m)
    count = cv.countNonZero(mask)
    if count < max(450, 0.065 * min(a[0].size, b[0].size)):
        return
    r = fields.zncc(x, y, mask)
    if r < 0.83:
        return
    l, t, w, h = cv.boundingRect(mask)
    if min(w, h) < 14:
        return
    # Require support across the overlap rather than a single shared mark.
    regions = [
        (l + i * w // 2, t + j * h // 2, w // 2, h // 2)
        for i in range(2)
        for j in range(2)
    ]
    if (
        sum(
            cv.countNonZero(
                cut(mask, box) & cv.inRange(cv.absdiff(cut(x, box), 0), 4, 255)
            )
            >= 22
            for box in regions
        )
        < 3
    ):
        return
    return {"zncc": r, "valid": count, "target": (l, t, w, h)}


def scan(planes, images):
    hits = []
    from functools import lru_cache

    @lru_cache(maxsize=64)
    def data(i):
        p = planes[i]
        if p.path not in images:
            images[p.path] = fields.decode(p.path)
        return raw_mask(p, images[p.path])

    for internal in [True, False]:
        for i, j, m, n in models(planes, internal, data):
            p, q = planes[i], planes[j]
            if not internal and not valid_pair(p, q, m):
                continue
            r = verify(data(i), data(j), m, internal)
            if r:
                hits.append(
                    dict(
                        module="F3" if internal else "F1" if p.ch == q.ch else "F2",
                        a=[p.path, p.box, p.ch],
                        b=[q.path, q.box, q.ch],
                        inliers=n,
                        **r,
                    )
                )
    return hits


def match(job):
    paper, _rows = job
    setup()
    planes = list(read(paper)) if (D / "features" / (paper + ".npz")).exists() else []
    return {"paper": paper, "hits": scan(planes, {})}
