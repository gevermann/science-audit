"""Polar well and excised specimen search. Run as a module with extract, filter, then match.
Angles in degrees CCW, mapping B to A after optional left-right reflection.
Coordinates and radii refer to the original raster. No database writes.
"""

import argparse
import json
import multiprocessing
import pickle
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners.within_paper_blot_rotation_flip_speckle_v4_scanner import decode

OUT = Path("data/sweeps/colony_xenograft_polar_w33")
N = 96
C = (N - 1) / 2
Y, X = np.indices((N, N), dtype=np.float32) - C
R = np.hypot(X, Y)
ANN = (R >= 0.12 * 46) & (R <= 0.88 * 46)
K = np.ones((3, 3), np.uint8)


def setup():
    cv.setNumThreads(1)
    cv.setRNGSeed(0)


@dataclass
class Region:
    kind: str
    paper: str
    path: str
    x: float
    y: float
    radius: float
    gray: np.ndarray
    mask: np.ndarray
    spots: int


def high(g):
    f = g.astype(np.float32)
    return cv.GaussianBlur(f, (0, 0), 0.9) - cv.GaussianBlur(f, (0, 0), 3.4)


def peaks(g, m):
    h = high(g)
    p = (
        (h == cv.erode(h, np.ones((5, 5), np.uint8)))
        & m
        & (h < -max(6, 0.75 * h[m].std()))
    )
    yy, xx = np.nonzero(p)
    if len(xx) < 12 or len(set(zip(xx // 24, yy // 24))) < 6:
        return 0
    return len(xx)


def crop(g, x, y, r):
    return cv.remap(
        g,
        (X * (r / 46) + x).astype("f"),
        (Y * (r / 46) + y).astype("f"),
        cv.INTER_LINEAR,
        borderMode=cv.BORDER_REPLICATE,
    )


def dishes(gray, small, s, paper, path):
    found = []
    for threshold in (244, 225):
        binary = cv.threshold(small, threshold, 255, cv.THRESH_BINARY_INV)[1]
        binary = cv.morphologyEx(binary, cv.MORPH_CLOSE, K)
        for contour in cv.findContours(binary, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)[0]:
            if len(contour) < 18:
                continue
            _x, _y, w, h = cv.boundingRect(contour)
            if min(w, h) < 34 or min(w, h) < 0.86 * max(w, h):
                continue
            area = cv.contourArea(contour)
            if (
                not 0.675 * w * h < area < 0.857 * w * h
                or 4 * np.pi * area < 0.52 * cv.arcLength(contour, True) ** 2
            ):
                continue
            (u, v), (a, b), _ = cv.fitEllipse(contour)
            r = (a + b) / 4
            if abs(r * 2 - w) > 0.15 * w or any(
                np.hypot(u - i, v - j) < max(q, r) * 0.7 for i, j, q in found
            ):
                continue
            g = crop(gray, (u + 0.5) / s - 0.5, (v + 0.5) / s - 0.5, r / s)
            spots = peaks(g, ANN)
            inside = g[ANN]
            if not spots or np.mean(inside > 250) > 0.55 or np.mean(inside < 15) > 0.25:
                continue
            found.append((u, v, r))
            yield Region(
                "C1",
                paper,
                path,
                (u + 0.5) / s - 0.5,
                (v + 0.5) / s - 0.5,
                r / s,
                g,
                ANN,
                spots,
            )


def specimens(gray, im, s, paper, path):
    # Red-brown tissue on neutral/cool backgrounds. Fill only small gaps before contouring.
    b, g, r = cv.split(im)
    red = (
        cv.inRange(r, 48, 248)
        & cv.inRange(cv.subtract(r, g), 18, 163)
        & cv.inRange(cv.subtract(r, b), 10, 175)
    )
    red = cv.morphologyEx(cv.morphologyEx(red, cv.MORPH_OPEN, K), cv.MORPH_CLOSE, K)
    blobs = []
    for co in cv.findContours(red, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)[0]:
        if len(co) < 12:
            continue
        x, y, w, h = cv.boundingRect(co)
        if (
            min(w, h) < 15
            or max(w, h) > min(w, h) * 2.7
            or max(w, h) > 0.38 * max(im.shape)
        ):
            continue
        area = cv.contourArea(co)
        if not 0.43 * w * h < area < 0.92 * w * h or area < 0.74 * cv.contourArea(
            cv.convexHull(co)
        ):
            continue
        mm = cv.moments(co)
        u, v = mm["m10"] / area, mm["m01"] / area
        radius = np.sqrt(area / np.pi)
        blobs.append((u, v, radius, co))
    if len(blobs) < 3:
        return
    centers = np.array([item[:3] for item in blobs])
    for u, v, rad, co in blobs:
        dx, dy, rs = centers.T
        aligned = (np.abs(dy - v) < rad * 1.35) & (np.abs(dx - u) < 18 * rad)
        aligned |= (np.abs(dx - u) < rad * 1.35) & (np.abs(dy - v) < 18 * rad)
        if np.sum(aligned & (rs > 0.48 * rad) & (rs < 2.1 * rad)) < 3:
            continue
        # Equal-area normalization preserves true scale for later verification.
        scale = 29 / rad
        poly = np.rint((co - [u, v]) * scale + C).astype(np.int32)
        if poly.min() < 1 or poly.max() > N - 2:
            continue
        m = cv.drawContours(np.zeros((N, N), np.uint8), [poly], 0, 1, -1)
        x, y = (u + 0.5) / s - 0.5, (v + 0.5) / s - 0.5
        patch = crop(gray, x, y, 46 / scale / s)
        inner = cv.erode(m, K, iterations=5) > 0
        if (
            inner.sum() < 800
            or patch[inner].std() < 7
            or high(patch)[inner].std() < 2.7
        ):
            continue
        yield Region("C2", paper, path, x, y, rad / s, patch, m > 0, 0)


def detect(image, paper="", path=""):
    s = 1 if max(image.shape[:2]) <= 1120 else 1000 / max(image.shape[:2])
    im = (
        cv.resize(image, None, fx=s, fy=s, interpolation=cv.INTER_AREA)
        if s < 1
        else image
    )
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    small = cv.cvtColor(im, cv.COLOR_BGR2GRAY) if s < 1 else gray
    return [*dishes(gray, small, s, paper, path), *specimens(gray, im, s, paper, path)]


def segment(row):
    return detect(decode(row), row["paper"], row["path"])


def extract(name, workers):
    start = time.monotonic()
    rows = json.loads((OUT / (name + ".json")).read_text())
    counts = {"C1": 0, "C2": 0}
    with (
        ProcessPoolExecutor(workers, initializer=setup) as pool,
        (OUT / (name + ".bin")).open("wb") as f,
    ):
        for i, regions in enumerate(pool.map(segment, rows, chunksize=8), 1):
            if regions:
                pickle.dump(regions, f, protocol=5)
            for r in regions:
                counts[r.kind] += 1
            if i % 2000 == 0 or i == len(rows):
                print(i, counts, time.monotonic() - start, flush=True)


def unit(x):
    return x / max(float(np.linalg.norm(x)), 1e-8)


def texture(r):
    if r.kind == "C1":
        f = r.gray.astype("f")
        return cv.GaussianBlur(f, (0, 0), 1.55) - cv.GaussianBlur(f, (0, 0), 4.2)
    m = r.mask.astype(np.float32)

    def smooth(s):
        return cv.GaussianBlur(r.gray * m, (0, 0), s) / np.maximum(
            cv.GaussianBlur(m, (0, 0), s), 1e-5
        )

    return (smooth(1) - smooth(3.4)) * m


def polar(a, lo, hi):
    theta = np.arange(360) * np.pi / 180
    rad = np.linspace(lo, hi, 32)[:, None]
    return cv.remap(
        a,
        (C + rad * np.cos(theta)).astype("f"),
        (C - rad * np.sin(theta)).astype("f"),
        cv.INTER_LINEAR,
    )


def spectrum(r):
    t = texture(r)
    if r.kind == "C1":
        p = polar(t, 0.12 * 46, 0.88 * 46)
    else:
        p = polar(t, 3, 44)
        p = np.vstack(
            (
                unit(p - p.mean(1, keepdims=True)),
                0.55 * unit(polar(r.mask.astype("f"), 14, 45)),
            )
        )
    p = unit(p - p.mean(1, keepdims=True))
    return np.fft.rfft(p, axis=1).astype(np.complex64)


def descriptor(f):
    # Pool neighboring radial bands, discarding the angular phase.
    bands = np.abs(f[:32, 1:41]).reshape(8, 4, 40).mean(1)
    # Remove the radial power envelope shared by otherwise unrelated objects.
    residual = bands - cv.GaussianBlur(bands, (9, 1), 2)
    return unit(residual - residual.mean(0)).ravel()


def ellipse_keys(r):
    m = cv.moments(r.mask.astype(np.uint8))
    ang = np.degrees(0.5 * np.arctan2(2 * m["mu11"], m["mu20"] - m["mu02"]))
    a = cv.getRotationMatrix2D((C, C), -ang, 1)
    g = cv.warpAffine(r.gray, a, (N, N))
    mask = cv.warpAffine(r.mask.astype(np.uint8) * 255, a, (N, N))
    orb = cv.ORB_create(nfeatures=40, edgeThreshold=9, patchSize=17, fastThreshold=6)
    return [
        orb.detectAndCompute(g1, cv.erode(m1, K, iterations=4))[1]
        for g1, m1 in [(g, mask), (cv.flip(g, 1), cv.flip(mask, 1))]
    ]


def rotation(f, g):
    # A left-right reflection samples pi - theta.
    curves = np.fft.irfft(
        np.stack(
            [(f * g.conj()).sum(0), (f * g).sum(0) * (-1.0) ** np.arange(f.shape[1])]
        ),
        n=360,
    )
    flip, angle = np.unravel_index(curves.argmax(), curves.shape)
    return float(curves[flip, angle]), int(angle), bool(flip), curves


def matrix(deg, flip, scale, dx, dy):
    a = cv.getRotationMatrix2D((C, C), float(deg), float(scale))
    if flip:
        a[:, 2] += 2 * C * a[:, 0]
        a[:, 0] *= -1
    a[:, 2] += [dx, dy]
    return a


def warp(arr, M):
    return cv.warpAffine(arr, M, (N, N), flags=cv.INTER_LINEAR)


def zncc(x, y):
    return float(unit(x - x.mean()) @ unit(y - y.mean()))


def refine(a, b, deg, flip):
    # Small similarity increments in target coordinates via a four-column image Jacobian.
    first, second = texture(a), texture(b)
    m = a.mask
    tumor = a.kind == "C2"
    if tumor:
        m = cv.erode(m.astype("B"), K, iterations=4) > 0
    mb = cv.erode(b.mask.astype("B"), K, iterations=4) if tumor else b.mask.astype("B")
    scale = 1.0
    dx = dy = 0.0
    best = None
    for _ in range(13):
        M = matrix(deg, flip, scale, dx, dy)
        t = warp(second, M)
        keep = m & (warp(mb, M) > 0)
        if keep.sum() < 600:
            break
        x, y = first[keep], t[keep]
        z = zncc(x, y)
        if best is None or z > best[0]:
            best = (z, deg % 360, scale, dx, dy, M)
        gx = cv.Sobel(t, cv.CV_32F, 1, 0, scale=0.125)[keep]
        gy = cv.Sobel(t, cv.CV_32F, 0, 1, scale=0.125)[keep]
        u, v = X[keep] - dx, Y[keep] - dy
        J = np.stack([gx, gy, (gx * v - gy * u) / 30, (gx * u + gy * v) / 30])
        err = y - y.mean() - (x - x.mean()) * y.std() / max(x.std(), 0.01)
        step = np.linalg.solve(J @ J.T + np.eye(4) * 0.01, J @ err)
        if np.linalg.norm(step) < 0.018:
            break
        tx, ty, da, ds = np.clip(step, -1.5, 1.5) * 0.82
        dx, dy = np.clip([dx + tx, dy + ty], -6, 6)
        deg += np.degrees(da / 30)
        scale = np.clip(scale * (1 + ds / 30), 0.88, 1.12)
    return best


def verify(a, b, initial):
    peak, angle, flip, curves = initial
    fit = refine(a, b, angle, flip)
    if fit is None or fit[0] < 0.85:
        return
    score, angle, scale, dx, dy, M = fit
    native = scale * a.radius / b.radius
    iou = None
    if a.kind == "C2":
        moved = warp(b.mask.astype("B"), M) > 0
        iou = float((a.mask & moved).sum() / (a.mask | moved).sum())
        if iou < 0.85 or not 0.85 <= native <= 1.15:
            return
    # Compare the strongest off-angle polar peaks and their Cartesian scores.
    null = 0.0
    if a.kind == "C1":
        off = np.abs((np.arange(360) - angle + 180) % 360 - 180) >= 15
        t, s = texture(a), texture(b)
        for mirrored, line in enumerate(curves):
            js = np.flatnonzero(
                off & (line >= np.roll(line, 1)) & (line >= np.roll(line, -1))
            )
            for j in js[np.argsort(line[js])[-5:]]:
                A = matrix(j, mirrored, scale, dx, dy)
                valid = a.mask & (warp(b.mask.astype("B"), A) > 0)
                null = max(null, zncc(t[valid], warp(s, A)[valid]))
        if score - null < 0.45:
            return
    return {
        "zncc": score,
        "angle": float(angle),
        "flip": flip,
        "scale": float(native),
        "dx": float(dx),
        "dy": float(dy),
        "iou": iou,
        "null": null,
        "polar": peak,
    }


def exhaustive_null(a, b, match):
    """Final C1 adjudication at every 1 degree offset from 15 through 345."""
    source, target = texture(b), texture(a)
    scale = match["scale"] * b.radius / a.radius
    mask = b.mask.astype("B")
    best = 0.0
    for mirrored in (False, True):
        for offset in range(15, 346):
            transform = matrix(
                match["angle"] + offset, mirrored, scale, match["dx"], match["dy"]
            )
            valid = a.mask & (warp(mask, transform) > 0)
            best = max(best, zncc(target[valid], warp(source, transform)[valid]))
    return best


def photograph(regions, image):
    """Discard flat drawings, chart glyphs, stains on tissue and isolated red objects."""
    accepted = []
    for r in regions:
        g = r.gray
        is_well = r.kind == "C1"
        radius = r.radius if is_well else r.radius * 46 / 29
        color = crop(image, r.x, r.y, radius).astype("f")
        inner = ANN if is_well else cv.erode(r.mask.astype("B"), K, iterations=5) > 0
        b, v, red = color[inner].T
        # Suppress black-background fluorescence, saturated inks and flat fills.
        h = high(g)
        if np.median(g[inner]) < 40 or np.mean(np.abs(h[inner]) > 2.5) < 0.24:
            continue
        if is_well:
            if np.sort(np.bincount(g[inner]))[-6:].sum() > 0.875 * inner.sum():
                continue
            if (
                np.median(red - b) > 12
                or np.median(v - b) > 13
                or np.median(g[inner]) < 70
            ):
                continue
            # Colony minima must be darker than a surrounding local annulus on all sides.
            peak = (
                (h == cv.erode(h, np.ones((5, 5), "B")))
                & inner
                & (h < -max(6, 0.75 * h[inner].std()))
            )
            y, x = np.where(peak)
            ring = np.stack(
                [
                    g[y + j, x + i]
                    for i, j in (
                        (3, 0),
                        (-3, 0),
                        (0, 3),
                        (0, -3),
                        (2, 2),
                        (-2, -2),
                        (-2, 2),
                        (2, -2),
                    )
                ]
            )
            dark = (ring.astype("f") - g[y, x] > 5).sum(0) >= 6
            if dark.sum() < 12 or len(set(zip(x[dark] // 24, y[dark] // 24))) < 6:
                continue
            r.spots = int(dark.sum())
        else:
            if h[inner & (R < 18)].std() < 2.8:
                continue
            if (
                np.median(v) < 23
                or np.median(b) < 15
                or np.mean((red - v < 12) | (red - b < 5)) > 0.25
            ):
                continue
            ring = (cv.dilate(r.mask.astype("B"), K, iterations=10) > 0) & (
                cv.dilate(r.mask.astype("B"), K, iterations=3) == 0
            )
            pad = color[ring]
            if (
                len(pad) < 100
                or np.mean(pad[:, 1]) < 65
                or np.mean(pad[:, 2] - pad[:, 1] > 15) > 0.28
            ):
                continue
            if (
                np.median(pad[:, 1]) - np.median(v) < 12
                and np.median(pad[:, 0]) - np.median(b) < 20
            ):
                continue
        accepted.append(r)
    for r in accepted:
        if (
            r.kind == "C1"
            or sum(
                b.kind == "C2"
                and 0.45 * r.radius < b.radius < 2.2 * r.radius
                and min(abs(r.x - b.x), abs(r.y - b.y)) < r.radius * 1.45
                and max(abs(r.x - b.x), abs(r.y - b.y)) < r.radius * 18
                for b in accepted
            )
            >= 3
        ):
            yield r


def screen(batch):
    row, regions = batch
    return list(photograph(regions, decode(row)))


def read_regions(path):
    with path.open("rb") as f:
        while True:
            try:
                yield pickle.load(f)
            except EOFError:
                return


def filter_cache(name, workers):
    start = time.monotonic()
    rows = {a["path"]: a for a in json.loads((OUT / (name + ".json")).read_text())}
    jobs = (
        (rows[regions[0].path], regions)
        for regions in read_regions(OUT / (name + ".bin"))
    )
    with (
        ProcessPoolExecutor(workers, initializer=setup) as pool,
        (OUT / (name + ".filtered")).open("wb") as f,
    ):
        for i, regions in enumerate(pool.map(screen, jobs, chunksize=6), 1):
            if regions:
                pickle.dump(regions, f, protocol=5)
    print(name, time.monotonic() - start, flush=True)


def locate(image, paper="", path=""):
    return list(photograph(detect(image, paper, path), image))


def neighbors(rows, desc, stats):
    # Dense blocked cosine products cover every unordered pair, including all cross-paper pairs.
    owners = np.array([r.paper for r in rows])
    for pos in range(0, len(rows), 128):
        block = desc[pos : pos + 128] @ desc.T
        for i, scores in enumerate(block, pos):
            same = owners[:i] == owners[i]
            n = int(same.sum())
            stats["within"] += n
            stats["cross"] += i - n
            for j in np.flatnonzero(
                same | (scores[:i] >= (0.36 if rows[i].kind == "C1" else 0.59))
            ):
                stats["fft_within" if same[j] else "fft_cross"] += 1
                yield int(j), i, float(scores[j])


def metadata(r):
    return {
        "paper": r.paper,
        "path": r.path,
        "x": r.x,
        "y": r.y,
        "radius": float(r.radius),
        "spots": r.spots,
    }


def search(rows, workers=1):
    hits = []
    stats = {
        "regions": len(rows),
        "within": 0,
        "cross": 0,
        "fft_within": 0,
        "fft_cross": 0,
        "refined": 0,
        "margin_rejections": 0,
    }
    if len(rows) < 2:
        return hits, stats
    spectra = [spectrum(r) for r in rows]
    desc = np.stack([descriptor(s) for s in spectra])
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(r.path, []).append(i)
    pairs = list(neighbors(rows, desc, stats))
    print(rows[0].kind, len(rows), len(pairs), flush=True)
    if workers == 1:
        return evaluate(pairs, rows, spectra, groups, stats), stats
    # The Linux CLI uses shared read-only input pages. No worker writes to disk.
    with ProcessPoolExecutor(
        workers,
        mp_context=multiprocessing.get_context("fork"),
        initializer=init_matches,
        initargs=(rows, spectra, groups),
    ) as pool:
        for chunk, counts in pool.map(
            evaluate_chunk, (pairs[i : i + 512] for i in range(0, len(pairs), 512))
        ):
            hits.extend(chunk)
            for k, v in counts.items():
                stats[k] += v
    return hits, stats


def init_matches(rows, spectra, groups):
    global _index
    setup()
    _index = (rows, spectra, groups)


def evaluate_chunk(pairs):
    stats = {"refined": 0, "margin_rejections": 0}
    return evaluate(pairs, *_index, stats), stats


def evaluate(pairs, rows, spectra, groups, stats):
    hits = []
    for i, j, similarity in pairs:
        a, b = rows[i], rows[j]
        if a.kind == "C2" and not 0.74 <= a.radius / b.radius <= 1.32:
            continue
        result = rotation(spectra[i], spectra[j])
        if result[0] < 0.36:
            continue
        stats["refined"] += 1
        match = verify(a, b, result)
        if not match:
            continue
        other = 0.0
        for src, dst in ((i, j), (j, i)):
            for k in groups[rows[dst].path]:
                if k in (i, j):
                    continue
                _, angle, flip, _ = rotation(spectra[src], spectra[k])
                fit = refine(rows[src], rows[k], angle, flip)
                if fit:
                    other = max(other, fit[0])
        if match["zncc"] - other < (0.45 if a.kind == "C1" else 0.4):
            stats["margin_rejections"] += 1
            continue
        if a.kind == "C2":
            ka = ellipse_keys(a)[0]
            kb = ellipse_keys(b)[int(match["flip"])]
            votes = (
                []
                if ka is None or kb is None
                else cv.BFMatcher(cv.NORM_HAMMING, crossCheck=True).match(ka, kb)
            )
            match["orb_support"] = sum(x.distance < 54 for x in votes)
        hits.append(
            dict(
                a=metadata(a),
                b=metadata(b),
                kind=a.kind,
                competitor=other,
                cosine=similarity,
                **match,
            )
        )
    return hits


def scan(regions, workers=1, *, screen_only=False):
    hits = []
    stats = {}
    for kind in ("C1", "C2"):
        found, stats[kind] = search([r for r in regions if r.kind == kind], workers)
        if kind == "C1" and not screen_only:
            index = {(r.path, r.x, r.y): r for r in regions if r.kind == kind}
            for hit in found:
                a, b = (
                    index[(side["path"], side["x"], side["y"])]
                    for side in (hit["a"], hit["b"])
                )
                hit["null"] = exhaustive_null(a, b, hit)
            found = [hit for hit in found if hit["zncc"] - hit["null"] >= 0.45]
        hits.extend(found)
    return {"hits": hits, "stats": stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["extract", "filter", "match"])
    parser.add_argument("--names", nargs="+", default=["cached", "fresh"])
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--output", default="strict.json")
    parser.add_argument(
        "--screen-only",
        action="store_true",
        help="Defer exhaustive angular controls to adjudication",
    )
    parser.add_argument(
        "--inventory",
        type=Path,
        help="Restrict the scan to paths in a frozen JSON inventory",
    )
    args = parser.parse_args()
    setup()
    if args.stage == "match":
        start = time.monotonic()
        include = (
            {row["path"] for row in json.loads(args.inventory.read_text())}
            if args.inventory
            else None
        )
        result = scan(
            [
                r
                for name in args.names
                for group in read_regions(OUT / (name + ".filtered"))
                for r in group
                if include is None or r.path in include
            ],
            args.workers,
            screen_only=args.screen_only,
        )
        (OUT / args.output).write_text(json.dumps(result, indent=1, sort_keys=True))
        print(result["stats"], len(result["hits"]), time.monotonic() - start)
    else:
        for name in args.names:
            (extract if args.stage == "extract" else filter_cache)(name, args.workers)


if __name__ == "__main__":
    # Keep pickled Region class names importable across CLI invocations.
    from tools.scanners.colony_plate_xenograft_tumor_forensics_scanner import (  # noqa: PLW0406
        main as run,
    )

    run()
