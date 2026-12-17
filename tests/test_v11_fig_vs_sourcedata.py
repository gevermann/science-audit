"""Comprehensive unit tests for Pillar 1 (batch_v11): Source-Data-vs-Published-Figure detector.

Uses synthetic PyMuPDF vector bar/scatter/error-bar/p-value PDFs, synthetic openpyxl
Source Data workbooks (.xlsx), and JATS XML captions to verify all true-positive rules
and negative controls.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import openpyxl
import pymupdf
import pytest

from batch_scanner.detectors import figure_vs_sourcedata as fvs
from scripts import run_v11_fig_vs_sourcedata as runner


# ---------------------------------------------------------------------------
# Synthetic PDF + Source Data + JATS XML Builders
# ---------------------------------------------------------------------------


def _build_vector_bar_pdf(
    pdf_path: Path,
    *,
    fig_caption: str = "Fig. 1 | Synthetic vector benchmark.",
    panel_letter: str = "b",
    ticks: list[float] = (0, 20, 40, 60, 80, 100),
    log_scale: bool = False,
    group_labels: list[str] = ("Ctrl", "DrugA", "DrugB", "DrugC"),
    bar_heights: list[float] = (20.0, 40.0, 60.0, 80.0),
    error_bars: list[float] | None = None,
    two_sided_eb: bool = True,
    scatter_dots: list[list[tuple[float, float]]] | None = None,  # list of (dx_offset, data_val) per group
    brackets: list[tuple[int, int, str, float]] | None = None,  # (idx_a, idx_b, label, y_data_level)
    jitter_tick_y: list[float] | None = None,  # optional noise to break R²
) -> Path:
    """Create a realistic vector bar/scatter plot PDF using PyMuPDF."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    shape = page.new_shape()

    spine_x = 120.0
    x_end = 420.0
    y_top = 120.0
    y_bot = 320.0

    t_vals = list(ticks)
    if log_scale:
        f_min = math.log10(min(t_vals))
        f_max = math.log10(max(t_vals))

        def val_to_y(v: float) -> float:
            return y_bot - (math.log10(v) - f_min) / (f_max - f_min) * (y_bot - y_top)

    else:
        v_min = min(t_vals)
        v_max = max(t_vals)

        def val_to_y(v: float) -> float:
            return y_bot - (v - v_min) / (v_max - v_min) * (y_bot - y_top)

    y_zero = val_to_y(0.0) if (not log_scale and min(t_vals) <= 0 <= max(t_vals)) else y_bot

    # Panel letter (bold, upper-left)
    page.insert_text((spine_x - 38.0, y_top - 22.0), panel_letter, fontsize=11.0, fontname="hebo")

    # Y-axis & X-axis spines
    shape.draw_line((spine_x, y_top), (spine_x, y_bot))
    shape.finish(color=(0, 0, 0), width=1.0, closePath=False)
    shape.draw_line((spine_x, y_zero), (x_end, y_zero))
    shape.finish(color=(0, 0, 0), width=1.0, closePath=False)

    # Tick marks & right-aligned labels
    for i, tv in enumerate(t_vals):
        yt = val_to_y(tv)
        if jitter_tick_y is not None and i < len(jitter_tick_y):
            yt += jitter_tick_y[i]
        shape.draw_line((spine_x - 4.0, yt), (spine_x, yt))
        shape.finish(color=(0, 0, 0), width=0.8, closePath=False)
        lbl = f"{int(tv)}" if tv == int(tv) else f"{tv:g}"
        w_est = len(lbl) * 4.2
        page.insert_text((spine_x - 8.0 - w_est, yt + 2.5), lbl, fontsize=7.5, fontname="helv")

    # Bars
    n_g = len(group_labels)
    spacing = (x_end - spine_x - 30.0) / max(n_g, 1)
    bar_w = min(28.0, 0.52 * spacing)
    centers = [spine_x + 25.0 + (i + 0.5) * spacing for i in range(n_g)]

    for i, (cx, bh, glbl) in enumerate(zip(centers, bar_heights, group_labels)):
        yb = val_to_y(bh)
        rect = pymupdf.Rect(cx - bar_w / 2.0, min(yb, y_zero), cx + bar_w / 2.0, max(yb, y_zero))
        shape.draw_rect(rect)
        shape.finish(color=(0, 0, 0), fill=(0.35, 0.55, 0.85), width=0.8)

        # X-axis label
        lw = len(glbl) * 4.0
        page.insert_text((cx - lw / 2.0, y_zero + 14.0), glbl, fontsize=7.5, fontname="helv")

        # Error bar
        if error_bars is not None and i < len(error_bars) and error_bars[i] > 0:
            eb = error_bars[i]
            y_hi = val_to_y(bh + eb)
            y_lo = val_to_y(max(bh - eb, min(t_vals) if log_scale else bh - eb)) if two_sided_eb else yb
            shape.draw_line((cx, y_hi), (cx, y_lo))
            shape.finish(color=(0, 0, 0), width=0.9, closePath=False)
            shape.draw_line((cx - 4.0, y_hi), (cx + 4.0, y_hi))
            shape.finish(color=(0, 0, 0), width=0.9, closePath=False)
            if two_sided_eb:
                shape.draw_line((cx - 4.0, y_lo), (cx + 4.0, y_lo))
                shape.finish(color=(0, 0, 0), width=0.9, closePath=False)

        # Scatter dots (drawn as both filled circle + stroked circle, like real Prism/Illustrator PDFs!)
        if scatter_dots is not None and i < len(scatter_dots):
            for dx, dv in scatter_dots[i]:
                yd = val_to_y(dv)
                shape.draw_circle((cx + dx, yd), 2.0)
                shape.finish(fill=(0.1, 0.1, 0.1), color=None)
                shape.draw_circle((cx + dx, yd), 2.0)
                shape.finish(fill=None, color=(1.0, 1.0, 1.0), width=0.4)

    # Significance brackets & text annotations
    if brackets:
        for ia, ib, text, y_data_lvl in brackets:
            by = val_to_y(y_data_lvl)
            x0, x1 = centers[ia], centers[ib]
            shape.draw_line((x0, by + 4.0), (x0, by))
            shape.draw_line((x0, by), (x1, by))
            shape.draw_line((x1, by), (x1, by + 4.0))
            shape.finish(color=(0, 0, 0), width=0.8, closePath=False)
            tw = len(text) * 3.8
            page.insert_text((0.5 * (x0 + x1) - tw / 2.0, by - 3.5), text, fontsize=7.5, fontname="helv")

    shape.commit()

    # Figure caption below plot
    page.insert_text((72.0, y_bot + 60.0), fig_caption, fontsize=8.5, fontname="helv")

    doc.save(str(pdf_path))
    doc.close()
    return pdf_path


