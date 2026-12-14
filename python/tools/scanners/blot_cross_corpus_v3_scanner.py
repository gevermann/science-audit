"""Cross-paper and local multi-lane registration for original figure rasters.

Call as a module with an inventory JSON (paper, path, sha), output directory
and optional --previous inventory. Scores are leads requiring label review.
"""

import argparse
import hashlib
import json
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image
from threadpoolctl import threadpool_limits

from tools.scanners import blot_band_clone_v2_scanner as film
from tools.scanners import papermill_cross_corpus_v3_scanner as corpus

MODES = (0, 1, 3)
SHIFTS = ((0, 5), (0, -5), (7, 0), (-7, 0), (13, 0), (-13, 0))


def read(r):
    p = Path(r["path"])
    if p.suffix.lower() in {".tif", ".tiff", ".gif"}:
        if hashlib.sha256(p.read_bytes()).hexdigest() != r["sha"]:
            raise ValueError(p)
        with Image.open(p) as im:
            a = np.asarray(im.convert("RGB"))[:, :, ::-1].copy()
        return film.extract(a, r["paper"], str(p))
    return film.read(r)


def prepare(files, folder, previous=None):
    cached = {}
    if previous:
        old = json.loads((previous / "inventory.json").read_bytes())
        bypath = {r["path"]: r["sha"] for r in old}
        cached = {r["sha"]: [] for r in old}
        for s in film.load(previous):
            cached[bypath[s.path]].append(s)
    remaining = [r for r in files if r["sha"] not in cached]
    print("new", len(remaining), flush=True)
    with ProcessPoolExecutor(6, initializer=film.setup) as pool:
        for i, (r, rows) in enumerate(
            zip(remaining, pool.map(read, remaining, chunksize=8))
        ):
            if i % 500 == 0:
                print(i, time.time(), flush=True)
            cached[r["sha"]] = rows
    strips = [
        replace(s, path=r["path"], paper=r["paper"])
        for r in files
        for s in cached[r["sha"]]
    ]
    (folder / "strips.json").write_text(
        json.dumps(
            [
                {
                    "paper": s.paper,
                    "path": s.path,
                    "box": s.box,
                    "inverted": s.inverted,
                    "peaks": s.peaks,
                    "width": s.pixels.shape[1],
                }
                for s in strips
            ]
        )
    )
    np.save(
        folder / "pixels.npy",
        np.hstack([s.pixels for s in strips])
        if strips
        else np.empty((32, 0), np.uint8),
    )
    return strips


def describe(pixels):
    """8x16 intensity and three 4x8 blocks. Derivatives change sign on reflection."""
    fine = cv.resize(pixels.astype(np.float32), (16, 8), interpolation=cv.INTER_AREA)
    coarse = cv.resize(fine, (8, 4), interpolation=cv.INTER_AREA)
    dx = cv.Sobel(coarse, cv.CV_32F, 1, 0, ksize=1)
    dy = cv.Sobel(coarse, cv.CV_32F, 0, 1, ksize=1)
    return np.concatenate(
        [
            film.unit(a).ravel() * weight
            for a, weight in zip((fine, coarse, dx, dy), (0.7, 0.3, 0.5, 0.4))
        ]
    ) / np.float32(np.sqrt(0.99))


def keys(x, mode):
    y = x.copy()
    for start, stop, width, sign in [
        (0, 128, 16, 1),
        (128, 160, 8, 1),
        (160, 192, 8, -1 if mode & 1 else 1),
        (192, 224, 8, -1 if mode & 2 else 1),
    ]:
        block = x[:, start:stop].reshape(len(x), -1, width)
        if mode & 1:
            block = block[:, :, ::-1]
        if mode & 2:
            block = block[:, ::-1]
        y[:, start:stop] = sign * block.reshape(len(x), -1)
    return y


def proposals(strips, previous, folder=None):
    anchors = []
    groups = defaultdict(list)
    for i, s in enumerate(strips):
        for anchor in film.windows(i, s):
            if s.paper not in previous:
                groups[s.paper].append(len(anchors))
            anchors.append(anchor)
    if len(anchors) < 2:
        return
    base = np.stack(
        [describe(strips[a.index].pixels[:, a.left : a.right]) for a in anchors]
    )
    if folder:
        np.save(folder / "descriptors.npy", base)
        (folder / "anchors.json").write_text(json.dumps([vars(a) for a in anchors]))
    cv.setRNGSeed(19)
    index = cv.flann_Index(base, {"algorithm": int(len(base) > 128), "trees": 4})
    for mode in MODES:
        query = keys(base, mode)
        for ids in groups.values():
            if len(ids) < 2:
                continue
            sim = query[ids] @ base[ids].T
            for u, v in zip(*np.where(np.triu(sim >= 0.845, 1))):
                yield anchors[ids[u]], anchors[ids[v]], mode
        for k in range(0, len(base), 2048):
            nn, dist = index.knnSearch(
                query[k : k + 2048], min(len(base), 12), params={"checks": 96}
            )
            for u, v in zip(*np.where(dist <= 0.17)):
                i, j = k + u, nn[u, v]
                if strips[anchors[i].index].paper != strips[anchors[j].index].paper:
                    yield anchors[min(i, j)], anchors[max(i, j)], mode


