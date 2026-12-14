"""W37 within-paper retrieval. Native xywh except flow boxes on <=2000px canvases.
Run as a module with prepare, scan or replay. No automatic promotion.
"""

import hashlib
import itertools
import json
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2 as cv
import numpy as np
from scipy.spatial import cKDTree

from tools.scanners import cross_corpus_multiscale_visual_facs_blot_index_v6 as index
from tools.scanners import facs_scatter_constellation_forensics_scanner as flow
from tools.scanners import within_paper_blot_rotation_flip_speckle_v4_scanner as blot

D = Path("data/sweeps/blot_v5_facs_v2_w37")
read, dump = flow.read, flow.dump
cv.setNumThreads(1)


def inventory():
    corpus = blot.corpus
    loose = read(corpus.v1.OUT / "loose.json")
    base = read(index.D / "inventory.json")
    known = {r["path"] for r in base}
    found = {index.key(r): r for r in base}
    for root, dirs, files in os.walk("data"):
        dirs.sort()
        folder = Path(root)
        if {"verification", "overlays", "dual", "decoded"}.intersection(folder.parts):
            dirs.clear()
            continue
        if folder == D:
            dirs[:] = ["fresh"]
            continue
        for name in sorted(files):
            p = folder / name
            if str(p) in known or not corpus.RASTER.search(name):
                continue
            pid = corpus.original(p, loose)
            if (
                not pid
                and flow.PMC.fullmatch(folder.name)
                and not corpus.DERIVED.search(str(p))
            ) and (
                p.parts[2].startswith("contagion_portfolio")
                or (
                    any(n.endswith(".xml") for n in files)
                    and re.search(
                        r"[-_](?:g|fig|f)\d+|^gr\d+|Fig\d+_HTML", name, re.IGNORECASE
                    )
                )
            ):
                pid = folder.name
            if pid and p.is_file() and p.stat().st_size:
                sha = hashlib.sha256(p.read_bytes()).hexdigest()
                found.setdefault((pid, sha), {"paper": pid, "path": str(p), "sha": sha})
    return list(found.values()), len(base)


def extract(row):
    image = blot.decode(row)
    strips = []
    for s in blot.film.extract(image):
        strips.append(
            dict(
                row,
                box=s.box,
                peaks=[c * s.box[3] / blot.film.H for l, b, c in s.peaks],
                inverted=s.inverted,
            )
        )
    return flow.job(row), strips


def prepare(workers=3):
    start = time.monotonic()
    files, n = inventory()
    print(len(files), n, flush=True)
    dump(D / "inventory.json", files)
    strips = read(index.D / "strips.json")
    from tools.scanners import facs_scatter_constellation_forensics_scanner as fc

    base = {index.key(r): r for r in files[:n]}
    panels = [
        dict(base[index.key(p)], box=p["box"], gates=p["gates"])
        for p in fc.compact()
        if index.key(p) in base
    ]
    panels.extend(
        {k: v for k, v in p.items() if k != "points"} for p in index.additional(0)
    )
    assert len(panels) == 123948
    with ProcessPoolExecutor(workers) as pool:
        for row, (p, s) in zip(files[n:], pool.map(extract, files[n:], chunksize=6)):
            if isinstance(p, str):
                raise TypeError(row, p)
            panels.extend({k: v for k, v in r.items() if k != "points"} for r in p)
            strips.extend(s)
    dump(D / "strips.json", strips)
    dump(D / "panels.json", panels)
    stats = {
        "figures": len(files),
        "cached": n,
        "hashes": len({r["sha"] for r in files}),
        "papers": len({r["paper"] for r in files}),
        "strips": len(strips),
        "panels": len(panels),
        "seconds": time.monotonic() - start,
    }
    dump(D / "prepare.json", stats)
    print(stats, flush=True)


def rank(a):
    hist = np.bincount(a.ravel(), minlength=256)
    return ((hist.cumsum() - hist * 0.5) / a.size).astype("f")[a]