def _build_source_data_xlsx(
    xlsx_path: Path,
    sheets: dict[str, dict[str, list[float]]],
    *,
    row_oriented: bool = False,
    add_summary_formulas: bool = False,
) -> Path:
    """Create a synthetic openpyxl Source Data workbook."""
    wb = openpyxl.Workbook()
    first = True
    for sheet_name, groups in sheets.items():
        ws = wb.active if first else wb.create_sheet(sheet_name)
        ws.title = sheet_name
        first = False

        if not row_oriented:
            labels = list(groups.keys())
            ws.append(labels)
            max_n = max(len(v) for v in groups.values())
            for r in range(max_n):
                ws.append([groups[lbl][r] if r < len(groups[lbl]) else None for lbl in labels])
            if add_summary_formulas:
                ws.append(["Mean"] + [f"=AVERAGE({openpyxl.utils.get_column_letter(i+1)}2:{openpyxl.utils.get_column_letter(i+1)}{max_n+1})" for i in range(1, len(labels))])
        else:
            max_n = max(len(v) for v in groups.values())
            hdr = [""] + [f"set{i+1}" for i in range(max_n)]
            if add_summary_formulas:
                hdr += ["average", "stdev"]
            ws.append(hdr)
            for r_idx, (lbl, vals) in enumerate(groups.items(), start=2):
                row = [lbl] + list(vals) + [None] * (max_n - len(vals))
                if add_summary_formulas:
                    end_col = openpyxl.utils.get_column_letter(1 + max_n)
                    row += [f"=AVERAGE(B{r_idx}:{end_col}{r_idx})", f"=STDEV(B{r_idx}:{end_col}{r_idx})"]
                ws.append(row)

    wb.save(str(xlsx_path))
    return xlsx_path


def _build_jats_xml(xml_path: Path, fig_label: str, caption_text: str) -> Path:
    xml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<article>
  <body>
    <fig id="Fig1">
      <label>{fig_label}</label>
      <caption><p>{caption_text}</p></caption>
    </fig>
  </body>
