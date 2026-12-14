"""Paper-local triage of native-resolution BGR micrographs. No automatic findings.

Coordinates are xywh. A displacement maps the transformed first panel into
the second panel. For translations, figure_delta includes both panel origins.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations, product

import cv2 as cv
import numpy as np


@dataclass
class Panel:
    figure: str
    box: tuple[int, int, int, int]
    image: np.ndarray
    channels: str
    fluorescence: bool
    condition: str = ""


def classify(im):
    """Require distributed fine structure, not just outlines or ink on paper."""
    h, w = im.shape[:2]
    if min(h, w) < 44 or max(h, w) > 2.9 * min(h, w):
        return
    b, g, r = cv.split(im)
    peak = cv.max(b, cv.max(g, r))
    color = cv.subtract(peak, cv.min(b, cv.min(g, r)))
    gray = cv.cvtColor(im, cv.COLOR_BGR2GRAY)
    dark = cv.mean(gray)[0] < 99
    chroma = cv.mean(color)[0]
    fl = dark and chroma > 4
    if cv.mean(cv.inRange(gray, 248, 255))[0] > 87:
        return
    signal = peak if fl else gray
    if cv.meanStdDev(signal)[1][0, 0] < 10:
        return
    core = signal[4:-4, 4:-4]
    gx = cv.mean(cv.absdiff(core[:, 3:], core[:, :-3]))[0]
    gy = cv.mean(cv.absdiff(core[3:], core[:-3]))[0]
    if min(gx, gy) < max(3.5, 0.29 * max(gx, gy)):
        return
    detail = cv.absdiff(signal, cv.GaussianBlur(signal, (7, 7), 1.55))
    active = cv.inRange(detail, 3, 65)
    grid = cv.resize(active, (6, 6), interpolation=cv.INTER_AREA)
    if (grid > 24).sum() < 19 or grid.mean() < 33:
        return
    # Line art has very few intermediate intensities away from flat fills.
    if cv.mean(cv.inRange(signal, 10, 244))[0] < 35:
        return
    hist = cv.calcHist([signal], [0], None, [64], [0, 256])
    if (hist > h * w * 0.001).sum() < 14:
        return
    channels = ""
    if chroma > 4:
        for name, c in zip("BGR", (b, g, r)):
            if cv.meanStdDev(c)[1][0, 0] < 8:
                continue
            if (
                fl
                and cv.countNonZero(
                    cv.inRange(cv.subtract(peak, c), 0, 20)
                    & cv.inRange(c, 36, 255)
                    & cv.inRange(color, 22, 255)
                )
                < 0.012 * h * w
            ):
                continue
            if cv.mean(cv.absdiff(c, cv.GaussianBlur(c, (7, 7), 1.6)))[0] > 1.4:
                channels += name
    if fl and not channels:
        return
    return channels, fl


def segment(image, figure="", caption=""):
    """White gutters or contiguous texture, with coordinates in source pixels."""
    if re.search(
        r"\b(insets?|time[- ]lapse|higher magnification|magnified (?:view|region)s?)\b",
        caption,
        re.IGNORECASE,
    ):
        return []
    h, w = image.shape[:2]
    factor = max(1, int(np.ceil(max(h, w) / 1800)))
    thumb = (
        cv.resize(image, (w // factor, h // factor), interpolation=cv.INTER_AREA)
        if factor > 1
        else image
    )
    ink = cv.bitwise_not(cv.inRange(thumb, (243, 243, 243), (255, 255, 255)))
    opened = cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones((5, 5), np.uint8))
    contours, _ = cv.findContours(opened, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    result = []
    for contour in contours:
        x, y, bw, bh = cv.boundingRect(contour)
        if min(bw, bh) * factor < 44 or cv.contourArea(contour) < 0.53 * bw * bh:
            continue
        if cv.mean(ink[y : y + bh, x : x + bw])[0] < 173:
            continue
        box = tuple(i * factor for i in (x, y, bw, bh))
        x, y, bw, bh = box
        crop = image[y : y + bh, x : x + bw]
        kind = classify(crop)
        if kind:
            result.append(Panel(figure, box, crop, *kind))
    return sorted(result, key=lambda p: p.box[1::-1])


def decode(path):
    image = cv.imread(path, cv.IMREAD_COLOR)
    if image is None:
        from PIL import Image

        with Image.open(path) as source:
            image = cv.cvtColor(np.asarray(source.convert("RGB")), cv.COLOR_RGB2BGR)
    return image


FLIPS = {"identity": None, "horizontal": 1, "vertical": 0, "rotate180": -1}


def orient(im, transform):
    code = FLIPS[transform]
    return im if code is None else cv.flip(im, code)


def mask(panel):
    """Blank peripheral lettering and saturated ink, including scale bars."""
    im = panel.image
    gray = cv.cvtColor(im, cv.COLOR_BGR2GRAY)
    ink = (
        cv.inRange(im, (218, 218, 218), (255, 255, 255))
        if panel.fluorescence
        else cv.inRange(gray, 0, 25) | cv.inRange(gray, 249, 255)
    )
    # Colored arrows and arrowheads are usually saturated yellow/cyan.
    for low, high in [((0, 210, 210), (45, 255, 255)), ((210, 210, 0), (255, 255, 45))]:
        ink |= cv.inRange(im, low, high)
    valid = cv.bitwise_not(cv.dilate(ink, np.ones((9, 9), np.uint8)))
    valid[:4] = valid[-4:] = 0
    valid[:, :4] = valid[:, -4:] = 0
    return valid


def plane(panel, channel):
    if channel == "Y":
        return cv.cvtColor(panel.image, cv.COLOR_BGR2GRAY)
    return cv.extractChannel(panel.image, "BGR".index(channel))


def highpass(im):
    f = im.astype("f")
    return f - cv.GaussianBlur(f, (0, 0), 2.5)


def zncc(x, y, m):
    if cv.countNonZero(m) < 400:
        return -1.0
    (mx,), (sx,) = cv.meanStdDev(x, mask=m)
    (my,), (sy,) = cv.meanStdDev(y, mask=m)
    if min(sx[0], sy[0]) < 2:
        return -1.0
    return float(
        (cv.mean(cv.multiply(x, y), mask=m)[0] - mx[0] * my[0]) / (sx[0] * sy[0])
    )


def shared(a, b, dx, dy):
    ax, ay = max(0, -dx), max(0, -dy)
    bx, by = ax + dx, ay + dy
    w = min(a.shape[1] - ax, b.shape[1] - bx)
    h = min(a.shape[0] - ay, b.shape[0] - by)
    return (ax, ay, bx, by, w, h)


def verify(a, b, ma, mb, dx, dy, control=None):
    ax, ay, bx, by, w, h = shared(a, b, dx, dy)
    fraction = w * h / min(a.size, b.size)
    if min(w, h) < 36 or fraction < 0.10:
        return
    l = np.s_[ay : ay + h, ax : ax + w]
    r = np.s_[by : by + h, bx : bx + w]
    x, y = a[l], b[r]
    m = ma[l] & mb[r]
    if cv.countNonZero(m) < 0.45 * m.size:
        return
    corr = zncc(x, y, m)
    if corr < 0.86:
        return
    # Reject matches carried by a bar, isolated label or one small detail.
    texture = cv.inRange(cv.absdiff(x, 0), 3, 150) & m
    if (cv.resize(texture, (4, 4), interpolation=cv.INTER_AREA) > 19).sum() < 8:
        return
    nulls = []
    for axis in (0, 1):
        for d in (-11, 11):
            nulls.append(zncc(x, np.roll(y, d, axis), m & np.roll(mb[r], d, axis)))
    # An unrelated panel when available; otherwise spatially permute tiles.
    if control is not None:
        other = cv.resize(control, (w, h), interpolation=cv.INTER_LINEAR)
    else:
        other = np.roll(y, (h // 2, w // 2), (0, 1))
    local = zncc(x, other, m)
    if corr - max(*nulls, local) < 0.45:
        return
    return {
        "zncc": corr,
        "shift_null": max(nulls),
        "local_null": local,
        "overlap": [ax, ay, bx, by, w, h],
        "fraction": fraction,
        "valid": cv.countNonZero(m),
    }


# Linear correlation of locally standardized, band-pass images. Padding keeps
# opposing edges separate. A common sampling pitch preserves translations.
N = 64


def spectrum(raw, valid, step, transform, size=N):
    h, w = raw.shape
    h, w = h // step, w // step
    raw = orient(raw, transform)[: h * step, : w * step]
    v = orient(valid, transform)[: h * step, : w * step]
    f = cv.resize(raw, (w, h), interpolation=cv.INTER_AREA).astype("f")
    x = f - cv.GaussianBlur(f, (5, 5), 1.05)
    rms = cv.sqrt(cv.blur(x * x, (7, 7)) + 1)
    z = np.zeros((size, size), "f")
    z[:h, :w] = np.clip(x / rms, -2.5, 2.5) * (
        cv.resize(v, (w, h), interpolation=cv.INTER_AREA) > 115
    )
    return cv.dft(z)


@lru_cache(4096)
def weights(ah, aw, bh, bw, size=N):
    d = np.arange(-size // 2, size // 2, dtype="f")
    d = np.roll(d, size // 2)

    def length(a, b):
        return np.maximum(0, np.minimum(a, b - d) + np.minimum(0, d))

    area = np.outer(length(ah, bh), length(aw, bw))
    return np.where(
        area >= 0.075 * min(ah * aw, bh * bw), 1 / np.sqrt(np.maximum(area, 1)), 0
    ).astype("f")


def refine(a, b, dx, dy, step):
    ax, ay, bx, by, w, h = shared(a, b, dx, dy)
    gap = step + 2
    if min(w, h) < max(36 - step, 2 * gap + 10):
        return
    patch = a[ay + gap : ay + h - gap, ax + gap : ax + w - gap]
    roi = b[by : by + h, bx : bx + w]
    _, score, _, (u, v) = cv.minMaxLoc(
        cv.matchTemplate(roi, patch, cv.TM_CCOEFF_NORMED)
    )
    if score > 0.55:
        return dx + u - gap, dy + v - gap


def grid_related(a, b):
    if a.condition and b.condition:
        return a.condition == b.condition
    if a.figure != b.figure:
        return False
    x, y, w, h = a.box
    X, Y, W, H = b.box
    return abs(x - X) < 0.25 * min(w, W) or abs(y - Y) < 0.25 * min(h, H)


def compare(panels, stats=None, *, indices=None):
    """Yield raw pixel matches, including ambiguous same-axis grids.

    Supply Panel.condition when known. Use distinct_conditions for reporting
    only labelled comparisons. indices restricts pairs but retains the paper
    as a source of unrelated control panels.
    """
    if stats is None:
        stats = {}
    stats.update(tested=0, cross_figure=0, grid_suppressed=0, size_excluded=0)

    @lru_cache(384)
    def valid(i):
        return mask(panels[i])

    @lru_cache(640)
    def raw(i, c):
        return plane(panels[i], c)

    @lru_cache(256)
    def hp(i, c, t):
        return orient(highpass(raw(i, c)), t)

    @lru_cache(3000)
    def fft(i, c, s, t, size):
        return spectrum(raw(i, c), valid(i), s, t, size)

    try:
        for i, j in combinations(range(len(panels)) if indices is None else indices, 2):
            a, b = panels[i], panels[j]
            ha, wa = a.image.shape[:2]
            hb, wb = b.image.shape[:2]
            # A 36 px strip is only three samples at pitch 12. Use a finer
            # grid where a 10% edge is large enough for native verification.
            size = 128 if min(max(ha, wa), max(hb, wb)) >= 360 else N
            step = (max(ha, wa, hb, wb) + size // 2 - 1) // (size // 2)
            if min(ha, wa, hb, wb) < step * 3:
                stats["size_excluded"] += 1
                continue
            weight = weights(ha // step, wa // step, hb // step, wb // step, size)
            both = a.fluorescence and b.fluorescence
            aligned = both and grid_related(a, b)
            single_merge = both and (len(a.channels) == 1) != (len(b.channels) == 1)
            if aligned and single_merge:
                stats["grid_suppressed"] += 1
                continue
            stats["tested"] += 1
            stats["cross_figure"] += int(a.figure != b.figure)
            channels = [("Y", "Y")]
            channels.extend(
                (c, d) for c, d in product(a.channels, b.channels) if both or c == d
            )
            best = None
            for c, d in channels:
                fb = fft(j, d, step, "identity", size)
                for t in FLIPS:
                    fa = fft(i, c, step, t, size)
                    score = cv.idft(
                        cv.mulSpectrums(fb, fa, 0, conjB=True), flags=cv.DFT_SCALE
                    )
                    _, peak, _, (u, v) = cv.minMaxLoc(cv.multiply(score, weight))
                    if peak < 5.25:
                        continue
                    dx, dy = tuple(
                        (k if k < size // 2 else k - size) * step for k in (u, v)
                    )
                    x, y = hp(i, c, t), hp(j, d, "identity")
                    offset = refine(x, y, dx, dy, step)
                    if not offset:
                        continue
                    dx, dy = offset
                    k = next((k for k in range(len(panels)) if k != i and k != j), None)
                    control = hp(k, d, "identity") if k is not None else None
                    result = verify(
                        x, y, orient(valid(i), t), valid(j), dx, dy, control
                    )
                    if not result:
                        continue
                    if result["fraction"] > 0.4 and not both:
                        continue
                    if both and a.condition and a.condition == b.condition and c == d:
                        continue
                    if best is None or result["zncc"] > best["zncc"]:
                        best = dict(
                            first=i,
                            second=j,
                            channels=c + d,
                            transform=t,
                            offset=[dx, dy],
                            figure_delta=[
                                dx + b.box[0] - a.box[0],
                                dy + b.box[1] - a.box[1],
                            ]
                            if t == "identity"
                            else None,
                            **result,
                        )
            # Disjoint contours can have intersecting bounding boxes.
            # Identical source coordinates are a crop artifact, not reuse.
            if best and not (a.figure == b.figure and best["figure_delta"] == [0, 0]):
                yield best
    finally:
        for cache in (valid, raw, hp, fft):
            cache.cache_clear()


def distinct_conditions(panels, stats=None):
    """Require independently assigned condition or stain labels before flagging.

    The caller supplies labels from the figure or caption. Unknown labels
    stay in the raw triage stream, never in the reporting stream.
    """
    for hit in compare(panels, stats):
        a, b = (panels[hit[key]] for key in ("first", "second"))
        if a.condition and b.condition and a.condition != b.condition:
            yield hit