def unit(a):
    b = a - a.mean()
    return b / max(1e-8, cv.norm(b))


def windows(row):
    w = row["box"][2]
    p = row["peaks"]
    yield 0, w, 0
    for k in range(len(p) - 2):
        l, m, r = p[k : k + 3]
        if min(m - l, r - m) < 6:
            continue
        x = max(0, round(l - (m - l) * 0.47))
        z = min(w, round(r + (r - m) * 0.47))
        if z - x >= 36 and (x or z < w):
            yield x, z, k + 1


def band_features(a):
    q = rank(a)
    r = cv.resize(q, (40, 12), interpolation=cv.INTER_AREA)
    return np.stack([unit(r), unit(r - cv.GaussianBlur(r, (0, 0), 1.2))])


def band_proposals(images, rows):
    # Compare every contiguous triple and every full row, including full three-lane rows.
    parts = [(i, x, z, k) for i, r in enumerate(rows) for x, z, k in windows(r)]
    if not parts:
        return
    base = np.stack([band_features(images[i][:, x:z]) for i, x, z, k in parts])
    vec = base.reshape(len(parts), -1)
    for m in range(4):
        a = base[:, :, :: -1 if m & 2 else 1, :: -1 if m & 1 else 1].reshape(
            len(parts), -1
        )
        for offset in range(0, len(parts), 256):
            scores = (a[offset : offset + 256] @ vec.T) * 0.5
            u, v = np.where(scores > 0.84)
            for t, b in zip(u, v):
                i, x, z, k = parts[t + offset]
                j, y, q, l = parts[b]
                if i >= j:
                    continue
                sub = bool(k or l)
                if sub and (
                    m == 2
                    or (not k and len(rows[i]["peaks"]) != 3)
                    or (not l and len(rows[j]["peaks"]) != 3)
                ):
                    continue
                aspect = (q - y) / (z - x) * images[i].shape[0] / images[j].shape[0]
                if not 0.66 <= aspect <= 1.52:
                    continue
                if (
                    rows[i]["path"] == rows[j]["path"]
                    and flow.overlap(rows[i]["box"], rows[j]["box"]) > 0.1
                ):
                    continue
                yield i, j, x, z, y, q, m, k, l, float(scores[t, b])


def band_score(a, b, m=0, proof=False):
    # Fit rank intensity, never optimize on the flank statistic.
    a = blot.film.orient(a, m).copy()
    h, w = a.shape
    sy, sx = np.array(b.shape) / a.shape
    warp = np.array([[sx, 0, (sx - 1) / 2], [0, sy, (sy - 1) / 2]], "f")
    left, right = rank(a), rank(b)
    try:
        fit, warp = cv.findTransformECC(
            left, right, warp, cv.MOTION_AFFINE, (3, 25, 1e-5), None, 3
        )
    except cv.error:
        return
    if (
        fit < 0.82
        or not (0.82 * sx < warp[0, 0] < 1.18 * sx and 0.7 * sy < warp[1, 1] < 1.3 * sy)
        or abs(warp[1, 0]) > 0.055
        or abs(warp[0, 1]) > 0.22
    ):
        return

    def sample(im, method=cv.INTER_CUBIC):
        return cv.warpAffine(im, warp, (w, h), flags=method | cv.WARP_INVERSE_MAP)

    valid = sample(np.ones_like(b), cv.INTER_LINEAR)
    valid = (
        cv.erode(
            valid,
            np.ones((5, 5), np.uint8),
            borderType=cv.BORDER_CONSTANT,
            borderValue=0,
        )
        > 0
    )
    other = sample(right)
    mask = valid & (cv.erode(np.minimum(left, other), np.ones((3, 3), np.uint8)) > 0.30)
    band = valid & (np.minimum(left, other) < 0.38)
    if mask.sum() < max(90, 0.13 * a.size) or band.sum() < 50:
        return
    hp, hq = map(blot.residual, (left, other))
    c = blot.corr
    flank = c(hp[mask], hq[mask])
    if flank < 0.72:
        return
    core = c(hp[band], hq[band])
    rho = c(left[valid], other[valid])
    raw = sample(b.astype("f"))
    noise = min(blot.residual(a)[mask].std(), blot.residual(raw)[mask].std())
    if rho < 0.85 or core < 0.68 or noise < 0.7:
        return
    shifts = [abs(c(hp[mask], np.roll(hq, s, axis=1)[mask])) for s in (-11, -6, 6, 11)]
    if max(shifts) > 0.42:
        return
    x, y = a[valid].astype(float) / 255, raw[valid].astype(float) / 255
    gamma = max(np.arange(0.35, 2.51, 0.025), key=lambda g: c(x**g, y))
    scale, bias = np.polyfit(x**gamma, y, 1)
    out = {
        "rank_r": rho,
        "band_hp": core,
        "flank_hp": flank,
        "noise": float(noise),
        "pixels": int(mask.sum()),
        "shifts": shifts,
        "warp": warp.tolist(),
        "gamma": float(gamma),
        "gain": float(scale),
        "bias": float(bias),
    }
    if proof:
        return out, np.vstack(
            [
                np.hstack([a, raw]),
                np.hstack([128 + 700 * hp * mask, 128 + 700 * hq * mask]),
            ]
        ).clip(0, 255).astype("uint8")
    return out


