"""Synthetic reproductions of audited error patterns, independent of the live queue."""

import csv
from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest
from scipy.stats import binomtest

from batch_scanner import worker
from batch_scanner.detectors import blot_splice_forensics as blot
from batch_scanner.detectors import clinical_diag_forensics as diag
from batch_scanner.detectors import source_data_forensics as source
from batch_scanner.detectors import visual_sift_forensics as visual
from batch_scanner.fetch import Package


def table(headers, rows, caption=""):
    def tr(values):
        return "<tr>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"

    return f"<table-wrap><caption>{caption}</caption><table>{tr(headers)}{''.join(map(tr, rows))}</table></table-wrap>"


def clinical(tmp_path, xml):
    path = tmp_path / "test.nxml"
    path.write_text(f"<article>{xml}</article>")
    return diag.scan(path)


@pytest.mark.parametrize(
    "values,expected",
    [
        (["80%", "90%", "94.2%"], [80, 90, 94.2, 4.2]),
        ([".92", ".88", ".82"], [92, 88, 82, 6]),
        (["1", ".90", ".80"], [100, 90, 80, 10]),
        (["0", "86", "87"], [0, 86, 87, 1]),
        (["80 (75–85)", "90 (86–94)", "90.51"], [80, 90, 90.51, 0.51]),
    ],
)
def test_accuracy_3327_3329_patterns(tmp_path, values, expected):
    (hit,) = clinical(
        tmp_path, table(["Sensitivity", "Specificity", "Accuracy"], [values])
    )
    assert hit["rule"] == "accuracy_outside_sens_spec"
    assert [
        hit[k] for k in ("sensitivity", "specificity", "accuracy", "margin_pp")
    ] == pytest.approx(expected)
    assert (
        hit["table_or_page"] == 1
        and hit["row_number"] == 2
        and hit["row"]["accuracy"] == values[-1]
    )


@pytest.mark.parametrize(
    "label",
    [
        "Balanced accuracy",
        "Accuracy (%) / AUC",
        "F1",
        "Accuracy (Youden)",
        "Kappa",
        "Area under curve",
    ],
)
def test_other_metrics(tmp_path, label):
    assert not clinical(
        tmp_path, table(["Sensitivity", "Specificity", label], [[80, 90, 99]])
    )


@pytest.mark.parametrize(
    "row",
    [
        [80, 90, 82],
        [80, 90, 90.5],
        [0.80, 0.90, 0.795],
        [80, 0.90, 99],
        [-1, 75, 90],
        [98, 101, 70],
        [10, 30, 105],
        [90, "—", 50],
        [80, 90, "75/100"],
        [80, 90, "92 (95–75)"],
    ],
)
def test_valid_or_ambiguous_accuracy(tmp_path, row):
    assert not clinical(
        tmp_path, table(["Sensitivity", "Specificity", "Accuracy"], [row])
    )


@pytest.mark.parametrize("method", ["wald", "wilson", "clopper_pearson"])
def test_cohort_vs_subgroup_3229_3310_patterns(tmp_path, method):
    def interval(p, n):
        if method == "wald":
            half = 1.96 * (p * (1 - p) / n) ** 0.5
            lo, hi = p - half, p + half
        else:
            lo, hi = binomtest(round(n * p), n).proportion_ci(
                method="exact" if method == "clopper_pearson" else method
            )
        return f"{100 * p:.1f}% ({100 * lo:.3f}–{100 * hi:.3f})"

    def report(n):
        return table(
            ["Test", "PPV (95% CI)", "PPV n"],
            [[i, interval(p, n), 100] for i, p in enumerate((0.8, 0.9))],
            "Diagnostic tests (N = 1,000)",
        )

    hits = clinical(tmp_path, report(1000))
    assert len(hits) == 2
    for h in hits:
        assert h["rule"] == "diagnostic_ci_full_n" and h["method"] == method
        assert h["subgroup_n"] == 100 and h["n"] == 1000 and h["width_ratio"] > 2
        assert h["published_ci"] == pytest.approx(h["full_n_ci"], abs=0.00001)
        assert h["subgroup_ci"][0] < h["published_ci"][0]
    assert not clinical(tmp_path, report(100))


@pytest.mark.parametrize(
    "metric,counts",
    [
        ("Sensitivity", [80, 100, 20, 800]),
        ("Specificity", [800, 20, 100, 80]),
        ("PPV", [80, 20, 100, 800]),
        ("NPV", [800, 100, 20, 80]),
    ],
)
def test_confusion_matrix(tmp_path, metric, counts):
    xml = table(
        ["Test", "TP", "FP", "FN", "TN", metric, "95% CI"],
        [[label, *counts, 80, "77.52–82.48"] for label in "AB"],
    )
    hits = clinical(tmp_path, xml)
    assert [h["subgroup_n"] for h in hits] == [100, 100]


