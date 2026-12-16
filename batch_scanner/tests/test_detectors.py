"""Run with PYTHONPATH=.:python and the staged batch science-audit-scanners on PATH."""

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
    hits = source.scan(path)
    assert all(h["score"] >= 0.96 for h in hits if h["rule"] in source.STRONG)
    assert rules(hits) == {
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
    (hit,) = source.scan(path)
    assert hit["rule"] == "seeded_stream" and hit["score"] >= 0.96


def test_generator_known_values():
    assert source.matlab_normal(0)[:3] == pytest.approx(
        [0.5376671395, 1.833885014, -2.258846861]
    )
    u, z = source.r_draws(1)
    assert u[0] == pytest.approx(0.265508663)
    assert z[0] == pytest.approx(-0.62645381)


@pytest.mark.parametrize("method", ["wald", "wilson"])
def test_single_full_cohort_row(tmp_path, method):
    path = tmp_path / "t.xml"
    for n in (100, 1000):
        l, u = diag.ci(0.8, n, method)
        path.write_text(
            f"<article><table><tr><th>N</th><th>Cases</th><th>Sensitivity (95% CI)</th></tr><tr><td>1000</td><td>100</td><td>80.0% ({l * 100:.2f}–{u * 100:.2f})</td></tr></table></article>"
        )
        # Even a perfect full-cohort match needs a second independent row.
        assert not diag.scan(path)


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
            page.draw_line((x, 100), (x, 190))
        for y in (100, 130, 160, 190):
            page.draw_line((50, y), (500, y))
        for j, values in enumerate(
            [
                ["N", "Cases", "Sensitivity (95% CI)"],
                ["1000", "100", "80.0% (77.52-82.48)"],
                ["1000", "200", "90.0% (88.14-91.86)"],
            ]
        ):
            for x, v in zip((55, 155, 255), values):
                page.insert_text((x, 120 + j * 30), v)
        pdf.save(path)
    assert rules(diag.scan(path)) == {"diagnostic_ci_full_n"}


def binary_rules(tmp_path, monkeypatch):
    ref = tmp_path / "ref.fa"
    ref.write_text(">transcript\nACGT\n")
    monkeypatch.setenv("GENCODE", str(ref))
    return rules(worker.rust(tmp_path))


def interval_rules(tmp_path, monkeypatch, value, header="OR (95% CI)"):
    # Repeat so even medium-tier parsing errors reach the worker's high tier.
    row = f"<tr><td>{value}</td></tr>"
    (tmp_path / "a.xml").write_text(
        f"<article><table><tr><th>{header}</th></tr>{row}{row}</table></article>"
    )
    return binary_rules(tmp_path, monkeypatch)


def test_ci_unicode_minus(tmp_path, monkeypatch):
    assert not interval_rules(tmp_path, monkeypatch, "−0.5 (–12.0 to 10.2)")
    assert diag.estimate("−0.5 (–12.0 to 10.2)") == ["-0.5", "-12.0", "10.2"]


def test_ci_thousands(tmp_path, monkeypatch):
    for value in ("1,196 (76.0)", "1,053 (67.0)", "1,196 [1,053, 1,205]"):
        assert not interval_rules(tmp_path, monkeypatch, value)
    assert diag.estimate(value) == ["1196", "1053", "1205"]


def test_ci_construct_id(tmp_path, monkeypatch):
    value = "CD19–137-ζ (previously known as CTL019)"
    assert not interval_rules(tmp_path, monkeypatch, value)
    assert diag.metric(value) is None


def test_ci_count_percentage(tmp_path, monkeypatch):
    assert not interval_rules(tmp_path, monkeypatch, "189,342 (52.5%)")
    assert diag.metric("189,342 (52.5%)") is None


def test_ci_cohort_header(tmp_path, monkeypatch):
    assert not interval_rules(
        tmp_path, monkeypatch, "0.7 (1.2–1.8)", "No Ischemia or LGE"
    )


def test_ci_equal_bounds(tmp_path, monkeypatch):
    assert not interval_rules(tmp_path, monkeypatch, "0.7 (1.20–1.2)")


@pytest.mark.parametrize(
    "value, rule",
    [
        ("0.72 [1.20, 1.80]", "effect_outside_ci"),
        ("−0.5 (−0.8–−1.2)", "reversed_ci"),
        ("1,196 [1,200, 1,300]", "effect_outside_ci"),
    ],
)
def test_ci_keeps_real_errors(tmp_path, monkeypatch, value, rule):
    assert interval_rules(tmp_path, monkeypatch, value) == {rule}


def sample_book(tmp_path, matches, title, metric):
    book = openpyxl.Workbook()
    a = book.active
    b = book.create_sheet(title)
    a.append(["Tumor ID", "ABSOLUTE_calls"])
    b.append(["Patient ID", metric])
    for i, x in enumerate(np.random.default_rng(75295).normal(size=10)):
        a.append([f"TCGA-{i}", x])
        b.append([f"TCGA-{i}" if i < matches else f"OTHER-{i}", x])
    path = tmp_path / "source.xlsx"
    book.save(path)
    return source.scan(path)


def test_matching_ids_and_metric(tmp_path):
    assert not sample_book(tmp_path, 7, "Clinical", "absolute calls ")


def test_master_sheet_references(tmp_path):
    assert not sample_book(tmp_path, 10, "Master table", "Ploidy")


def test_distinct_ids_or_metric(tmp_path):
    for count, label in [(6, "absolute calls"), (10, "Unrelated")]:
        assert rules(sample_book(tmp_path, count, "Clinical", label)) == {
            "duplicate_column"
        }


def test_same_sheet_different_genes(tmp_path):
    path = tmp_path / "data.csv"
    with path.open("w") as f:
        writer = csv.writer(f)
        writer.writerow(["Sample ID", "Kidney Cxcl9", "Brain Isg15"])
        for i, x in enumerate(np.random.default_rng(61087).normal(size=10)):
            writer.writerow([i, x, x])
    (hit,) = source.scan(path)
    assert hit["rule"] == "duplicate_column" and hit["score"] >= 0.96


def test_survival_table():
    table = np.full((200, 280, 3), 255, "B")
    for i in range(10):
        cv.putText(
            table,
            f"{118 - i}   {91 - i}   {59 - i}   {33 - i}   {24 - i}",
            (4, 17 + 19 * i),
            cv.FONT_HERSHEY_SIMPLEX,
            0.48,
            (0, 0, 0),
            1,
            cv.LINE_AA,
        )
    assert visual.text_panel(table)
    assert not visual.scan({"a": table, "b": table.copy()})


def confocal(shift=0, channels="B"):
    field = 255 - cv.cvtColor(tissue(), cv.COLOR_BGR2GRAY)
    added = 255 - cv.cvtColor(tissue(456), cv.COLOR_BGR2GRAY)
    single = cv.merge([field if c in channels else np.zeros_like(field) for c in "BGR"])
    merge = cv.merge(
        [np.roll(field, shift, axis=1) if c in channels else added for c in "BGR"]
    )
    return np.hstack((single, np.full((320, 18, 3), 255, "B"), merge))


@pytest.mark.parametrize("channels", ["B", "G", "R", "BG", "BR"])
def test_adjacent_confocal_merge(channels):
    image = confocal(channels=channels)
    assert len(list(visual.sift.segment(image))) == 2
    assert not visual.scan({"a": image})
    assert "sift_overlap" in rules(
        visual.scan({"a": image[:, :320], "b": image[:, -320:]})
    )


def test_same_channel_copy_in_adjacent_panels():
    image = confocal()
    image[:, -320:] = image[:, :320]
    assert "sift_overlap" in rules(visual.scan({"a": image}))


def test_shifted_confocal_kept():
    assert "sift_overlap" in rules(visual.scan({"a": confocal(15)}))


def test_overlapping_pdf_dot_frames(tmp_path, monkeypatch):
    with diag.pymupdf.open() as pdf:
        page = pdf.new_page()
        for r in [(20, 30, 150, 140), (25, 25, 145, 145)]:
            page.draw_rect(r)
        for i in range(106):
            page.draw_circle((34 + i, 40 + (i * 17) % 91), 1, fill=(0, 0, 0))
        pdf.save(tmp_path / "dots.pdf")
    assert "dots_clone" not in binary_rules(tmp_path, monkeypatch)


def traces(tmp_path, monkeypatch, offset, shared):
    with diag.pymupdf.open() as pdf:
        page = pdf.new_page()
        shape = page.new_shape()
        for x in (20, 20 + offset):
            shape.draw_polyline([(x + i * 4, 50 + (i * 17) % 53) for i in range(32)])
            if not shared:
                shape.finish(closePath=False)
        if shared:
            shape.finish(closePath=False)
        shape.commit()
        pdf.save(tmp_path / "traces.pdf")
    return binary_rules(tmp_path, monkeypatch)


def test_shared_pdf_drawing_index(tmp_path, monkeypatch):
    assert "trace_clone" not in traces(tmp_path, monkeypatch, 180, True)


def test_overlapping_pdf_trace_boxes(tmp_path, monkeypatch):
    assert "trace_clone" not in traces(tmp_path, monkeypatch, 20, False)


def test_independent_pdf_traces(tmp_path, monkeypatch):
    assert "trace_clone" in traces(tmp_path, monkeypatch, 180, False)


def test_smooth_neighboring_bands():
    y, x = np.indices((40, 240))
    a = np.random.default_rng(4).normal(195, 1.5, x.shape)
    for k in (30, 90, 150, 210):
        a -= 125 * np.exp(-(((x - k) / 17) ** 4 + ((y - 20) / 4) ** 2))
    im = cv.cvtColor(a.astype("B"), cv.COLOR_GRAY2BGR)
    assert len(blot.film.extract(im)[0].peaks) == 4
    assert "sub_band_clone" not in rules(blot.scan({"a": im}))


def test_blot_repeated_lane_null():
    im = np.tile(gel(45)[:, :60], (1, 4, 1))
    assert len(blot.film.extract(im)[0].peaks) == 4
    assert "sub_band_clone" not in rules(blot.scan({"a": im}))


def test_six_row_midpoint_boundary(tmp_path):
    path = tmp_path / "replicates.csv"
    with path.open("w") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Rep 1", "Rep 2", "Rep 3"])
        for a, b in np.random.default_rng(9123).normal(size=(6, 2)):
            writer.writerow([a, b, (a + b) / 2 + 0.00009])
    (hit,) = source.scan(path)
    assert hit["rule"] == "exact_midpoint" and hit["score"] >= 0.96


def test_horizontal_replicate_blocks(tmp_path):
    path = tmp_path / "assays.xlsx"
    book = openpyxl.Workbook()
    values = np.random.default_rng(712345).normal(size=(2, 12))
    for i, gene in enumerate(("Cxcl9", "Isg15")):
        sheet = book.active if not i else book.create_sheet()
        sheet.append([gene, "Control"])
        sheet.append([None] + [f"#{j % 4 + 1}" for j in range(12)])
        for j, row in enumerate(values):
            cells = row.tolist()
            if not j:
                cells[3] = None if i else "outlier"
            sheet.append([f"Age {j}", *cells])
    book.save(path)
    hits = source.scan(path)
    assert [
        h["n"]
        for h in hits
        if h["rule"] == "duplicate_replicate_row" and h["score"] >= 0.96
    ] == [11, 12]


def test_numbered_replicates_mixed_precision(tmp_path):
    path = tmp_path / "assays.csv"
    with path.open("w") as f:
        writer = csv.writer(f)
        for block in ([12.2, 35, 13.1, 24.7, 10.5, 12.7], [4.51, 1.42, 4.75, 7.61]):
            writer.writerow(["Gene", "#1", "#3"])
            for i, x in enumerate(block):
                writer.writerow([f"Gene {i}", x, x])
            writer.writerow([])
    (hit,) = source.scan(path)
    assert hit["rule"] == "duplicate_column" and hit["score"] >= 0.96


def test_exact_midpoint_small_values_not_false_positive(tmp_path):
    path = tmp_path / "conductance.csv"
    with path.open("w") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Rep 1", "Rep 2", "Rep 3"])
        for a, b, c in [
            (0.000010, 0.000030, 0.000027),
            (0.000040, 0.000015, 0.000019),
            (0.000012, 0.000050, 0.000044),
            (0.000060, 0.000020, 0.000025),
            (0.000018, 0.000042, 0.000038),
            (0.000055, 0.000011, 0.000015),
        ]:
            writer.writerow([a, b, c])
    assert "exact_midpoint" not in rules(source.scan(path))


def test_iou_exceeds_dice_and_f1_harmonic_bound(tmp_path):
    xml = tmp_path / "seg.xml"
    xml.write_text(
        "<article><table>"
        "<tr><th>Model</th><th>Dice (%)</th><th>IoU (%)</th><th>Precision (%)</th><th>Recall (%)</th><th>F1 (%)</th></tr>"
        "<tr><td>BadSeg</td><td>71.52</td><td>87.46</td><td>80.0</td><td>60.0</td><td>75.0</td></tr>"
        "<tr><td>GoodSeg</td><td>85.00</td><td>73.91</td><td>80.0</td><td>60.0</td><td>68.57</td></tr>"
        "<tr><td>MacroValid</td><td>82.00</td><td>70.00</td><td>60.0</td><td>60.0</td><td>45.0</td></tr>"
        "</table></article>"
    )
    hits = diag.scan(xml)
    assert rules(hits) == {"iou_exceeds_dice", "f1_exceeds_harmonic_bound"}
    assert {h["row"]["model"] for h in hits} == {"BadSeg"}
