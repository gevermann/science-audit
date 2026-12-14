"""Within-paper forensic triage. Run as a module with prepare, scan or review.
Coordinates are native, half-open xywh. No database writes.
"""

import argparse
import hashlib
import itertools
import json
import re
import sqlite3
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image
from scipy.fft import irfft2, next_fast_len, rfft2

from tools.scanners import blot_band_clone_v2_scanner as film
from tools.scanners import papermill_cross_corpus_v3_scanner as corpus

OUT = Path("data/sweeps/blot_rot_flip_speckle_v4_w31")
read, dump = corpus.read, corpus.dump
MODES = ("identity", "horizontal", "vertical", "180")
SCALES = (0.85, 1.0, 1.15)


def inventory():
    loose = read(corpus.v1.OUT / "loose.json")
    by_path = {}
    for pid, row in read(OUT.parent / "border_channel_if_w30/manifest.json").items():
        for name in row["figures"]:
            by_path[name] = pid
    for path in sorted(Path("data").rglob("*")):
        if (
            not corpus.RASTER.search(path.name)
            or "overlays" in path.parts
            or (OUT in path.parents and "fresh" not in path.parts)
        ):
            continue
        pid = corpus.original(path, loose)
        if (
            not pid
            and path.parts[2].startswith("contagion_portfolio")
            and re.fullmatch("PMC[0-9]+", path.parent.name)
            and re.fullmatch("PMC[0-9]+", path.parent.parent.name)
            and not corpus.DERIVED.search(str(path))
        ):
            pid = path.parent.name
        if pid:
            by_path[str(path)] = pid
    found = {}
    for name, pid in sorted(by_path.items()):
        sha = hashlib.sha256(Path(name).read_bytes()).hexdigest()
        found.setdefault((pid, sha), {"path": name, "paper": pid, "sha": sha})
    return list(found.values())


def decode(r):
    p = Path(r["path"])
    b = p.read_bytes()
    if hashlib.sha256(b).hexdigest() != r["sha"]:
        raise ValueError(p)
    if p.suffix.lower() in (".tif", ".tiff", ".gif"):
        with Image.open(p) as im:
            return np.asarray(im.convert("RGB"))[:, :, ::-1].copy()
    a = cv.imdecode(np.frombuffer(b, np.uint8), cv.IMREAD_COLOR)
    if a is None:
        raise ValueError(p)
    return a


def segment(r):
    image = decode(r)
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    out = []
    for s in film.extract(image):
        x, y, w, h = s.box
        if w < 60:
            continue
        a = gray[y : y + h, x : x + w]
        if s.inverted:
            a = 255 - a
        out.append(
            (
                {
                    "box": s.box,
                    "inverted": s.inverted,
                    "peaks": [c * h / film.H for l, b, c in s.peaks],
                },
                a.tobytes(),
            )
        )
    return out


def prepare(workers):
    start = time.monotonic()
    files = inventory()
    dump(OUT / "inventory.json", files)
    print("inventory", len(files), flush=True)
    unique = {r["sha"]: r for r in files}
    cache = {}
    with (
        (OUT / "pixels.bin").open("wb") as f,
        ProcessPoolExecutor(workers, initializer=film.setup) as pool,
    ):
        for i, (sha, rows) in enumerate(
            zip(unique, pool.map(segment, unique.values(), chunksize=8))
        ):
            cache[sha] = []
            for meta, pixels in rows:
                cache[sha].append(dict(meta, offset=f.tell()))
                f.write(pixels)
            if i % 2000 == 0:
                print(i, time.monotonic() - start, flush=True)
    rows = [dict(r, **meta) for r in files for meta in cache[r["sha"]]]
    dump(OUT / "strips.json", rows)
    dump(
        OUT / "prepare.json",
        {
            "figures": len(files),
            "hashes": len(unique),
            "papers": len({r["paper"] for r in files}),
            "strips": len(rows),
            "seconds": time.monotonic() - start,
        },
    )


# Coarse retrieval. A 60-pixel tile centered on each adjacent lane pair
# slides across the entire other strip. The DFT is circular only in y
# (one row of vertical tolerance). Refinement uses valid pixels only.


