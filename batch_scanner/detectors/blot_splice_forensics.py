"""Native-resolution band registration, with independent background controls."""

from itertools import combinations_with_replacement

import cv2 as cv
import numpy as np
from tools.scanners import blot_band_clone_v2_scanner as film


def seams(gray):
    # A sharp edge alone is common at lane boundaries. Require a persistent
    # signed step and a coincident change in background grain away from the edge.
    h, w = gray.shape
    if h < 20:
        return
    diff = np.diff(gray.astype("f"), axis=1)
    profile = np.median(diff, axis=0)
    noise = film.highpass(gray)
    for k in np.flatnonzero(abs(profile) > max(12, 7 * np.median(abs(profile)))):
        x = int(k + 1)
        if min(x, w - x) < max(18, w * 0.10):
            continue
        # Check the transition across several columns on both sides. A
        # thin stroke or tick returns to its original background immediately.
        step = np.sign(profile[k]) * (
            gray[:, x : x + 4].astype("f") - gray[:, x - 4 : x]
        )
        if (step > 4).mean(axis=0).min() < 0.80 or (
            np.sign(profile[k]) * diff[:, k] > 4
        ).mean() < 0.82:
            continue

        def grain(block):
            # Robust scale ignores sparse band edges.
            return float(np.median(abs(block - np.median(block))) * 1.4826)

        a, b = grain(noise[:, x - 13 : x - 3]), grain(noise[:, x + 3 : x + 13])
        ratio = max(a, b) / max(0.5, min(a, b))
        if min(a, b) > 0.6 and ratio >= 2.6:
            yield {
                "rule": "vertical_splice",
                "x": x,
                "step": float(profile[k]),
                "noise": [a, b],
                "variance_ratio": ratio**2,
            }


def corr(a, b, min_std=0.8):
    if min(a.std(), b.std()) < min_std:
        return 0.0
    return float(np.corrcoef(a, b)[0, 1])


def grain(detail):
    # Remove horizontal band contours, even where their tails reach the flanks.
    return detail - cv.GaussianBlur(detail, (7, 1), 1.25)


def pair_score(template, match, mask):
    background = corr(
        grain(template)[mask].ravel(), grain(match)[mask].ravel(), min_std=0.5
    )
    core = corr(template[~mask].ravel(), match[~mask].ravel())
    return (core + background) / 2, core, background


def controls(strip, detail, template, mask, excluded):
    """Register against each other lane with the same orientation and scoring."""
    th, tw = template.shape
    for _, _, center in strip.peaks:
        col = round(center * detail.shape[1] / strip.pixels.shape[1] - tw / 2)
        if any(abs(col - x) < tw for x in excluded):
            continue
        start = max(0, col - 3)
        lane = detail[:, start : col + tw + 3]
        if lane.shape[1] < tw:
            continue
        scores = cv.matchTemplate(lane, template, cv.TM_CCOEFF_NORMED)
        _, _, _, (x, y) = cv.minMaxLoc(scores)
        yield pair_score(template, lane[y : y + th, x : x + tw], mask)[0]


def scan(images):
    strips = []
    hits = []
    for name, image in images.items():
        for s in film.extract(image, path=name):
            x, y, w, h = s.box
            g = cv.cvtColor(image[y : y + h, x : x + w], cv.COLOR_BGR2GRAY)
            if s.inverted:
                g = 255 - g
            for hit in seams(g):
                hits.append(dict(hit, asset=name, box=s.box))
            # Log intensity turns power-law gamma changes into linear scale.
            detail = film.highpass(64 * np.log1p(g.astype("f")))
            strips.append((s, g, detail))
    for (a, g, u), (b, _, v) in combinations_with_replacement(strips, 2):
        h, w = g.shape
        for l, r, _ in a.peaks:
            left, right = (
                round(l * w / a.pixels.shape[1]),
                round(r * w / a.pixels.shape[1]),
            )
            if right - left < 24 or h < 16:
                continue
            # Background samples flank the band vertically, inside its lane.
            profile = np.median(g[:, left:right], axis=1)
            base = np.percentile(profile, 85)
            ink = profile < base - 0.35 * (base - profile.min())
            rows = np.flatnonzero(ink)
            if not len(rows):
                continue
            top, bottom = max(1, int(rows[0]) - 6), min(h - 1, int(rows[-1]) + 7)
            sample = u[top:bottom, left:right]
            if sample.shape[0] < 16:
                continue
            bg = (
                ~cv.dilate(ink.astype("B")[:, None], np.ones((5, 1), "B"))
                .ravel()
                .astype(bool)
            )[top:bottom]
            if bg.sum() * sample.shape[1] < 50 or np.any(
                np.array(v.shape) < sample.shape
            ):
                continue
            for mode, template in [
                ("normal", sample),
                ("flip", sample[:, ::-1]),
                ("180", sample[::-1, ::-1]),
            ]:
                scores = cv.matchTemplate(v, template, cv.TM_CCOEFF_NORMED)
                if a is b:
                    scores[:, :right] = -1
                _, score, _, (x, y) = cv.minMaxLoc(scores)
                if score < 0.85:
                    continue
                th, tw = template.shape
                match = v[y : y + th, x : x + tw]
                mask = bg[::-1] if mode == "180" else bg
                combined, core, speckle = pair_score(template, match, mask)
                if speckle < 0.68 or core < 0.85:
                    continue
                if a is b:
                    nulls = list(controls(a, u, template, mask, (left, x)))
                else:
                    nulls = list(controls(a, u, template, mask, (left,)))
                    nulls.extend(controls(b, v, template, mask, (x,)))
                if nulls and combined > max(nulls) + 0.25:
                    hits.append(
                        {
                            "rule": "sub_band_clone",
                            "mode": mode,
                            "zncc": core,
                            "speckle": speckle,
                            "combined": combined,
                            "null_max": max(nulls),
                            "a": [a.path, a.box[0] + left, a.box[1] + top, tw, th],
                            "b": [b.path, b.box[0] + x, b.box[1] + y, tw, th],
                        }
                    )
                    break
    return hits