def scan_bands(rows, images):
    hits = {}
    count = 0
    for i, j, x, z, y, q, m, k, l, coarse in band_proposals(images, rows):
        count += 1
        score = band_score(images[i][:, x:z], images[j][:, y:q], m)
        if score and ((i, j) not in hits or hits[i, j]["flank_hp"] < score["flank_hp"]):
            hits[i, j] = dict(
                i=i,
                j=j,
                ranges=[[x, z], [y, q]],
                mode=m,
                triples=[k, l],
                coarse=coarse,
                **score,
            )
    return list(hits.values()), count


def append_fresh():
    files = read(D / "inventory.json")
    seen = {index.key(r) for r in files}
    stats = read(D / "prepare.json")
    start = time.monotonic()
    import pymupdf

    fresh = read(D / "fresh.json")
    assert len(fresh) == len({p["pmcid"] for p in fresh}) == 80
    missing = []
    n = 0
    for p in fresh:
        pid = p["pmcid"]
        assert pid not in read(D / "prior.json") and p["citations"] >= 50
        for name, sha in p["sha256"].items():
            path = D / "fresh" / pid / name
            assert flow.sha(path.read_bytes()) == sha
            if name.endswith(".pdf"):
                with pymupdf.open(path) as doc:
                    assert len(doc) > 0
            if not blot.corpus.RASTER.search(name):
                continue
            n += 1
            if (pid, sha) not in seen:
                missing.append({"paper": pid, "path": str(path), "sha": sha})
                seen.add((pid, sha))
    panels = read(D / "panels.json")
    strips = read(D / "strips.json")
    for row in missing:
        pp, ss = extract(row)
        panels.extend({k: v for k, v in r.items() if k != "points"} for r in pp)
        strips.extend(ss)
    files.extend(missing)
    stats.update(
        figures=len(files),
        papers=len({r["paper"] for r in files}),
        hashes=len({r["sha"] for r in files}),
        strips=len(strips),
        panels=len(panels),
        seconds=stats["seconds"] + time.monotonic() - start,
        fresh=len(fresh),
        fresh_assets=n,
        fresh_added=n
        - sum(
            r["paper"] in {p["pmcid"] for p in fresh} for r in files[: stats["cached"]]
        ),
    )
    for name, val in [
        ("inventory", files),
        ("strips", strips),
        ("panels", panels),
        ("prepare", stats),
    ]:
        dump(D / (name + ".json"), val)
    print(stats)


def load_regions(rows, kind):
    out = []
    name = None
    for r in rows:
        if r["path"] != name:
            name = r["path"]
            image = (
                flow.load(name)
                if kind == "panels"
                else cv.cvtColor(blot.decode(r), cv.COLOR_BGR2GRAY)
            )
        a = flow.crop(image, r["box"]).copy()
        out.append(255 - a if r.get("inverted") else a)
    return out