def anchors(row):
    w = row["box"][2]
    p = row["peaks"]
    return sorted(
        {max(0, min(w - 60, round((a + b) / 2) - 30)) for a, b in itertools.pairwise(p)}
    )


def coarse(images, rows, threshold=0.74):
    templates = []
    owners = []
    offsets = []
    for i, (im, row) in enumerate(zip(images, rows)):
        hp = film.highpass(im)
        for x in anchors(row):
            a = cv.resize(hp[:, x : x + 60], (20, 8), interpolation=cv.INTER_AREA)
            a -= a.mean()
            a /= max(1.0e-6, cv.norm(a))
            templates.extend(film.orient(a, m) for m in range(4))
            owners.extend([i] * 4)
            offsets.extend([x] * 4)
    if not templates:
        return
    templates = np.stack(templates)
    owners = np.array(owners)
    offsets = np.array(offsets)
    inverted = np.array([row.get("inverted", False) for row in rows])
    spectra = {}
    for j, im in enumerate(images):
        hp = film.highpass(im)
        n = owners.searchsorted(j, side="right")
        for scale in SCALES:
            w = max(20, round(im.shape[1] / (3 * scale)))
            target = cv.resize(hp, (w, 8), interpolation=cv.INTER_AREA)
            size = next_fast_len(w, real=True)
            if size not in spectra:
                if len(spectra) > 5:
                    spectra.clear()
                spectra[size] = rfft2(templates, s=(8, size)).conj()

            # Sliding centered sum of squares of all valid target windows.
            def sums(a):
                prefix = np.cumsum(np.r_[0.0, a.sum(axis=0)], dtype=np.float64)
                return prefix[20:] - prefix[:-20]

            norm = np.sqrt(
                np.maximum(1.0e-8, sums(target**2) - sums(target) ** 2 / 160)
            )
            cc = irfft2(spectra[size][:n] * rfft2(target, s=(8, size)), s=(8, size))
            score = np.maximum(np.maximum(cc[:, 0], cc[:, 1]), cc[:, -1])[:, : w - 19]
            score /= norm.astype(np.float32)
            step = im.shape[1] / w
            # Self matches must use two spatially disjoint intervals.
            start = owners.searchsorted(j)
            dst = np.arange(w - 19) * step
            src = offsets[start:n, None]
            score[start:][(dst + 20 * step > src + 3) & (dst < src + 57)] = -1
            best = score.argmax(axis=1)
            values = score[np.arange(n), best]
            # Self and reversed-polarity candidates have fewer comparisons
            # and can tolerate more aliasing at the proposal stage.
            sensitive = (owners[:n] == j) | (inverted[owners[:n]] != inverted[j])
            for k in np.flatnonzero(
                (values >= threshold) | (sensitive & (values >= 0.82))
            ):
                yield (
                    int(owners[k]),
                    j,
                    int(k % 4),
                    int(offsets[k]),
                    float(best[k] * step),
                    20 * step,
                    float(values[k]),
                )


def load_images(rows):
    data = np.memmap(OUT / "pixels.bin", dtype=np.uint8, mode="r")
    return [
        np.ndarray(
            (r["box"][3], r["box"][2]), dtype=np.uint8, buffer=data, offset=r["offset"]
        )
        for r in rows
    ]


def groups():
    result = defaultdict(list)
    for r in read(OUT / "strips.json"):
        result[r["paper"]].append(r)
    return sorted(result.items(), key=lambda t: -len(t[1]))


