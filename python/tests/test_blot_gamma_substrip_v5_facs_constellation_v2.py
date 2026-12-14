"""Deterministic retrieval controls. Real regressions run against local PMC sources."""

from pathlib import Path

import cv2 as cv
import numpy as np
import pytest

from tools.scanners import blot_gamma_substrip_v5_facs_constellation_v2_scanner as s


def gel(seed=1):
    y, x = np.indices((40, 240))
    a = np.full_like(x, 192.0, dtype=float)
    for i, k in enumerate([30, 90, 150, 210]):
        a -= (98 + 15 * i) * np.exp(-(((x - k) / 19) ** 4 + ((y - 18 - i) / 5) ** 2))
    return (
        (a + np.random.default_rng(seed).normal(0, 9, x.shape))
        .clip(0, 255)
        .astype("uint8")
    )


def rows(a, b):
    return [
        {
            "path": str(i),
            "box": [0, 0, img.shape[1], img.shape[0]],
            "peaks": list(np.arange(img.shape[1] // 60) * 60 + 30),
        }
        for i, img in enumerate([a, b])
    ]


@pytest.mark.parametrize("gamma", [0.55, 1.8])
@pytest.mark.parametrize("mode", [0, 1, 2, 3])
def test_gamma(gamma, mode):
    a = gel()
    b = s.blot.film.orient((12 + 222 * (a / 255) ** gamma).astype("uint8"), mode)
    h, _ = s.scan_bands(rows(a, b), [a, b])
    assert h and h[0]["mode"] == mode and h[0]["flank_hp"] > 0.72
    assert h[0]["gamma"] == pytest.approx(gamma, abs=0.06)


@pytest.mark.parametrize("factor", [0.8, 1.25])
def test_stretch(factor):
    a = gel()
    b = cv.resize(a, None, fx=factor, fy=1, interpolation=cv.INTER_CUBIC)
    assert s.scan_bands(rows(a, b), [a, b])[0]


@pytest.mark.parametrize("mode", [0, 1, 3])
def test_three_lane(mode):
    a = gel()
    b = s.blot.film.orient(a[:, 60:], mode)
    h, _ = s.scan_bands(rows(a, b), [a, b])
    assert h and h[0]["triples"][0] == 2


@pytest.mark.parametrize("seed", range(2, 10))
def test_unrelated_membrane(seed):
    a, b = gel(), gel(seed)
    assert not s.scan_bands(rows(a, b), [a, b])[0]


def plot(seed, gate=64, color=(170, 15, 15), copy=None, shift=0):
    a = np.full((128, 128, 3), 255, np.uint8)
    for k, (x, y, w, h) in enumerate(s.REGIONS[1:5], 1):
        rng = np.random.default_rng((8 if copy in [k, 0] else seed) * 9 + k)
        for u, v in rng.integers([9, 12], [53, 51], (58, 2)):
            a[y + v, x + u + shift] = color
    cv.rectangle(a, (1, 1), (126, 126), (0, 0, 0))
    for t in range(10, 120, 8):
        cv.line(a, (1, t), (5, t), (0, 0, 0))
    cv.line(a, (gate, 0), (gate, 127), (0, 0, 0))
    cv.line(a, (0, gate), (127, gate), (0, 0, 0))
    cv.putText(a, "25.2%", (5, 15), 0, 0.3, (0, 0, 0))
    return a


@pytest.mark.parametrize("q,shift", [(0, 0), (2, 0), (4, 0), (0, 4), (2, 4), (4, 4)])
def test_cloud(q, shift):
    a, b = plot(8), plot(2, 59, (15, 130, 15), q, shift)
    h, _ = s.scan_panels([{}, {}], [a, b])
    assert h and h[0]["region"] == q and h[0]["inliers"] >= 12


@pytest.mark.parametrize("seed", range(8))
def test_frames(seed):
    assert not s.scan_panels([{}, {}], [plot(seed), plot(8)])[0]


@pytest.mark.parametrize(
    "text",
    [
        "Membranes stripped and re-probed with GAPDH",
        "Same samples and loading controls",
        "Same lanes were used",
        "Blots were stripped, then probed again",
    ],
)
def test_shared(text):
    assert s.shared(text)


@pytest.mark.parametrize(
    "pid,pattern,target",
    [
        ("PMC5334619", "*g002.jpg", [(218, 861, 626, 862)]),
        ("PMC7469810", "*g004.jpg", [(399, 279, 399, 417), (563, 418, 565, 280)]),
        ("PMC13187239", "*Fig4_HTML.jpg", [(316, 52, 571, 52)]),
    ],
)
def test_real(pid, pattern, target):
    files = list((Path("data/papers") / pid / "figures").glob(pattern))
    if not files:
        pytest.skip("local source unavailable")
    path = files[0]
    im = s.flow.load(path)
    if pid == "PMC13187239":
        r = {"path": str(path), "paper": pid, "sha": s.flow.sha(path.read_bytes())}
        items = [dict(r, **m) for m, _ in s.blot.segment(r)]
        hits, _ = s.scan_bands(items, s.load_regions(items, "strips"))
    else:
        items = s.flow.segment(im)
        hits, _ = s.scan_panels(items, [s.flow.crop(im, i["box"]) for i in items])
    locs = {frozenset(tuple(items[h[k]]["box"][:2]) for k in ["i", "j"]) for h in hits}
    for a, b, c, d in target:
        assert frozenset([(a, b), (c, d)]) in locs


def test_independent_real_gapdh_rows():
    # Four-lane T98G and U251 references from different treatment rows in Fig 8D.
    path = Path(
        "data/sweeps/contagion_portfolio_v5_w28/papers/PMC4826243/PMC4990999/kaup-12-07-1178446-g008.jpg"
    )
    if not path.exists():
        pytest.skip("local source unavailable")
    img = cv.imread(str(path), cv.IMREAD_GRAYSCALE)
    a, b = [img[461:481, x : x + 131] for x in (50, 187)]
    assert s.band_score(a, b) is None
    assert s.band_score(a, b, 1) is None