</article>
"""
    xml_path.write_text(xml_str, encoding="utf-8")
    return xml_path


# ---------------------------------------------------------------------------
# TRUE POSITIVE TESTS
# ---------------------------------------------------------------------------


def test_phantom_significance_stars_and_exact_p_ge_010(tmp_path: Path):
    """Printed '*' and 'P = 0.004' between two groups whose Source Data yields p >= 0.40 on ALL tests."""
    groups = {
        "Ctrl": [48.0, 52.0, 45.0, 55.0, 50.0, 49.0],  # mean=49.83
        "Treat": [54.0, 47.0, 53.0, 48.0, 56.0, 50.0],  # mean=51.33, unpaired -> ALL tests p > 0.45!
        "PosCtrl": [82.0, 85.0, 79.0, 88.0, 84.0, 80.0],  # mean=83.0
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="b",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sds,
        brackets=[(0, 1, "P = 0.004", 72.0), (0, 2, "***", 94.0)],
    )
    xlsx = _build_source_data_xlsx(tmp_path / "source_data.xlsx", {"Fig. 1b": groups})
    xml = _build_jats_xml(tmp_path / "article.xml", "Fig. 1", "(b) Data represent mean ± SD (n = 6).")

    hits = fvs.scan_paper([pdf], [xlsx], [xml])
    phantom = [h for h in hits if h["rule"] == "fig_vs_sd_phantom_significance"]
    assert len(phantom) == 1
    hit = phantom[0]
    assert hit["group_a"]["label"] == "Ctrl"
    assert hit["group_b"]["label"] == "Treat"
    assert hit["min_p"] >= 0.10
    assert hit["axis_calibration"]["r2"] >= 0.999
    assert hit["trigger"] == "all_tests_ge_0.10"
    # Verify genuine '***' bracket (Ctrl vs PosCtrl) did NOT trigger!
    assert all(h["group_b"]["label"] != "PosCtrl" for h in phantom)


def test_phantom_significance_exact_p_gt_3x_crossing_005(tmp_path: Path):
    """Printed exact p = 0.008 where ALL tests give p ~ 0.075 (> 3x and crossing 0.05)."""
    # Choose two groups whose Student/Welch/MWU/paired/log p-values are all in [0.06, 0.14]
    groups = {
        "WT": [40.0, 46.0, 38.0, 44.0, 42.0, 45.0],
        "KO": [52.0, 44.0, 50.0, 41.0, 48.0, 46.0],
    }
    tests = fvs.compute_all_two_group_tests(groups["WT"], groups["KO"])
    assert 0.05 < min(tests.values()) < 0.15

    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]
    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="c",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sds,
        brackets=[(0, 1, "p = 0.008", 70.0)],
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Figure 1c": groups})

    hits = fvs.scan_paper([pdf], [xlsx])
    phantom = [h for h in hits if h["rule"] == "fig_vs_sd_phantom_significance"]
    assert len(phantom) == 1
    assert phantom[0]["p_ratio"] > 3.0
    assert phantom[0]["min_p"] > 0.05


def test_sd_vs_sem_swap_caption_claims_sd_plots_sem(tmp_path: Path):
    """Bar heights match Source Data means (<1%), caption claims SD, but error bars equal SEM (n=9)."""
    groups = {
        "G1": [15, 22, 28, 31, 35, 38, 42, 46, 53],  # n=9, sd~11.8, sem~3.93
        "G2": [25, 34, 41, 45, 50, 54, 58, 63, 71],
        "G3": [35, 44, 52, 57, 61, 65, 70, 76, 84],
        "G4": [40, 49, 58, 63, 68, 72, 77, 83, 91],
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sems = [float(np.std(v, ddof=1) / math.sqrt(len(v))) for v in groups.values()]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="a",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sems,  # Plotted SEM!
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1a": groups})
    xml = _build_jats_xml(
        tmp_path / "article.xml",
        "Fig. 1",
        "Bars show mean ± SD across n = 9 biological replicates per group.",
    )

    hits = fvs.scan_paper([pdf], [xlsx], [xml])
    swaps = [h for h in hits if h["rule"] == "fig_vs_sd_sd_sem_or_bar_mismatch"]
    assert len(swaps) == 1
    assert swaps[0]["subtype"] == "sd_sem_swap"
    assert swaps[0]["caption_claim"] == "SD"
    assert swaps[0]["plotted_metric"] == "SEM"
    assert len(swaps[0]["measured_vs_computed"]) == 4


def test_sd_vs_sem_swap_caption_claims_sem_plots_sd(tmp_path: Path):
    """Reverse swap: caption explicitly claims SEM, while plotted error bars match SD (n=9)."""
    groups = {
        "G1": [18, 22, 25, 28, 30, 32, 35, 38, 42],
        "G2": [28, 33, 37, 40, 44, 47, 50, 54, 59],
        "G3": [38, 43, 47, 51, 55, 59, 63, 67, 72],
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="b",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sds,  # Plotted SD!
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1b": groups})
    xml = _build_jats_xml(
        tmp_path / "article.xml",
        "Fig. 1",
        "Error bars represent SEM (n = 9 per group).",
    )

    hits = fvs.scan_paper([pdf], [xlsx], [xml])
    swaps = [h for h in hits if h["rule"] == "fig_vs_sd_sd_sem_or_bar_mismatch"]
    assert len(swaps) == 1
    assert swaps[0]["subtype"] == "sd_sem_swap"
    assert swaps[0]["caption_claim"] == "SEM"
    assert swaps[0]["plotted_metric"] == "SD"


def test_single_bar_outlier_deletion_mismatch(tmp_path: Path):
    """3 sibling bars match Source Data means < 2%, while 1 bar diverges by > 25% (manual edit / outlier drop)."""
    groups = {
        "Ctrl": [24.0, 26.0, 25.0, 25.5, 24.5],  # mean=25.0
        "Dose1": [44.0, 46.0, 45.0, 45.5, 44.5],  # mean=45.0
        "Dose2": [64.0, 66.0, 65.0, 65.5, 64.5],  # mean=65.0
        "Dose3": [50.0, 52.0, 48.0, 51.0, 49.0],  # mean=50.0, but PDF plots 78.0 (+56%!)
    }
    plotted_bars = [25.0, 45.0, 65.0, 78.0]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="d",
        group_labels=list(groups.keys()),
        bar_heights=plotted_bars,
        error_bars=sds,
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1d": groups})

    hits = fvs.scan_paper([pdf], [xlsx])
    bar_hits = [h for h in hits if h["rule"] == "fig_vs_sd_sd_sem_or_bar_mismatch"]
    assert len(bar_hits) == 1
    assert bar_hits[0]["subtype"] == "selective_bar_mismatch"
    div = bar_hits[0]["measured_vs_computed"]["diverging_bars"]
    assert len(div) == 1
    assert div[0]["group"] == "Dose3"
    assert div[0]["rel_err"] > 0.50


def test_selective_errorbar_mismatch(tmp_path: Path):
    """All 4 bar heights match < 1% and 3 error bars match SD < 1%, while 1 error bar is shrunk by 50%."""
    groups = {
        "G1": [15, 25, 30, 35, 45],  # mean=30, sd=11.18
        "G2": [25, 35, 40, 45, 55],  # mean=40, sd=11.18
        "G3": [35, 45, 50, 55, 65],  # mean=50, sd=11.18
        "G4": [45, 55, 60, 65, 75],  # mean=60, sd=11.18 -> PDF plots 3.0!
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]
    plotted_ebs = [sds[0], sds[1], sds[2], 2.8]  # 75% smaller error bar on G4 (and not SEM=5.0 either!)

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="b",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=plotted_ebs,
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1b": groups})

    hits = fvs.scan_paper([pdf], [xlsx])
    eb_hits = [h for h in hits if h["rule"] == "fig_vs_sd_sd_sem_or_bar_mismatch"]
    assert len(eb_hits) == 1
    assert eb_hits[0]["subtype"] == "selective_errorbar_mismatch"
    assert eb_hits[0]["measured_vs_computed"]["diverging_error_bars"][0]["group"] == "G4"


def test_sample_count_mismatch_scatter_dots(tmp_path: Path):
    """Source Data has n=8 replicates per group across 3 groups, while PDF plots only 5 jittered dots each."""
    groups = {
        "Ctrl": [18, 20, 22, 24, 26, 28, 30, 32],
        "Low": [38, 40, 42, 44, 46, 48, 50, 52],
        "High": [62, 64, 66, 68, 70, 72, 74, 76],
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]
    # Only plot 5 jittered dots per group instead of 8!
    dots = [
        [(-5.0, 20.0), (-2.5, 22.0), (0.0, 25.0), (2.5, 28.0), (5.0, 30.0)],
        [(-5.0, 40.0), (-2.5, 42.0), (0.0, 45.0), (2.5, 48.0), (5.0, 50.0)],
        [(-5.0, 64.0), (-2.5, 66.0), (0.0, 69.0), (2.5, 72.0), (5.0, 74.0)],
    ]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="e",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sds,
        scatter_dots=dots,
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1e": groups})
    xml = _build_jats_xml(tmp_path / "article.xml", "Fig. 1", "(e) Mean ± SD, n = 8 mice per group.")

    hits = fvs.scan_paper([pdf], [xlsx], [xml])
    cnt_hits = [h for h in hits if h["rule"] == "fig_vs_sd_sample_count_mismatch"]
    assert len(cnt_hits) == 1
    assert len(cnt_hits[0]["measured_vs_computed"]) == 3
    assert all(m["pdf_dot_count"] == 5 and m["sd_row_count"] == 8 for m in cnt_hits[0]["measured_vs_computed"])


def test_row_oriented_source_data_with_formulas(tmp_path: Path):
    """Row-oriented Source Data with explicit =AVERAGE / =STDEV columns is parsed accurately."""
    groups = {
        "Control": [30.0, 35.0, 25.0, 32.0, 28.0],
        "Compound": [36.0, 27.0, 33.0, 29.0, 31.0],  # mixed signs -> ALL tests p > 0.55!
        "Positive": [75.0, 78.0, 72.0, 80.0, 76.0],
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="b",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sds,
        brackets=[(0, 1, "**", 55.0)],
    )
    xlsx = _build_source_data_xlsx(
        tmp_path / "sd.xlsx",
        {"Fig. 1b": groups},
        row_oriented=True,
        add_summary_formulas=True,
    )

    hits = fvs.scan_paper([pdf], [xlsx])
    phantom = [h for h in hits if h["rule"] == "fig_vs_sd_phantom_significance"]
    assert len(phantom) == 1
    assert phantom[0]["min_p"] >= 0.50


# ---------------------------------------------------------------------------
# NEGATIVE CONTROL TESTS (MUST PRODUCE ZERO FALSE POSITIVES!)
# ---------------------------------------------------------------------------


def test_negative_matching_bars_sd_scatter_and_valid_p(tmp_path: Path):
    """Completely honest bar + SD + scatter + significant p plot must produce 0 hits."""
    groups = {
        "Ctrl": [20.0, 23.0, 25.0, 27.0, 30.0],
        "Drug1": [45.0, 48.0, 50.0, 52.0, 55.0],
        "Drug2": [70.0, 73.0, 75.0, 77.0, 80.0],
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]
    dots = [[((j - 2) * 3.0, v) for j, v in enumerate(vals)] for vals in groups.values()]
    p_01 = fvs.compute_all_two_group_tests(groups["Ctrl"], groups["Drug1"])["student_t"]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="a",
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sds,
        scatter_dots=dots,
        brackets=[(0, 1, f"P = {p_01:.4f}", 68.0), (0, 2, "***", 92.0)],
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1a": groups})
    xml = _build_jats_xml(tmp_path / "article.xml", "Fig. 1", "Bars show mean ± SD (n = 5).")

    hits = fvs.scan_paper([pdf], [xlsx], [xml])
    assert hits == []


def test_negative_log_scale_bars_and_error_bars(tmp_path: Path):
    """Log10 y-axis (1, 10, 100, 1000) with matching bars and SDs produces 0 hits."""
    groups = {
        "G1": [8.0, 10.0, 11.0, 12.0, 9.0],  # mean=10
        "G2": [80.0, 95.0, 105.0, 115.0, 105.0],  # mean=100
        "G3": [420.0, 480.0, 510.0, 540.0, 550.0],  # mean=500
    }
    means = [float(np.mean(v)) for v in groups.values()]
    sds = [float(np.std(v, ddof=1)) for v in groups.values()]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="b",
        ticks=[1, 10, 100, 1000],
        log_scale=True,
        group_labels=list(groups.keys()),
        bar_heights=means,
        error_bars=sds,
        two_sided_eb=False,
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1b": groups})
    xml = _build_jats_xml(tmp_path / "article.xml", "Fig. 1", "Data represent mean ± SD (n = 5).")

    panels = fvs.extract_pdf_panels(pdf)
    assert len(panels) == 1
    assert panels[0].axis.scale == "log10"
    assert panels[0].axis.r2 >= 0.9999

    hits = fvs.scan_paper([pdf], [xlsx], [xml])
    assert hits == []


def test_negative_paired_ttest_is_significant(tmp_path: Path):
    """Unpaired t-test gives p > 0.30, BUT paired t-test on equal-n subjects is p < 0.002 -> MUST NOT FIRE!"""
    # High subject-to-subject baseline variation, consistent +6 treatment boost per subject
    pre = [20.0, 35.0, 50.0, 65.0, 80.0, 42.0]
    post = [x + 6.0 + (i % 2) * 0.8 for i, x in enumerate(pre)]
    groups = {"Pre": pre, "Post": post}
    tests = fvs.compute_all_two_group_tests(pre, post)
    assert tests["student_t"] > 0.30
    assert tests["paired_t"] < 0.005

    means = [float(np.mean(pre)), float(np.mean(post))]
    sds = [float(np.std(pre, ddof=1)), float(np.std(post, ddof=1))]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="c",
        group_labels=["Pre", "Post"],
        bar_heights=means,
        error_bars=sds,
        brackets=[(0, 1, f"P = {tests['paired_t']:.4f}", 90.0)],
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1c": groups})

    hits = fvs.scan_paper([pdf], [xlsx])
    assert hits == []


def test_negative_borderline_p_0048_vs_0052(tmp_path: Path):
    """Borderline printed p = 0.048 when Source Data gives p ~ 0.052 must NEVER fire."""
    # Construct two groups with ALL two-sided test p-values right around 0.052..0.09
    a = [40.0, 46.0, 42.0, 48.0, 44.0, 44.0]
    b = [49.4, 44.0, 51.4, 45.0, 47.6, 47.6]
    tests = fvs.compute_all_two_group_tests(a, b)
    assert 0.05 < min(tests.values()) < 0.08

    means = [float(np.mean(a)), float(np.mean(b))]
    sds = [float(np.std(a, ddof=1)), float(np.std(b, ddof=1))]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="a",
        group_labels=["Ctrl", "Treat"],
        bar_heights=means,
        error_bars=sds,
        brackets=[(0, 1, "P = 0.048", 75.0)],
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1a": {"Ctrl": a, "Treat": b}})

    hits = fvs.scan_paper([pdf], [xlsx])
    assert hits == []


def test_negative_unjittered_tied_dots_overlap(tmp_path: Path):
    """Unjittered dots with identical values stacking at identical PDF coords must NOT fire sample count mismatch."""
    groups = {
        "G1": [20.0, 20.0, 40.0, 40.0, 60.0, 60.0],  # 6 rows, 3 distinct y values
        "G2": [30.0, 30.0, 50.0, 50.0, 70.0, 70.0],  # 6 rows, 3 distinct y values
    }
    means = [float(np.mean(v)) for v in groups.values()]
    # Only 3 visible non-jittered dot positions because ties stacked exactly on top of each other
    dots = [
        [(0.0, 20.0), (0.0, 40.0), (0.0, 60.0)],
        [(0.0, 30.0), (0.0, 50.0), (0.0, 70.0)],
    ]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="a",
        group_labels=list(groups.keys()),
        bar_heights=means,
        scatter_dots=dots,
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1a": groups})

    hits = fvs.scan_paper([pdf], [xlsx])
    assert hits == []


def test_negative_percent_vs_fraction_unit_scale(tmp_path: Path):
    """PDF plots % of control (100, 75, 50) while Source Data stores fraction (1.0, 0.75, 0.50) -> 0 hits."""
    groups = {
        "Ctrl": [0.95, 1.00, 1.05, 0.98, 1.02],
        "Mid": [0.70, 0.74, 0.75, 0.76, 0.80],
        "High": [0.45, 0.49, 0.50, 0.51, 0.55],
    }
    means_pct = [float(np.mean(v)) * 100.0 for v in groups.values()]
    sds_pct = [float(np.std(v, ddof=1)) * 100.0 for v in groups.values()]

    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="b",
        ticks=[0, 25, 50, 75, 100, 125],
        group_labels=list(groups.keys()),
        bar_heights=means_pct,
        error_bars=sds_pct,
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1b": groups})
    xml = _build_jats_xml(tmp_path / "article.xml", "Fig. 1", "Mean ± SD (n = 5).")

    hits = fvs.scan_paper([pdf], [xlsx], [xml])
    assert hits == []


def test_negative_poor_axis_calibration_rejected(tmp_path: Path):
    """Corrupted non-linear y-axis ticks (R² < 0.999) must be rejected cleanly."""
    groups = {
        "Ctrl": [48.0, 52.0, 45.0, 55.0],
        "Treat": [50.0, 51.0, 49.0, 52.0],
        "Other": [70.0, 72.0, 68.0, 71.0],
    }
    means = [float(np.mean(v)) for v in groups.values()]
    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="b",
        group_labels=list(groups.keys()),
        bar_heights=means,
        brackets=[(0, 1, "***", 85.0)],
        jitter_tick_y=[0.0, 18.0, -14.0, 16.0, -12.0, 0.0],  # Destroys linearity!
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1b": groups})

    assert fvs.extract_pdf_panels(pdf) == []
    assert fvs.scan_paper([pdf], [xlsx]) == []


def test_cli_local_dir_and_atomic_insert_mock(tmp_path: Path, capsys):
    """Verify CLI --local-dir --json and atomic DB insertion with advisory lock 99001 + dedupe."""
    groups = {
        "Ctrl": [48.0, 52.0, 45.0, 55.0, 50.0],
        "Treat": [50.0, 54.0, 47.0, 53.0, 51.0],
    }
    means = [float(np.mean(v)) for v in groups.values()]
    _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="a",
        group_labels=list(groups.keys()),
        bar_heights=means,
        brackets=[(0, 1, "P = 0.002", 75.0)],
    )
    _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1a": groups})

    rc = runner.run_cli(["--local-dir", str(tmp_path), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hit_count"] == 1
    hits = out["hits"]

    # Test insert_hits_atomic with a mocked psycopg connection
    conn = MagicMock()
    conn.transaction.return_value.__enter__.return_value = None
    conn.transaction.return_value.__exit__.return_value = None
    # Calls: advisory lock -> MAX(id)+1 -> dedupe check (None) -> INSERT
    cur_max = MagicMock()
    cur_max.fetchone.return_value = {"id": 5001}
    cur_exists = MagicMock()
    cur_exists.fetchone.return_value = None
    conn.execute.side_effect = [MagicMock(), cur_max, cur_exists, MagicMock()]

    ids = runner.insert_hits_atomic(conn, "PMC9999999", hits, paper_meta={"doi": "10.1038/test", "citations": 120})
    assert ids == [5001]
    lock_call = conn.execute.call_args_list[0]
    assert "pg_advisory_xact_lock" in lock_call.args[0]
    assert lock_call.args[1] == (99001,)
    insert_call = conn.execute.call_args_list[3]
    assert "INSERT INTO scanner_hits" in insert_call.args[0]
    assert insert_call.args[1][2] == "batch_v11/fig_vs_sd_phantom_significance"


def test_negative_concentric_ring_illustrator_dots(tmp_path: Path):
    """Illustrator 'Outline Stroke' concentric rings around filled circles must NOT double-count dots."""
    groups = {
        "Saline": [14.0, 24.0, 27.0, 31.0, 33.0],
        "IFNa": [43.0, 48.0, 52.0, 74.0, 79.0],
    }
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    shape = page.new_shape()
    spine_x, x_end, y_top, y_bot = 120.0, 320.0, 120.0, 320.0

    def val_to_y(v: float) -> float:
        return y_bot - (v / 100.0) * (y_bot - y_top)

    page.insert_text((spine_x - 35.0, y_top - 20.0), "j", fontsize=11.0, fontname="hebo")
    shape.draw_line((spine_x, y_top), (spine_x, y_bot))
    shape.finish(color=(0, 0, 0), width=1.0, closePath=False)
    shape.draw_line((spine_x, y_bot), (x_end, y_bot))
    shape.finish(color=(0, 0, 0), width=1.0, closePath=False)
    for tv in (0, 20, 40, 60, 80, 100):
        yt = val_to_y(tv)
        shape.draw_line((spine_x - 4.0, yt), (spine_x, yt))
        shape.finish(color=(0, 0, 0), width=0.8, closePath=False)
        page.insert_text((spine_x - 22.0, yt + 2.5), str(tv), fontsize=7.5, fontname="helv")

    for gi, (lbl, vals) in enumerate(groups.items()):
        cx = 175.0 + gi * 90.0
        page.insert_text((cx - 12.0, y_bot + 14.0), lbl, fontsize=7.5, fontname="helv")
        for j, v in enumerate(vals):
            dx = (j - 2) * 3.0
            cy = val_to_y(v)
            # Inner filled circle (r=1.1) + outer filled concentric ring (r=1.6) at exact same center
            shape.draw_circle((cx + dx, cy), 1.1)
            shape.finish(fill=(0.4, 0.4, 0.4), color=None)
            shape.draw_circle((cx + dx, cy), 1.6)
            shape.finish(fill=(0.4, 0.4, 0.4), color=None)

    shape.commit()
    page.insert_text((72.0, y_bot + 55.0), "Fig. 6 | Microglia activation.", fontsize=8.5, fontname="helv")
    pdf = tmp_path / "paper.pdf"
    doc.save(str(pdf))
    doc.close()

    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 6j": groups})
    panels = fvs.extract_pdf_panels(pdf)
    assert len(panels) == 1
    assert [len(g.dot_coords) for g in panels[0].groups] == [5, 5]
    assert fvs.scan_paper([pdf], [xlsx]) == []


def test_negative_prism_merged_subcolumn_headers(tmp_path: Path):
    """Prism 2-way grouped workbook (merged group header over 3 replicate sub-columns) must NOT misfire."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fig. 3d"
    # Header row has GroupA spanning cols B:D (C, D blank) and GroupB spanning cols E:G (F, G blank)
    ws.append(["Dose", "VirusA", None, None, "VirusB", None, None])
    for d_idx in range(7):
        ws.append([f"d{d_idx}", 20 + d_idx * 3, 21 + d_idx * 3, 19 + d_idx * 3, 60 + d_idx * 2, 61 + d_idx * 2, 59 + d_idx * 2])
    xlsx = tmp_path / "prism_grouped.xlsx"
    wb.save(str(xlsx))

    # Column-oriented parser should refuse to slice only col B and col E as 7-row groups!
    tables = fvs.parse_source_data_workbook(xlsx)
    col_tables = [t for t in tables if t.orientation == "col"]
    assert col_tables == []


