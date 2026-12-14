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
                    hits.append(
                        dict(rule="sift_overlap", channels=[ca, cb], **pos, **hit)
                    )
                    break
            else:
                continue
            break
    return hits
