"""Paper-local image correspondence triage. Inputs are BGR, boxes are xywh.

A candidate never establishes a biological conflict. Review figure labels and
captions, original files, and paired PDF evidence before any escalation.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners.intrapaper_image_forensics_scanner import (
    highpass,
    ncc,
    photographic_roi,
)

MIN_SHIFT = 24
SHIFTS = [(13, 0), (-13, 0), (0, 13), (0, -13), (9, 9), (9, -9), (-9, 9), (-9, -9)]


@dataclass
class Figure:
    name: str
    image: np.ndarray
    caption: str = ""


def planes(image):
    b, g, r = cv.split(image)
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    peak = cv.max(cv.max(r, g), b)
    # Local background distinguishes dark fluorescence from bright-field.
    dark = cv.blur(gray, (31, 31)) < 86
    channels = [b, g, r]
    energy = [cv.blur(c, (31, 31)) for c in channels]
    dominant = np.where(energy[1] > energy[0], g, b)
    dominant = np.where(energy[2] > cv.max(*energy[:2]), r, dominant)
    # Blue/green transmission emphasizes DAB absorption and hematoxylin
    # counterstaining. A luminance proxy, not quantitative stain unmixing.
    stain = cv.addWeighted(b, 0.55, g, 0.45, 0)
    return {
        "gray": gray,
        "max": peak,
        "R": r,
        "G": g,
        "B": b,
        "stain": stain,
        "adaptive": np.where(dark, peak, gray),
        "secondary": np.where(dark, dominant, stain),
    }


def segment(im):
    residual = cv.absdiff(im, cv.GaussianBlur(im, (7, 7), 1.35))
    active = cv.inRange(residual, 3, 49)
    texture = (cv.blur(active, (17, 17)) > 45) & (
        cv.blur(cv.inRange(im, 8, 247), (17, 17)) > 68
    )
    # Remove gutters and borders before identifying connected photo regions.
    core = cv.morphologyEx(
        texture.astype("uint8"), cv.MORPH_OPEN, np.ones((7, 7), np.uint8)
    )
    core[cv.blur(cv.inRange(im, 249, 255), (5, 5)) > 220] = 0
    _n, labels, stats, _ = cv.connectedComponentsWithStats(core)
    valid = (stats[:, 4] >= 900) & (stats[:, 2:4].min(1) >= 25)
    valid[0] = False
    return np.where(valid[labels], labels, 0)


def features(figures):
    sift = cv.SIFT_create(contrastThreshold=0.024)
    enhancer = cv.createCLAHE(2, (8, 8))
    points = []
    descriptors = []
    masks = []
    for i, fig in enumerate(figures):
        p = planes(fig.image)
        regions = segment(p["adaptive"])
        masks.append(regions)
        if not regions.any():
            continue
        mask = (regions > 0).astype("uint8")
        for key, limit in [("adaptive", 1150), ("secondary", 650)]:
            if (
                key == "secondary"
                and cv.mean(cv.absdiff(p[key], p["adaptive"]), mask)[0] < 2
            ):
                continue
            im = enhancer.apply(p[key])
            kps = sorted(sift.detect(im, mask), key=lambda k: -k.response)
            counts = defaultdict(int)

            def rank(k, counts=counts):
                tile = tuple(int(v // 64) for v in k.pt)
                counts[tile] += 1
                return counts[tile]

            kps = sorted(kps, key=rank)[:limit]
            if not kps:
                continue
            kps, d = sift.compute(im, kps)
            descriptors.append(np.sqrt(d / np.maximum(1, d.sum(1, keepdims=True))))
            for k in kps:
                x, y = k.pt
                points.append((i, int(regions[round(y), round(x)]), x, y))
    return masks, points, np.vstack(descriptors) if descriptors else None


def correspondences(points, d, flip, index):
    # Reflection reverses the transverse axis of the orientation-normalized
    # SIFT grid and negates each relative gradient angle.
    query = (
        d.reshape(-1, 4, 4, 8)[
            :,
            ::-1,
            :,
            :,
        ][:, :, :, [0, 7, 6, 5, 4, 3, 2, 1]]
        if flip
        else d
    )
    ids, dist = index.knnSearch(
        np.ascontiguousarray(query.reshape(d.shape)), 8, params={"checks": 52}
    )
    pts = np.float32(points)
    near = (pts[ids, 0] == pts[:, None, 0]) & (
        np.sum((pts[ids, 2:] - pts[:, None, 2:]) ** 2, axis=2) < MIN_SHIFT**2
    )
    dist[near] = np.inf
    rows = np.arange(len(d))
    best = dist.argmin(1)
    first = dist[rows, best].copy()
    choices = ids[rows, best]
    # Two luminance views of the same landmark are not competitors.
    same = (pts[ids, 0] == pts[choices, None, 0]) & (
        np.sum((pts[ids, 2:] - pts[choices, None, 2:]) ** 2, axis=2) < 5**2
    )
    dist[same] = np.inf
    second = dist.min(1)
    groups = defaultdict(dict)
    for k in np.flatnonzero((first < 0.77**2 * second) & np.isfinite(second)):
        a, b = sorted([points[k], points[choices[k]]])
        group = groups[a[:2], b[:2]]
        xy = tuple(round(z) for z in b[2:])
        if xy not in group or first[k] < group[xy][0]:
            group[xy] = (first[k], a[2:], b[2:])
    for key, group in groups.items():
        if len(group) >= 10:
            _, src, dst = zip(*group.values())
            yield key, np.float32(src), np.float32(dst)


def models(src, dst, flip, within):
    sign = np.float32([-1 if flip else 1, 1])
    while len(src) >= 10:
        m, inliers = cv.estimateAffinePartial2D(
            src * sign,
            dst,
            method=cv.RANSAC,
            ransacReprojThreshold=1.7,
            maxIters=2500,
            confidence=0.999,
        )
        if m is None or inliers.sum() < 10:
            break
        keep = inliers.ravel().astype(bool)
        a, b = src[keep], dst[keep]
        src, dst = src[~keep], dst[~keep]
        m[:, :2] *= sign
        if not 0.52 <= np.linalg.norm(m[:, 0]) <= 1.95:
            continue
        boxes = [cv.boundingRect(t) for t in (a, b)]
        if within:
            (x, y, w, h), (u, v, s, t) = boxes
            if x + w > u and u + s > x and y + h > v and v + t > y:
                continue
        if any(
            len(np.unique(np.rint(t), axis=0)) < 10
            or min(cv.minAreaRect(t)[1]) < 22
            or cv.contourArea(cv.convexHull(t)) < max(1350, 0.32 * box[2] * box[3])
            for t, box in zip((a, b), boxes)
        ):
            continue
        yield m, boxes, b


def stats(u, v, mask):
    h, w = mask.shape
    controls = {}
    for dx, dy in SHIFTS:
        p = np.s_[max(0, dy) : h + min(0, dy), max(0, dx) : w + min(0, dx)]
        q = np.s_[max(0, -dy) : h - max(0, dy), max(0, -dx) : w - max(0, dx)]
        usable = mask[p] & mask[q]
        if usable.sum() >= 300:
            controls[f"{dx},{dy}"] = ncc(u[p][usable], v[q][usable])
    return {
        "ncc": ncc(u[mask], v[mask]),
        "controls": controls,
        "max_abs_control": max(map(abs, controls.values()), default=1),
    }


def channels(image, mask):
    p = planes(image)
    return {
        k: highpass(v)
        for k, v in p.items()
        if k not in ("adaptive", "secondary") and v[mask].std() >= 5
    }


def merge_guard(a, b, mask):
    def active(im):
        pixels = im[mask].astype(float)
        peak = pixels.max(1)
        if np.median(peak) > 125:
            return None
        colored = pixels[peak > 40]
        if len(colored) < 50:
            return None
        # A true overlay can contain spatially independent color components.
        ratios = colored / colored.max(1, keepdims=True)
        return ratios.mean(0), np.max(ratios.std(0))

    x, y = active(a), active(b)
    if x is None or y is None:
        return False
    return min(x[1], y[1]) < 0.16 and max(x[1], y[1]) > 0.24


def confirm(a, b, m, box, points, ma, mb):
    x, y, w, h = box
    local = m.copy()
    local[:, 2] -= [x, y]
    target = b.image[y : y + h, x : x + w]
    warp = cv.warpAffine(a.image, local, (w, h), flags=cv.INTER_CUBIC)
    mask = cv.fillConvexPoly(
        np.zeros((h, w), np.uint8), cv.convexHull(points).astype(np.int32) - [x, y], 1
    )
    mask &= cv.warpAffine(ma.astype("uint8"), local, (w, h), flags=cv.INTER_NEAREST)
    mask &= mb[y : y + h, x : x + w].astype("uint8")
    mask = cv.erode(
        mask, np.ones((3, 3), np.uint8), borderType=cv.BORDER_CONSTANT, borderValue=0
    ).astype(bool)
    if mask.sum() < 1150 or mask.mean() < 0.23 or merge_guard(warp, target, mask):
        return
    for im in (warp, target):
        intensity = planes(im)["adaptive"]
        if not photographic_roi(intensity):
            return
        hist = np.bincount(intensity[mask] // 4) / mask.sum()
        if -np.sum(hist[hist > 0] * np.log2(hist[hist > 0])) < 2.9:
            return
    left, right = channels(warp, mask), channels(target, mask)
    pairs = [
        (k, l) for k in left for l in right if k == l or (k in "RGB" and l in "RGB")
    ]
    if not pairs:
        return
    k, l = max(pairs, key=lambda pair: ncc(left[pair[0]][mask], right[pair[1]][mask]))
    measurement = stats(left[k], right[l], mask)
    if (
        measurement["ncc"] < 0.86
        or measurement["max_abs_control"] > 0.24
        or len(measurement["controls"]) < 6
    ):
        return
    metrics = {f"{u}/{v}": stats(left[u], right[v], mask) for u, v in pairs}
    return (
        dict(best=f"{k}/{l}", channels=metrics, pixels=int(mask.sum()), **measurement),
        warp,
        target,
        mask,
    )


def render(path, a, b, boxes, warp, target, mask, hit):
    def tile(im, w, h):
        ratio = min(w / im.shape[1], h / im.shape[0])
        out = np.full((h, w, 3), 238, np.uint8)
        small = cv.resize(
            im,
            None,
            fx=ratio,
            fy=ratio,
            interpolation=cv.INTER_AREA if ratio < 1 else cv.INTER_LINEAR,
        )
        out[: small.shape[0], : small.shape[1]] = small
        return out

    def context(fig, box):
        return tile(cv.rectangle(fig.image.copy(), box, (0, 120, 255), 2), 590, 560)

    y, x = np.indices(mask.shape)
    checker = np.where(((x // 12 + y // 12) % 2 == 0)[..., None], warp, target)
    k, l = hit["best"].split("/")
    diff = cv.absdiff(planes(warp)[k], planes(target)[l])
    diff = cv.cvtColor(cv.convertScaleAbs(diff, alpha=3), cv.COLOR_GRAY2BGR)
    diff[~mask] = 100
    text = f"{hit['detector']} {a.name} / {b.name}   {hit['best']} NCC {hit['ncc']:.5f} null {hit['max_abs_control']:.5f} n={hit['inliers']}"
    label = cv.putText(
        np.zeros((32, 1180, 3), np.uint8),
        text,
        (5, 21),
        cv.FONT_HERSHEY_SIMPLEX,
        0.48,
        (255, 255, 255),
        1,
        cv.LINE_AA,
    )
    canvas = np.vstack(
        [
            label,
            np.hstack([context(a, boxes[0]), context(b, boxes[1])]),
            np.hstack([tile(im, 295, 270) for im in (warp, target, checker, diff)]),
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv.imwrite(str(path), canvas):
        raise OSError(path)


def scan(figures, directory=None):
    """Return review-only candidates, using one paper-wide neighbor index."""
    cv.setRNGSeed(18)
    masks, points, d = features(figures)
    if len(points) < 20:
        return []
    index = cv.flann_Index(d, {"algorithm": 1, "trees": 4})
    hits = []
    for flip in (False, True):
        for ((i, u), (j, v)), src, dst in correspondences(points, d, flip, index):
            a, b = figures[i], figures[j]
            for m, boxes, inliers in models(src, dst, flip, i == j):
                result = confirm(
                    a, b, m, boxes[1], inliers, masks[i] == u, masks[j] == v
                )
                if result is None:
                    continue
                hit, warp, target, mask = result
                hit.update(
                    source=a.name,
                    target=b.name,
                    boxes=boxes,
                    matrix=m.tolist(),
                    flip=flip,
                    inliers=len(inliers),
                    detector="V2" if i == j and u == v else "V1",
                    status="requires_label_review",
                )
                if channel_strip(hit, a.caption):
                    hit["status"] = "possible_same_field_channel_strip"
                if directory:
                    path = Path(directory) / f"{len(hits):03}.png"
                    render(path, a, b, boxes, warp, target, mask, hit)
                    hit["overlay"] = str(path)
                hits.append(hit)
    return hits


@dataclass(frozen=True)
class PanelLabel:
    """Reviewer transcription of one panel, tied to a source region in pixels.

    condition identifies the asserted biological field, excluding display
    channel. Record marker names separately when they describe the same field.
    """

    figure: str
    box: tuple[int, int, int, int]
    condition: str
    display: str = ""
    shared_control: bool = False

    def contains(self, figure, box):
        x, y, w, h = self.box
        a, b, s, t = box
        return (
            self.figure == figure
            and x <= a
            and y <= b
            and a + s <= x + w
            and b + t <= y + h
        )


def conflicting_labels(hit, source: PanelLabel, target: PanelLabel) -> bool:
    """Fail closed for unknown labels, shared fields and merge displays.

    Labels must come from the panel text and caption. A difference in display
    channel alone, including in a channel strip, cannot establish a conflict.
    """
    for panel, name, box in zip(
        (source, target), (hit["source"], hit["target"]), hit["boxes"], strict=True
    ):
        if (
            not panel.contains(name, box)
            or not panel.condition.strip()
            or panel.shared_control
        ):
            return False
        if re.search(
            r"\b(?:merge[ds]?|overlay|composite|superimposed)\b",
            panel.display,
            re.IGNORECASE,
        ):
            return False
    return source.condition.strip().casefold() != target.condition.strip().casefold()


def channel_strip(hit, caption):
    """Prioritize horizontal/vertical channel strips for merge review."""
    if hit["source"] != hit["target"] or not re.search(
        r"\b(?:DAPI|merge[ds]?|overlay|colocali[sz]ation|co-?label\w*|fluorescen\w*|confocal)\b",
        caption,
        re.IGNORECASE,
    ):
        return False
    (x, y, w, h), (a, b, s, t) = hit["boxes"]
    return abs((x + w / 2) - (a + s / 2)) < 0.25 * max(w, s) or abs(
        (y + h / 2) - (b + t / 2)
    ) < 0.25 * max(h, t)
