"""Deterministic image-level cases, including acquisition geometry and labels."""

from pathlib import Path

import cv2 as cv
import numpy as np
import pytest

from tools.scanners import border_overlap_single_channel_fluorescence_scanner as scan


def nuclei(seed, n=256):
    rng = np.random.default_rng(seed)
    z = np.zeros((n, n), np.uint8)
    for x, y in rng.integers(0, n, (n * n // 86, 2)):
        cv.ellipse(
            z,
            (int(x), int(y)),
            (int(rng.integers(2, 6)), 3),
            int(rng.integers(180)),
            0,
            360,
            int(rng.integers(55, 225)),
            -1,
        )
    return cv.GaussianBlur(z, (5, 5), 0.9)


def merge(*ids):
    return cv.merge([nuclei(i) if i else np.zeros((256, 256), np.uint8) for i in ids])


def histology(im):
    return cv.merge([218 - im // 2, 206 - im // 2, 226 - im // 3])


def pair(a, b, **kw):
    gutter = np.full((a.shape[0], 12, 3), 255, np.uint8)
    return scan.segment(np.hstack((a, gutter, b)), **kw)


@pytest.mark.parametrize(
    "dx,dy,t",
    [
        (216, 0, "identity"),
        (0, 216, "identity"),
        (144, 140, "identity"),
        (208, 0, "rotate180"),
        (0, 200, "horizontal"),
        (192, 16, "vertical"),
        (200, 0, "horizontal"),
        (160, 96, "rotate180"),
    ],
)
def test_borders(dx, dy, t):
    field = nuclei(304, 512)
    a = histology(field[:256, :256])
    b = histology(field[dy : dy + 256, dx : dx + 256])
    panels = pair(scan.orient(a, t), b)
    hits = list(scan.compare(panels))
    assert len(hits) == 1
    assert hits[0]["transform"] == t and hits[0]["offset"] == [-dx, -dy]


@pytest.mark.parametrize(
    "ids,channel",
    [((1, 5, 6), "BB"), ((7, 3, 6), "GG"), ((8, 9, 4), "RR"), ((8, 4, 6), "RG")],
)
def test_independent_channel(ids, channel):
    a = merge(1, 3, 4)
    b = merge(*ids)
    if channel == "BB":
        b[:, :, 0] = np.roll(b[:, :, 0], (17, 6), (0, 1))
    panels = scan.segment(a, "figure A") + scan.segment(b, "figure B")
    hits = list(scan.compare(panels))
    assert len(hits) == 1 and hits[0]["channels"] == channel
    assert hits[0]["offset"] == ([6, 17] if channel == "BB" else [0, 0])


def test_ihc_shifted_blue():
    a, b = histology(nuclei(46)), histology(nuclei(48))
    b[:, :64, 0] = a[:, -64:, 0]
    hits = list(scan.compare(pair(a, b)))
    assert hits and hits[0]["channels"] == "BB" and hits[0]["offset"] == [-192, 0]


@pytest.mark.parametrize("k", range(18))
def test_negatives(k):
    a, b = merge(1, 2, 3), merge(5 + k, 25 + k, 45 + k)
    caption = ""
    if k in (0, 1, 2):
        a, b = merge(1, 0, 0), merge(1, 2, 0)
        if k == 2:
            a = merge(0, 2, 0)
    elif k == 3:
        b = a.copy()
        caption = "Inset shows a higher magnification of the boxed region."
    elif k == 4:
        a, b = histology(nuclei(1)), histology(nuclei(2))
        for z in [a, b]:
            z[:, 96:148] = 200
            z[220:225, 145:240] = 0
    elif k in (5, 6, 7):
        a[:] = b[:] = [0, 12, 254][k - 5]
    elif k == 8:
        a[:] = b[:] = np.arange(256, dtype=np.uint8)[None, :, None]
    elif k == 9:
        a[:] = b[:] = 255
        for z in [a, b]:
            for i in range(6):
                cv.rectangle(
                    z, (36 * i, 60 + i * 5), (36 * i + 20, 235), (0, 0, 200), -1
                )
    elif k == 10:
        b = a.copy()
        caption = "Time-lapse imaging of live cells"
    elif k == 11:
        for z in [a, b]:
            cv.arrowedLine(z, (0, 0), (100, 90), (0, 255, 255), 6)
            cv.putText(z, "B", (10, 45), 0, 1, (255, 255, 255), 3)
            cv.rectangle(z, (158, 235), (246, 241), (255, 255, 255), -1)
    panels = pair(a, b, caption=caption)
    if k == 1:
        panels = scan.segment(np.vstack([a, np.full((12, 256, 3), 255, np.uint8), b]))
    if k < 3:
        assert len(panels) == 2
    assert not list(scan.compare(panels))


def test_cached_control_rad():
    path = next(
        Path("data/sweeps/contagion_portfolio_v6_w29/papers").glob(
            "*/PMC6873609/*g0005.jpg"
        ),
        None,
    )
    if not path:
        pytest.skip("PMC6873609 not cached")
    panels = scan.segment(scan.decode(str(path)))
    hits = list(scan.compare(panels))
    assert len(panels) == 3 and hits == list(scan.compare(panels))
    assert any(
        h["figure_delta"] == [228, 98] and h["channels"] == "BB" and h["zncc"] >= 0.86
        for h in hits
    )


def test_three_stain_grid():
    gutter = np.full((256, 8, 3), 255, np.uint8)
    grid = np.hstack((merge(1, 0, 0), gutter, merge(0, 2, 0), gutter, merge(1, 2, 0)))
    panels = scan.segment(grid)
    assert len(panels) == 3
    stats = {}
    assert not list(scan.compare(panels, stats))
    assert stats["grid_suppressed"] == 2


def test_ten_percent():
    field = nuclei(201, 760)
    a = histology(field[:400, :400])
    b = histology(field[:400, 360:])
    hits = list(scan.compare(pair(a, b)))
    assert hits and hits[0]["offset"] == [-360, 0]


def test_reporting_requires_different_labels():
    panels = pair(merge(4, 5, 6), merge(4, 7, 8))
    assert not list(scan.distinct_conditions(panels))
    panels[0].condition = panels[1].condition = "control"
    assert not list(scan.distinct_conditions(panels))
    panels[1].condition = "treated"
    assert next(scan.distinct_conditions(panels))["channels"] == "BB"


def test_same_pixels_in_nested_boxes():
    image = merge(7, 8, 9)
    panels = [
        scan.Panel("fig", (x, 0, 192, 256), image[:, x : x + 192], "BGR", True)
        for x in [0, 64]
    ]
    assert not list(scan.compare(panels))