def propose(images, rows):
    # Also seed whole-strip fits at the exact observed width ratio. This
    # protects faint lanes when a different, stronger pair wins the FFT.
    small = np.stack(
        [cv.resize(a, (36, 9), interpolation=cv.INTER_AREA) for a in images]
    ).astype("f")
    small -= small.mean((1, 2), keepdims=True)
    small /= np.maximum(1.0e-6, np.linalg.norm(small, axis=(1, 2), keepdims=True))
    w = np.array([a.shape[1] for a in images])
    ratio = w[None, :] / w[:, None]
    good = np.triu((ratio >= 0.78) & (ratio <= 1.27), 1)
    for m in range(4):
        sims = (
            np.stack([film.orient(x, m).ravel() for x in small])
            @ small.reshape(len(small), -1).T
        )
        for i, j in zip(*np.where(good & (sims > 0.79))):
            yield int(i), int(j), m, 0, 0, int(w[j]), float(sims[i, j]), int(w[i])
    # Prefer the original high-confidence tiles when two different
    # offsets clear every gate for the same pair and orientation.
    secondary = []
    for t in coarse(images, rows, 0.90):
        if t[-1] >= 0.90:
            yield *t, 60
        else:
            secondary.append((*t, 60))
    yield from secondary


def retrieve(item):
    pid, rows = item
    images = load_images(rows)
    proposals = list(propose(images, rows))
    return pid, proposals


def search(workers):
    start = time.monotonic()
    tasks = groups()
    n = 0
    with (
        ProcessPoolExecutor(workers, initializer=film.setup) as pool,
        (OUT / "seeds.jsonl").open("w") as f,
    ):
        for i, (pid, seeds) in enumerate(pool.map(retrieve, tasks)):
            f.write(json.dumps([pid, seeds], separators=(",", ":")) + "\n")
            n += len(seeds)
            if i % 100 == 0:
                print(i, n, time.monotonic() - start, flush=True)
    dump(OUT / "search.json", {"seeds": n, "seconds": time.monotonic() - start})


def corr(a, b):
    x = a.astype("f").ravel()
    y = b.astype("f").ravel()
    x -= x.mean()
    y -= y.mean()
    return float((x @ y) / max(1e-9, cv.norm(x) * cv.norm(y)))