def structured(a):
    peaks = film.band_peaks(a)
    if len(peaks) < 2 or (a < 5).mean() > 0.14:
        return False
    shapes = [
        cv.resize(a[:, int(l) : int(r)], (16, 16)).astype(float) for l, r, _ in peaks
    ]
    widths = [r - l for l, r, _ in peaks]
    return max(widths) > 1.12 * min(widths) or any(
        np.abs(s - shapes[0]).mean() > max(7, 0.05 * np.ptp(a)) for s in shapes[1:]
    )


def background(a):
    lo, hi = np.percentile(a, [5, 80])
    clear = cv.GaussianBlur(a, (5, 5), 1) > hi - 0.15 * (hi - lo)
    return cv.erode(clear.astype("uint8"), np.ones((5, 5), "uint8")).astype(bool)


def shifted(a, b):
    h, w = a.shape
    return [
        film.ncc(
            a[max(y, 0) : h + min(y, 0), max(x, 0) : w + min(x, 0)],
            b[max(-y, 0) : h - max(y, 0), max(-x, 0) : w - max(x, 0)],
        )
        for x, y in SHIFTS
    ]


def score(a, b):
    z = film.ncc(a, b)
    if z < 0.92:
        return
    ha, hb = film.highpass(a), film.highpass(b)
    hp = film.ncc(ha, hb)
    if hp < 0.65:
        return
    controls = shifted(a, b)
    null = shifted(ha, hb)
    margin = z - max(map(abs, controls))
    if margin < 0.16 or hp - max(map(abs, null)) < 0.36:
        return
    mask = background(a) & background(b)
    mask[:2] = mask[-2:] = False
    mask[:, :2] = mask[:, -2:] = False
    if (
        mask.sum() < max(80, 0.07 * a.size)
        or min(ha[mask].std(), hb[mask].std()) < 0.85
    ):
        return
    grain = film.ncc(ha[mask][None], hb[mask][None])
    if grain < 0.48:
        return
    ga, gb = film.texture(a)[mask], film.texture(b)[mask]
    detail = film.ncc(ga[None], gb[None])
    if detail < 0.34 or min(np.median(abs(ga)), np.median(abs(gb))) < 0.5:
        return
    if structured(a) and structured(b):
        return {
            "zncc": z,
            "hp_ncc": hp,
            "shifted": controls,
            "hp_shifted": null,
            "margin": margin,
            "grain_ncc": grain,
            "detail_ncc": detail,
            "background_pixels": int(mask.sum()),
        }


def register(s, t, a, b, mode):
    """Search in height-normalized coordinates, retaining the strongest admissible registration."""
    u = film.orient(s.pixels, mode)
    v = t.pixels
    w = u.shape[1]
    ratio = b.width / a.width
    cx = (a.left + a.right) / 2
    if mode & 1:
        cx = w - cx
    cy = (b.left + b.right) / 2
    best = None
    scales = [ratio, 1, 0.8, 1.25, 0.75, 1.35] + [
        ratio + d / a.width for d in (-2, -1, 1, 2)
    ]
    for width in dict.fromkeys(round(w * k) for k in scales):
        if not 0.75 <= width / w <= 1.35 or abs(width / w - ratio) * a.width > max(
            6, 0.08 * b.width
        ):
            continue
        span = min(round(a.width * width / w), b.width)
        # Lane centres can be displaced by clipped end lanes. Leave a
        # search margin on both sides of partial templates at the film edge.
        if span < 24:
            continue
        if not (a.full and b.full):
            span = max(24, span - 4)
        x = int(np.clip(round(cx * width / w - span / 2), 0, width - span))
        y = int(np.clip(round(cy - span / 2), 0, v.shape[1] - span))
        left = max(0, y - 6)
        patch = cv.resize(u, (width, film.H))[:, x : x + span]
        res = cv.matchTemplate(
            v[:, left : y + span + 6], patch[4:-4], cv.TM_CCOEFF_NORMED
        )
        _, val, _, (dx, dy) = cv.minMaxLoc(res)
        if val < 0.89:
            continue
        dy -= 4
        h = film.H - abs(dy)
        hit = {
            "transform": film.MODES[mode],
            "stretch": width / w,
            "scaled_width": width,
            "window_a": [x, max(0, -dy), span, h],
            "window_b": [left + dx, max(0, dy), span, h],
            "coverage": span / min(width, v.shape[1]),
            "shift": [left + dx - x, dy],
        }
        if (
            s.path == t.path
            and s.paper == t.paper
            and film.intersection(
                film.original_box(s, hit, True), film.original_box(t, hit, False)
            )
        ):
            continue
        scores = score(*film.aligned(s, t, hit))
        if scores and (not best or scores["hp_ncc"] > best["hp_ncc"]):
            best = dict(hit, **scores)
    return best


