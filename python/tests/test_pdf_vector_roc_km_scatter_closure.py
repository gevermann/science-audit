"""End-to-end PDFs with measured, invariant-preserving controls."""

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pymupdf as fitz
import pytest

from tools.scanners import pdf_vector_roc_km_scatter_closure_scanner as s


def text(pg, x, y, value):
    pg.insert_text((x, y), value, fontsize=9)


def axes(doc, title, kind, percent=False, inverse=False, unit="months"):
    pg = doc.new_page(width=450, height=390)
    pg.draw_polyline([(95, 60), (95, 300), (335, 300)])
    text(pg, 105, 49, title)
    for i in range(5):
        f = i / 4
        x, y = 95 + 240 * f, 300 - 240 * f
        label = (
            f"{((1 - f if inverse else f) * (100 if percent else 1)):g}"
            if kind == "roc"
            else f"{f * 60:g}"
        )
        text(pg, x - fitz.get_text_length(label, fontsize=9) / 2, 313, label)
        text(pg, 70, y + 3, f"{f * (100 if percent else 1):g}")
        pg.draw_line((x, 300), (x, 303))
        pg.draw_line((92, y), (95, y))
    xlabel, ylabel = {
        "roc": ("Specificity" if inverse else "1 - Specificity", "Sensitivity"),
        "km": ("Time (" + unit + ")", "Survival probability"),
        "scatter": ("Component 1", "Component 2"),
    }[kind]
    pg.insert_text((50, 245), ylabel, fontsize=9, rotate=90)
    text(pg, 160, 330, xlabel)
    return pg


def plot(pg, points):
    pg.draw_polyline(
        [(95 + 240 * x, 300 - 240 * y) for x, y in points],
        color=(0.1, 0.2, 0.8),
        width=1.2,
    )


def roc(doc, claim, inverse=False, percent=False, shape="standard"):
    pg = axes(doc, "Marker alpha", "roc", percent, inverse)
    a = [(0, 0), (0, 0.5), (0.25, 0.5), (0.25, 0.9), (0.75, 0.9), (0.75, 1), (1, 1)]
    if shape == "reverse":
        a[3:4] = [(0.25, 0.9), (0.45, 0.9), (0.45, 0.65)]
    if shape == "low":
        a = [(0, 0), (0.5, 0), (0.5, 0.4), (1, 0.4), (1, 1)]
    plot(pg, a)
    pg.draw_line((95, 300), (335, 60), dashes="[3 4] 0")
    text(pg, 141, 265, claim)


def km(doc, claim="", label="Cohort alpha", percent=False, censor=False, shift=0):
    pg = axes(doc, label, "km", percent)
    steps = [(0, 1)]
    for x, y in [(6, 0.9), (12, 0.7), (24 + shift, 0.48), (36, 0.33), (48, 0.26)]:
        steps.extend([(x / 60, steps[-1][1]), (x / 60, y)])
    plot(pg, steps + [(1, 0.26)])
    if censor:
        for i in range(5):
            pg.draw_line((297 + i * 6, 234), (297 + i * 6, 241))
    if claim:
        text(pg, 106, 285, claim)


def scatter(doc, transform, style, second="Platform beta", seed=19):
    rng = np.random.default_rng(19)
    pts = rng.uniform(0.08, 0.92, (32, 2))
    for i, label in enumerate(("Platform alpha", second)):
        pg = axes(doc, label, "scatter")
        a = (
            pts
            if not i
            else transform(np.random.default_rng(seed).uniform(0.08, 0.92, pts.shape))[
                ::-1
            ]
        )
        color = [(0.8, 0.1, 0.2), (0.1, 0.6, 0.2)][i]
        for x, y in a * 240:
            x += 95
            y += 60
            if style == "triangle":
                pg.draw_polyline(
                    [(x - 2, y + 2), (x + 2, y + 2), (x, y - 2)],
                    closePath=True,
                    fill=color,
                )
            elif style == "square":
                pg.draw_rect((x - 2, y - 2, x + 2, y + 2), fill=color)
            else:
                pg.draw_circle((x, y), 2, fill=color)


def make(tmp_path, draw):
    path = tmp_path / "paper.pdf"
    with fitz.open() as doc:
        draw(doc)
        doc.save(path)
    return s.scan(path)