def test_prevalence_and_algebra(tmp_path):
    rows = [[key, 80, 90, "66.67 (63.74–69.59)"] for key in "AB"]
    xml = table(["Test (N=1000)", "Sensitivity", "Specificity", "PPV (95% CI)"], rows)
    assert [h["subgroup_n"] for h in clinical(tmp_path, xml)] == [240, 240]
    xml = table(
        ["Test", "Prevalence", "Sensitivity (95% CI)"],
        [[key, "20%", "0.80 (.7752–.8248)"] for key in "AB"],
        "N=1000",
    )
    assert [h["subgroup_n"] for h in clinical(tmp_path, xml)] == [200, 200]


def test_two_distinct_rows_in_one_table(tmp_path):
    head = ["Test", "N", "Cases", "Sensitivity (95% CI)"]
    row = ["A", 1000, 100, "80 (77.52–82.48)"]
    assert not clinical(
        tmp_path, table(head, [row, row]) + table(head, [["B", *row[1:]]])
    )
    for other in (
        ["B", 1000, 601, row[-1]],
        ["B", 1000, 100, "80 (77.1–82.48)"],
        ["B", 1000, 100, "80 (77.52–82.8)"],
    ):
        assert not clinical(tmp_path, table(head, [row, other]))
    assert len(clinical(tmp_path, table(head, [row, ["B", 1000, 600, row[-1]]]))) == 2


def test_single_row_two_metrics(tmp_path):
    xml = table(
        ["N", "Cases", "Sensitivity (95% CI)", "Specificity (95% CI)"],
        [[1000, 500, "80 (77.52–82.48)", "90 (88.14–91.86)"]],
    )
    assert not clinical(tmp_path, xml)


@pytest.mark.parametrize(
    "labels",
    [
        ["LCI", "Rep2", "Rep3"],
        ["Rep1", "upper", "Rep3"],
        ["Rep1", "Rep2", "95% CI"],
        ["mean-SD", "mean+SD", "estimate"],
        ["A", "B", "C"],
    ],
)
def test_interval_midpoint(tmp_path, labels):
    path = tmp_path / "ci.csv"
    with path.open("w") as out:
        writer = csv.writer(out)
        writer.writerow(labels)
        for i in range(1, 8):
            a, b = i, i * 3
            writer.writerow(
                [b, a, 2 * i] if labels[0] != "A" and i % 2 else [a, b, 2 * i]
            )
    assert "exact_midpoint" not in {h["rule"] for h in source.scan(path)}


def test_phase_projection_in_nonadjacent_grid():
    rng = np.random.default_rng(2)
    field = rng.integers(0, 255, (120, 120), dtype="B")
    gray = cv.merge([field] * 3)
    merge = cv.merge(
        [field, rng.integers(0, 255, field.shape, dtype="B"), np.zeros_like(field)]
    )
    a = SimpleNamespace(path="fig", box=(0, 0, 120, 120))
    b = SimpleNamespace(path="fig", box=(270, 0, 120, 120))
    hit = {"matrix": np.eye(3), "mirror": False}
    assert visual.channel_merge(a, b, gray, merge, hit)
    assert not visual.channel_merge(a, b, gray, gray, hit)
    b.path = "other"
    assert not visual.channel_merge(a, b, gray, merge, hit)


SEQ = "ACTGGACTTAACGTACGAT"


def binary(tmp_path, monkeypatch, xml="<article/>"):
    ref = tmp_path / "ref.fa"
    ref.write_text(f">a|b|||tx|HGS|\n{SEQ}\n")
    monkeypatch.setenv("GENCODE", str(ref))
    (tmp_path / "article.xml").write_text(xml)
    return {h["rule"] for h in worker.rust(tmp_path)}


def test_control_does_not_bleed(tmp_path, monkeypatch):
    xml = table(
        ["Label", "Sequence"],
        [["scrambled", "—"], ["si-Hrs", SEQ], ["NTC", "—"]],
        f"<p>Negative control: {SEQ}</p>",
    )
    assert not binary(
        tmp_path,
        monkeypatch,
        f"<article>{xml}<p>Negative control was used. si-HGS: {SEQ}</p></article>",
    )


@pytest.mark.parametrize(
    "label",
    [
        "scramble",
        "non-targeting",
        "negative control",
        "neg. ctrl",
        "shCtrl",
        "siNC",
        "siCtrl",
        "sgCtrl",
        "shNT",
        "siNT",
        "ctrl",
        "NTC",
    ],
)
def test_control_same_row(tmp_path, monkeypatch, label):
    xml = table(["Label", "Sequence"], [[label, SEQ]])
    assert binary(tmp_path, monkeypatch, xml) == {"gene_targeting_control"}


