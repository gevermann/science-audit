"""Synthetic PDFs, including negative controls for each detector."""

from io import BytesIO

import cv2 as cv
import numpy as np
import pymupdf as pdf
import pytest
from PIL import Image

from tools.scanners import pdf_bar_forest_delivery_forensics_scanner as scan


def page_data(doc):
    with pdf.open(stream=doc.tobytes(), filetype="pdf") as reopened:
        page = reopened[0]
        return 1, scan.geometry(page.get_drawings()), page.get_text("words")


@pytest.mark.parametrize(
    "mode", ["clone", "control", "error", "grid", "stack", "same", "missing"]
)
def test_bars(mode):
    doc = pdf.open()
    page = doc.new_page()
    for i, offset in enumerate((70, 320)):
        label = "A" if not i or mode == "same" else "B"
        page.insert_text((offset - 12, 82), label)
        scale = 1 + 0.2 * i
        for j, (height, error) in enumerate(zip([68, 37, 81, 52], [6, 11, 4, 8])):
            if mode == "grid":
                error = 5
            if i and j and mode == "control":
                height += 8
            if i and j == 2 and mode == "error":
                error += 3
            x = offset + 32 * j
            y = 200 - scale * height
            top = y - error * scale
            page.draw_rect((x - 10, y, x + 10, 200), fill=(0.5, 0.5, 0.5))
            if mode == "stack":
                page.draw_rect((x - 10, 60, x + 10, y), fill=(0.4, 0.4, 0.4))
            if not (mode == "missing" and j == 2 and i):
                page.draw_line((x, y), (x, top))
                page.draw_line((x - 4, top), (x + 4, top))
    series = list(scan.panels(*page_data(doc)))
    assert len(list(scan.clones(series))) == int(mode == "clone")


@pytest.mark.parametrize(
    "mode", ["clean", "study", "pooled", "clipped", "endpoint", "linear", "no_null"]
)
def test_forest(mode):
    doc = pdf.open()
    p = doc.new_page()
    log = mode != "linear"
    p.insert_text((45, 60), ("RR" if log else "MD") + " (95% CI)")
    if mode != "no_null":
        p.draw_line((350, 60), (350, 245))
    for i, center in enumerate([-0.3, 0.25, 0.4, -0.15, 0.2, 0.12]):
        y = 85 + i * 28
        z = np.array([center - 0.5, center, center + 0.5])
        lo, est, hi = np.exp(z) if log else z
        p.insert_text((45, y + 4), f"{est:.4f} [{lo:.4f}, {hi:.4f}]")
        l, c, r = 350 + 100 * z
        if i == 5:
            shift = 30 if mode == "pooled" else 0
            p.draw_polyline(
                [
                    (l + shift, y),
                    (c + shift, y - 4),
                    (r + shift, y),
                    (c + shift, y + 4),
                    (l + shift, y),
                ],
                fill=(0, 0, 0),
            )
            continue
        if i == 4:
            if mode in ("study", "linear", "no_null"):
                c -= 35
            if mode in ("clipped", "endpoint"):
                r -= 28
        p.draw_rect((c - 3, y - 3, c + 3, y + 3), fill=(0, 0, 0))
        p.draw_line((l, y), (r, y))
        p.draw_line((l, y - 3), (l, y + 3))
        if mode == "clipped" and i == 4:
            p.draw_polyline([(r - 4, y - 3), (r, y), (r - 4, y + 3)])
        else:
            p.draw_line((r, y - 3), (r, y + 3))
    plots = list(scan.forests(*page_data(doc)))
    if mode == "no_null":
        assert not plots
        return
    assert len(plots) == 1
    mismatches = plots[0]["mismatches"]
    assert len(mismatches) == int(mode in ("study", "pooled", "endpoint", "linear"))
    if mismatches:
        assert mismatches[0]["pooled"] == (mode == "pooled")


@pytest.mark.parametrize("mode", ["swap", "jpeg", "cmyk", "margin", "wrong_label"])
def test_delivery(tmp_path, mode):
    rng = np.random.default_rng(77)
    pixels = cv.resize(rng.integers(0, 256, (115, 150, 3), dtype=np.uint8), (600, 460))
    source = tmp_path / "fig.jpg"
    Image.fromarray(pixels).save(source, quality=93)
    if mode in ("swap", "wrong_label"):
        pixels[:220, :295] = pixels[230:450, 300:595]
    a = Image.fromarray(pixels)
    if mode == "margin":
        a = a.crop((7, 7, 593, 453))
    if mode == "cmyk":
        a = a.convert("CMYK")
    buffer = BytesIO()
    a.resize((480, 368)).save(buffer, format="JPEG", quality=63)
    doc = pdf.open()
    p = doc.new_page()
    p.insert_image((40, 40, 520, 408), stream=buffer.getvalue())
    p.insert_text((40, 430), "Figure 2. Comparison of microscopy fields")
    assets = [{"label": 3 if mode == "wrong_label" else 2, "image": str(source)}]
    with pdf.open(stream=doc.tobytes(), filetype="pdf") as doc:
        result = list(scan.delivery(doc, assets))
        verified = [
            scan.confirm(r, *scan.pair_images(doc, r)) for r in result if r["hit"]
        ]
        assert sum(v is not None for v in verified) == int(mode == "swap")
    assert len(result) == int(mode != "wrong_label")
    assert sum(r["hit"] for r in result) == int(mode == "swap")


def test_nested_figure_supplement():
    xml = scan.ET.fromstring("""<article xmlns:xlink="http://www.w3.org/1999/xlink">
    <fig><label>Figure 2.</label><graphic xlink:href="main.jpg"/>
    <fig><label>Figure 2—figure supplement 1.</label>
    <graphic xlink:href="supp.jpg"/></fig></fig></article>""")
    assert list(scan.graphics(xml)) == [(2, "main.jpg")]


def test_historical_delivery():
    folder = scan.Path("data/papers/PMC5400542")
    path = folder / "PMC5400542.pdf"
    if not path.exists():
        pytest.skip("historical article not installed")
    assets = [
        {"label": n, "image": str(folder / "figures" / name)}
        for n, name in scan.graphics(scan.ET.parse(folder / "PMC5400542.xml"))
    ]
    with pdf.open(path) as doc:
        pairs = list(scan.delivery(doc, assets))
        assert len(pairs) == 7
        assert [
            p["label"]
            for p in pairs
            if p["hit"] and scan.confirm(p, *scan.pair_images(doc, p))
        ] == [6]
