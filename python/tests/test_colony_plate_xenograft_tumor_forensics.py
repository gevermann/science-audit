"""End-to-end synthetic controls plus on-disk historical regression."""

from pathlib import Path

import cv2 as cv
import numpy as np
import pytest

from tools.scanners import colony_plate_xenograft_tumor_forensics_scanner as scanner

scanner.setup()


def well(seed, kind="well"):
    im = np.full((180, 180, 3), 255, "B")
    cv.circle(im, (90, 90), 77, (180, 165, 165), 3)
    cv.circle(im, (90, 90), 74, (222, 195, 211), -1)
    rng = np.random.default_rng(seed)
    if kind == "pie":
        for i in range(6):
            cv.ellipse(
                im,
                (90, 90),
                (75, 75),
                0,
                i * 60,
                (i + 1) * 60,
                tuple(map(int, rng.integers(20, 230, 3))),
                -1,
            )
            cv.putText(
                im,
                "16%",
                (int(74 + 43 * np.cos(i + 0.5)), int(90 + 43 * np.sin(i + 0.5))),
                0,
                0.35,
                (0, 0, 0),
                1,
            )
    elif kind == "venn":
        cv.circle(im, (62, 90), 47, (100, 140, 220), -1)
        cv.circle(im, (118, 90), 47, (20, 90, 120), 2)
    elif kind == "well":
        for _ in range(140):
            t = rng.uniform(0, 6.283)
            r = 65 * np.sqrt(rng.random())
            cv.circle(
                im,
                (round(90 + r * np.cos(t)), round(90 + r * np.sin(t))),
                int(rng.integers(1, 4)),
                (125, 45, 98),
                -1,
                cv.LINE_AA,
            )
    return im


def rotate(im, angle, flip, scale=1, background=255):
    if flip:
        im = cv.flip(im, 1)
    return cv.warpAffine(
        im,
        cv.getRotationMatrix2D((89.5, 89.5), angle, scale),
        (180, 180),
        borderValue=(background,) * 3,
    )


def organ(seed, smooth=False):
    rng = np.random.default_rng(seed)
    m = np.zeros((180, 180), "B")
    cv.ellipse(m, (90, 90), (47, 37), 20, 0, 360, 255, -1)
    cv.circle(m, (67, 68), 24, 255, -1)
    t = cv.resize(rng.normal(size=(29, 29)), (180, 180), interpolation=cv.INTER_CUBIC)
    return np.where(
        m[:, :, None] > 0,
        np.clip(
            np.array([63, 75, 155]) + (0 if smooth else 21 * t[:, :, None]), 20, 235
        ),
        0,
    ).astype("B")


def panel(specimen, seed):
    im = np.full((210, 720, 3), (215, 174, 118) if seed % 2 else (229, 233, 237), "B")
    for x in range(seed % 8, 720, 14):
        cv.line(im, (x, 0), (x, 209), (150, 150, 150), 1)
    for y in range(0, 210, 14):
        cv.line(im, (0, y), (719, y), (155, 155, 155), 1)
    for x in range(0, 720, 7):
        cv.line(im, (x, 209), (x, 195 if x % 35 else 185), (10, 10, 10), 1)
    for i, obj in enumerate([organ(seed), specimen, organ(seed + 1), organ(seed + 2)]):
        roi = im[:180, 180 * i : 180 * (i + 1)]
        m = obj[:, :, 2] > 40
        roi[m] = obj[m]
    return im


def compare(a, b, scope):
    if scope == "within":
        regions = scanner.locate(np.vstack([a, b]), "p", "fig")
    else:
        regions = scanner.locate(a, "p", "a") + scanner.locate(
            b, "q" if scope == "cross" else "p", "b"
        )
    return scanner.scan(regions)["hits"]