def scan(strips, previous=(), folder=None, stats=None):
    film.setup()
    counts = Counter()
    seen = set()
    hits = []

    @lru_cache(4096)
    def texture(i):
        return film.texture(strips[i].pixels)

    with threadpool_limits(1):
        for a, b, m in proposals(strips, previous, folder):
            if not 0.68 <= b.width / a.width <= 1.45 or (
                a.index == b.index and a.right > b.left
            ):
                continue
            if (a, b, m) in seen:
                continue
            seen.add((a, b, m))
            s, t = strips[a.index], strips[b.index]
            key = "within" if s.paper == t.paper else "cross"
            counts[key] += 1
            if not film.plausible(texture(a.index), texture(b.index), a, b, m):
                continue
            counts[key + "_registered"] += 1
            match = register(s, t, a, b, m)
            if match:
                hits.append(dict(i=a.index, j=b.index, **match))
    counts["passing_windows"] = len(hits)
    if stats is not None:
        stats.update(counts)
    return film.keep_best(hits)


def annotate(hit, strips, files):
    s, t = (strips[hit[k]] for k in ("i", "j"))
    for key, r in [("a", s), ("b", t)]:
        hit[key] = dict(
            **corpus.metadata(files[r.path]),
            box=film.original_box(r, hit, key == "a"),
            inverted=r.inverted,
        )
    if s.paper == t.paper:
        hit["stratum"] = "within_paper"
    else:
        status = corpus.classify(hit["a"], hit["b"])
        hit.update(status)
        if status["notice_or_same_doi"] or (
            hit["a"].get("title") and hit["a"]["title"] == hit["b"].get("title")
        ):
            hit["stratum"] = "excluded_notice_or_same_article"
        elif status["shared_full_names"]:
            hit["stratum"] = "shared_author"
        elif status["shared_surnames"]:
            hit["stratum"] = "ambiguous_surname"
        else:
            hit["stratum"] = status["author_status"]


def render(path, s, t, hit):
    film.overlay(path, s, t, hit)
    image = cv.imread(str(path))
    a, b = film.aligned(s, t, hit)
    y, x = np.indices(a.shape)
    checker = np.where((x // 6 + y // 6) % 2, a, b)
    row = cv.resize(
        checker,
        (image.shape[1], min(320, round(a.shape[0] * image.shape[1] / a.shape[1]))),
    )
    if not cv.imwrite(
        str(path), np.vstack([image, cv.cvtColor(row, cv.COLOR_GRAY2BGR)])
    ):
        raise OSError(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--prepared", action="store_true")
    parser.add_argument(
        "--cache",
        type=Path,
        help="Directory with a trusted v2 inventory and packed strip cache",
    )
    args = parser.parse_args()
    folder = args.folder
    folder.mkdir(parents=True, exist_ok=True)
    files = {r["path"]: r for r in corpus.read(args.inventory)}
    previous = (
        {r["paper"] for r in corpus.read(args.previous)} if args.previous else set()
    )
    stats = {
        "begin": time.time(),
        "papers": len({r["paper"] for r in files.values()}),
        "figures": len(files),
        "within_papers": len({r["paper"] for r in files.values()} - previous),
    }
    strips = (
        film.load(folder)
        if args.prepared
        else prepare(list(files.values()), folder, args.cache)
    )
    stats.update(
        strips=len(strips),
        figures_with_strips=len({s.path for s in strips}),
        within_strips=sum(s.paper not in previous for s in strips),
    )
    print(stats, flush=True)
    hits = scan(strips, previous, folder, stats)
    stats.update(end=time.time(), pairs=len(hits))
    print(stats, flush=True)
    (folder / "blot_raw.json").write_text(json.dumps(hits, indent=1))
    for i, h in enumerate(hits):
        annotate(h, strips, files)
        path = folder / "overlays" / "blot" / f"{i:04d}.png"
        render(path, strips[h["i"]], strips[h["j"]], h)
        h["overlay"] = str(path)
    stats["strata"] = dict(Counter(h["stratum"] for h in hits))
    (folder / "blot.json").write_text(json.dumps(hits, indent=1))
    (folder / "stats.json").write_text(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