def align(a, b, seed):
    i, j, m, x, y, v, _quality, u = seed
    h, w = a.shape
    k, _n = b.shape
    if i == j and w < 120:
        return
    # Move the source into target orientation, then estimate residual
    # subpixel registration from intensities, never from background scores.
    x = w - x - u if m & 1 else x
    src = film.orient(a, m)
    sx = v / u
    sy = k / h
    warp = np.array([[sx, 0, y - x * sx + (sx - 1) / 2], [0, sy, (sy - 1) / 2]], "f")
    local = src[:, x : x + u]
    localwarp = warp.copy()
    localwarp[0, 2] += x * sx
    init = cv.warpAffine(
        b,
        localwarp,
        (u, h),
        flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP,
        borderMode=cv.BORDER_REFLECT,
    )
    # Reject coarse aliases before fitting.
    margin = min(5, h // 5)
    if (
        cv.minMaxLoc(
            cv.matchTemplate(
                film.highpass(init),
                film.highpass(local)[margin:-margin, 5:-5],
                cv.TM_CCOEFF_NORMED,
            )
        )[1]
        < 0.70
    ):
        return
    try:
        score, matrix = cv.findTransformECC(
            local, b, localwarp, cv.MOTION_AFFINE, (3, 20, 1.0e-5), None, 3
        )
    except cv.error:
        return
    if (
        score < 0.83
        or not 0.78 <= matrix[0, 0] <= 1.27
        or abs(matrix[1, 0]) > 0.05
        or abs(matrix[0, 1]) > 0.15
        or not 0.65 * sy < matrix[1, 1] < 1.4 * sy
    ):
        return
    matrix[:, 2] -= matrix[:, 0] * x
    aligned = cv.warpAffine(
        b,
        matrix,
        (w, h),
        flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP,
        borderMode=cv.BORDER_REFLECT,
    )
    return src, aligned, matrix, x


def residual(a):
    # A small antialias filter limits resampling noise before high-pass.
    z = cv.GaussianBlur(a.astype("f"), (3, 3), 0.5)
    return z - cv.GaussianBlur(z, (0, 0), 0.75)


def measure(a, b):
    # Remove the core in BOTH strips and add a guard around it.
    hp, hq = residual(a), residual(b)
    mask = np.minimum(a > np.percentile(a, 25), b > np.percentile(b, 25))
    mask = cv.erode(mask.astype("uint8"), np.ones((3, 3), "uint8")).astype(bool)
    if mask.sum() < max(120, 0.23 * a.size):
        return
    bg = min(hp[mask].std(), hq[mask].std())
    shifts = [abs(corr(hp[:, s:], hq[:, :-s])) for s in (7, 11)]
    shifts.extend(abs(corr(hp[:, :-s], hq[:, s:])) for s in (7, 11))
    shifts.append(abs(corr(hp, np.roll(hq, hq.shape[1] // 3, axis=1))))
    return {
        "hp": corr(hp, hq),
        "bg": corr(hp[mask], hq[mask]),
        "noise": float(bg),
        "null": max(shifts),
    }


def bounds(mat, w, h, n, mode, internal, x, u):
    # Bound both footprints including shear. Never score reflected padding.
    sx, tx = map(float, mat[0, [0, 2]])
    shear = float(mat[0, 1]) * (h - 1)
    left = max(0, int(np.ceil((-tx - min(0, shear)) / sx)))
    right = min(w, int(np.floor((n - 1 - tx - max(0, shear)) / sx)) + 1)
    if internal:
        if mode & 1:
            mid = (w - 1 - tx) / (1 + sx)
            if x + u / 2 < mid:
                right = min(right, int(mid) - 1)
            else:
                left = max(left, int(mid) + 2)
        elif tx > 0:
            right = min(right, int(tx + left * sx))
        else:
            left = max(left, int(np.ceil(tx + right * sx)))
    return left, right


def verify(images, rows, seed, debug=False):
    i, j, m, _, _, _, _, u = seed
    fit = align(images[i], images[j], seed)
    if fit is None:
        return
    a, b, mat, x = fit
    h, w = a.shape
    k, n = images[j].shape
    l, r = bounds(mat, w, h, n, m, i == j, x, u)
    if r - l < 60:
        return
    windows = [(l, r)]
    if r - l > 65:
        left = max(l, min(r - 60, x))
        windows.append((left, left + 60))
    for left, right in windows:
        # Restrict the vertical interval to pixels mapped inside B.
        ys = np.arange(2, h - 2)
        mapped = (
            ys[:, None] * mat[1, 1]
            + mat[1, 2]
            + np.array([left, right - 1]) * mat[1, 0]
        )
        ys = ys[((mapped >= 0) & (mapped <= k - 1)).all(axis=1)]
        if len(ys) < 8:
            continue
        top, bottom = int(ys[0]), int(ys[-1] + 1)
        x1, x2 = (w - right, w - left) if m & 1 else (left, right)
        y1, y2 = (h - bottom, h - top) if m & 2 else (top, bottom)
        corners = (
            np.array([[s, t, 1] for s in (left, right - 1) for t in (top, bottom - 1)])
            @ mat.T
        )
        bx, by = np.floor(corners.min(axis=0)).astype(int).tolist()
        ex, ey = (np.ceil(corners.max(axis=0)).astype(int) + 1).tolist()
        if ex - bx < 60 or (i == j and max(bx, x1) < min(ex, x2)):
            continue
        peaks = [
            sum(lo <= p < hi for p in rows[idx]["peaks"])
            for idx, lo, hi in [(i, x1, x2), (j, bx, ex)]
        ]
        if min(peaks) < 2:
            continue
        aa = a[top:bottom, left:right]
        bb = b[top:bottom, left:right]
        hp = residual(aa)
        if corr(hp, residual(bb)) < 0.88:
            continue
        stats = measure(aa, bb)
        if not stats or stats["bg"] < 0.55 or stats["noise"] < 1.2:
            continue
        # Check for genuinely textured flanks, excluding the band edges too.
        flank = (aa >= np.percentile(aa, 55)) & (bb >= np.percentile(bb, 55))
        if flank.sum() < 80 or min(hp[flank].std(), residual(bb)[flank].std()) < 0.75:
            continue
        counts = np.bincount((aa // 8).ravel(), minlength=32)
        freq = counts[counts > 0] / aa.size
        entropy = float(-sum(freq * np.log2(freq)))
        if entropy < 2:
            continue
        other = 0
        for t, c in enumerate(images):
            if t in (i, j) or rows[t]["path"] not in (rows[i]["path"], rows[j]["path"]):
                continue
            for ref in (hp, residual(bb)):
                other = max(
                    other,
                    abs(
                        corr(
                            ref, residual(cv.resize(c, (w, h))[top:bottom, left:right])
                        )
                    ),
                )
        margin = stats["hp"] - max(other, stats["null"])
        if margin < 0.40 and not debug:
            continue
        return dict(
            i=i,
            j=j,
            mode=MODES[m],
            matrix=mat.tolist(),
            boxes=[[x1, y1, x2 - x1, y2 - y1], [bx, by, ex - bx, ey - by]],
            peaks=peaks,
            entropy=entropy,
            other=other,
            margin=margin,
            **stats,
        )


def matches(images, rows, seeds):
    hits = {}
    for seed in seeds:
        key = tuple(seed[:3])
        if key in hits:
            continue
        hit = verify(images, rows, seed)
        if hit:
            hits[key] = hit
    return list(hits.values())


def check_task(item):
    pid, rows, seeds = item
    return pid, matches(load_images(rows), rows, seeds)


def screen(workers):
    start = time.monotonic()
    lookup = dict(groups())

    def tasks():
        with (OUT / "seeds.jsonl").open() as f:
            for line in f:
                pid, seeds = json.loads(line)
                yield pid, lookup[pid], seeds

    count = 0
    with (
        (OUT / "matches.jsonl").open("w") as f,
        ProcessPoolExecutor(workers, initializer=film.setup) as pool,
    ):
        for i, (pid, hits) in enumerate(pool.map(check_task, tasks())):
            count += len(hits)
            if hits:
                print(json.dumps([pid, hits]), file=f, flush=True)
            if i % 100 == 0:
                print(i, count, time.monotonic() - start, flush=True)
    assert i + 1 == len(lookup)
    dump(OUT / "screen.json", {"hits": count, "seconds": time.monotonic() - start})


SHARED = re.compile(
    r"re[- ]?prob(?:ed|ing)|same (?:membrane|blot|lysate|samples)|shared (?:loading )?control|(?:loading control|actin|gapdh).{0,80}(?:reused|shared|same as)",
    re.IGNORECASE | re.DOTALL,
)
CONTROL = re.compile(r"gapdh|actin|tubulin|vinculin|loading control", re.IGNORECASE)


def disposition(text, labels, internal, mode, incompatible=False):
    """Never infer a label conflict from an OCR difference alone."""
    if (
        not internal
        and SHARED.search(text)
        and (not incompatible or all(CONTROL.search(z) for z in labels))
    ):
        return "shared reference"
    if internal or mode in ("horizontal", "180") or incompatible:
        return "requires visual review"
    return "incompatible labels unestablished"


def proof(a, b):
    def row(x):
        return np.hstack(
            [
                x,
                cv.createCLAHE(3, (6, 2)).apply(x),
                np.clip(128 + 12 * residual(x), 0, 255).astype("uint8"),
            ]
        )

    return np.vstack([row(a), row(b)])


def register_page(doc, gray):
    """Find the figure on pages assembled from individual PDF objects."""
    import pymupdf

    cv.setRNGSeed(0)
    sift = cv.SIFT_create(nfeatures=1600)
    key, features = sift.detectAndCompute(gray, None)
    best = 0
    for page in doc:
        if not page.get_images():
            continue
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(1.5, 1.5), colorspace=pymupdf.csGRAY
        )
        a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
        target, desc = sift.detectAndCompute(a, None)
        if desc is None or len(desc) < 2:
            continue
        pairs = cv.FlannBasedMatcher(
            {"algorithm": 1, "trees": 4}, {"checks": 32}
        ).knnMatch(features, desc, k=2)
        good = list(
            {m.trainIdx: m for m, n in pairs if m.distance < 0.72 * n.distance}.values()
        )
        if len(good) < 12:
            continue
        matrix, mask = cv.estimateAffinePartial2D(
            np.float32([key[m.queryIdx].pt for m in good]),
            np.float32([target[m.trainIdx].pt for m in good]),
        )
        if (
            matrix is not None
            and np.linalg.norm(matrix[0, :2]) > 0.1
            and mask.sum() > best
        ):
            best = int(mask.sum())
            result = page.number, matrix
        if best >= 50:
            break
    if best < 12:
        raise ValueError("Unlocated figure", best)
    num, matrix = result
    page = doc[num]
    pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), colorspace=pymupdf.csGRAY)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    projected = cv.warpAffine(
        a, 2 * matrix, gray.shape[::-1], flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP
    )
    score = corr(projected, gray)
    if score < 0.68:
        raise ValueError("Ambiguous page", score)
    return projected, {
        "page": num + 1,
        "inliers": best,
        "render_scale": 3,
        "whole_corr": score,
        "matrix": (2 * matrix).tolist(),
        "text": page.get_text(),
    }


def render_pdf(doc, gray):
    """Locate the whole published figure before measuring either candidate."""
    import pymupdf

    def render(page, box, scale):
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(scale, scale),
            clip=box,
            colorspace=pymupdf.csGRAY,
        )
        return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)

    h, w = gray.shape
    best = None
    for page in doc:
        for info in page.get_image_info():
            box = pymupdf.Rect(info["bbox"])
            if (
                box.width < 55
                or box.height < 35
                or abs(box.width * h / (box.height * w) - 1) > 0.12
            ):
                continue

            thumb = render(page, box, 120 / box.width)
            score = corr(
                thumb, cv.resize(gray, thumb.shape[::-1], interpolation=cv.INTER_AREA)
            )
            if best is None or score > best[0]:
                best = (score, page.number, box)
    if not best or best[0] < 0.45:
        return register_page(doc, gray)
    score, num, box = best
    page = doc[num]
    rendered = render(page, box, max(3.0, w / box.width))
    resized = cv.resize(rendered, (w, h), interpolation=cv.INTER_AREA)
    small = (min(w, 600), round(h * min(w, 600) / w))
    fit, matrix = cv.findTransformECC(
        cv.resize(gray, small),
        cv.resize(resized, small),
        np.eye(2, 3, dtype="f"),
        cv.MOTION_AFFINE,
        (3, 25, 1.0e-5),
    )
    if fit < 0.85:
        return register_page(doc, gray)
    matrix[:, 2] *= w / small[0]
    projected = cv.warpAffine(
        resized, matrix, (w, h), flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP
    )
    return projected, {
        "page": num + 1,
        "bbox": list(box),
        "whole_ecc": fit,
        "matrix": matrix.tolist(),
        "text": page.get_text(),
    }


def exclusions():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        return {
            str(p)
            for (p,) in db.execute(
                "select id from papers union select pmcid from papers union select paper_id from scanner_hits"
            )
        }


def review():
    """Apply caption and panel checks to dual-format records. No automatic accusations."""
    excluded = exclusions()
    rows = []
    for report in sorted((OUT / "review").glob("PMC*/PMC*-*.json")):
        if report.name.endswith((".labels.json", ".check.json")):
            continue
        data = read(report)
        hit = data["hit"]
        if hit["pid"] in excluded:
            continue
        ocr = report.with_suffix(".labels.json")
        labels = (
            [" ".join(t[1] for t in side or [] if t[2] >= 0.8) for side in read(ocr)]
            if ocr.exists()
            else []
        )
        text = " ".join(f["caption"] + " " + f["text"] for f in data["figures"])
        pdf = data["pdf"]
        decision = disposition(text, labels, hit["kind"] == "internal", hit["mode"])
        if (
            not pdf
            or pdf["hp"] < 0.88
            or pdf["bg"] < 0.55
            or pdf["noise"] < 1.2
            or pdf["hp"] - pdf["null"] < 0.40
        ):
            decision = "PDF insufficient"
        rows.append({"report": str(report), "labels": labels, "decision": decision})
    dump(OUT / "context.json", rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "scan", "review"))
    parser.add_argument("--workers", type=int, default=5)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.stage == "prepare":
        prepare(args.workers)
    elif args.stage == "scan":
        search(args.workers)
        screen(args.workers)
    else:
        review()


if __name__ == "__main__":
    main()