POSITIVES = [
    ("roc_auc", lambda d: roc(d, "AUC = 0.94")),
    (
        "roc_point",
        lambda d: roc(d, "Sensitivity = 98% Specificity = 90%", percent=True),
    ),
    ("roc_reversal", lambda d: roc(d, "AUC = 0.80", shape="reverse")),
    ("roc_auc", lambda d: roc(d, "AUC = 0.83", shape="low", inverse=True)),
    ("km_median", lambda d: km(d, "Median survival = 16 months")),
    ("km_landmark", lambda d: km(d, "3-year survival = 55%", percent=True)),
    ("km_horizon", lambda d: km(d, "Maximum follow-up was 3 years")),
    ("km_duplicate", lambda d: (km(d), km(d, label="Cohort beta", percent=True))),
    ("cloud", lambda d: scatter(d, lambda a: a, "circle")),
    ("cloud", lambda d: scatter(d, lambda a: a * [1, -1] + [0, 1], "square")),
    ("cloud", lambda d: scatter(d, lambda a: 1 - a, "triangle")),
    (
        "cloud",
        lambda d: scatter(
            d, lambda a: a[:, ::-1] * [-0.8, 0.6] + [0.9, 0.15], "circle"
        ),
    ),
]
NEGATIVES = [
    ("roc", lambda d: roc(d, "AUC = 0.825", inverse=True)),
    ("roc", lambda d: roc(d, "AUC = 82.5%", percent=True)),
    ("roc", lambda d: roc(d, "AUC = 0.80", percent=True, inverse=True)),
    ("roc", lambda d: roc(d, "Sensitivity = 0.7 Specificity = 0.75")),
    ("roc", lambda d: roc(d, "Sensitivity = 90% Specificity = 50%")),
    ("roc", lambda d: roc(d, "AUC = 0.825 AUC = 0.65")),
    ("km", lambda d: km(d, "Median survival = 2 years", censor=True)),
    ("km", lambda d: km(d, "Maximum follow-up was 48 months")),
    ("km", lambda d: km(d, "Median survival = 23 months", percent=True)),
    ("km", lambda d: km(d, "1-year survival = 70%")),
    ("km", lambda d: km(d, "3-year survival = 33%", percent=True)),
    ("km", lambda d: (km(d), km(d, label="Cohort beta", shift=1))),
    ("km", lambda d: (km(d), km(d, label="Cohort alpha"))),
    ("scatter", lambda d: scatter(d, lambda a: a, "circle", second="Subgroup zoom")),
    ("scatter", lambda d: scatter(d, lambda a: a, "triangle", second="Platform alpha")),
    ("scatter", lambda d: scatter(d, lambda a: a, "circle", seed=71)),
    ("scatter", lambda d: scatter(d, lambda a: 1 - a, "square", seed=99)),
    (
        "scatter",
        lambda d: scatter(
            d,
            lambda a: a + np.random.default_rng(3).normal(0, 0.025, a.shape),
            "circle",
        ),
    ),
]


@pytest.mark.parametrize("expected,draw", POSITIVES)
def test_positive(tmp_path, expected, draw):
    result = make(tmp_path, draw)
    assert [h["type"] for h in result["hits"]] == [expected], result


@pytest.mark.parametrize("kind,draw", NEGATIVES)
def test_negative(tmp_path, kind, draw):
    result = make(tmp_path, draw)
    assert result["counts"].get(kind), result
    assert not result["hits"], result


def test_metric(tmp_path):
    def draw(doc):
        scatter(doc, lambda a: a, "circle", seed=63)
        text(doc[0], 120, 111, "R²Y = 0.625 Q²Y = 0.464")

    make(tmp_path, draw)
    xml = tmp_path / "test.xml"
    xml.write_text(
        "<table><tr><th>Label</th><th>R²Y</th><th>Q²Y</th></tr><tr><td>Platform alpha</td><td>0.436</td><td>0.284</td></tr></table>"
    )
    assert {h["key"] for h in s.scan(tmp_path / "paper.pdf", xml)["hits"]} == {
        "R2Y",
        "Q2Y",
    }


def cached(pmc):
    manifest = s.ROOT / "inventory.json"
    if not manifest.exists():
        pytest.skip("local corpus not installed")
    row = next(
        (r for r in s.inventory() if r["pmc"] == pmc and r["group"] == "cached"), None
    )
    if not row or not Path(row["path"]).exists():
        pytest.skip(pmc + " not cached")
    return fitz.open(row["path"]), ET.parse(s.find_xml(row))


def test_operating_point_raster():
    # Visually transcribed PDF Fig 3E bounds. Evaluate actual gold ink
    # (including stroke width) against independently read table cells.
    doc, xml = cached("PMC7343511")
    row = next(
        ["".join(c.itertext()) for c in tr]
        for tr in xml.iter("tr")
        if "260.35" in "".join(tr.itertext())
    )
    assert " ".join(row) in " ".join(doc[7].get_text().split())
    sensitivity, specificity, cutoff, auc = map(float, row[1:5])
    assert (cutoff, auc) == (260.35, 0.889)
    img = s.image(doc, doc[6].get_images()[-1][0]).astype(float)
    b, g, r = img[423:655, 497:730].transpose(2, 0, 1)
    y, x = np.where((r - b > 50) & (g - b > 30) & (r - g > 20))
    points = np.column_stack(((x + 497 - 501) / 226, (653 - y - 423) / 226))
    assert len(points) > 200
    assert np.linalg.norm(
        points - [1 - specificity, sensitivity], axis=1
    ).min() == pytest.approx(0.07824, abs=0.001)
    assert np.median(points[abs(points[:, 0] - 0.306) < 0.01, 1]) == pytest.approx(
        0.832, abs=0.01
    )


