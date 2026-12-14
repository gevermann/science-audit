"""Review candidates for one paper's raster figures or extracted PDF images.

Pass only one paper per invocation. Boxes are xywh in the input raster.
A horizontal reflection about x=0 (if present) precedes similarity rotation
(clockwise in pixel coordinates), scaling and translation. No database writes.
"""

import argparse
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import cv2 as cv
import numpy as np

OUT = Path("data/sweeps/intrapaper_image_w8/overlays")
MIN_POINTS = 8


def photo_mask(gray):
    """Require distributed texture and midtones throughout a neighbourhood."""

    def fraction(x):
        return cv.blur(x.astype(np.float32), (21, 21))

    y = gray.astype(np.float32)
    residual = np.abs(y - cv.GaussianBlur(y, (0, 0), 1.4))
    # A few large edges can give a high variance even around printed glyphs.
    active = (
        (fraction((gray > 9) & (gray < 246)) > 0.62)
        & (fraction((residual > 2) & (residual < 38)) > 0.34)
        & (fraction(y * y) - fraction(y) ** 2 > 42)
    )
    kernel = np.ones((7, 7), np.uint8)
    core = cv.morphologyEx(active.astype(np.uint8), cv.MORPH_OPEN, kernel)
    _n, labels, stats, _ = cv.connectedComponentsWithStats(core)
    valid = (stats[:, 4] >= 1250) & (stats[:, 2:4].min(axis=1) >= 30)
    valid[0] = False
    return np.where(valid[labels], labels, 0).astype(np.int32)


@dataclass
class Features:
    xy: np.ndarray
    desc: np.ndarray
    panel: np.ndarray


@dataclass
class Figure:
    name: str
    pixels: np.ndarray
    mask: np.ndarray
    features: dict


