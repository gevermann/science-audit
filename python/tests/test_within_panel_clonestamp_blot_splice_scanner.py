import cv2 as cv
import numpy as np
import pytest

from tools.scanners import within_panel_clonestamp_blot_splice_scanner as s


def photo(kind, mode):
    rng = np.random.default_rng(161)
    base = 145 + rng.normal(0, 7, (152, 292))
    if kind == "cell":
        for x, y in rng.integers([0, 0], [292, 152], size=(500, 2)):
            cv.circle(
                base, (x, y), int(rng.integers(2, 7)), int(rng.integers(45, 200)), -1
            )
        base = cv.GaussianBlur(base, (3, 3), 0.7)
    elif kind == "colony":
        for x, y in [(65, 65), (146, 82), (223, 81)]:
            cv.circle(base, (x, y), 33, 190, -1)
            cv.circle(base, (x, y), 32, 76, 2)
            for dx, dy in rng.integers(-20, 21, (110, 2)):
                cv.circle(
                    base,
                    (x + dx, y + dy),
                    int(rng.integers(1, 4)),
                    int(rng.integers(50, 180)),
                    -1,
                )
        # Sensor grain across both the agar and colony interiors.
        base += rng.normal(0, 5, base.shape)
    else:
        base[:] = 223 + rng.normal(0, 2, base.shape)
        for x in (65, 145):
            mask = np.zeros_like(base, dtype=np.uint8)
            cv.ellipse(mask, (x, 65), (29, 24), 20, 0, 360, 1, -1)
            base[mask > 0] = cv.GaussianBlur(
                rng.normal(95, 38, base.shape), (3, 3), 0.6
            )[mask > 0]
    base[45:117, 187:259] = s.orient(base[29:101, 29:101], mode)
    return base.astype("uint8")


@pytest.mark.parametrize(
    "kind,mode",
    [
        ("cell", "same"),
        ("cell", "horizontal"),
        ("cell", "vertical"),
        ("colony", "180"),
        ("tumor", "same"),
    ],
)
def test_photo(kind, mode):
    a = photo(kind, mode)
    hits = s.scan(a)["hits"]
    assert any(
        r["mode"] == mode
        and r["hp"] >= 0.88
        and r["margin"] >= 0.35
        and abs(abs(r["src"][0] - r["dst"][0]) - 158) < 60
        for r in hits
    )
    assert hits == s.scan(a)["hits"]
    if kind in ("tumor", "colony"):
        assert any(r.get("whole_object") for r in hits)


def strip():
    rng = np.random.default_rng(48)
    y, x = np.mgrid[:44, :240]
    a = 192 + rng.normal(0, 4, x.shape)
    for i in range(20, 240, 40):
        a -= rng.integers(80, 140) * np.exp(
            -(((x - i) / 10) ** 4) - ((y - 21) / 4) ** 2
        )
    return a.astype("uint8")


@pytest.mark.parametrize("mode", ["same", "horizontal", "180"])
def test_lane(mode):
    a = strip()
    a[:, 120:160] = s.orient(a[:, :40], mode)
    hits = s.scan(a)["hits"]
    assert any(
        r["kind"] == "W2a"
        and r["mode"] == mode
        and r["noise"] >= 0.90
        and r["margin"] >= 0.35
        for r in hits
    )


def test_stamp():
    a = strip()
    a[:16, 145:161] = a[:16, 2:18]
    assert any(
        r["kind"] == "W2b"
        and r["src"] == [2, 0, 16, 16]
        and r["dst"] == [145, 0, 16, 16]
        for r in s.scan(a)["hits"]
    )


def test_seam():
    a = strip()
    a[:, 119:] += 27
    assert any(r["kind"] == "W3" and r["x"] == 119 for r in s.scan(a)["hits"])


@pytest.mark.parametrize(
    "case",
    ["black", "white", "clipped", "blocks", "aligned", "plain", "gradient", "flat"],
)
def test_blot_controls(case):
    a = strip()
    if case in ["white", "black"]:
        a[:, 119:] += 25
        a[:, 118:120] = 255 if case == "white" else 0
    if case == "clipped":
        a[a < 155] = 0
        a[:, 120:160] = a[:, :40]
    if case == "blocks":
        a = cv.imdecode(cv.imencode(".jpg", a, [cv.IMWRITE_JPEG_QUALITY, 26])[1], 0)
    if case == "aligned":
        a[:, 120:] += 29
    if case == "gradient":
        a[:, 115:] += np.minimum(30, np.arange(125) * 4).astype("uint8")
    if case == "flat":
        a[a > 160] = 191
    assert not s.scan(a)["hits"]


@pytest.mark.parametrize(
    "case", ["grid", "striated", "bars", "icons", "scale", "noise"]
)
def test_photo_controls(case):
    y, x = np.mgrid[:160, :320]
    a = np.full(x.shape, 248, np.uint8)
    if case == "grid":
        a = ((x % 8 < 2) | (y % 8 < 2)).astype("uint8") * 175 + 40
    if case == "striated":
        a = (132 + 68 * np.sin(x * 0.54 + y * 0.22) + 12 * np.cos(y * 0.62)).astype(
            "uint8"
        )
    if case in ("scale", "noise"):
        a = np.random.default_rng(6).normal(150, 24, a.shape).astype("uint8")
    for i in range(10, 290, 40):
        if case == "bars":
            cv.rectangle(a, (i, 45), (i + 22, 133), 81, -1)
            cv.putText(a, "10", (i, 152), 0, 0.4, 0)
            cv.line(a, (0, 133), (300, 133), 0, 2)
        if case == "icons":
            cv.circle(a, (i, 50), 17, 95, -1)
            cv.arrowedLine(a, (i, 65), (i, 120), 25, 2)
        if case == "scale":
            cv.rectangle(a, (i, 124), (i + 31, 129), 255, -1)
    assert not s.scan(a)["hits"]


def test_disjoint_photos():
    a = np.random.default_rng(56).integers(20, 225, (100, 106), dtype="uint8")
    im = np.hstack([a, np.full((100, 8), 255, np.uint8), a])
    result = s.scan(im)
    assert len(result["panels"]) == 2
    assert not result["hits"]


@pytest.mark.parametrize("index", [36, 44])
def test_historical_registration(index):
    import json

    path = s.OUT / "photo-candidates.json"
    if not path.exists():
        pytest.skip("Requires frozen corpus")
    row = json.loads(path.read_text())[index]
    assert row["paper"] == {36: "PMC4742173", 44: "PMC5112592"}[index]
    findings = s.scan(s.read(row))["hits"]
    assert any(
        r["kind"] == "W1"
        and r["src"] == row["src"]
        and r["dst"] == row["dst"]
        and r["hp"] == row["hp"]
        for r in findings
    )