def test_horizon_raster():
    doc, xml = cached("PMC5549059")
    for text0 in [
        " ".join(doc[1].get_text().split()),
        " ".join("".join(xml.getroot().itertext()).split()),
    ]:
        assert "between January 2009 and February 2013" in text0
        assert re.search(r"updated on February 1, 2012.{1,55}from inclusion", text0)
    limit = 12 * (2012 - 2009) + 2 - 1
    # PDF 3C labels 0,20,...100. Blue step y517 -> 522 near x202,
    # verify the two horizontal plateaus on either side of the drop.
    b, g, r = s.image(doc, doc[5].get_images()[0][0]).astype(float).transpose(2, 0, 1)
    mask = (b - r > 28) & (b - g > 10)
    y, x = np.where(mask[510:530, 195:212])
    assert np.median(y[x < 6]) == 7 and np.median(y[x > 8]) == 12
    assert mask[517:523, 202].all()
    assert (202 - 79) * 100 / (321 - 79) > 50 > 1.25 * limit


def test_pls_raster():
    doc, xml = cached("PMC13649496")
    hits = s.analyze(s.extract(doc), doc)["hits"]
    pairs = [
        h
        for h in hits
        if h["type"] == "cloud" and (h["a"]["page"], h["b"]["page"]) == (5, 10)
    ]
    assert [h["matched"] for h in pairs] == [56, 47, 44]
    assert max(h["hausdorff"] for h in pairs) < 0.002
    assert all(h["fraction"] == 1 for h in pairs)
    rows = [["".join(c.itertext()) for c in tr] for tr in xml.iter("tr")]
    assert [v[1:3] for v in rows if v and v[0] == "NMR"] == [
        ["0.625", "0.464"],
        ["0.436", "0.284"],
    ]
    assert "NMR 0.436 0.284" in " ".join(doc[5].get_text().split())
    # Both visually inspected NMR insets print the first row's metrics.
    first, second = [s.image(doc, doc[i].get_images()[0][0]) for i in (4, 9)]
    a = first[1110:1185, 160:640, 0].astype(float)
    b = second[1107:1182, 160:640, 0].astype(float)
    assert a.std() > 30 and np.corrcoef(a.ravel(), b.ravel())[0, 1] > 0.85


def test_increasing_specificity_and_exact_area(tmp_path):
    def draw(doc):
        pg = axes(doc, "Analyte beta", "roc")
        # Replace the x-axis text by increasing specificity. FPR increases leftward.
        pg.add_redact_annot(fitz.Rect(150, 318, 310, 341))
        pg.apply_redactions()
        text(pg, 160, 330, "Specificity")
        plot(
            pg,
            [
                (1, 0),
                (1, 0.5),
                (0.75, 0.5),
                (0.75, 0.9),
                (0.25, 0.9),
                (0.25, 1),
                (0, 1),
            ],
        )
        text(pg, 141, 265, "AUC = 0.65")

    (hit,) = make(tmp_path, draw)["hits"]
    assert hit["type"] == "roc_auc"
    assert hit["area"] == pytest.approx(0.825, abs=0.003)


def test_table_median_unit_conversion(tmp_path):
    make(tmp_path, lambda d: km(d))
    xml = tmp_path / "table.xml"
    xml.write_text(
        "<table><tr><th>Group</th><th>Median survival (years)</th></tr><tr><td>Cohort alpha</td><td>1</td></tr></table>"
    )
    (hit,) = s.scan(tmp_path / "paper.pdf", xml)["hits"]
    assert hit["type"] == "km_median"
    assert hit["printed"] == 12
    assert hit["median"] == pytest.approx(24, abs=0.01)


def test_one_to_one_and_boundary():
    a = np.random.default_rng(6).uniform(0.05, 0.95, (20, 2))
    a[:2] = [[0, 0], [1, 1]]
    b = a.copy()
    b[-3:] = a[2]
    assert s.match_cloud(a, b)["matched"] == 17
    b[-4] = a[2]
    assert s.match_cloud(a, b) is None


def test_pdf_replay_on_verified_lead():
    doc, xml = cached("PMC10657428")
    result = s.analyze(s.extract(doc), doc)
    assert sorted(
        h["events"]
        for h in result["hits"]
        if h["type"] == "km_duplicate" and (h["a"]["page"], h["b"]["page"]) == (9, 10)
    ) == [26, 27]
    body = " ".join("".join(xml.getroot().itertext()).split())
    assert "91.3% versus 89.3%" in body


def test_stippled_bars_are_not_marker_clouds():
    grid = np.array([(x, y) for x in range(60) for y in range(75) if (x + y) % 2])
    assert not s.cloud_ok(grid)
