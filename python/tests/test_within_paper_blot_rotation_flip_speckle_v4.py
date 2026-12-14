"""Wave 31. Exercise segmentation, retrieval and strict gates together."""

from pathlib import Path

import cv2 as cv
import numpy as np
import pytest

from tools.scanners import within_paper_blot_rotation_flip_speckle_v4_scanner as scan


def synthetic(seed, lanes=4, noise=8):
    rng = np.random.default_rng(seed)
    h, w = 30, 40 * lanes
    y, x = np.mgrid[:h, :w]
    a = 204 + rng.normal(0, noise, (h, w))
    for j in range(lanes):
        cx = 20 + 40 * j + rng.uniform(-2, 2)
        cy = 15 + rng.uniform(-2, 2)
        a -= rng.uniform(110, 167) * np.exp(
            -(((x - cx) / 12) ** 4) - ((y - cy) / 5) ** 2
        )
    return np.clip(a, 0, 255).astype(np.uint8)


def run(*figures):
    rows = []
    images = []
    for i, figure in enumerate(figures):
        for s in scan.film.extract(figure):
            x, y, w, h = s.box
            if w < 60:
                continue
            rows.append(
                {
                    "path": str(i),
                    "box": s.box,
                    "inverted": s.inverted,
                    "peaks": [c * h / 32 for _, _, c in s.peaks],
                }
            )
            a = figure[y : y + h, x : x + w]
            images.append(255 - a if s.inverted else a)
    if not images:
        return []
    return scan.matches(images, rows, scan.propose(images, rows))


@pytest.mark.parametrize("case", range(12))
def test_positive(case):
    a = synthetic(100 + case)
    mode = [3, 1, 2, 0, 0, 0, 1, 0, 0, 3, 1, 2][case]
    b = scan.film.orient(a, mode).copy()
    if case in (3, 4):
        b = cv.resize(b, (184 if case == 3 else 136, 30), interpolation=cv.INTER_CUBIC)
    if case == 5:
        b = (0.78 * b + 17).astype("uint8")
    if case in (6, 7):
        hits = run(np.hstack((a, b)))
    elif case == 8:
        hits = run(a, 255 - b[:, 20:-20])
    elif case == 9:
        hits = run(a, 255 - b)
    elif case == 10:
        hits = run(
            np.pad(
                np.vstack((a, np.full((12, 160), 255, "uint8"), b)),
                10,
                constant_values=255,
            )
        )
    else:
        hits = run(a, b)
    assert any(
        t["mode"] == scan.MODES[mode] and (case not in (6, 7) or t["i"] == t["j"])
        for t in hits
    )


@pytest.mark.parametrize("case", range(18))
def test_negative(case):
    if case < 6:
        a = synthetic(case)
        b = synthetic(case + 30)
    elif case < 9:
        a = synthetic(case, noise=0)
        b = a.copy()
    else:
        a = np.full((30, 160), 255, "uint8")
        if case in (10, 11):
            cv.ellipse(a, (80, 15), (25, 7), 0, 0, 360, 10, -1)
        elif case in (12, 13):
            a[4:27, ::4] = 0
        elif case in (14, 15):
            cv.putText(a, "ERK1  GAPDH", (4, 22), 0, 0.65, 0, 2)
        elif case == 16:
            for x in range(8, 155, 25):
                cv.rectangle(a, (x, 7), (x + 10, 28), 0, -1)
        elif case == 17:
            for x, y in np.random.default_rng(8).integers([0, 0], [160, 30], (100, 2)):
                cv.circle(a, (int(x), int(y)), 2, 0, -1)
        b = a.copy()
    assert not run(a, b)


@pytest.mark.parametrize(
    "pmc,mode,anchors",
    [
        ("PMC5938701", "180", [(568, 191), (451, 432)]),
        ("PMC6688135", "identity", [(89, 744), (505, 603)]),
        ("PMC5386557", "identity", [(610, 188), (610, 528)]),
        ("PMC5325366", "horizontal", [(501, 271), (501, 271)]),
    ],
)
def test_historical(pmc, mode, anchors):
    root = Path("data/papers") / pmc / "figures"
    if not root.exists():
        pytest.skip("No cached historical figures")
    rows = []
    images = []
    for path in sorted(root.glob("*.jpg")):
        record = {
            "path": str(path),
            "sha": scan.hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for row, data in scan.segment(record):
            rows.append(dict(row, path=str(path)))
            images.append(np.frombuffer(data, "uint8").reshape(row["box"][3], -1))
    hits = scan.matches(images, rows, scan.propose(images, rows))
    assert any(
        hit["mode"] == mode
        and sorted(rows[hit[k]]["box"][:2] for k in ("i", "j")) == sorted(anchors)
        for hit in hits
    )


def test_shared_control():
    assert (
        scan.disposition(
            "The same membrane was reprobed.", ["GAPDH", "GAPDH"], False, "identity"
        )
        == "shared reference"
    )
    assert (
        scan.disposition(
            "GAPDH was used as a loading control.",
            ["GAPDH", "GAPDH"],
            False,
            "identity",
        )
        == "incompatible labels unestablished"
    )
    assert (
        scan.disposition(
            "GAPDH was used as a loading control.",
            ["GAPDH", "GAPDH"],
            False,
            "identity",
            incompatible=True,
        )
        == "requires visual review"
    )


def test_unrelated_real_strips():
    # The two cell models in Fig 7 have other independent, three-lane rows.
    p = Path("data/papers/PMC5938701/figures/41419_2018_564_Fig7_HTML.jpg")
    if not p.exists():
        pytest.skip("No cached historical figures")
    a = cv.imread(str(p), 0)
    strips = [a[164:184, 568:672], a[219:239, 451:550]]
    assert all(len(scan.film.band_peaks(s)) >= 2 for s in strips)
    assert not run(*strips)
