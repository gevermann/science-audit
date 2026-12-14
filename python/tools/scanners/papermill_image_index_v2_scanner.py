"""Cross-publication field retrieval. Run as a module from the workspace root.

All geometry is in full v1 working raster coordinates (long edge <=1400).
Raw registrations require independent review. No automated database writes.
"""

import argparse
import hashlib
import json
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import papermill_image_index_scanner as v1

OUT = Path("data/sweeps/papermill_image_index_v2_w11")
photo = v1.photo
cv.setNumThreads(1)


def inventory():
    """Include PMC WebP and other publisher formats omitted by the v1 inventory."""
    seen = set()
    for r in v1.inventory():
        if Path(r.path).parts[1] in ("papers", "sweeps"):
            seen.add((r.paper, r.sha))
            yield r
    for base in ("data/sweeps", "data/papers"):
        for p in sorted(Path(base).rglob("*")):
            if (
                p.suffix.lower() not in {".tif", ".tiff", ".webp", ".gif"}
                and p.name != "a2.png"
            ):
                continue
            match = v1.PMCID.search(str(p))
            if match:
                key = match[0], hashlib.sha256(p.read_bytes()).hexdigest()
                if key not in seen:
                    seen.add(key)
                    yield v1.Raster(key[0], str(p), key[1])


def texture(g):
    def mean(x):
        return cv.blur(np.float32(x), (23, 23))

    y = np.float32(g)
    detail = cv.absdiff(g, cv.GaussianBlur(g, (0, 0), 1.5))
    return (
        (mean(y * y) - mean(y) ** 2 > 36)
        & (mean((g > 6) & (g < 249)) > 0.60)
        & (mean(detail >= 3) > 0.32)
    ).astype("uint8")