def test_negative_dense_strip_plot_minor_overlap(tmp_path: Path):
    """Dense strip plot (n=50 per group) with 4 overlapping dots (8% < 20%) must NOT fire."""
    rng = np.random.default_rng(42)
    g1 = [float(x) for x in rng.uniform(15, 45, 50)]
    g2 = [float(x) for x in rng.uniform(55, 85, 50)]
    groups = {"A": g1, "B": g2}
    means = [float(np.mean(g1)), float(np.mean(g2))]
    # Plot 46 of 50 jittered dots (8% minor overlap)
    dots = [
        [((i % 9) - 4) * 2.5, v] for i, v in enumerate(g1[:46])
    ], [
        [((i % 9) - 4) * 2.5, v] for i, v in enumerate(g2[:46])
    ]
    pdf = _build_vector_bar_pdf(
        tmp_path / "paper.pdf",
        panel_letter="c",
        group_labels=["A", "B"],
        bar_heights=means,
        scatter_dots=dots,
    )
    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 1c": groups})
    assert fvs.scan_paper([pdf], [xlsx]) == []


def test_negative_beeswarm_two_column_dot_only_not_split(tmp_path: Path):
    """Dot-only beeswarm plot where one group has 2 vertical columns (3+2 dots) must NOT split into 2 groups."""
    groups = {
        "G1": [20.0, 22.0, 24.0, 26.0, 28.0],
        "G2": [40.0, 42.0, 44.0, 46.0, 48.0],
        "G3": [60.0, 62.0, 64.0, 66.0, 68.0],
        "G4": [75.0, 77.0, 79.0, 81.0, 83.0],
    }
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    shape = page.new_shape()
    spine_x, x_end, y_top, y_bot = 100.0, 360.0, 100.0, 300.0

    def val_to_y(v: float) -> float:
        return y_bot - (v / 100.0) * (y_bot - y_top)

    shape.draw_line((spine_x, y_top), (spine_x, y_bot))
    shape.finish(color=(0, 0, 0), width=1.0, closePath=False)
    shape.draw_line((spine_x, y_bot), (x_end, y_bot))
    shape.finish(color=(0, 0, 0), width=1.0, closePath=False)
    for tv in (0, 20, 40, 60, 80, 100):
        yt = val_to_y(tv)
        shape.draw_line((spine_x - 4.0, yt), (spine_x, yt))
        shape.finish(color=(0, 0, 0), width=0.8, closePath=False)
        page.insert_text((spine_x - 22.0, yt + 2.5), str(tv), fontsize=7.5, fontname="helv")

    centers = [140.0, 200.0, 260.0, 320.0]
    for cx, vals in zip(centers, groups.values()):
        # Beeswarm 2-column jitter (3 dots at cx-3.5, 2 dots at cx+3.5 -> 7 pt gap!)
        offsets = [-3.5, -3.5, -3.5, 3.5, 3.5]
        for dx, v in zip(offsets, vals):
            shape.draw_circle((cx + dx, val_to_y(v)), 2.0)
            shape.finish(fill=(0.2, 0.2, 0.2), color=None)
    shape.commit()
    page.insert_text((72.0, y_bot + 50.0), "Fig. 3 | Beeswarm groups.", fontsize=8.5, fontname="helv")
    pdf = tmp_path / "beeswarm.pdf"
    doc.save(str(pdf))
    doc.close()

    xlsx = _build_source_data_xlsx(tmp_path / "sd.xlsx", {"Fig. 3": groups})
    panels = fvs.extract_pdf_panels(pdf)
    assert len(panels) == 1
    assert len(panels[0].groups) == 4
    assert [len(g.dot_coords) for g in panels[0].groups] == [5, 5, 5, 5]
    assert fvs.scan_paper([pdf], [xlsx]) == []


def test_negative_row_oriented_merged_two_way_groups(tmp_path: Path):
    """Row-oriented 2-way table (WT cols B:E, CKO cols F:I) must NOT concatenate WT+CKO into n=8."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fig. 5e"
    ws.append([None, "WT", None, None, None, "Prx1-CKO", None, None, None])
    ws.append(["Rankl", 0.97, 1.03, 0.96, 1.04, 0.91, 0.86, 0.85, 0.92])
    ws.append(["Opg", 1.00, 1.00, 0.99, 1.01, 0.97, 0.86, 0.90, 0.93])
    ws.append(["Sost", 1.00, 1.00, 1.01, 0.99, 1.02, 1.09, 1.00, 1.11])
    xlsx = tmp_path / "row_two_way.xlsx"
    wb.save(str(xlsx))

    tables = fvs.parse_source_data_workbook(xlsx)
    assert tables == []



