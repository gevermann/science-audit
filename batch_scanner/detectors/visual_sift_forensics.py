"""Distributed SIFT correspondences, homography and pixel-level controls."""

from itertools import combinations

import cv2 as cv
import numpy as np
from tools.scanners import (
    multiscale_rotation_sift_microscopy_zoom_forensics_scanner as sift,
)


def views(image):
    yield "lightness", image
    if image.mean() < 95 and np.ptp(image, axis=2).mean() > 5:
        for name, plane in zip("BGR", cv.split(image)):
            if plane.std() > 12 and plane.mean() < np.max(image, axis=2).mean() * 0.97:
                yield name, cv.cvtColor(plane, cv.COLOR_GRAY2BGR)


def text_panel(image):
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    if (gray > 225).mean() < 0.50 or (gray < 105).mean() < 0.005:
        return False
    ink = (gray < 160).astype("B")
    stats = cv.connectedComponentsWithStats(ink)[2][1:]
    # Count similarly sized characters and blank rows between lines. A tinted
    # background and antialiasing can leave very few pure black/white pixels.
    glyphs = stats[
        (stats[:, 4] >= 4) & (stats[:, 3] >= 3) & (stats[:, 2] <= 2 * stats[:, 3])
    ]
    if len(glyphs) < 6:
        return False
    height = np.median(glyphs[:, 3])
    regular = glyphs[abs(glyphs[:, 3] - height) <= 0.45 * height]
    blank = ink.mean(axis=1) < 0.02
    return (
        len(regular) >= 6
        and regular[:, 4].sum() >= 0.35 * ink.sum()
        and (blank.mean() >= 0.12 or ((gray < 75) | (gray > 225)).mean() > 0.88)
    )


def channel_merge(a, b, left, right, hit):
    if a.path != b.path or hit["mirror"]:
        return False
    x, y, w, h = a.box
    u, v, s, t = b.box
    if abs(w - s) > max(2, w * 0.03) or abs(h - t) > max(2, h * 0.03):
        return False
    grid = (abs(x - u) <= 0.08 * w and abs(y - v) >= 0.9 * h) or (
        abs(y - v) <= 0.08 * h and abs(x - u) >= 0.9 * w
    )
    matrix = np.array(hit["matrix"])
    corners = np.float32([[[0, 0], [s, 0], [0, t], [s, t]]])
    shift = cv.perspectiveTransform(corners, matrix) - corners
    if np.max(abs(shift)) > 3.5 or np.max(abs(shift.mean(axis=1))) > 2.5:
        return False

    aligned = cv.warpPerspective(right, matrix, (w, h))
    left, right = (im[5:-5, 5:-5].astype("f") for im in (left, aligned))

    def projections(im):
        # White lettering is not fluorescence. Keep grayscale phase contrast
        # as a single plane so it can also match a pseudocolored projection.
        color = (im - im.min(axis=2, keepdims=True)).std(axis=(0, 1))
        if color.max() < 8:
            return ("gray",), [im.mean(axis=2)]
        channels = tuple(np.flatnonzero(color >= max(8, 0.25 * color.max())))
        return channels, [im[:, :, c] for c in channels]

    ca, planes_a = projections(left)
    cb, planes_b = projections(right)
    if ca == cb:
        return False  # A repeated view in the same stain is still a lead.
    for p in planes_a:
        for q in planes_b:
            if min(p.std(), q.std()) < 10:
                continue
            if grid and np.corrcoef(p.ravel(), q.ravel())[0, 1] >= 0.90:
                return True
            # Permit nonlinear contrast in a common nuclear mask. Ignore
            # nearly empty or solid masks and require near-identical support.
            m, n = (plane > plane.mean() + plane.std() for plane in (p, q))
            if 0.02 < m.mean() < 0.45 and (m & n).sum() >= 0.95 * (m | n).sum():
                return True
    return False


def compare(a, b, ia, ib):
    if min(len(a.xy), len(b.xy)) < 18:
        return
    for flip in (False, True):
        desc = sift.reflect(b.desc) if flip else b.desc
        pairs = cv.BFMatcher().knnMatch(desc, a.desc, k=2)
        good = [p for p, q in pairs if p.distance < 0.75 * q.distance]
        if len(good) < 18:
            continue
        src = np.float32([b.xy[p.queryIdx] for p in good])
        dst = np.float32([a.xy[p.trainIdx] for p in good])
        mat, ok = cv.findHomography(src, dst, cv.RANSAC, 2.0)
        if mat is None or ok.sum() < 18:
            continue
        if any(
            cv.contourArea(cv.convexHull(pts[ok.ravel() > 0])) < 600
            for pts in (src, dst)
        ):
            continue

        def warp(z, mat=mat):
            return cv.warpPerspective(z, mat, ia.shape[:2][::-1])

        mask = cv.inRange(sift.interior(ia) & warp(sift.interior(ib)), 255, 255)
        if cv.countNonZero(mask) < 1600:
            continue

        def detail(im):
            return sift.fields.highpass(cv.GaussianBlur(sift.plane(im), (5, 5), 0.7))

        x, y = detail(ia), detail(warp(ib))
        score = sift.fields.zncc(x, y, mask)
        if score < 0.72:
            continue
        null = max(
            abs(sift.fields.zncc(x, np.roll(y, k, axis), mask))
            for axis in (0, 1)
            for k in (-17, 17)
        )
        if score - null >= 0.4:
            return {
                "zncc": score,
                "null": null,
                "mirror": flip,
                "matrix": mat.tolist(),
                "inliers": int(ok.sum()),
            }


def scan(images):
    panels = []
    for name, im in images.items():
        for p in sift.segment(im, name):
            tile = sift.crop(im, p.box)
            if text_panel(tile):
                continue
            channels = [
                (channel, img, p if img is tile else sift.describe(img))
                for channel, img in views(tile)
            ]
            panels.append((p, channels))
    hits = []
    for (a, left), (b, right) in combinations(panels, 2):
        pos = {"a": [a.path, a.box], "b": [b.path, b.box]}
        if not sift.distinct_regions(pos):
            continue
        for ca, ua, fa in left:
            for cb, ub, fb in right:
                hit = compare(fa, fb, ua, ub)
                if hit:
                    if channel_merge(a, b, left[0][1], right[0][1], hit):
                        break
                    hits.append(
                        dict(rule="sift_overlap", channels=[ca, cb], **pos, **hit)
                    )
                    break
            else:
                continue
            break
    return hits
