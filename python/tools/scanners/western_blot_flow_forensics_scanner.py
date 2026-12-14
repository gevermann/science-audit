"""Within-paper blot and flow triage. Coordinates are (x, y, width, height)
in the original raster. No candidate implies a label conflict without review.
"""

import argparse
import json
import re
from dataclasses import dataclass
from itertools import combinations, pairwise
from pathlib import Path

import cv2 as cv
import numpy as np
from lxml import etree

Box = tuple[int, int, int, int]


@dataclass
class Region:
    path: str
    box: Box
    pixels: np.ndarray
    # Band extents relative to the strip. Flow regions have a validity mask.
    bands: tuple = ()
    mask: np.ndarray | None = None
    inset: int = 0


def crop(image, box):
    x, y, w, h = box
    return image[y : y + h, x : x + w]


def intersection(a, b):
    x, y, w, h = a
    u, v, s, t = b
    return max(0, min(x + w, u + s) - max(x, u)) * max(0, min(y + h, v + t) - max(y, v))


def hp(a):
    return a - cv.GaussianBlur(a, (0, 0), 1.4)


def bands(a):
    """Find multiple broad, soft, horizontally aligned dark islands."""
    h, w = a.shape
    if h < 11 or w < 36 or w / h < 1.8:
        return ()
    soft = cv.GaussianBlur(a, (5, 5), 1)
    base = np.percentile(soft, 78)
    contrast = base - np.percentile(soft, 4)
    if contrast < 23 or base < 95:
        return ()
    dark = (soft < base - 0.47 * contrast).astype("uint8")
    if not 0.045 < dark.mean() < 0.49:
        return ()
    _, _, stats, _ = cv.connectedComponentsWithStats(dark)
    spans = []
    for x, y, s, t, area in stats[1:].tolist():
        if (
            s >= max(7, 0.39 * h, 1.08 * t)
            and 3 <= t <= 0.83 * h
            and area >= 0.35 * s * t
            and 0.19 * h < y + t / 2 < 0.81 * h
            and s < 0.69 * w
        ):
            spans.append((x, x + s, y + t / 2))
    if len(spans) < 2:
        return ()
    cy = np.median([s[2] for s in spans])
    out = []
    for x, end, y in sorted(spans):
        if abs(y - cy) < 0.21 * h and (not out or x > out[-1][1]):
            out.append((x, end))
    if len(out) < 2:
        return ()
    # Exclude flat vector bars, lettering and grids with step edges.
    residual = np.abs(hp(a))
    if (residual > 1.3).mean() < 0.115 or residual.std() < 1.15:
        return ()
    if (np.abs(np.diff(a, axis=0)) > 0.55 * contrast).mean() > 0.055:
        return ()
    if np.abs(np.diff(a, axis=0)).mean() < 0.84 * np.abs(np.diff(a, axis=1)).mean():
        return ()
    return tuple(out)


def runs(mask):
    edges = np.diff(np.r_[0, mask, 0])
    return list(
        zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist())
    )


def cloud(bgr):
    """Discard borders, crosshairs and corner annotations before density estimation."""
    h, w = bgr.shape[:2]
    ink = (bgr.min(axis=2) < 206).astype("uint8")
    valid = np.ones((h, w), bool)
    for i, view in enumerate((ink, ink.T)):
        n = len(view)
        lines = runs(view.mean(axis=1) > 0.61)
        centers = [(a + b) / 2 for a, b in lines]
        if not (
            any(
                0.14 * n < (a + b) / 2 < 0.86 * n and b - a < 0.06 * n for a, b in lines
            )
            and min(centers) < 0.09 * n
            and max(centers) > 0.91 * n
        ):
            return
        v = valid.T if i else valid
        pad = max(2, round(0.014 * n))
        for a, b in lines:
            v[max(0, a - pad) : b + pad] = False
        v[: pad + 1] = v[-pad - 1 :] = False
    y, x = np.ogrid[:h, :w]
    valid[
        (np.minimum(y, h - 1 - y) < 0.20 * h) & (np.minimum(x, w - 1 - x) < 0.34 * w)
    ] = False
    ink[~valid] = 0
    if not 0.005 < ink.mean() < 0.32:
        return
    _, _, stats, _ = cv.connectedComponentsWithStats(ink)
    if len(stats) < 12 or np.sum(stats[1:, 4] < 0.003 * h * w) < 9:
        return
    # Sampling an occupancy map makes dot color immaterial.
    density = cv.GaussianBlur(ink.astype("float32"), (0, 0), 0.8)
    return density, valid