@pytest.mark.parametrize(
    "angle,flip,light,scope",
    [
        (37, False, 0, "within"),
        (128, False, 0, "within"),
        (243, False, 0, "paper"),
        (65, True, 0, "within"),
        (19, False, 18, "paper"),
        (211, False, 0, "cross"),
    ],
)
def test_plate(angle, flip, light, scope):
    a = well(angle)
    b = cv.add(rotate(a, angle, flip), (light,) * 3)
    (hit,) = compare(a, b, scope)
    assert hit["kind"] == "C1" and hit["flip"] == flip and hit["zncc"] >= 0.85
    assert (
        abs(
            (hit["angle"] - (angle if flip or scope == "within" else -angle) + 180)
            % 360
            - 180
        )
        < 2
    )


@pytest.mark.parametrize(
    "angle,flip,scale,scope",
    [
        (52, False, 1, "within"),
        (0, True, 1.1, "paper"),
        (115, False, 1, "paper"),
        (203, True, 0.95, "cross"),
        (307, False, 1, "cross"),
        (91, True, 1, "within"),
    ],
)
def test_tumor(angle, flip, scale, scope):
    obj = organ(500 + angle)
    (hit,) = compare(
        panel(obj, 10), panel(rotate(obj, angle, flip, scale, 0), 21), scope
    )
    assert (
        hit["kind"] == "C2"
        and hit["flip"] == flip
        and hit["iou"] >= 0.85
        and hit["zncc"] >= 0.85
    )
    assert (
        abs(
            (hit["angle"] - (angle if flip or scope == "within" else -angle) + 180)
            % 360
            - 180
        )
        < 2
    )


@pytest.mark.parametrize("seed", range(5))
def test_distinct_wells(seed):
    assert not compare(well(seed), well(seed + 400), "within")


@pytest.mark.parametrize("seed", range(5))
def test_distinct_tumors(seed):
    assert not compare(panel(organ(seed), 90), panel(organ(seed + 42), 80), "within")


@pytest.mark.parametrize(
    "kind", ["pie", "venn", "empty", "smooth", "microscopy", "blot", "facs", "bar"]
)
def test_non_targets(kind):
    a = well(2, kind)
    rng = np.random.default_rng(3)
    if kind == "smooth":
        a = np.hstack([organ(1, True)] * 4)
    if kind == "microscopy":
        a = rng.integers(0, 215, size=a.shape, dtype="B")
    if kind in ("bar", "blot", "facs"):
        a[:] = 255
        for i in range(5):
            if kind == "bar":
                cv.rectangle(
                    a, (10 + i * 32, 160), (31 + i * 32, 15 + 16 * i), (70, 75, 155), -1
                )
            elif kind == "blot":
                cv.rectangle(a, (10 + i * 32, 62), (32 + i * 32, 79), (50, 50, 50), -1)
            else:
                for p in rng.normal(90, 19, (200, 2)).astype(int):
                    cv.circle(a, tuple(p), 1, (130, 30, 30), -1)
    assert not scanner.locate(a)


def test_historical():
    paths = [
        Path("data/papers/PMC5626923/figures/gr2.jpg"),
        Path("data/papers/PMC5361675/figures/aging-09-475-g002.jpg"),
    ]
    if not all(p.exists() for p in paths):
        pytest.skip("requires local PMC rasters")
    hits = compare(*(cv.imread(str(p)) for p in paths), "cross")
    assert len(hits) == 8
    assert all(
        h["kind"] == "C1" and 300 < h["angle"] < 312 and not h["flip"] for h in hits
    )
    assert len({(h["b"]["x"], h["b"]["y"]) for h in hits}) == 8

    # In row-major order, the two cell-line grids have different label order.
    def label(side, centers, split_y):
        return int(np.argmin(np.abs(np.asarray(centers) - side["x"]))) + 4 * int(
            side["y"] > split_y
        )

    assert {
        label(h["a"], [464, 538, 616, 688], 627): label(
            h["b"], [274, 369, 465, 563], 713
        )
        for h in hits
    } == {0: 2, 1: 5, 2: 0, 3: 7, 4: 4, 5: 1, 6: 6, 7: 3}