def extract(name, pixels, limit=1800):
    gray = cv.cvtColor(pixels, cv.COLOR_BGR2GRAY) if pixels.ndim == 3 else pixels
    labels = photo_mask(gray)
    mask = (labels > 0).astype(np.uint8)
    variants = {}
    if mask.any():
        sift = cv.SIFT_create(contrastThreshold=0.018)
        for flip in (False, True):
            im = cv.flip(gray, 1) if flip else gray
            region = cv.flip(mask, 1) if flip else mask
            points = sorted(sift.detect(im, region), key=lambda p: -p.response)
            # Round-robin across tiles to retain low-contrast small panels.
            counts = defaultdict(int)

            def rank(p, counts=counts):
                tile = tuple(int(x // 64) for x in p.pt)
                counts[tile] += 1
                return counts[tile]

            points = sorted(points, key=rank)[:limit]
            if len(points) < MIN_POINTS:
                continue
            points, d = sift.compute(im, points)
            xy = np.float32([p.pt for p in points])
            if flip:
                xy[:, 0] = gray.shape[1] - 1 - xy[:, 0]
            x, y = np.rint(xy).astype(int).T
            variants[flip] = Features(
                xy, np.sqrt(d / np.maximum(1, d.sum(1, keepdims=True))), labels[y, x]
            )
    return Figure(name, gray, mask, variants)


def votes(a, b, index, same):
    # FLANN reports squared L2. Reject local neighbours before Lowe's test.
    ids, dist = index.knnSearch(a.desc, 5 if same else 2, params={"checks": 48})
    if same:
        dist[np.sum((a.xy[:, None] - b.xy[ids]) ** 2, axis=2) < 36**2] = np.inf
        order = np.argsort(dist, axis=1)
        ids = np.take_along_axis(ids, order, axis=1)
        dist = np.take_along_axis(dist, order, axis=1)
    groups = defaultdict(dict)
    for i in np.flatnonzero(
        (dist[:, 0] < 0.77**2 * dist[:, 1]) & np.isfinite(dist[:, 1])
    ):
        j = ids[i, 0]
        x, y = a.xy[i], b.xy[j]
        u, v = a.panel[i], b.panel[j]
        if same and (u > v or (u == v and tuple(x) > tuple(y))):
            x, y, u, v = y, x, v, u
        key = tuple(np.rint(y))
        g = groups[u, v]
        if key not in g or g[key][0] > dist[i, 0]:
            g[key] = (dist[i, 0], x, y)
    for group in groups.values():
        if len(group) >= MIN_POINTS:
            _, src, dst = zip(*group.values())
            yield np.float32(src), np.float32(dst)


def disjoint(a, b):
    x, y, w, h = a
    X, Y, W, H = b
    return (x + w <= X or X + W <= x or y + h <= Y or Y + H <= y) and np.hypot(
        x - X + (w - W) / 2, y - Y + (h - H) / 2
    ) >= 36


def fits(src, dst, flip, same):
    sign = np.float32([-1 if flip else 1, 1])
    while len(src) >= MIN_POINTS:
        m, keep = cv.estimateAffinePartial2D(
            src * sign,
            dst,
            method=cv.RANSAC,
            ransacReprojThreshold=2,
            maxIters=3000,
            confidence=0.999,
        )
        if m is None or keep.sum() < MIN_POINTS:
            break
        ok = keep.ravel().astype(bool)
        x, y = src[ok], dst[ok]
        src, dst = src[~ok], dst[~ok]
        m[:, :2] *= sign
        # Similarity has equal singular values and exactly zero shear.
        scale = np.linalg.norm(m[:, 0])
        if not 0.5 <= scale <= 2 or not np.isfinite(m).all():
            continue
        if any(
            len(np.unique(np.rint(p), axis=0)) < MIN_POINTS
            or cv.contourArea(cv.convexHull(p)) < 1050
            or min(cv.minAreaRect(p)[1]) < 20
            for p in (x, y)
        ):
            continue
        boxes = [cv.boundingRect(p) for p in (x, y)]
        if same and not disjoint(*boxes):
            continue
        yield m, boxes, y


def ncc(u, v):
    u = u - u.mean()
    v = v - v.mean()
    return float(np.sum(u * v) / max(1.0, np.sqrt(np.sum(u * u) * np.sum(v * v))))


def highpass(im):
    y = im.astype(np.float64)
    return y - cv.GaussianBlur(y, (0, 0), 1.8)


def photographic_roi(im):
    """Veto orthogonal line art, rulers and dense high-contrast lettering.

    The fourth angular moment combines parallel and perpendicular edges.
    Clip weights so one bright annotation does not dominate an entire field.
    """
    dx = cv.Sobel(im, cv.CV_32F, 1, 0)
    dy = cv.Sobel(im, cv.CV_32F, 0, 1)
    weight = np.minimum(dx**2 + dy**2, 150**2)
    alignment = np.abs(np.sum(weight * np.exp(4j * np.arctan2(dy, dx))))
    if alignment >= 0.25 * weight.sum() or max(im.shape) > 6 * min(im.shape):
        return False
    sharp = np.mean(
        np.abs(
            im.astype(np.float32) - cv.GaussianBlur(im.astype(np.float32), (0, 0), 1.4)
        )
        > 38
    )
    saturated = np.mean((im < 15) | (im > 240))
    return sharp < 0.31 and (sharp < 0.15 or saturated < 0.20)


def confirm(a, b, m, box, points):
    x, y, w, h = box
    local = m.copy()
    local[:, 2] -= [x, y]
    target = b.pixels[y : y + h, x : x + w]
    if not photographic_roi(target):
        return
    warp = cv.warpAffine(a.pixels, local, (w, h), flags=cv.INTER_CUBIC)
    mask = cv.fillConvexPoly(
        np.zeros(target.shape, np.uint8),
        cv.convexHull(points).astype(np.int32) - [x, y],
        1,
    )
    mask &= cv.warpAffine(a.mask, local, (w, h), flags=cv.INTER_NEAREST)
    mask &= b.mask[y : y + h, x : x + w]
    mask = cv.erode(
        mask, np.ones((3, 3), np.uint8), borderType=cv.BORDER_CONSTANT, borderValue=0
    ).astype(bool)
    if mask.sum() < 1000:
        return
    for im in (warp, target):
        hist = np.bincount(im[mask] // 4) / mask.sum()
        if -np.sum(hist[hist > 0] * np.log2(hist[hist > 0])) < 2.65:
            return
    u, v = highpass(warp), highpass(target)
    score = ncc(u[mask], v[mask])
    if score < 0.72:
        return
    controls = {}
    for dx, dy in (
        (13, 0),
        (-13, 0),
        (0, 13),
        (0, -13),
        (9, 9),
        (-9, -9),
        (9, -9),
        (-9, 9),
    ):
        p = np.s_[max(0, dy) : h + min(0, dy), max(0, dx) : w + min(0, dx)]
        q = np.s_[max(0, -dy) : h - max(0, dy), max(0, -dx) : w - max(0, dx)]
        usable = mask[p] & mask[q]
        if usable.sum() >= 300:
            controls[f"{dx},{dy}"] = ncc(u[p][usable], v[q][usable])
    null = max(map(abs, controls.values()), default=1)
    if len(controls) >= 4 and score - null >= 0.45:
        return (
            {
                "ncc": score,
                "controls": controls,
                "max_abs_control": null,
                "delta": score - null,
                "pixels": int(mask.sum()),
            },
            warp,
            target,
            mask,
        )


def overlay(path, a, b, boxes, warp, target, mask, hit):
    def tile(im, width, height):
        h, w = im.shape[:2]
        s = min(width / w, height / h)
        out = np.full((height, width, 3), 245, np.uint8)
        resized = cv.resize(
            im,
            None,
            fx=s,
            fy=s,
            interpolation=cv.INTER_AREA if s < 1 else cv.INTER_LINEAR,
        )
        h, w = resized.shape[:2]
        x, y = (width - w) // 2, (height - h) // 2
        out[y : y + h, x : x + w] = resized
        return out

    def context(fig, box, color):
        im = cv.cvtColor(fig.pixels, cv.COLOR_GRAY2BGR)
        cv.rectangle(im, box, color, max(2, max(im.shape) // 300))
        return tile(im, 660, 630)

    def label(text):
        return cv.putText(
            np.zeros((38, 1320, 3), np.uint8),
            text,
            (12, 26),
            cv.FONT_HERSHEY_SIMPLEX,
            0.63,
            (255, 255, 255),
            1,
            cv.LINE_AA,
        )

    diff = cv.merge([np.zeros_like(target), target, warp])
    diff[~mask] //= 4
    top = np.hstack(
        [context(a, boxes[0], (0, 0, 255)), context(b, boxes[1], (0, 175, 0))]
    )
    bottom = np.hstack(
        [tile(cv.cvtColor(im, cv.COLOR_GRAY2BGR), 440, 320) for im in (warp, target)]
        + [tile(diff, 440, 320)]
    )
    canvas = np.vstack(
        [
            label(f"Red: {a.name}     Green: {b.name}"),
            top,
            label(
                f"Warped source                            Target                                       R/G overlap     NCC {hit['ncc']:.4f}   null {hit['max_abs_control']:.4f}"
            ),
            bottom,
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv.imwrite(str(path), canvas):
        raise OSError(path)


def scan(figures, directory=None):
    """Compare all pairs including self. Each Figure is one unique raster."""
    hits = []
    for j, b in enumerate(figures):
        fixed = b.features.get(False)
        if fixed is None:
            continue
        cv.setRNGSeed(17)
        index = cv.flann_Index(fixed.desc, {"algorithm": 1, "trees": 4})
        for a in figures[: j + 1]:
            for flip, features in a.features.items():
                for src, dst in votes(features, fixed, index, a is b):
                    for m, boxes, points in fits(src, dst, flip, a is b):
                        result = confirm(a, b, m, boxes[1], points)
                        if result is None:
                            continue
                        hit, warp, target, mask = result
                        hit.update(
                            source=a.name,
                            target=b.name,
                            source_box=boxes[0],
                            target_box=boxes[1],
                            horizontal_flip=flip,
                            clockwise_deg=float(
                                np.degrees(np.arctan2(-m[0, 1], m[1, 1]))
                            ),
                            scale=float(np.linalg.norm(m[:, 0])),
                            matrix=m.tolist(),
                            inliers=len(points),
                        )
                        if directory is not None:
                            path = Path(directory) / f"match-{len(hits):03}.png"
                            overlay(path, a, b, boxes, warp, target, mask, hit)
                            hit["overlay"] = str(path)
                        hits.append(hit)
    return hits


def is_diagram(description):
    """Reject whole-figure diagrams without skipping mixed assay figures."""
    return bool(
        re.match(
            r"^(?:(?:a|the) )?(?:schematic (?:representation|diagram|illustrations?|model|of)\b|"
            r"consort diagram\b|graphical abstract\b|model for .{1,120}\.)",
            description.strip(),
            re.IGNORECASE,
        )
    )


def scan_paths(paths, directory, descriptions=None):
    """Use optional JATS descriptions keyed by the same paths as the input."""
    descriptions = descriptions or {}
    figures = []
    for path in paths:
        if is_diagram(descriptions.get(path, "")):
            continue
        im = cv.imread(str(path), cv.IMREAD_GRAYSCALE)
        if im is None:
            raise ValueError(f"Cannot decode {path}")
        figures.append(extract(Path(path).name, im))
    return {
        "features": {
            f.name: len(f.features[False].xy) if False in f.features else 0
            for f in figures
        },
        "hits": scan(figures, directory),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper")
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    print(json.dumps(scan_paths(args.paths, args.out / args.paper), indent=2))