def regions(path, image):
    if image.ndim == 2:
        image = cv.cvtColor(image, cv.COLOR_GRAY2BGR)
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    candidates = set()
    # Dark frames, gray backgrounds, and color crosshairs.
    for plane, level in [(gray, 246), (gray, 149), (image.min(axis=2), 206)]:
        binary = cv.threshold(plane, level, 255, cv.THRESH_BINARY_INV)[1]
        contours, _ = cv.findContours(binary, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)
        for c in contours:
            x, y, w, h = cv.boundingRect(c)
            if h < 14 or w < 40 or cv.contourArea(c) < 0.72 * w * h:
                continue
            if 1.8 <= w / h <= 23 or (0.75 <= w / h <= 1.33 and min(w, h) >= 64):
                candidates.add((x, y, w, h))
    result = []
    for box in sorted(candidates, key=lambda b: (-b[2] * b[3], b)):
        x, y, w, h = box
        if any(intersection(box, r.box) > 0.78 * w * h for r in result):
            continue
        if w / h < 1.8:
            dots = cloud(crop(image, box))
            if dots is not None:
                result.append(Region(path, box, dots[0], mask=dots[1]))
            continue
        pad = max(2, round(0.085 * h))
        inner = (x + pad, y + pad, w - 2 * pad, h - 2 * pad)
        a = crop(gray, inner).astype("float32")
        if a.shape[0] < 11:
            continue
        rgb = crop(image, inner)
        if (np.ptp(rgb, axis=2) > 24).mean() > 0.08:
            continue
        spans = bands(a)
        if spans:
            result.append(Region(path, inner, a, spans, inset=pad))
    return result


def zncc(a, b):
    x = a - a.mean()
    y = b - b.mean()
    return float(
        np.clip(
            (x * y).sum() / max(1e-8, np.sqrt((x * x).sum() * (y * y).sum())), -1, 1
        )
    )


def scores(a, b, mask=None):
    def corr(x, y):
        return zncc(x, y) if mask is None else zncc(x[mask], y[mask])

    u, v = hp(a), hp(b)
    raw = corr(a, b)
    detail = corr(u, v)
    texture = {}
    if mask is None:
        if raw < 0.88 or detail < 0.78 or not bands(a) or not bands(b):
            return
        # Smooth repeating band silhouettes alone are insufficient.
        if min(u.std(), v.std()) < 1.6:
            return

        # A global HP score can be dominated by the shared band silhouette.
        # Check either grain off the bands or irregular edges along the lanes.
        def background(z):
            low, high = np.percentile(z, [5, 80])
            bg = (cv.GaussianBlur(z, (5, 5), 1) > high - 0.12 * (high - low)).astype(
                "uint8"
            )
            return cv.erode(bg, np.ones((3, 3), np.uint8)) > 0

        bg = background(a) & background(b)
        bg[:2] = bg[-2:] = False
        bg[:, :2] = bg[:, -2:] = False
        grain = 0.0
        if bg.sum() >= max(100, 0.15 * a.size) and min(u[bg].std(), v[bg].std()) > 1.25:
            grain = zncc(u[bg].clip(-5, 5), v[bg].clip(-5, 5))

        # Limit leverage of dark frame remnants or one saturated edge.
        def edge(z):
            return np.diff(z[2:-2, 2:-2], axis=1).clip(-8, 8)

        edges = zncc(edge(u), edge(v))
        if max(grain, edges) < 0.78:
            return
        texture = {"grain_ncc": grain, "edge_ncc": edges}
        x, y, peak = a, b, raw
    else:
        if detail < 0.82 or np.count_nonzero((a > 0.08) & mask) < 60:
            return
        x, y, peak = u, v, detail
    h, w = x.shape
    controls = []
    for dx, dy in [(round(w * 0.19), 0), (round(w * 0.32), 0), (0, round(h * 0.33))]:
        for sign in (1, -1):
            s = np.s_[dy:h, dx:w]
            t = np.s_[: h - dy, : w - dx]
            if sign < 0:
                s, t = t, s
            if mask is None:
                controls.append(zncc(x[s], y[t]))
            else:
                m = mask[s] & mask[t]
                controls.append(zncc(x[s][m], y[t][m]))
    maximum = max(controls)
    if peak - maximum >= 0.35:
        return dict(
            **texture,
            zncc=raw,
            hp_ncc=detail,
            controls=controls,
            max_control=maximum,
            margin=peak - maximum,
        )