def task(arg):
    kind, pid, rows = arg
    images = load_regions(rows, kind)
    hits, count = (scan_bands if kind == "strips" else scan_panels)(rows, images)
    return pid, len(rows), count, hits


def group(kind):
    groups = defaultdict(list)
    for row in read(D / (kind + ".json")):
        groups[row["paper"]].append(row)
    return groups


def scan(kind, workers=3, replay=False):
    start = time.monotonic()
    groups = group(kind)
    OLD = {index.key(r) for r in read(flow.OUT / "figures.json")}
    recent = {r["paper"] for r in read(D / "inventory.json") if index.key(r) not in OLD}
    tasks = sorted(
        [(kind, p, q) for p, q in groups.items() if len(q) > 1],
        key=lambda t: (t[1] not in recent, -len(t[2]), t[1]),
    )
    pairs = checks = total = 0
    path = D / (kind + ("-replay" if replay else "") + ".jsonl")
    with ProcessPoolExecutor(workers) as pool, path.open("w") as f:
        for i, (p, n, c, hits) in enumerate(pool.map(task, tasks, chunksize=1)):
            pairs += n * (n - 1) // 2
            checks += c
            total += len(hits)
            if hits:
                print(json.dumps([p, hits], sort_keys=True), file=f, flush=True)
            if i % 250 == 0:
                print(
                    i,
                    len(tasks),
                    pairs,
                    checks,
                    total,
                    time.monotonic() - start,
                    flush=True,
                )
    stats = {
        "pairs": pairs,
        "proposals": checks,
        "raw": total,
        "seconds": time.monotonic() - start,
        "sha256": flow.sha(path.read_bytes()),
    }
    dump(path.with_suffix(".stats.json"), stats)
    print(stats)
    if replay:
        assert path.read_bytes() == (D / (kind + ".jsonl")).read_bytes()


SIDE = 128
REGIONS = [
    (0, 0, 128, 128),
    (0, 0, 64, 64),
    (64, 0, 64, 64),
    (0, 64, 64, 64),
    (64, 64, 64, 64),
    (32, 32, 64, 64),
]


def landmarks(image):
    # Darkness is independent of which RGB channel carries the event ink.
    ink = flow.darkness(image)
    plane = cv.resize(ink, (SIDE, SIDE), interpolation=cv.INTER_AREA)
    color = cv.resize(
        cv.subtract(image.max(2), image.min(2)),
        (SIDE, SIDE),
        interpolation=cv.INTER_AREA,
    )
    valid = np.ones_like(plane)
    valid[:7] = valid[-7:] = valid[:, :7] = valid[:, -7:] = 0
    valid[:21, :39] = valid[-21:, :39] = valid[:21, -39:] = valid[-21:, -39:] = 0
    for axis, mask in [(plane, valid), (plane.T, valid.T)]:
        for line in np.flatnonzero((axis > 48).mean(1) > 0.51):
            mask[max(0, line - 3) : line + 4] = 0
    # Text runs are chains of aligned components. Remove the entire box.
    binary = ((plane > 78) * valid).astype("uint8")
    stats = cv.connectedComponentsWithStats(binary)[2][1:]
    glyphs = stats[(stats[:, 3] >= 4) & (stats[:, 3] < 16) & (stats[:, 2] < 13)]
    if len(glyphs) > 80:
        return None
    for x, y, w, h, _ in glyphs:
        run = glyphs[
            (abs(glyphs[:, 1] + glyphs[:, 3] - y - h) <= 1)
            & (abs(glyphs[:, 0] - x) < 18)
        ]
        if len(run) >= 3:
            a, b = run[:, :2].min(0)
            u, v = (run[:, :2] + run[:, 2:4]).max(0)
            valid[b - 2 : v + 3, a - 2 : u + 3] = 0
    z = (color if np.sum((color > 38) & (valid > 0)) > 120 else plane).astype("f")
    hp = z - cv.GaussianBlur(z, (0, 0), 1.3)
    # Local maxima include peripheral dots and separated peaks along a density ridge.
    mask = (
        (hp == cv.dilate(hp, np.ones((3, 3), np.uint8)))
        & (hp > 14)
        & (z > 28)
        & (valid > 0)
    )
    y, x = np.nonzero(mask)
    if len(x) < 12 or len(x) > 1500:
        return None
    order = np.argsort(-hp[y, x], kind="stable")[:360]
    points = np.column_stack([x[order], y[order]]).astype("f")
    return hp, valid, points