def features(g, limit=4800):
    mask = texture(g)
    empty = np.empty((0, 4), "f"), np.empty((0, 128), "uint8")
    if mask.sum() < 1000:
        return empty
    # SIFT's octave pyramid sees the entire raster. Tiles affect only
    # the response budget, never the support of a descriptor.
    im = cv.createCLAHE(clipLimit=1.6, tileGridSize=(8, 8)).apply(g)
    sift = cv.SIFT_create(contrastThreshold=0.018)
    points = sorted(sift.detect(im, mask), key=lambda p: -p.response)
    if len(points) < 8:
        return empty
    if len(points) > limit:
        counts = {}

        def rank(p):
            tile = int(p.pt[0] // 64), int(p.pt[1] // 64)
            counts[tile] = counts.get(tile, 0) + 1
            return counts[tile]

        points = sorted(points, key=rank)[:limit]
    points, d = sift.compute(im, points)
    xy = np.float32([(*p.pt, p.angle, p.size) for p in points])
    root = np.sqrt(d / np.maximum(1, d.sum(1, keepdims=True)))
    return xy, np.rint(root * 255).astype("uint8")


def extract(job):
    raster, folder = job
    name = folder / (raster.sha + ".npz")
    if name.exists():
        return 0
    x, d = features(v1.read(raster.path))
    np.savez(name, x=x, d=d)
    return 1


def prepare(files, folder, workers):
    folder.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    jobs = {f.sha: (f, folder) for f in files}
    done = 0
    with ProcessPoolExecutor(workers) as pool:
        for i, n in enumerate(pool.map(extract, jobs.values(), chunksize=4), 1):
            done += n
            if i % 500 == 0:
                print("prepared", i, done, time.monotonic() - start, flush=True)
    return {"seconds": time.monotonic() - start, "computed": done, "unique": len(jobs)}


def load(r, folder):
    with np.load(folder / (r.sha + ".npz")) as z:
        return z["x"], z["d"]


def binary_index(descriptors, tables=12):
    """Pair each random hyperplane with its reflected plane.

    A flip swaps the halves of a table key. Sorting those halves lets each
    descriptor probe both orientations with a single posting. Keep parity
    to reconstruct which comparison to perform. Tied halves are ambiguous.
    """
    rng = np.random.default_rng(112)
    sample = np.float32(descriptors[:: max(1, len(descriptors) // 50000)])
    sample = np.vstack((sample, v1.reflected(sample)))
    mean = sample.mean(0)
    # Partial whitening reduces collisions between common gradient directions.
    vals, basis = np.linalg.eigh(np.cov(sample.T))
    weights = (basis * (vals + 12) ** -0.32) @ basis.T
    plane = np.float32(weights @ rng.standard_normal((128, 12 * tables + 32)))
    perm = v1.reflected(np.arange(128))[0]
    paired = np.ascontiguousarray(np.hstack((plane, plane[perm])))
    keys = np.empty((tables, len(descriptors)), np.uint32)
    signature = np.empty(len(descriptors), np.uint64)
    for lo in range(0, len(descriptors), 32768):
        sl = slice(lo, lo + 32768)
        z = (np.float32(descriptors[sl]) - mean) @ paired > 0
        a, b = np.split(z, 2, axis=1)
        signature[sl] = (
            np.packbits(np.hstack((a[:, -32:], b[:, -32:])), axis=1)
            .view("uint64")
            .ravel()
        )

        def blocks(bits):
            packed = (
                np.packbits(bits[:, :-32], axis=1)
                .reshape(-1, tables // 2, 3)
                .astype(np.uint32)
            )
            x, y, w = packed.transpose(2, 0, 1)
            return np.stack(((x << 4) | (y >> 4), ((y & 15) << 8) | w), axis=2).reshape(
                -1, tables
            )

        u, w = blocks(a), blocks(b)
        keys[:, sl] = ((np.minimum(u, w) << 13) | (np.maximum(u, w) << 1) | (u > w)).T
    return keys, signature


def postings(keys, sig, desc, owner):
    """Bound expansion by discarding heavy buckets. Filter by independent
    Hamming distance before fetching the full 128-dimensional descriptors.
    """
    packed = (keys.astype("uint64") << 32) | np.arange(len(keys), dtype="uint64")
    packed.sort()
    group = np.uint32(packed >> 33)
    bounds = np.flatnonzero(np.r_[True, group[1:] != group[:-1], True])
    sizes = np.diff(bounds)
    ids = packed.astype(np.uint32)
    parity = (packed >> 32).astype(np.uint8) & 1
    for offset in range(1, 13):
        # One pair per starting position and offset, never cross a bucket.
        starts = np.flatnonzero(group[:-offset] == group[offset:])
        if not len(starts):
            break
        if offset == 1:
            heavy = np.repeat(sizes > 13, sizes)
        starts = starts[~heavy[starts]]
        l = ids[starts]
        r = ids[starts + offset]
        flip = parity[starts] ^ parity[starts + offset]
        other = sig[r]
        h = np.bitwise_count(
            sig[l] ^ np.where(flip, (other << 32) | (other >> 32), other)
        )
        keep = (h <= 17) & (owner[l] != owner[r])
        l, r, flip = l[keep], r[keep], flip[keep]
        for low in range(0, len(l), 32768):
            s = slice(low, low + 32768)
            i, j, f = l[s], r[s], flip[s].astype(bool)
            a = desc[i]
            a[f] = v1.reflected(a[f])
            diff = np.float32(a) - desc[j]
            ok = np.einsum("ij,ij->i", diff, diff) < (255 * 0.285) ** 2
            i, j = i[ok], j[ok]
            yield (
                (np.minimum(i, j).astype(np.uint64) << 32)
                | (np.maximum(i, j).astype(np.uint64) << 1)
                | f[ok]
            )


def vote(matches, xy, owner, files):
    """Overlapping 30 degree bins, distinct points on each side."""
    if not len(matches):
        return []
    left = np.uint32(matches >> 32)
    right = np.uint32(matches) >> 1
    flip = np.int64(matches & 1)
    angle = xy[right, 2] - np.where(flip, 180 - xy[left, 2], xy[left, 2])
    pair = (np.int64(owner[left]) * len(files) + owner[right]) * 2 + flip
    result = {}
    for shift in (0, 15):
        keys = pair * 12 + np.floor((angle + shift) % 360 / 30).astype(np.int64)
        order = keys.argsort()
        values, starts, counts = np.unique(
            keys[order], return_index=True, return_counts=True
        )
        for at in np.flatnonzero(counts >= 3):
            code = int(values[at] // 12)
            i, j = divmod(code // 2, len(files))
            if files[i].paper == files[j].paper:
                continue
            idx = order[starts[at] : starts[at] + counts[at]]
            if any(
                len(np.unique(np.rint(xy[side[idx], :2]), axis=0)) < 3
                for side in (left, right)
            ):
                continue
            result.setdefault((i, j, bool(code % 2)), set()).update(idx.tolist())
    candidates = []
    for (i, j, f), ids in sorted(result.items()):
        idx = sorted(ids)
        a, b = xy[left[idx]], xy[right[idx]]
        # A vote predicts scale, rotation and translation. Require support
        # at another distinct location before paying for local rematching.
        if not consistent(a, b, angle[idx], f):
            continue
        candidates.append((i, j, f, a[:, :2], b[:, :2]))
    return candidates


def consistent(a, b, angle, flip):
    # Complex coordinates keep the two-dimensional similarity explicit.
    z = a[:, 0] * (-1 if flip else 1) + 1j * a[:, 1]
    w = b[:, 0] + 1j * b[:, 1]
    scale = b[:, 3] / a[:, 3]
    model = scale * np.exp(1j * np.deg2rad(angle))
    for start in range(0, len(a), 32):
        s = slice(start, start + 32)
        length = np.abs(z - z[s, None])
        residual = np.abs(w - w[s, None] - model[s, None] * (z - z[s, None]))
        if np.any(
            (length >= 8)
            & (length <= 200)
            & (residual <= 3 + 0.18 * np.abs(w - w[s, None]))
            & (np.abs(w - w[s, None]) >= 8)
        ):
            return True
    return False


def indexed(job):
    r, folder = job
    x, d = load(r, folder)
    if not len(x):
        return x, d
    g = v1.read(r.path)
    # Avoid text and annotation stopwords at retrieval only. Keep adjacent
    # points available for verification on the original texture mask.
    saturation = cv.blur(np.float32((g < 10) | (g > 246)), (25, 25))
    u, v = np.rint(x[:, :2]).astype(int).T
    keep = saturation[v, u] < 0.18
    return x[keep], d[keep]


def retrieve(files, folder, tables=16, workers=2):
    start = time.monotonic()
    sizes = []
    points = []
    ds = []
    with ThreadPoolExecutor(workers) as pool:
        for x, d in pool.map(indexed, [(r, folder) for r in files]):
            points.append(x)
            sizes.append(len(x))
            ds.append(d)
    stats = {
        "figures": len(files),
        "papers": len({r.paper for r in files}),
        "textured_figures": sum(bool(n) for n in sizes),
        "textured_papers": len({r.paper for r, n in zip(files, sizes) if n}),
        "descriptors": sum(sizes),
    }
    print(stats, flush=True)
    if not sum(sizes):
        return [], stats
    xy = np.vstack(points)
    desc = np.vstack(ds)
    del points, ds
    owner = np.repeat(np.arange(len(files), dtype=np.int32), sizes)
    keys, sig = binary_index(desc, tables)
    print("coded", time.monotonic() - start, flush=True)

    def table(k):
        items = list(postings(keys[k], sig, desc, owner))
        print(
            "table",
            k,
            sum(map(len, items)),
            round(time.monotonic() - start, 2),
            flush=True,
        )
        return np.concatenate(items) if items else np.empty(0, "uint64")

    with ThreadPoolExecutor(min(workers, 3)) as pool:
        matches = np.unique(np.concatenate(list(pool.map(table, range(tables)))))
    # A printed glyph or recurring texture may link hundreds of figures.
    # Suppress such hubs before accumulating votes.
    a, b = np.uint32(matches >> 32), np.uint32(matches) >> 1
    freq = np.bincount(np.concatenate((a, b)), minlength=len(desc))
    matches = matches[(freq[a] <= 8) & (freq[b] <= 8)]
    candidates = vote(matches, xy, owner, files)
    stats.update(
        matches=len(matches),
        candidates=len(candidates),
        index_sec=time.monotonic() - start,
    )
    return candidates, stats


def fits(src, dst, flip):
    """Peel disjoint consensus sets, allowing modest anisotropic resizing."""
    while len(src) >= 8:
        m, keep = cv.estimateAffine2D(
            src,
            dst,
            method=cv.RANSAC,
            ransacReprojThreshold=1.8,
            maxIters=4000,
            confidence=0.999,
        )
        if m is None or keep.sum() < 8:
            return
        ok = keep.ravel().astype(bool)
        x, y = src[ok], dst[ok]
        src, dst = src[~ok], dst[~ok]
        if not np.isfinite(m).all() or (np.linalg.det(m[:, :2]) < 0) != flip:
            continue
        hi, lo = np.linalg.svd(m[:, :2], compute_uv=False)
        if lo < 0.45 or hi > 2.2 or hi / lo > 1.16 or (lo * hi < 1 and lo < 1 / 2.2):
            continue
        if any(
            len(np.unique(np.rint(p), axis=0)) < 8 or min(cv.minAreaRect(p)[1]) < 15
            for p in (x, y)
        ):
            continue
        if cv.contourArea(cv.convexHull(y)) < 1050:
            continue
        yield m, [cv.boundingRect(p) for p in (x, y)], y


def neighborhood(r, points, folder):
    x, d = load(r, folder)
    # Expand votes into local verification windows. This does not require
    # an intact gutter or a one-to-one mapping of segmented panels.
    keep = np.zeros(len(x), bool)
    for u, v in np.unique(np.floor(points / 32), axis=0) * 32 + 16:
        keep |= (np.abs(x[:, 0] - u) <= 110) & (np.abs(x[:, 1] - v) <= 110)
    return x[keep, :2], d[keep]


def verify(job):
    a, b, flip, left, right, folder, directory = job
    # Score at the resolution of the larger field.
    x, d = neighborhood(a, left, folder)
    y, q = neighborhood(b, right, folder)
    if min(len(d), len(q)) < 8:
        return []
    if flip:
        d = v1.reflected(d)
    good = {}
    for u, w in cv.BFMatcher().knnMatch(np.float32(d), np.float32(q), k=2):
        key = tuple(np.rint(y[u.trainIdx]))
        if u.distance < min(0.87 * w.distance, 255 * 0.39) and (
            key not in good or u.distance < good[key].distance
        ):
            good[key] = u
    s = x[[u.queryIdx for u in good.values()]]
    t = y[[u.trainIdx for u in good.values()]]
    hits = []

    def field(r):
        g = v1.read(r.path)
        return photo.Figure(
            r.paper, g, texture(g) | texture(cv.createCLAHE(1.6, (8, 8)).apply(g)), {}
        )

    for m, boxes, points in fits(s, t, flip):
        source, target = a, b
        if abs(np.linalg.det(m[:, :2])) < 1:
            source, target = b, a
            inv = cv.invertAffineTransform(m)
            mapped = cv.transform(points[:, None, :], inv)[:, 0]
            boxes = [boxes[1], cv.boundingRect(mapped)]
            points, m = mapped, inv
        one, two = field(source), field(target)
        bx, by, bw, bh = boxes[1]
        if (
            bx < 0
            or by < 0
            or bx + bw > two.pixels.shape[1]
            or by + bh > two.pixels.shape[0]
        ):
            continue
        result = photo.confirm(one, two, m, boxes[1], points)
        if not result:
            continue
        hit, warp, crop, mask = result
        out = (
            directory
            / "overlays"
            / f"{source.paper}-{source.sha[:10]}-{target.paper}-{target.sha[:10]}-{int(flip)}-{len(hits)}.png"
        )
        photo.overlay(out, one, two, boxes, warp, crop, mask, hit)
        hit.update(
            papers=[source.__dict__, target.__dict__],
            source_box=boxes[0],
            target_box=boxes[1],
            matrix=m.tolist(),
            horizontal_flip=flip,
            clockwise_deg=float(np.degrees(np.arctan2(-m[0, 1], m[1, 1]))),
            singular_values=np.linalg.svd(m[:, :2], compute_uv=False).tolist(),
            inliers=len(points),
            votes=len(left),
            overlay_path=str(out),
        )
        hits.append(hit)
    return hits


def scan(files, directory, workers=6, folder=None):
    directory.mkdir(parents=True, exist_ok=True)
    folder = folder or directory / "features"
    prep = prepare(files, folder, workers)
    candidates, stats = retrieve(files, folder, workers=workers)
    stats["preparation"] = prep
    print(stats, flush=True)
    jobs = [
        (files[i], files[j], f, x, y, folder, directory) for i, j, f, x, y in candidates
    ]
    (directory / "candidates.json").write_text(
        json.dumps([[i, j, f, x.tolist(), y.tolist()] for i, j, f, x, y in candidates])
    )
    start = time.monotonic()
    hits = []
    with ProcessPoolExecutor(workers) as pool:
        for n, batch in enumerate(pool.map(verify, jobs, chunksize=4), 1):
            hits.extend(batch)
            if n % 500 == 0:
                print(
                    "verified",
                    n,
                    len(hits),
                    round(time.monotonic() - start, 2),
                    flush=True,
                )
    stats.update(verification_sec=time.monotonic() - start, registered=len(hits))
    return {"stats": stats, "hits": hits}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument(
        "--output", type=Path, default=OUT / "runs" / str(time.time_ns())
    )
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    if args.inventory:
        files = [v1.Raster(**r) for r in json.loads(args.inventory.read_bytes())]
        for r in files:
            if hashlib.sha256(Path(r.path).read_bytes()).hexdigest() != r.sha:
                raise ValueError(r.path)
    else:
        files = list(inventory())
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "inventory.json").write_text(
        json.dumps([r.__dict__ for r in files], indent=1)
    )
    result = v1.enrich(scan(files, args.output, args.workers, args.cache))
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        known = v1.known_pairs(db)
    for h in result["hits"]:
        h["previously_logged"] = tuple(sorted(r["paper"] for r in h["papers"])) in known
    (args.output / "screen.json").write_text(json.dumps(result, indent=1))
    print(result["stats"])


if __name__ == "__main__":
    main()
