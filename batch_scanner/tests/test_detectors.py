"""Run with PYTHONPATH=.:python and the release science-audit-scanners on PATH."""

import csv

import cv2 as cv
import numpy as np
import openpyxl
import pytest
from tests.test_colony_plate_xenograft_tumor_forensics import organ, panel, rotate, well
from tests.test_facs_scatter_constellation_forensics import draw
from tests.test_multiscale_rotation_sift_microscopy_zoom import tissue

from batch_scanner import worker
from batch_scanner.detectors import blot_splice_forensics as blot
from batch_scanner.detectors import clinical_diag_forensics as diag
from batch_scanner.detectors import facs_colony_forensics as flow
from batch_scanner.detectors import source_data_forensics as source
from batch_scanner.detectors import visual_sift_forensics as visual


def rules(hits):
    return {h["rule"] for h in hits}


def test_binary(tmp_path, monkeypatch):
    ref = tmp_path / "ref.fa"
    ref.write_text(">transcript\nACGT\n")
    monkeypatch.setenv("GENCODE", str(ref))
    for value, expect in [("0.72", {"effect_outside_ci"}), ("1.4", set())]:
        (tmp_path / "a.xml").write_text(
            f"<article><table><tr><th>OR (95% CI)</th></tr><tr><td>{value} (1.20-1.80)</td></tr></table></article>"
        )
        assert rules(worker.rust(tmp_path)) == expect


def test_workbooks(tmp_path):
    path = tmp_path / "source.xlsx"
    book = openpyxl.Workbook()
    s = book.active
    s.append(["Rep 1", "Rep 2", "Mean"])
    rows = np.random.default_rng(75001).normal(size=(12, 2))
    for a, b in rows:
        s.append([a, b, (a + b) / 2])
    book.save(path)
    assert not source.scan(path)
    s["C1"] = "Rep 3"
    t = book.create_sheet()
    t.append(["Group 2", "Other", "Other 2", "Replicate 4"])
    for i, (a, b) in enumerate(rows, 2):
        t.append([a, a + 0.25, a * 3, f"=B{i}+C{i}"])
    book.save(path)
    assert rules(source.scan(path)) == {
        "exact_midpoint",
        "raw_replicate_formula",
        "duplicate_column",
        "additive_offset",
        "multiplicative_offset",
    }


@pytest.mark.parametrize(
    "stream",
    [
        np.random.default_rng(5000).normal(size=8),
        np.random.RandomState(2018).uniform(size=8),
        np.random.RandomState(121).normal(size=8),
        np.random.default_rng(28).uniform(size=8),
        *source.r_draws(1),
        source.matlab_normal(0),
        np.random.RandomState(5489).uniform(size=8),
    ],
)
def test_stream(tmp_path, stream):
    path = tmp_path / "data.csv"
    with path.open("w") as f:
        w = csv.writer(f)
        w.writerow(["Raw"])
        w.writerows(stream[:, None])
    assert rules(source.scan(path)) == {"seeded_stream"}


def test_generator_known_values():
    assert source.matlab_normal(0)[:3] == pytest.approx(
        [0.5376671395, 1.833885014, -2.258846861]
    )
    u, z = source.r_draws(1)
    assert u[0] == pytest.approx(0.265508663)
    assert z[0] == pytest.approx(-0.62645381)


@pytest.mark.parametrize("method", ["wald", "wilson"])
def test_full_cohort(tmp_path, method):
    path = tmp_path / "t.xml"
    for n in (100, 1000):
        l, u = diag.ci(0.8, n, method)
        path.write_text(
            f"<article><table><tr><th>N</th><th>Cases</th><th>Sensitivity (95% CI)</th></tr><tr><td>1000</td><td>100</td><td>80.0% ({l * 100:.2f}–{u * 100:.2f})</td></tr></table></article>"
        )
        assert rules(diag.scan(path)) == (
            {f"sensitivity_full_cohort_{method}"} if n == 1000 else set()
        )