def offsets(x, y):
    # Geometric hash of translation vectors. Select a common displacement
    # before reciprocal assignment on the aspect-normalized panel canvases.
    d = np.rint(x[:110, None] - y[None, :110]).astype(np.int32).reshape(-1, 2)
    code = (d[:, 0] + 128) * 257 + d[:, 1] + 128
    h = np.bincount(code, minlength=257**2).reshape(257, 257).astype("f")
    h = cv.boxFilter(h, -1, (3, 3), normalize=False)
    _, votes, _, (v, u) = cv.minMaxLoc(h[107:150, 107:150])
    return u - 21, v - 21, votes


def constellation(a, b, region, proof=False, control=False):
    if a is None or b is None:
        return
    hp, mask, x = a
    hq, other, y = b
    l, t, w, h = REGIONS[region]
    x = x[(x[:, 0] >= l) & (x[:, 0] < l + w) & (x[:, 1] >= t) & (x[:, 1] < t + h)]
    y = y[
        (y[:, 0] >= l - 22)
        & (y[:, 0] < l + w + 22)
        & (y[:, 1] >= t - 22)
        & (y[:, 1] < t + h + 22)
    ]
    if min(len(x), len(y)) < 12:
        return
    u, v, votes = offsets(x, y)
    if votes < 10 and not control:
        return

    # Use the highest masked correspondence in a small neighborhood of the vote.
    def move(z, dx, dy):
        return cv.warpAffine(z, np.float32([[1, 0, dx], [0, 1, dy]]), (SIDE, SIDE))

    part = np.zeros_like(mask)
    part[t : t + h, l : l + w] = 1
    part *= mask
    if not control:
        # A loose rejection bound on the local high-pass peak, before masked refinement.
        patch = (hp * part)[t : t + h, l : l + w]
        area = cv.copyMakeBorder(hq * other, 22, 22, 22, 22, cv.BORDER_CONSTANT)[
            t : t + h + 44, l : l + w + 44
        ]
        peak = cv.matchTemplate(area, patch, cv.TM_CCORR_NORMED)
        if peak.max() < 0.21:
            return
        _, _, _, (px, py) = cv.minMaxLoc(peak)
        u, v = 22 - px, 22 - py

    def score(dx, dy):
        valid = (part * move(other, dx, dy)) > 0
        if valid.sum() < 740:
            return -1.0
        return blot.corr(hp[valid], move(hq, dx, dy)[valid])

    guesses = {(0, 0)} | {
        (u + i, v + j) for i, j in itertools.product((-1, 0, 1), repeat=2)
    }
    r, dx, dy = max((score(i, j), i, j) for i, j in guesses)
    if r < 0.42 and not control:
        return
    r, dx, dy = max(
        (score(dx + i, dy + j), dx + i, dy + j)
        for i, j in itertools.product((-0.5, 0, 0.5), repeat=2)
    )
    valid = (part * move(other, dx, dy)) > 0
    z = y + [dx, dy]

    def visible(p):
        xx, yy = np.rint(p).astype(int).T
        return p[
            (xx >= 0)
            & (xx < SIDE)
            & (yy >= 0)
            & (yy < SIDE)
            & valid[yy.clip(0, 127), xx.clip(0, 127)]
        ]

    x, z = visible(x), visible(z)
    if not len(x) or not len(z):
        return
    dist, idx = cKDTree(z).query(x)
    ok = (dist <= 1.45) & (cKDTree(x).query(z)[1][idx] == np.arange(len(x)))
    count = int(ok.sum())
    frac = count / max(len(x), len(z))
    if not control and (
        count < 12
        or frac < 0.32
        or min(np.ptp(x[ok], axis=0)) < 14
        or flow.lattice(x[ok])
    ):
        return
    shifts = [score(dx + i, dy + j) for i, j in ((-6, 0), (6, 0), (0, 6), (0, -6))]
    if not control and r - max(shifts) < 0.3:
        return
    out = {
        "region": region,
        "hp": r,
        "inliers": count,
        "points": [len(x), len(z)],
        "fraction": frac,
        "shift": [dx, dy],
        "votes": votes,
        "pixels": int(valid.sum()),
        "shifts": shifts,
    }
    if proof:
        panels = []
        for plane, pts in ((hp, x[ok]), (move(hq, dx, dy), z[idx[ok]])):
            canvas = cv.cvtColor(
                (128 + plane * valid).clip(0, 255).astype("uint8"), cv.COLOR_GRAY2BGR
            )
            for q in pts:
                cv.circle(canvas, tuple(np.rint(q).astype(int)), 2, (60, 200, 40))
            panels.append(canvas)
        return out, np.hstack(panels)
    return out