def orient(a, mode):
    if mode == "mirror":
        return cv.flip(a, 1)
    if mode == "180":
        return cv.flip(a, -1)
    return a


def windows(r):
    """Whole strip plus overlapping adjacent two-lane windows."""
    w = r.box[2]
    yield 0, w
    if len(r.bands) > 2:
        for (x, end), (x2, end2) in zip(r.bands, r.bands[1:]):
            pad = max(2, round((x2 - end) / 2))
            yield max(0, x - pad), min(w, end2 + pad)


def templates(a):
    # Preserve the original sampling phase even after trimming the frame.
    ah = a.box[3]
    for left, right in windows(a):
        if right - left < 0.80 * 1.8 * ah:
            continue
        for scale in (1, 0.95, 1.05, 0.9, 1.10, 0.85, 1.15):

            def phase(start, scale=scale):
                shift = (scale - 1) * (start + 0.5)
                return shift - round(shift)

            tx, ty = phase(left + a.inset), phase(a.inset)
            w, h = round((right - left) * scale), round(ah * scale)
            pad = max(1, round(0.09 * h))
            sx = max(1, round(0.025 * w))
            if h - 2 * pad < 11:
                continue
            sample = cv.warpAffine(
                a.pixels[:, left:right],
                np.float32([[scale, 0, tx], [0, scale, ty]]),
                (w, h),
                borderMode=cv.BORDER_REPLICATE,
            )
            template = hp(sample)[pad : h - pad, sx : w - sx]
            yield left, right, scale, tx, ty, pad, sx, sample, template


def blot_matches(a, b, bank):
    ax, ay, aw, ah = a.box
    bx, by, bw, bh = b.box
    if a is not b and a.path == b.path and intersection(a.box, b.box):
        return
    if not 0.6 < ah / bh < 1.67:
        return
    target = hp(b.pixels)
    for left, right, scale, tx, ty, pad, sx, sample, template in bank:
        h, w = sample.shape
        if a is b and right - left > 0.59 * aw:
            continue
        if w > bw + 4 or h - 2 * pad > bh or w - 2 * sx > bw:
            continue
        for mode in ("normal", "mirror", "180"):
            response = cv.matchTemplate(
                target, orient(template, mode), cv.TM_CCOEFF_NORMED
            )
            if a is b:
                response[:, max(0, left - w + sx + 1) : right + sx] = -1
            _, peak, _, (x, y) = cv.minMaxLoc(response)
            if peak < 0.66:
                continue
            du = max(0, sx - x)
            dv = max(0, pad - y)
            tw = min(w - du, bw - max(0, x - sx))
            th = min(h - dv, bh - max(0, y - pad))
            box = (bx + max(0, x - sx), by + max(0, y - pad), tw, th)
            source = (ax + left, ay, right - left, ah)
            if a.path == b.path and intersection(source, box):
                continue
            u = orient(sample, mode)[dv : dv + th, du : du + tw]
            v = crop(b.pixels, (box[0] - bx, box[1] - by, tw, th))
            result = scores(u, v)
            if result:
                yield (
                    dict(
                        **result,
                        boxes=[source, box],
                        transform=mode,
                        scale=scale,
                        shift=[x - sx, y - pad],
                        trim=[du, dv],
                        phase=[tx, ty],
                    ),
                    u,
                    v,
                )
                break