def test_small_clone_patch(monkeypatch):
    image = np.random.default_rng(4).integers(150, 220, (40, 100), dtype="B")
    image[15:24, :16] = 50
    image[:, 40:56] = image[:, :16]
    strip = SimpleNamespace(
        path="a",
        pixels=image,
        inverted=False,
        box=(0, 0, 100, 40),
        peaks=[(0, 16, 8), (40, 56, 48), (80, 96, 88)],
    )
    monkeypatch.setattr(blot.film, "extract", lambda *args, **kwargs: [strip])
    assert not blot.scan({"a": cv.cvtColor(image, cv.COLOR_GRAY2BGR)})


@pytest.mark.parametrize("location", [16, 120])
def test_blot_border_or_tick(location):
    rng = np.random.default_rng(1)
    image = rng.normal(180, 2, (40, 240))
    image[:, location:] = rng.normal(
        140 if location == 16 else 180, 9, (40, 240 - location)
    )
    if location == 120:
        image[:, location] = 20
    assert not list(blot.seams(image.astype("B")))


@pytest.mark.parametrize("kind", ["dots", "trace"])
def test_duplicate_pdf_pair(tmp_path, monkeypatch, kind):
    with diag.pymupdf.open() as pdf:
        page = pdf.new_page()
        points = [(40 + 4 * i, 50 + i * 17 % 53) for i in range(32)]
        if kind == "dots":
            page.draw_rect((25, 25, 200, 135))
            for p in points:
                page.draw_circle(p, 1, fill=(0, 0, 0))
        else:
            page.draw_polyline(points, closePath=False)
        pdf.save(tmp_path / "0-PMC123.1.pdf")
    other = tmp_path / "article-2-mmc1.pdf"
    other.write_bytes((tmp_path / "0-PMC123.1.pdf").read_bytes())
    rule = kind + "_clone"
    assert rule not in binary(tmp_path, monkeypatch)
    other.rename(tmp_path / "supplement.pdf")
    assert rule in binary(tmp_path, monkeypatch)