def test_matrix():
    clean = {
        "n": "200",
        "cases": "100",
        "sensitivity": "80%",
        "specificity": "90%",
        "ppv": "88.9%",
        "npv": "81.8%",
    }
    assert not list(diag.check(clean))
    assert "infeasible_confusion_matrix" in diag.check(dict(clean, ppv="55%"))
    row = dict(clean, **{"case iqr": "9 (6–12)", "cutoff": ">=10"})
    assert "case_quantile_sensitivity_bound" in diag.check(row)
    assert not list(diag.check(dict(row, cutoff=">=5")))
    assert "copied_diagnostic_ci" in diag.check(
        {"sensitivity": "88 (75–98)", "specificity": "92 (75–98)"}
    )


def gel(seed, seam=False):
    y, x = np.indices((40, 240))
    rng = np.random.default_rng(seed)
    a = rng.normal(193, 3, x.shape)
    if seam:
        a[:, 120:] = rng.normal(158, 11, (40, 120))
    for i, k in enumerate([30, 90, 150, 210]):
        a -= (92 + 10 * i) * np.exp(-(((x - k) / 17) ** 4 + ((y - 18 - i) / 5) ** 2))
    return cv.cvtColor(a.clip(0, 255).astype("B"), cv.COLOR_GRAY2BGR)


@pytest.mark.parametrize("seed", range(12))
def test_seam_and_negative(seed):
    a = gel(seed, True)
    assert "vertical_splice" in rules(blot.scan({"a": a}))
    a = gel(seed)
    assert not blot.scan({"a": a, "b": gel(seed + 100)})
    a[:, 120:] -= 25  # brightness boundary with the same grain
    assert not blot.scan({"a": a})


@pytest.mark.parametrize("flip", [None, 1, -1])
@pytest.mark.parametrize("same", [False, True])
def test_single_band(flip, same):
    a = gel(45)
    b = a if same else gel(24)
    band = (245 * (a[5:33, :60] / 255) ** 1.3).astype("B")
    b[5:33, 120:180] = band if flip is None else cv.flip(band, flip)
    hits = blot.scan({"a": a} if same else {"a": a, "b": b})
    assert "sub_band_clone" in rules(hits)


@pytest.mark.parametrize("flip", [True, False])
def test_sift(flip):
    a = tissue()
    b = cv.warpAffine(
        cv.flip(a, 1) if flip else a,
        cv.getRotationMatrix2D((159.5, 159.5), 23, 1.12),
        (320, 320),
        borderMode=cv.BORDER_REFLECT_101,
    )
    assert not visual.scan({"a": a, "b": tissue(300)})
    assert "sift_overlap" in rules(visual.scan({"a": a, "b": b}))
    assert visual.scan({"a": np.hstack([a, np.full((320, 18, 3), 255, "B"), b])})


def test_facs():
    assert "facs_constellation" in rules(
        flow.scan({"a": draw(1), "b": draw(1, gate=193)})
    )
    assert not flow.scan({"a": draw(1), "b": draw(2)})


def test_polar():
    assert "colony_reuse" in rules(
        flow.scan({"a": well(37), "b": rotate(well(37), 37, False)})
    )
    assert not flow.scan({"a": well(37), "b": well(14)})
    assert "tumor_reuse" in rules(
        flow.scan({"a": panel(organ(9), 12), "b": panel(organ(9), 20)})
    )
    assert not flow.scan({"a": panel(organ(11), 12), "b": panel(organ(9), 20)})


def test_split_channel_overlap():
    blue = 255 - cv.cvtColor(tissue(), cv.COLOR_BGR2GRAY)
    green = 255 - cv.cvtColor(tissue(456), cv.COLOR_BGR2GRAY)
    zero = np.zeros_like(blue)
    images = {"a": cv.merge([blue, zero, zero]), "b": cv.merge([blue, green, zero])}
    assert visual.scan(images)


def test_pdf(tmp_path):
    path = tmp_path / "table.pdf"
    with diag.pymupdf.open() as pdf:
        page = pdf.new_page()
        for x in (50, 150, 250, 500):
            page.draw_line((x, 100), (x, 160))
        for y in (100, 130, 160):
            page.draw_line((50, y), (500, y))
        for j, values in enumerate(
            [
                ["N", "Cases", "Sensitivity (95% CI)"],
                ["1000", "100", "80.0% (77.52-82.48)"],
            ]
        ):
            for x, v in zip((55, 155, 255), values):
                page.insert_text((x, 120 + j * 30), v)
        pdf.save(path)
    assert rules(diag.scan(path)) == {"sensitivity_full_cohort_wald"}