def flow_matches(a, b):
    if a.path == b.path and intersection(a.box, b.box):
        return
    h, w = b.pixels.shape
    size = (w, h)
    pad = max(4, round(0.07 * min(w, h)))
    target = cv.copyMakeBorder(hp(b.pixels), pad, pad, pad, pad, cv.BORDER_CONSTANT)
    for mode in ("normal", "mirror", "180"):
        u = orient(cv.resize(a.pixels, size), mode)
        mask = orient(
            cv.resize(a.mask.astype("uint8"), size, interpolation=cv.INTER_NEAREST),
            mode,
        )
        response = cv.matchTemplate(target, hp(u), cv.TM_CCOEFF_NORMED)
        _, peak, _, (x, y) = cv.minMaxLoc(response)
        if peak < 0.48:
            continue
        dx, dy = x - pad, y - pad
        warp = np.float32([[1, 0, dx], [0, 1, dy]])
        u = cv.warpAffine(u, warp, size)
        valid = (cv.warpAffine(mask, warp, size) > 0) & b.mask
        valid = cv.erode(valid.astype("uint8"), np.ones((5, 5), np.uint8)) > 0
        if valid.mean() < 0.21:
            continue
        result = scores(u, b.pixels, valid)
        if result:
            yield (
                dict(
                    **result,
                    boxes=[a.box, b.box],
                    transform=mode,
                    scale=[w / a.box[2], h / a.box[3]],
                    shift=[dx, dy],
                ),
                u * valid,
                b.pixels * valid,
            )


FACS = re.compile(r"annexin|flow cytom|\bFACS\b|apoptosis quadrants?", re.IGNORECASE)
LABEL = r"Q[1-4]|viable|early apoptotic|late apoptotic|necrotic"
NUMBER = r"(?:100|[0-9]{1,2})(?:\.\d+)?"
VALUE = re.compile(
    rf"\b({LABEL})(?: cells)?\s*(?:[:=]|was|were)?\s*({NUMBER})\s*%", re.IGNORECASE
)
REUSE = re.compile(
    r"same (?:loading control|blot|membrane|gel)|re[- ]?(?:used|probed)|shared (?:loading )?control|stripped and|common loading control|same .{0,15}(?:actin|gapdh|tubulin)",
    re.IGNORECASE,
)


def closure(labels, values, source, condition):
    labels = [k.lower() for k in labels]
    if set(labels) not in (
        {"q1", "q2", "q3", "q4"},
        {"viable", "early apoptotic", "late apoptotic", "necrotic"},
    ):
        return
    total = round(sum(values), 8)
    if total < 95 or total > 103:
        return {
            "detector": "B2_closure",
            "source": source,
            "condition": condition,
            "percentages": dict(zip(labels, values)),
            "total": total,
        }


def quadrant_checks(doc):
    def content(e):
        return " ".join("".join(e.itertext()).split())

    for node in doc.xpath("//fig/caption|//table-wrap"):
        text = content(node)
        if not FACS.search(text):
            continue
        location = doc.getpath(node)
        if node.tag == "caption":
            for sentence in re.split(r"(?<=[.?!])\s+|;", text):
                matches = list(VALUE.finditer(sentence))
                if len(matches) != 4:
                    continue
                if any(
                    not re.fullmatch(
                        r"[\s,/]*(?:and\s+)?", sentence[a.end() : b.start()]
                    )
                    for a, b in pairwise(matches)
                ):
                    continue
                hit = closure(
                    [m[1] for m in matches],
                    [float(m[2]) for m in matches],
                    location,
                    sentence,
                )
                if hit:
                    yield dict(hit, caption=text)
        else:
            for table in node.xpath(".//table"):
                if table.xpath('.//*[@colspan!="1" or @rowspan!="1"]'):
                    continue
                rows = [
                    [content(c) for c in tr.xpath("./td|./th")]
                    for tr in table.xpath(".//tr")
                ]
                if not rows or len(set(map(len, rows))) != 1:
                    continue
                for matrix in [rows, list(zip(*rows))]:
                    if len(matrix[0]) != 5:
                        continue
                    headers = matrix[0][1:]
                    labels = [
                        re.sub(r"\s*(?:cells)?\s*\(?%?\)?$", "", s, flags=re.IGNORECASE)
                        for s in headers
                    ]
                    for row in matrix[1:]:
                        if not row[0] or not all(
                            re.fullmatch(NUMBER + r"\s*%?", s)
                            and ("%" in s or "%" in label)
                            for s, label in zip(row[1:], headers)
                        ):
                            continue
                        hit = closure(
                            labels,
                            [float(s.strip("% ")) for s in row[1:]],
                            location,
                            row[0],
                        )
                        if hit:
                            yield dict(hit, caption=text)