def scan_panels(rows, images):
    data = list(map(landmarks, images))
    hits = {}
    count = 0
    for k, box in enumerate(REGIONS):
        ids = []
        features = []
        spectra = []
        for i, a in enumerate(data):
            if a is None:
                continue
            hp, mask, pts = a
            l, t, w, h = box
            if (
                np.count_nonzero(
                    (pts[:, 0] >= l)
                    & (pts[:, 0] < l + w)
                    & (pts[:, 1] >= t)
                    & (pts[:, 1] < t + h)
                )
                < 12
            ):
                continue
            ids.append(i)
            # Subregion proposal vector. Bright peak locations are retained.
            z = flow.crop(np.maximum(hp, 0) * mask, box)
            features.append(
                unit(cv.resize(z, (24, 24), interpolation=cv.INTER_AREA)).ravel()
            )
            # Fourier magnitude of the sparse raster is a translation-invariant
            # sketch of pairwise offsets for shifted partial clouds.
            raster = np.zeros((h, w), "f")
            dots = pts.astype(int) - [l, t]
            dots = dots[(dots.min(1) >= 0) & (dots.max(1) < w)]
            raster[dots[:, 1], dots[:, 0]] = 1
            f = cv.dft(raster, flags=cv.DFT_COMPLEX_OUTPUT)
            spectra.append(
                unit(cv.magnitude(f[:, :, 0], f[:, :, 1])[1:22, 1:22]).ravel()
            )
        if len(ids) < 2:
            continue
        vec = np.stack(features)
        sim = vec @ vec.T
        spec = np.stack(spectra)
        for s, t in zip(*np.where(np.triu((sim > 0.52) | (spec @ spec.T > 0.73), 1))):
            i, j = ids[s], ids[t]
            count += 1
            result = constellation(data[i], data[j], k)
            if result and (
                (i, j) not in hits or hits[i, j]["inliers"] < result["inliers"]
            ):
                hits[i, j] = dict(i=i, j=j, **result)
    return list(hits.values()), count


def shared(text):
    return bool(
        blot.SHARED.search(text)
        or re.search(
            r"stripp(?:ed|ing).{0,100}(?:prob|blot)|same.{0,20}(?:lanes|loading|lysates)",
            text,
            re.IGNORECASE | re.DOTALL,
        )
    )


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["prepare", "scan", "replay"])
    parser.add_argument("--kind", choices=["strips", "panels"])
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    D.mkdir(parents=True, exist_ok=True)
    if args.stage == "prepare":
        prepare(args.workers)
        return
    for k in [args.kind] if args.kind else ["strips", "panels"]:
        scan(k, args.workers, replay=args.stage == "replay")


if __name__ == "__main__":
    main()