def test_grid_schematic(tmp_path, monkeypatch):
    with diag.pymupdf.open() as pdf:
        page = pdf.new_page()
        for x in (25, 225):
            page.draw_rect((x, 25, x + 150, 175))
            for i in range(36):
                page.draw_circle(
                    (x + 15 + 20 * (i % 6), 40 + 20 * (i // 6)), 1, fill=(0, 0, 0)
                )
        pdf.save(tmp_path / "grid.pdf")
    assert "dots_clone" not in binary(tmp_path, monkeypatch)


@pytest.mark.parametrize("key", ["PMC1.1/PMC1.1.xml", "article.tgz"])
def test_fast_fetch(tmp_path, monkeypatch, key):
    pkg = Package(tmp_path)
    urls = []

    def download(url, name):
        urls.append(url)
        (tmp_path / name).write_text("<article/>")

    monkeypatch.setattr(pkg, "download", download)
    pkg.fetch({"pmcid": "PMC1", "s3_key": key}, xml_only=True)
    assert len(urls) == 1 and urls[0].endswith(
        key if key.endswith("xml") else "fullTextXML"
    )


def test_fast_engines(tmp_path, monkeypatch):
    monkeypatch.setenv("BATCH_FAST_CLINICAL_ONLY", "1")
    ref = tmp_path / "ref.fa"
    ref.write_text(f">a|b|||tx|HGS|\n{SEQ}\n")
    monkeypatch.setenv("GENCODE", str(ref))
    for ext in ("pdf", "jpg", "xlsx"):
        (tmp_path / f"bad.{ext}").touch()
    for engine in (
        worker.blot_splice_forensics,
        worker.visual_sift_forensics,
        worker.facs_colony_forensics,
    ):
        monkeypatch.setattr(
            engine, "scan", lambda _: pytest.fail("image engine called")
        )
    xml = table(["Sensitivity", "Specificity", "Accuracy"], [[80, 90, 95]]) + table(
        ["OR (95% CI)"], [["0.72 (1.2–1.8)"]]
    )
    (tmp_path / "article.xml").write_text(
        f"<article>{xml}<p>shCtrl: {SEQ}</p></article>"
    )
    assert {h["rule"] for h in worker.scan(tmp_path)} == {
        "accuracy_outside_sens_spec",
        "effect_outside_ci",
        "gene_targeting_control",
    }


@pytest.mark.parametrize("n,den", [(25, 10), (100000, 50000)])
def test_min_cohort_and_width(tmp_path, n, den):
    low, high = diag.ci(0.8, n, "wald")
    xml = table(
        ["Model", "N", "Cases", "Sensitivity (95% CI)"],
        [[k, n, den, f"0.80 ({low:.5f}–{high:.5f})"] for k in "AB"],
    )
    assert not clinical(tmp_path, xml)


def test_inline_fraction_and_caption(tmp_path):
    xml = table(
        ["Test", "NPV"],
        [[key, "80% (80/100) (95% CI: 77.52–82.48)"] for key in "AB"],
        "Performance in 1,000 patients",
    )
    assert [h["subgroup_n"] for h in clinical(tmp_path, xml)] == [100, 100]


def test_conflicting_total(tmp_path):
    xml = table(
        ["Test", "N", "Cases", "Controls", "Sensitivity (95% CI)"],
        [[k, 1000, 100, 800, "80 (77.52–82.48)"] for k in "AB"],
    )
    assert not clinical(tmp_path, xml)


def test_default_full_scan(tmp_path, monkeypatch):
    monkeypatch.delenv("BATCH_FAST_CLINICAL_ONLY", raising=False)
    (tmp_path / "article.xml").write_text("<article/>")
    calls = []
    monkeypatch.setattr(worker, "rust", lambda _, fast: calls.append(fast) or [])
    for engine in (
        worker.blot_splice_forensics,
        worker.visual_sift_forensics,
        worker.facs_colony_forensics,
    ):
        monkeypatch.setattr(engine, "scan", lambda _: calls.append("image") or [])
    assert not worker.scan(tmp_path)
    assert calls == [False, "image", "image", "image"]


def test_3310_continuity_corrected_cohort_intervals(tmp_path):
    previous = table(["Outcome", "Cooled* (n=63)", "Non-cooled (n=67)"], [])
    report = table(
        ["", "Cooled", "Non-cooled"],
        [
            ["Sensitivity", "0·88 (0·79–0·97)", "0·94 (0·88–1·0)"],
            ["Specificity", "0·82 (0·72–0·92)", "0·68 (0·56–0·80)"],
            ["Positive predictive value", "0·76 (0·65–0·87)", "0·74 (0·63–0·85)"],
            ["Negative predictive value", "0·91 (0·83–0·99)", "0·92 (0·85–0·99)"],
        ],
    ).replace(
        "</table-wrap>",
        "<table-wrap-foot>Proportions (95% CI).</table-wrap-foot></table-wrap>",
    )
    hits = clinical(tmp_path, previous + report)
    assert {(h["n"], h["metric"], h["subgroup_n"]) for h in hits} == {
        (63, "sensitivity", 25),
        (63, "npv", 34),
        (67, "specificity", 34),
        (67, "npv", 25),
    }
    assert all(h["method"] == "wald_cc" for h in hits)
    assert not clinical(tmp_path, previous.replace("Cooled*", "Other") + report)
    assert not clinical(tmp_path, previous + table(["Other"], []) + report)


def test_3256_validation_cohorts(tmp_path):
    previous = """<table><tr><th colspan="2">Stanford</th><th colspan="2">MESA</th></tr>
    <tr><th>Training</th><th>Test</th><th>Training</th><th>Test</th></tr>
    <tr><td>No. of exams</td><td>151</td><td>42</td><td>163</td><td>46</td></tr></table>"""
    report = table(
        ["Cutoff CAC score", "Metric", "Cohorts"],
        [
            ["Stanford", "MESA"],
            ["400", "Sensitivity (%)", "83.3 (72.1, 94.6)", "75.0 (62.5, 87.5)"],
            ["Specificity (%)", "100 (100, 100)", "100 (100, 100)"],
            ["PPV (%)", "100 (100, 100)", "100 (100, 100)"],
            ["NPV (%)", "97.3 (92.4, 100)", "95.0 (88.7, 100)"],
        ],
    )
    hits = clinical(tmp_path, previous + "<p>Sensitivity (95% CI)" + report + "</p>")
    assert {(h["n"], h["subgroup_n"]) for h in hits} == {(42, 6), (46, 8)}
    assert not clinical(tmp_path, previous + report)


def test_3327_correctly_classified_instances(tmp_path):
    report = table(
        ["AUC", "Sensitivity", "Specificity", "Correctly classified instances"],
        [[0.873, 77.84, 86.7, 93.6], [0.998, 99.5, 98, 99.4]],
    )
    (hit,) = clinical(tmp_path, report)
    assert hit["margin_pp"] == pytest.approx(6.9)


def test_3229_figure_4b_as_structured_rows(tmp_path):
    report = table(
        ["Group", "N", "TP", "FP", "PPV (95% CI)"],
        [
            ["Overall", 10286, 794, 258, "75.5 (74.6, 76.3)"],
            ["Male", 6657, 601, 165, "78.5 (77.5, 79.4)"],
            ["Female", 3629, 193, 93, "67.5 (65.9, 69.0)"],
        ],
    )
    hits = clinical(tmp_path, report)
    assert {h["subgroup_n"] for h in hits} == {1052, 766, 286}
