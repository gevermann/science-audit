"""Comprehensive synthetic PDF unit tests for Pillar 2 (batch_v11/vector_plot_*).

Generates real vector PDFs via PyMuPDF (pymupdf / fitz) covering:
  - Precision vector plot extraction & y-axis calibration
  - All 3 v11 rules (true positives)
  - Negative controls: legitimate SD / SEM / median+IQR / 95% CI plots,
    log-scale axes, integer-quantized dots, tiny clusters, point-range glyphs,
    borderline p-values, paired before/after shifts, and single-star / ns labels.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from statistics import mean, median, quantiles, stdev

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pymupdf
import pytest
from scipy.stats import t as student_t

from batch_scanner.detectors import vector_plot_forensics as v11
from scripts import run_v11_vector_plot_forensics as runner


# ---------------------------------------------------------------------------
# Synthetic Vector PDF Plot Builder
# ---------------------------------------------------------------------------


def draw_panel(
    page: pymupdf.Page,
    *,
    box: tuple[float, float, float, float] = (90.0, 90.0, 330.0, 250.0),
    y_min: float = 0.0,
    y_max: float = 100.0,
    y_ticks: list[tuple[float, str]] | None = None,
    panel_label: str = "a",
    y_label: str = "Relative expression (%)",
    groups_data: list[list[float]],
    bar_heights: list[float] | None = None,
    error_bars: list[tuple[float, str]] | None = None,  # (half_len_data, "up" | "both")
    brackets: list[tuple[int, int, float, str]] | None = None,  # (i, j, y_data, text)
    dot_radius: float = 2.6,
    separate_fill_stroke: bool = False,
    thin_filled_axes: bool = False,
    log_y: bool = False,
    point_range_stems: bool = False,
) -> dict:
    """Draw a vector Cartesian plot onto a PyMuPDF page and return geometry metadata."""
    x0, y0, x1, y1 = box
    fw = x1 - x0
    fh = y1 - y0

    def to_y(val: float) -> float:
        if log_y:
            lo = math.log10(y_min)
            hi = math.log10(y_max)
            frac = (math.log10(val) - lo) / (hi - lo)
        else:
            frac = (val - y_min) / (y_max - y_min)
        return y1 - frac * fh

    shape = page.new_shape()

    # Draw axes (either stroked lines or Illustrator-style thin filled strips)
    if thin_filled_axes:
        shape.draw_rect(pymupdf.Rect(x0 - 0.5, y0, x0 + 0.5, y1))
        shape.draw_rect(pymupdf.Rect(x0, y1 - 0.5, x1, y1 + 0.5))
        shape.finish(fill=(0, 0, 0), color=None)
    else:
        shape.draw_line((x0, y0), (x0, y1))
        shape.draw_line((x0, y1), (x1, y1))
        shape.finish(color=(0, 0, 0), width=1.0)

    # Y-axis tick labels
    if y_ticks is None:
        if log_y:
            y_ticks = [(1.0, "1"), (10.0, "10"), (100.0, "100"), (1000.0, "1000")]
        else:
            step = (y_max - y_min) / 4.0
            y_ticks = [(y_min + k * step, f"{y_min + k * step:g}") for k in range(5)]

    for tval, tlabel in y_ticks:
        ty = to_y(tval)
        shape.draw_line((x0 - 3.0, ty), (x0, ty))
        shape.finish(color=(0, 0, 0), width=0.8)
        page.insert_text((x0 - 28.0, ty + 3.0), tlabel, fontsize=8.0)

    # Panel label & y-axis label
    if panel_label:
        page.insert_text((x0 - 22.0, y0 - 10.0), panel_label, fontsize=11.0)
    if y_label:
        page.insert_text((x0 - 75.0, y0 - 10.0), y_label, fontsize=8.0)

    n_groups = len(groups_data)
    spacing = fw / (n_groups + 1)
    bar_w = min(28.0, 0.52 * spacing)
    group_cxs = [x0 + (i + 1) * spacing for i in range(n_groups)]

    # Draw bars
    if bar_heights is not None:
        for i, bh in enumerate(bar_heights):
            cx = group_cxs[i]
            top_y = to_y(bh)
            rect = pymupdf.Rect(cx - bar_w / 2.0, top_y, cx + bar_w / 2.0, y1)
            if separate_fill_stroke:
                shape.draw_rect(rect)
                shape.finish(fill=(0.82, 0.85, 0.90), color=None)
                shape.draw_rect(rect)
                shape.finish(color=(0, 0, 0), width=0.9)
            else:
                shape.draw_rect(rect)
                shape.finish(fill=(0.82, 0.85, 0.90), color=(0, 0, 0), width=0.9)

    # Draw error bars
    if error_bars is not None and bar_heights is not None:
        cap_half = min(6.0, 0.25 * bar_w)
        for i, item in enumerate(error_bars):
            if item is None:
                continue
            elen_data, kind = item
            cx = group_cxs[i]
            top_y = to_y(bar_heights[i])
            dy = abs(to_y(y_min + elen_data) - to_y(y_min))
            if kind == "up":
                y_hi = top_y - dy
                shape.draw_line((cx, y_hi), (cx, top_y))
                shape.draw_line((cx - cap_half, y_hi), (cx + cap_half, y_hi))
                shape.finish(color=(0, 0, 0), width=0.9)
            else:
                y_hi = top_y - dy
                y_lo = top_y + dy
                shape.draw_line((cx, y_hi), (cx, y_lo))
                shape.draw_line((cx - cap_half, y_hi), (cx + cap_half, y_hi))
                shape.draw_line((cx - cap_half, y_lo), (cx + cap_half, y_lo))
                shape.finish(color=(0, 0, 0), width=0.9)

    # Draw dots
    for i, vals in enumerate(groups_data):
        cx = group_cxs[i]
        if point_range_stems and len(vals) >= 2:
            ys_s = sorted(to_y(v) for v in vals)
            shape.draw_line((cx, ys_s[0]), (cx, ys_s[-1]))
            shape.finish(color=(0, 0, 0), width=0.9)
        for j, v in enumerate(vals):
            jitter = 0.0 if point_range_stems else (((j % 3) - 1) * min(3.2, 0.16 * bar_w))
            dx = cx + jitter
            dy = to_y(v)
            if separate_fill_stroke:
                # Prism/Illustrator pattern: separate fill path + stroke path at same coords
                shape.draw_circle((dx, dy), dot_radius)
                shape.finish(fill=(0.15, 0.35, 0.70), color=None)
                shape.draw_circle((dx, dy), dot_radius)
                shape.finish(color=(0, 0, 0), width=0.6)
            else:
                shape.draw_circle((dx, dy), dot_radius)
                shape.finish(fill=(0.15, 0.35, 0.70), color=(0, 0, 0), width=0.6)

    # Draw significance brackets
    if brackets:
        for gi, gj, y_data, text in brackets:
            bx0, bx1 = group_cxs[gi], group_cxs[gj]
            by = to_y(y_data)
            shape.draw_line((bx0, by + 5.0), (bx0, by))
            shape.draw_line((bx0, by), (bx1, by))
            shape.draw_line((bx1, by), (bx1, by + 5.0))
            shape.finish(color=(0, 0, 0), width=0.9)
            mx = 0.5 * (bx0 + bx1)
            est_w = 4.2 * len(text)
            page.insert_text((mx - 0.5 * est_w, by - 3.5), text, fontsize=8.0)

    shape.commit()
    return {"group_cxs": group_cxs}


def make_pdf(tmp_path: Path, name: str, draw_fn) -> Path:
    pdf_path = tmp_path / name
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    draw_fn(page)
    doc.save(pdf_path)
    doc.close()
    return pdf_path


# ---------------------------------------------------------------------------
# 1. Extractor & Calibration Tests
# ---------------------------------------------------------------------------


def test_extractor_calibration_and_fill_stroke_dedup(tmp_path):
    groups = [
        [20.0, 26.0, 31.0, 23.0],
        [45.0, 52.0, 48.0, 55.0],
        [68.0, 74.0, 70.0, 76.0],
    ]
    bars = [mean(g) for g in groups]
    errs = [(stdev(g), "up") for g in groups]

    pdf_path = make_pdf(
        tmp_path,
        "extract_dedup.pdf",
        lambda p: draw_panel(
            p,
            panel_label="b",
            groups_data=groups,
            bar_heights=bars,
            error_bars=errs,
            separate_fill_stroke=True,
            thin_filled_axes=True,
        ),
    )
    with pymupdf.open(pdf_path) as doc:
        panels = v11.extract_panels(doc[0])
    assert len(panels) == 1
    panel = panels[0]
    assert panel.panel_label == "b"
    assert panel.y_cal.r2 >= 0.9999
    assert not panel.y_cal.is_log
    assert len(panel.bars) == 3
    # Crucially: separate fill + stroke circles must be deduplicated to 4 dots per bar (NOT 8!)
    assert [len(b.dots) for b in panel.bars] == [4, 4, 4]
    assert all(b.error_bar_pt is not None and b.error_bar_capped for b in panel.bars)


def test_broken_nonlinear_axis_rejected(tmp_path):
    # Piecewise/broken y-axis ticks (0, 10, 20, 200, 400) fail linear R^2 >= 0.999
    def _draw(page):
        box = (90.0, 90.0, 320.0, 250.0)
        x0, y0, x1, y1 = box
        shape = page.new_shape()
        shape.draw_line((x0, y0), (x0, y1))
        shape.draw_line((x0, y1), (x1, y1))
        shape.finish(color=(0, 0, 0), width=1.0)
        for frac, lbl in [(0.0, "0"), (0.25, "10"), (0.5, "20"), (0.75, "200"), (1.0, "400")]:
            ty = y1 - frac * (y1 - y0)
            page.insert_text((x0 - 28.0, ty + 3.0), lbl, fontsize=8.0)
        for cx in (140.0, 200.0, 260.0):
            for dy in (120.0, 150.0, 180.0):
                shape.draw_circle((cx, dy), 2.5)
                shape.finish(fill=(0.2, 0.2, 0.2), color=(0, 0, 0), width=0.5)
        shape.commit()

    pdf_path = make_pdf(tmp_path, "broken_axis.pdf", _draw)
    with pymupdf.open(pdf_path) as doc:
        panels = v11.extract_panels(doc[0])
    assert panels == []


# ---------------------------------------------------------------------------
# 2. Rule 1: vector_dot_vs_bar_or_errorbar_mismatch (TPs & Negative Controls)
# ---------------------------------------------------------------------------


def test_rule1_tp_bar_mismatch_single_inflated_group(tmp_path):
    groups = [
        [20.0, 24.0, 28.0, 22.0],  # mean 23.5
        [40.0, 45.0, 48.0, 43.0],  # mean 44.0
        [30.0, 35.0, 33.0, 38.0],  # mean 34.0 -> bar inflated to 62.0 (+28% of axis span!)
        [52.0, 58.0, 55.0, 51.0],  # mean 54.0
    ]
    bars = [mean(groups[0]), mean(groups[1]), 62.0, mean(groups[3])]
    errs = [(stdev(g), "up") for g in groups]

    pdf_path = make_pdf(
        tmp_path,
        "tp_bar_mismatch.pdf",
        lambda p: draw_panel(p, groups_data=groups, bar_heights=bars, error_bars=errs),
    )
    hits, stats = v11.scan_pdf(pdf_path)
    assert stats["bar_dot_panels"] == 1
    r1 = [h for h in hits if h["rule"] == "vector_dot_vs_bar_or_errorbar_mismatch"]
    assert len(r1) == 1
    assert r1[0]["subkind"] == "bar_mismatch"
    assert r1[0]["bar_mismatch_groups"] == [2]
    assert r1[0]["max_bar_dev_frac"] > 0.20


def test_rule1_tp_fabricated_errorbar_mismatch(tmp_path):
    groups = [
        [20.0, 30.0, 40.0, 50.0, 35.0],  # SD = 11.18, SEM = 5.0, IQR/2 = 5.0, CI95 = 13.88
        [25.0, 35.0, 45.0, 55.0, 40.0],
        [30.0, 40.0, 50.0, 60.0, 45.0],
    ]
    bars = [mean(g) for g in groups]
    # Fabricated tiny error bars (1.8 data units -> ~2.9 pt) vs SD=11.2, SEM=5.0, IQR/2=5.0, CI95=13.9
    # Wait: make them huge or tiny enough to deviate > 35% from ALL 4 metrics AND > 2pt!
    # SD=11.18, SEM=5.0, IQR/2=5.0, CI95=13.88 -> 26.0 data units deviates > 87% from CI95 and > 130% from SD!
    errs = [(26.0, "up"), (26.0, "up"), (stdev(groups[2]), "up")]

    pdf_path = make_pdf(
        tmp_path,
        "tp_err_mismatch.pdf",
        lambda p: draw_panel(p, y_max=120.0, groups_data=groups, bar_heights=bars, error_bars=errs),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    r1 = [h for h in hits if h["rule"] == "vector_dot_vs_bar_or_errorbar_mismatch"]
    assert len(r1) == 1
    assert r1[0]["subkind"] == "errorbar_mismatch"
    assert r1[0]["errorbar_mismatch_groups"] == [0, 1]


@pytest.mark.parametrize("err_kind", ["sd_up", "sd_both", "sem", "median_iqr", "ci95"])
def test_rule1_negative_controls_legitimate_plots(tmp_path, err_kind):
    groups = [
        [15.0, 22.0, 28.0, 34.0, 19.0],
        [38.0, 44.0, 52.0, 49.0, 61.0],
        [55.0, 63.0, 68.0, 74.0, 59.0],
        [25.0, 31.0, 42.0, 37.0, 29.0],
    ]
    if err_kind == "median_iqr":
        bars = [median(g) for g in groups]
        errs = [((quantiles(g, n=4, method="inclusive")[2] - quantiles(g, n=4, method="inclusive")[0]) / 2.0, "both") for g in groups]
    else:
        bars = [mean(g) for g in groups]
        if err_kind == "sd_up":
            errs = [(stdev(g), "up") for g in groups]
        elif err_kind == "sd_both":
            errs = [(stdev(g), "both") for g in groups]
        elif err_kind == "sem":
            errs = [(stdev(g) / math.sqrt(len(g)), "up") for g in groups]
        else:
            t_c = float(student_t.ppf(0.975, df=len(groups[0]) - 1))
            errs = [(t_c * stdev(g) / math.sqrt(len(g)), "both") for g in groups]

    pdf_path = make_pdf(
        tmp_path,
        f"neg_{err_kind}.pdf",
        lambda p: draw_panel(p, groups_data=groups, bar_heights=bars, error_bars=errs),
    )
    hits, stats = v11.scan_pdf(pdf_path)
    assert stats["bar_dot_panels"] == 1
    assert hits == []


def test_rule1_negative_control_log_scale_axis(tmp_path):
    # On a log-scale y-axis, arithmetic mean of raw data sits far above mean of log-y pixels!
    groups = [
        [2.0, 5.0, 12.0, 80.0],
        [3.0, 10.0, 40.0, 400.0],
        [4.0, 15.0, 50.0, 600.0],
    ]
    bars = [mean(g) for g in groups]  # arithmetic mean plotted on log axis!
    errs = [(stdev(g) * 0.1, "up") for g in groups]

    pdf_path = make_pdf(
        tmp_path,
        "neg_log_scale.pdf",
        lambda p: draw_panel(
            p,
            y_min=1.0,
            y_max=1000.0,
            y_label="Viral titer (log10 PFU)",
            groups_data=groups,
            bar_heights=bars,
            error_bars=errs,
            log_y=True,
        ),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert hits == []


# ---------------------------------------------------------------------------
# 3. Rule 2: vector_dot_exact_symmetric_or_midpoint (TPs & Negative Controls)
# ---------------------------------------------------------------------------


def test_rule2_tp_symmetric_triplets_pure_dotplot(tmp_path):
    # 4 groups of n=3 constructed as (mean - SD, mean, mean + SD) with non-integer continuous values
    groups = [
        [18.37, 29.62, 40.87],
        [33.14, 47.89, 62.64],
        [41.23, 53.71, 66.19],
        [54.68, 71.43, 88.18],
    ]
    pdf_path = make_pdf(
        tmp_path,
        "tp_sym_triplets.pdf",
        lambda p: draw_panel(p, panel_label="c", groups_data=groups),
    )
    hits, stats = v11.scan_pdf(pdf_path)
    assert stats["dot_panels"] == 1
    r2 = [h for h in hits if h["rule"] == "vector_dot_exact_symmetric_or_midpoint"]
    assert len(r2) == 1
    assert r2[0]["matched_groups"] == 4
    assert r2[0]["max_midpoint_err_pt"] < 0.05
    assert r2[0]["p_panel"] < 1e-4


def test_rule2_tp_mirror_symmetric_n5_groups(tmp_path):
    # 4 groups of n=5 with exact mirror symmetry around non-integer centers
    groups = [
        [14.21, 22.85, 29.40, 35.95, 44.59],
        [27.13, 35.61, 46.25, 56.89, 65.37],
        [33.42, 41.18, 52.80, 64.42, 72.18],
        [46.19, 57.03, 66.70, 76.37, 87.21],
    ]
    pdf_path = make_pdf(
        tmp_path,
        "tp_sym_n5.pdf",
        lambda p: draw_panel(p, groups_data=groups),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    r2 = [h for h in hits if h["rule"] == "vector_dot_exact_symmetric_or_midpoint"]
    assert len(r2) == 1
    assert r2[0]["matched_groups"] == 4


def test_rule2_negative_control_integer_quantized_dots(tmp_path):
    # Integer clinical scores on a 0..10 axis naturally form exact midpoint triplets!
    groups = [
        [1.0, 2.0, 3.0],
        [2.0, 4.0, 6.0],
        [3.0, 5.0, 7.0],
        [4.0, 6.0, 8.0],
        [5.0, 7.0, 9.0],
    ]
    pdf_path = make_pdf(
        tmp_path,
        "neg_integer_quantized.pdf",
        lambda p: draw_panel(p, y_min=0.0, y_max=10.0, groups_data=groups),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_exact_symmetric_or_midpoint"] == []


def test_rule2_negative_control_tiny_clusters(tmp_path):
    # Span of 2.0 data units on 0..100 axis (160pt height) -> 3.2 pt (< 5 pt floor)
    groups = [
        [20.11, 21.11, 22.11],
        [35.23, 36.23, 37.23],
        [50.37, 51.37, 52.37],
        [65.49, 66.49, 67.49],
    ]
    pdf_path = make_pdf(
        tmp_path,
        "neg_tiny_clusters.pdf",
        lambda p: draw_panel(p, groups_data=groups),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_exact_symmetric_or_midpoint"] == []


def test_rule2_negative_control_point_range_glyph(tmp_path):
    # 3 vertically aligned circles joined by a stem (mean + circular error-bar caps), NOT 3 replicates
    groups = [
        [18.37, 29.62, 40.87],
        [33.14, 47.89, 62.64],
        [41.23, 53.71, 66.19],
        [54.68, 71.43, 88.18],
    ]
    pdf_path = make_pdf(
        tmp_path,
        "neg_point_range.pdf",
        lambda p: draw_panel(p, groups_data=groups, point_range_stems=True),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_exact_symmetric_or_midpoint"] == []


def test_rule2_negative_control_random_continuous_triplicates(tmp_path):
    rng = np.random.default_rng(42)
    groups = [
        sorted(rng.uniform(15.0 + 10.0 * i, 45.0 + 10.0 * i, 3).tolist())
        for i in range(5)
    ]
    pdf_path = make_pdf(
        tmp_path,
        "neg_random_triplicates.pdf",
        lambda p: draw_panel(p, groups_data=groups),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_exact_symmetric_or_midpoint"] == []


# ---------------------------------------------------------------------------
# 4. Rule 3: vector_dot_phantom_pvalue (TPs & Negative Controls)
# ---------------------------------------------------------------------------


def test_rule3_tp_phantom_stars_and_numeric_pvalue(tmp_path):
    # Nearly identical overlapping groups (means ~42 vs ~43, huge overlap -> all 4 tests p > 0.5)
    groups = [
        [28.5, 36.2, 41.8, 46.1, 52.4, 58.0],
        [29.1, 35.8, 43.0, 45.4, 53.2, 57.5],
        [68.0, 74.2, 79.1, 82.3, 85.0, 88.4],
    ]
    bars = [mean(g) for g in groups]
    errs = [(stdev(g), "up") for g in groups]
    brackets = [
        (0, 1, 78.0, "***"),       # PHANTOM! overlapping groups claimed p < 0.001
        (0, 2, 95.0, "P < 0.001"), # LEGITIMATE! huge separation
    ]
    pdf_path = make_pdf(
        tmp_path,
        "tp_phantom_p.pdf",
        lambda p: draw_panel(
            p,
            y_max=110.0,
            groups_data=groups,
            bar_heights=bars,
            error_bars=errs,
            brackets=brackets,
        ),
    )
    hits, stats = v11.scan_pdf(pdf_path)
    assert stats["brackets"] == 2
    r3 = [h for h in hits if h["rule"] == "vector_dot_phantom_pvalue"]
    assert len(r3) == 1
    assert r3[0]["bracket"]["group_i"] == 0
    assert r3[0]["bracket"]["group_j"] == 1
    assert r3[0]["bracket"]["raw_label"] == "***"
    assert r3[0]["min_recomputed_p"] >= 0.50


def test_rule3_tp_numeric_p_unequal_n(tmp_path):
    groups = [
        [25.0, 32.0, 40.0, 48.0, 55.0],
        [26.0, 31.0, 39.0, 44.0, 49.0, 54.0, 58.0],
    ]
    brackets = [(0, 1, 75.0, "p = 0.003")]
    pdf_path = make_pdf(
        tmp_path,
        "tp_phantom_numeric.pdf",
        lambda p: draw_panel(p, groups_data=groups, brackets=brackets),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    r3 = [h for h in hits if h["rule"] == "vector_dot_phantom_pvalue"]
    assert len(r3) == 1
    assert r3[0]["recomputed_p"]["paired_t"] is None
    assert r3[0]["min_recomputed_p"] >= 0.50


def test_rule3_negative_control_borderline_pvalue(tmp_path):
    # Recomputed Student/Welch/MWU p is ~0.07 (borderline, < 0.15) -> MUST NOT FLAG!
    groups = [
        [30.0, 34.0, 38.0, 42.0, 46.0],
        [40.0, 44.0, 48.0, 52.0, 56.0],
    ]
    brackets = [(0, 1, 75.0, "**")]
    pdf_path = make_pdf(
        tmp_path,
        "neg_borderline_p.pdf",
        lambda p: draw_panel(p, groups_data=groups, brackets=brackets),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_phantom_pvalue"] == []


def test_rule3_negative_control_paired_before_after_shift(tmp_path):
    # Huge between-subject variance so unpaired t / Welch / MWU all yield p > 0.70,
    # YET every subject consistently increased by +3.5 (rank-paired t yields p < 0.0001)!
    groups = [
        [10.0, 25.0, 40.0, 55.0, 70.0],
        [13.4, 28.6, 43.5, 58.3, 73.7],
    ]
    brackets = [(0, 1, 88.0, "***")]
    pdf_path = make_pdf(
        tmp_path,
        "neg_paired_shift.pdf",
        lambda p: draw_panel(p, groups_data=groups, brackets=brackets),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_phantom_pvalue"] == []


def test_rule3_negative_control_single_star_and_ns(tmp_path):
    # Identical distributions, but labels are "*" (p < 0.05, NOT < 0.01) or "ns" -> MUST NOT FLAG!
    groups = [
        [25.0, 35.0, 45.0, 55.0],
        [26.0, 34.0, 46.0, 54.0],
        [27.0, 36.0, 44.0, 53.0],
    ]
    brackets = [
        (0, 1, 72.0, "*"),
        (1, 2, 86.0, "ns"),
    ]
    pdf_path = make_pdf(
        tmp_path,
        "neg_single_star_ns.pdf",
        lambda p: draw_panel(p, groups_data=groups, brackets=brackets),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_phantom_pvalue"] == []


def test_rule1_negative_control_superscript_pow10_log_axis(tmp_path):
    """Regression test: 10^5..10^10 superscript y-ticks glued by get_text('words') into '105'..'1010'."""
    def _draw(page):
        x0, y0, x1, y1 = 90.0, 90.0, 320.0, 250.0
        fh = y1 - y0
        shape = page.new_shape()
        shape.draw_line((x0, y0), (x0, y1))
        shape.draw_line((x0, y1), (x1, y1))
        shape.finish(color=(0, 0, 0), width=1.0)
        # Render "10" at fontsize 8 and exponent at fontsize 5.5 slightly raised
        for idx, exp in enumerate((5, 6, 7, 8, 9, 10)):
            ty = y1 - (idx / 5.0) * fh
            page.insert_text((x0 - 24.0, ty + 3.0), "10", fontsize=8.0)
            page.insert_text((x0 - 15.0, ty - 0.5), str(exp), fontsize=5.5)
        for i, cx in enumerate((135.0, 195.0, 255.0)):
            bar_top = y1 - (0.35 + 0.12 * i) * fh
            shape.draw_rect(pymupdf.Rect(cx - 12.0, bar_top, cx + 12.0, y1))
            shape.finish(fill=(0.8, 0.85, 0.9), color=(0, 0, 0), width=0.8)
            for dy in (bar_top - 22.0, bar_top + 6.0, bar_top + 14.0):
                shape.draw_circle((cx, dy), 2.5)
                shape.finish(fill=(0, 0, 0), color=(0, 0, 0), width=0.5)
        shape.commit()

    pdf_path = make_pdf(tmp_path, "neg_superscript_pow10.pdf", _draw)
    with pymupdf.open(pdf_path) as doc:
        panels = v11.extract_panels(doc[0])
    assert panels == []


def test_rule1_negative_control_inframe_legend_above_bars(tmp_path):
    """Regression test: legend color swatches + text in top-left above bars must not pollute dots."""
    groups = [
        [20.0, 25.0, 30.0],
        [28.0, 33.0, 38.0],
        [45.0, 50.0, 55.0],
    ]
    bars = [mean(g) for g in groups]
    errs = [(stdev(g), "up") for g in groups]

    def _draw(page):
        meta = draw_panel(page, groups_data=groups, bar_heights=bars, error_bars=errs)
        # Draw legend swatches directly above bar 0 and bar 1
        cx0 = meta["group_cxs"][0]
        shape = page.new_shape()
        for k, name in enumerate(("WT control", "KO mutant", "Rescue")):
            ly = 104.0 + 11.0 * k
            shape.draw_rect(pymupdf.Rect(cx0 - 3.0, ly - 3.0, cx0 + 3.0, ly + 3.0))
            shape.finish(fill=(0.2 * k, 0.4, 0.7), color=(0, 0, 0), width=0.6)
            page.insert_text((cx0 + 7.0, ly + 2.5), name, fontsize=7.5)
        shape.commit()

    pdf_path = make_pdf(tmp_path, "neg_inframe_legend.pdf", _draw)
    hits, stats = v11.scan_pdf(pdf_path)
    assert stats["bar_dot_panels"] == 1
    assert hits == []


def test_rule2_negative_control_hatched_arithmetic_ladder(tmp_path):
    """Regression test: evenly-spaced hatched bar stripes (arithmetic ladder) must not flag Rule 2."""
    groups = [
        [10.2 + 5.18 * k for k in range(10)],
        [12.4 + 5.18 * k for k in range(10)],
        [15.1 + 5.18 * k for k in range(11)],
        [17.8 + 5.18 * k for k in range(11)],
    ]
    # Slightly clip last value like a bar boundary
    groups[0][-1] -= 0.4
    groups[2][-1] -= 0.3
    pdf_path = make_pdf(
        tmp_path,
        "neg_hatched_ladder.pdf",
        lambda p: draw_panel(p, groups_data=groups),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_exact_symmetric_or_midpoint"] == []


def test_rule3_negative_control_forked_nested_bracket(tmp_path):
    """Regression test: lower sub-bar of a forked bracket (group 0 vs {group 1, group 2}) must not inherit '****'."""
    groups = [
        [20.0, 22.0, 25.0, 27.0, 23.0],  # low group (legitimately **** vs groups 1 & 2)
        [52.0, 56.0, 54.0, 58.0, 55.0],  # high group 1
        [51.0, 55.0, 57.0, 53.0, 54.0],  # high group 2 (nearly identical to group 1!)
    ]
    bars = [mean(g) for g in groups]
    errs = [(stdev(g), "up") for g in groups]

    def _draw(page):
        meta = draw_panel(page, y_max=100.0, groups_data=groups, bar_heights=bars, error_bars=errs)
        c0, c1, c2 = meta["group_cxs"]
        mid12 = 0.5 * (c1 + c2)
        shape = page.new_shape()
        # Lower sub-bar joining group 1 and group 2, with upward fork stem to upper bracket
        y_sub = 250.0 - 0.68 * 160.0
        y_top = 250.0 - 0.78 * 160.0
        shape.draw_line((c1, y_sub), (c2, y_sub))
        shape.draw_line((mid12, y_sub), (mid12, y_top))
        shape.draw_line((c0, y_top), (mid12, y_top))
        shape.draw_line((c0, y_top), (c0, y_top + 18.0))
        shape.finish(color=(0, 0, 0), width=0.9)
        page.insert_text((0.5 * (c0 + mid12) - 8.0, y_top - 3.0), "****", fontsize=8.0)
        shape.commit()

    pdf_path = make_pdf(tmp_path, "neg_forked_bracket.pdf", _draw)
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_phantom_pvalue"] == []


def test_rule3_negative_control_separated_single_stars_and_line_curve(tmp_path):
    """Regression test: flat curve segment passing through dots + widely separated single '*' must not merge to '**'."""
    groups = [
        [24.0, 27.0, 32.0],
        [25.0, 28.0, 32.0],
        [26.0, 29.0, 31.5],
    ]

    def _draw(page):
        meta = draw_panel(page, y_max=40.0, groups_data=groups)
        c0, c1, c2 = meta["group_cxs"]
        y_line = 250.0 - (32.0 / 40.0) * 160.0
        shape = page.new_shape()
        # Horizontal line connecting top dot of group 0 to top dot of group 1
        shape.draw_line((c0, y_line), (c1, y_line))
        shape.finish(color=(0.9, 0.5, 0.1), width=1.0)
        # Widely separated single '*' stars above group 0 and group 1
        page.insert_text((c0 - 2.0, y_line - 6.0), "*", fontsize=8.0)
        page.insert_text((c1 - 2.0, y_line - 6.0), "*", fontsize=8.0)
        shape.commit()

    pdf_path = make_pdf(tmp_path, "neg_line_curve_stars.pdf", _draw)
    hits, _ = v11.scan_pdf(pdf_path)
    assert [h for h in hits if h["rule"] == "vector_dot_phantom_pvalue"] == []


# ---------------------------------------------------------------------------
# 5. Integration & CLI Summary Helpers
# ---------------------------------------------------------------------------


def test_scan_paper_and_hit_summary(tmp_path):
    groups = [
        [18.37, 29.62, 40.87],
        [33.14, 47.89, 62.64],
        [41.23, 53.71, 66.19],
        [54.68, 71.43, 88.18],
    ]
    pdf_path = make_pdf(
        tmp_path,
        "paper_fig.pdf",
        lambda p: draw_panel(p, panel_label="d", groups_data=groups),
    )
    hits = v11.scan_paper([pdf_path, tmp_path / "ignore.txt"])
    assert len(hits) == 1
    summary = runner.hit_summary(hits[0])
    assert "p.1 panel d" in summary
    assert "4/4" in summary


def test_insert_hits_advisory_lock_and_dedup(tmp_path):
    """Verify DB insert uses pg_advisory_xact_lock(99001), batch_v11/*, status='new', and deduplicates."""
    groups = [
        [20.0, 24.0, 28.0, 22.0],
        [40.0, 45.0, 48.0, 43.0],
        [30.0, 35.0, 33.0, 38.0],
        [52.0, 58.0, 55.0, 51.0],
    ]
    bars = [mean(groups[0]), mean(groups[1]), 62.0, mean(groups[3])]
    errs = [(stdev(g), "up") for g in groups]
    pdf_path = make_pdf(
        tmp_path,
        "insert_test.pdf",
        lambda p: draw_panel(p, groups_data=groups, bar_heights=bars, error_bars=errs),
    )
    hits, _ = v11.scan_pdf(pdf_path)
    assert len(hits) == 1

    class _FakeRes:
        def __init__(self, row=None):
            self._row = row

        def fetchone(self):
            return self._row

    class _FakeTx:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class _FakeDB:
        def __init__(self):
            self.sqls = []
            self.rows = []

        def transaction(self):
            return _FakeTx()

        def execute(self, sql, params=None):
            self.sqls.append((sql, params))
            if "COALESCE(MAX(id)" in sql:
                return _FakeRes({"id": 500 + len(self.rows)})
            if "SELECT id FROM scanner_hits" in sql:
                paper_id, scanner, fp = params
                for r in self.rows:
                    if r["paper_id"] == paper_id and r["scanner_name"] == scanner and r["fp"] == fp:
                        return _FakeRes({"id": r["id"]})
                return _FakeRes(None)
            if "INSERT INTO scanner_hits" in sql:
                hid, pid, scanner, score, summary, evidence_jsonb = params
                ev = evidence_jsonb.obj
                self.rows.append(
                    {
                        "id": hid,
                        "paper_id": pid,
                        "scanner_name": scanner,
                        "score": score,
                        "summary": summary,
                        "evidence": ev,
                        "fp": ev["fingerprint"],
                    }
                )
            return _FakeRes(None)

    db = _FakeDB()
    paper = {"pmcid": "PMC9999999", "predicted_grade": "S", "journal": "Nature", "year": 2019, "citations": 500, "title": "Synthetic"}
    ids1 = runner.insert_hits(db, paper, hits)
    ids2 = runner.insert_hits(db, paper, hits)  # exact duplicate must be skipped
    assert ids1 == [500]
    assert ids2 == []
    assert any("pg_advisory_xact_lock(99001)" in sql for sql, _ in db.sqls)
    assert db.rows[0]["scanner_name"] == "batch_v11/vector_dot_vs_bar_or_errorbar_mismatch"
    ev = db.rows[0]["evidence"]
    assert ev["page"] == 1
    assert len(ev["panel_bbox"]) == 4
    assert len(ev["groups"]) == 4
    assert "dot_ys_pt" in ev["groups"][0] and "bar_bbox" in ev["groups"][0]