def overlay(path, hit, u, v):
    def normalize(a):
        lo, hi = np.percentile(a, [0.5, 99.5])
        return np.clip((a - lo) * 255 / max(hi - lo, 1e-6), 0, 255).astype("uint8")

    def width(a, n):
        return cv.resize(
            a,
            (n, max(1, round(n * a.shape[0] / a.shape[1]))),
            interpolation=cv.INTER_CUBIC,
        )

    def label(a, s):
        a = cv.copyMakeBorder(a, 32, 0, 0, 0, cv.BORDER_CONSTANT, value=(25, 25, 25))
        cv.putText(
            a, s, (9, 22), cv.FONT_HERSHEY_SIMPLEX, 0.54, (255, 255, 255), 1, cv.LINE_AA
        )
        return a

    originals = []
    for name in dict.fromkeys(hit["paths"]):
        im = cv.imread(name)
        for k, (p, (x, y, w, h)) in enumerate(zip(hit["paths"], hit["boxes"])):
            if p != name:
                continue
            color = (0, 0, 255) if k == 0 else (240, 190, 0)
            cv.rectangle(im, (x - 3, y - 3), (x + w + 2, y + h + 2), color, 2)
        originals.append(label(width(im, min(1450, im.shape[1])), Path(name).name))
    x, y = map(normalize, (u, v))
    tiles = [
        label(width(tile, 415), text)
        for tile, text in zip(
            (
                cv.cvtColor(x, cv.COLOR_GRAY2BGR),
                cv.cvtColor(y, cv.COLOR_GRAY2BGR),
                cv.merge([y, y, x]),
            ),
            ("A aligned", "B", "A red / B cyan"),
        )
    ]
    title = f"{hit['detector']}   {hit['transform']}   scale {hit['scale']}   ZNCC {hit['zncc']:.5f}   HP {hit['hp_ncc']:.5f}   control {hit['max_control']:.5f}   margin {hit['margin']:.5f}"
    parts = [label(np.hstack(tiles), title)] + originals
    size = max(a.shape[1] for a in parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv.imwrite(
        str(path),
        np.vstack(
            [
                cv.copyMakeBorder(a, 0, 0, 0, size - a.shape[1], cv.BORDER_CONSTANT)
                for a in parts
            ]
        ),
    ):
        raise OSError(path)


def scan(paper, directory=None):
    """Read one manifest containing figures {path: label}, captions {label: text} and optional JATS xml."""
    gels, dots = [], []
    for p in paper["figures"]:
        image = cv.imread(p)
        if image is None:
            raise ValueError(p)
        for r in regions(p, image):
            (dots if r.mask is not None else gels).append(r)
    hits = []
    gels.sort(key=lambda r: r.box[2])

    def pairs():
        for a, b in combinations(dots, 2):
            yield "B2", a, b, flow_matches(a, b)
        for i, a in enumerate(gels):
            bank = list(templates(a))
            for b in gels[i:]:
                yield "B1", a, b, blot_matches(a, b, bank)

    for detector, a, b, results in pairs():
        accepted = []
        for result, u, v in results:
            if any(
                all(
                    intersection(k, l) > 0.64 * min(k[2] * k[3], l[2] * l[3])
                    for k, l in zip(result["boxes"], old)
                )
                for old in accepted
            ):
                continue
            accepted.append(result["boxes"])
            paths = [a.path, b.path]
            labels = [paper["figures"][p] for p in paths]
            caps = [paper.get("captions", {}).get(l, "") for l in labels]
            review = detector == "B1" and any(REUSE.search(c) for c in caps)
            hit = dict(
                result,
                detector=detector,
                paths=paths,
                labels=labels,
                captions=caps,
                review="exclude_pending_control_review"
                if review
                else "pending_label_review",
            )
            if directory is not None:
                path = Path(directory) / paper["pmcid"] / f"{len(hits):03}.png"
                overlay(path, hit, u, v)
                hit["overlay"] = str(path)
            hits.append(hit)
    if paper.get("xml"):
        hits.extend(
            quadrant_checks(
                etree.parse(paper["xml"], etree.XMLParser(resolve_entities=False))
            )
        )
    return {
        "pmcid": paper["pmcid"],
        "figures": len(paper["figures"]),
        "gels": [[r.path, r.box] for r in gels],
        "plots": [[r.path, r.box] for r in dots],
        "hits": hits,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    cv.setNumThreads(1)
    for paper in json.loads(args.manifest.read_text()):
        print(json.dumps(scan(paper, args.directory)))
