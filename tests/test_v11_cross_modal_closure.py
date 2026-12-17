"""Comprehensive synthetic PDF + JATS XML unit tests for batch_v11 Pillar 5.

Tests every true-positive sub-rule and negative-control guard for:
  - batch_v11/cross_modal_km_closure
  - batch_v11/cross_modal_consort_table_closure
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pymupdf
import pytest

from batch_scanner.detectors import cross_modal_closure as cmc


# ---------------------------------------------------------------------------
# Synthetic survival & PDF / JATS fixture builders
# ---------------------------------------------------------------------------


def _simulate_km(
    n: int,
    rate: float,
    max_t: float = 36.0,
    censor_rate: float = 0.01,
    seed: int = 42,
) -> tuple[list[tuple[float, int]], list[tuple[float, float]], list[float], list[int]]:
    """Simulate exact IPD, exact KM step curve, and exact risk table."""
    rng = np.random.default_rng(seed)
    t_event = rng.exponential(scale=1.0 / rate, size=n)
    t_cens = rng.exponential(scale=1.0 / censor_rate, size=n) if censor_rate > 0 else np.full(n, 1e9)
    obs_t = np.minimum(np.minimum(t_event, t_cens), max_t)
    ev = ((t_event <= t_cens) & (t_event <= max_t)).astype(int)
    ipd = [(float(t), int(e)) for t, e in zip(obs_t, ev)]

    # Exact KM step function
    unique_event_times = sorted({t for t, e in ipd if e == 1})
    s = 1.0
    curve = [(0.0, 1.0)]
    for t in unique_event_times:
        at_risk = sum(1 for tt, _ in ipd if tt >= t - 1e-12)
        d = sum(1 for tt, e in ipd if abs(tt - t) <= 1e-12 and e == 1)
        if at_risk > 0 and d > 0:
            s *= 1.0 - d / at_risk
            curve.append((t, s))
    curve.append((max_t, s))

    risk_times = [0.0, 6.0, 12.0, 18.0, 24.0, 30.0, 36.0]
    n_risk = [sum(1 for tt, _ in ipd if tt >= rt - 1e-9) for rt in risk_times]
    return ipd, curve, risk_times, n_risk


def _draw_km_panel(
    page: pymupdf.Page,
    *,
    origin_x: float = 95.0,
    top_y: float = 80.0,
    width: float = 360.0,
    height: float = 180.0,
    x_ticks: list[float],
    y_ticks: list[float] = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
    y_scale: float = 1.0,
    curves: list[dict[str, Any]],
    risk_rows: list[tuple[str, list[int]]],
    annotations: list[str] | None = None,
    y_label: str = "Survival probability",
    x_label: str = "Time (months)",
    risk_header: str = "Number at risk",
    caption: str = "",
) -> None:
    """Draw a crisp calibrated vector KM panel on a PyMuPDF page."""
    x0, y0 = origin_x, top_y
    x1, y1 = origin_x + width, top_y + height
    t_min, t_max = min(x_ticks), max(x_ticks)

    def map_x(t: float) -> float:
        return x0 + (t - t_min) / (t_max - t_min) * width

    def map_y(s: float) -> float:
        # s in [0, 1]
        return y1 - s * height

    # Axes (L-shaped path)
    sh = page.new_shape()
    sh.draw_line((x0, y0), (x0, y1))
    sh.draw_line((x0, y1), (x1, y1))
    sh.finish(color=(0, 0, 0), width=1.0, closePath=False)
    sh.commit()

    # Y ticks + labels
    for yt in y_ticks:
        yp = map_y(yt)
        sh = page.new_shape()
        sh.draw_line((x0 - 3, yp), (x0, yp))
        sh.finish(color=(0, 0, 0), width=0.8)
        sh.commit()
        lbl = f"{yt * y_scale:.0f}" if y_scale == 100.0 else f"{yt:.1f}"
        page.insert_text((x0 - 24, yp + 3), lbl, fontsize=8)

    # X ticks + labels
    for xt in x_ticks:
        xp = map_x(xt)
        sh = page.new_shape()
        sh.draw_line((xp, y1), (xp, y1 + 3))
        sh.finish(color=(0, 0, 0), width=0.8)
        sh.commit()
        lbl = f"{xt:.0f}"
        page.insert_text((xp - 4, y1 + 14), lbl, fontsize=8)

    page.insert_text((x0 - 65, y0 + height / 2), y_label, fontsize=8)
    page.insert_text((x0 + width * 0.4, y1 + 28), x_label, fontsize=8)

    # Step curves + legend
    leg_y = y0 + 18.0
    leg_x = x1 - 125.0
    for c in curves:
        pts = c["points"]  # list of (t, S in [0, 1])
        col = c.get("color", (0.0, 0.2, 0.8))
        dashes = c.get("dashes")
        sh = page.new_shape()
        prev_t, prev_s = pts[0]
        for nxt_t, nxt_s in pts[1:]:
            # Horizontal segment then vertical drop
            p_a = (map_x(prev_t), map_y(prev_s))
            p_b = (map_x(nxt_t), map_y(prev_s))
            p_c = (map_x(nxt_t), map_y(nxt_s))
            if abs(p_b[0] - p_a[0]) > 0.05:
                sh.draw_line(p_a, p_b)
            if abs(p_c[1] - p_b[1]) > 0.05:
                sh.draw_line(p_b, p_c)
            prev_t, prev_s = nxt_t, nxt_s
        sh.finish(color=col, width=1.4, dashes=dashes, closePath=False)
        sh.commit()

        if c.get("label"):
            lsh = page.new_shape()
            lsh.draw_line((leg_x, leg_y), (leg_x + 18, leg_y))
            lsh.finish(color=col, width=1.6, dashes=dashes, closePath=False)
            lsh.commit()
            page.insert_text((leg_x + 24, leg_y + 3), c["label"], fontsize=8)
            leg_y += 14.0

    # Inline statistical annotations (HR, p-value, deaths)
    if annotations:
        ay = y1 - 36.0
        for line in annotations:
            page.insert_text((x0 + 12, ay), line, fontsize=8)
            ay += 12.0

    # Number at risk table below x-axis
    ry = y1 + 46.0
    page.insert_text((x0 - 65, ry), risk_header, fontsize=8)
    for arm_name, counts in risk_rows:
        ry += 14.0
        page.insert_text((x0 - 65, ry), arm_name, fontsize=8)
        for xt, cnt in zip(x_ticks, counts):
            xp = map_x(xt)
            page.insert_text((xp - 5, ry), str(cnt), fontsize=8)

    if caption:
        page.insert_text((x0 - 65, ry + 32.0), caption, fontsize=8)


def _make_km_pdf(path: Path, **panel_kwargs: Any) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    _draw_km_panel(page, **panel_kwargs)
    doc.save(path)
    doc.close()
    return path


def _make_consort_pdf(path: Path, boxes: list[tuple[tuple[float, float, float, float], str]], footer: str = "") -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for (x0, y0, x1, y1), txt in boxes:
        rect = pymupdf.Rect(x0, y0, x1, y1)
        sh = page.new_shape()
        sh.draw_rect(rect)
        sh.finish(color=(0, 0, 0), fill=(0.97, 0.97, 0.97), width=1.0)
        sh.commit()
        page.insert_textbox(pymupdf.Rect(x0 + 4, y0 + 3, x1 - 4, y1 - 3), txt, fontsize=8.5)
    if footer:
        page.insert_text((45, 730), footer, fontsize=8)
    doc.save(path)
    doc.close()
    return path


def _make_jats_xml(
    path: Path,
    *,
    title: str = "Randomized Phase 3 Trial of Drug A vs Placebo",
    abstract: str = "",
    methods: str = "",
    tables_xml: str = "",
) -> Path:
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<article>
  <front>
    <article-meta>
      <title-group><article-title>{title}</article-title></title-group>
      <abstract><p>{abstract}</p></abstract>
    </article-meta>
  </front>
  <body>
    <sec><title>Methods</title><p>{methods}</p></sec>
    <sec><title>Results</title>{tables_xml}</sec>
  </body>
</article>
"""
    path.write_text(xml, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Direct math tests: Guyot (2012) IPD reconstruction + Mantel-Haenszel log-rank
# ---------------------------------------------------------------------------


def test_guyot_reconstruction_and_logrank_accuracy():
    ipd_a, curve_a, rt, nr_a = _simulate_km(150, rate=0.020, seed=101)
    ipd_b, curve_b, _, nr_b = _simulate_km(150, rate=0.055, seed=202)
    true_lr = cmc.logrank_test(ipd_a, ipd_b)

    rec_a = cmc.reconstruct_ipd_guyot(curve_a, rt, nr_a)
    rec_b = cmc.reconstruct_ipd_guyot(curve_b, rt, nr_b)
    rec_lr = cmc.logrank_test(rec_a["ipd"], rec_b["ipd"])

    assert rec_a["mae"] < 0.015
    assert rec_b["mae"] < 0.015
    assert true_lr["p_value"] < 1e-4
    assert rec_lr["p_value"] < 1e-4
    # Direction matches: A has lower hazard than B => HR(A vs B) < 1
    assert rec_lr["hr_a_vs_b"] is not None and rec_lr["hr_a_vs_b"] < 0.6


# ---------------------------------------------------------------------------
# TRUE POSITIVES: Pillar 5A — cross_modal_km_closure
# ---------------------------------------------------------------------------


def test_km_risk_set_monotonicity_violation(tmp_path: Path):
    _, curve_a, rt, nr_a = _simulate_km(120, rate=0.03, seed=11)
    # Inject impossible risk-set increase: 78 -> 91 between t=12 and t=18
    bad_nr = [120, 98, 78, 91, 62, 48, 35]
    pdf = _make_km_pdf(
        tmp_path / "km_mono.pdf",
        x_ticks=rt,
        curves=[{"points": curve_a, "color": (0.1, 0.2, 0.8), "label": "Drug A"}],
        risk_rows=[("Drug A", bad_nr)],
        caption="Figure 2. Kaplan-Meier curve of overall survival.",
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    subrules = {h["subrule"] for h in hits}
    assert "km_risk_set_monotonicity" in subrules
    assert all(h["scanner_name"] == cmc.SCANNER_KM for h in hits)


def test_km_step_drop_exceeds_risk_set_decrease(tmp_path: Path):
    # Curve drops sharply 1.0 -> 0.50 between t=0 and t=6, implying >= 50 events out of 100,
    # yet number-at-risk only drops from 100 to 92 (only 8 exits total -> mathematically impossible!)
    curve = [
        (0.0, 1.00),
        (2.0, 0.80),
        (4.0, 0.65),
        (6.0, 0.50),
        (12.0, 0.45),
        (18.0, 0.40),
        (24.0, 0.38),
        (30.0, 0.35),
        (36.0, 0.34),
    ]
    rt = [0.0, 6.0, 12.0, 18.0, 24.0, 30.0, 36.0]
    nr = [100, 92, 84, 76, 68, 60, 52]
    pdf = _make_km_pdf(
        tmp_path / "km_step_imp.pdf",
        x_ticks=rt,
        curves=[{"points": curve, "color": (0.8, 0.1, 0.1), "label": "Treatment"}],
        risk_rows=[("Treatment", nr)],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert any(h["subrule"] == "km_step_exceeds_risk_drop" for h in hits)


def test_km_implied_events_exceed_stated_deaths(tmp_path: Path):
    # True arm has ~65 deaths across follow-up, but panel states "Total of 12 deaths"
    ipd_a, curve_a, rt, nr_a = _simulate_km(150, rate=0.05, censor_rate=0.005, seed=77)
    assert sum(e for _, e in ipd_a) > 60
    pdf = _make_km_pdf(
        tmp_path / "km_stated_events.pdf",
        x_ticks=rt,
        curves=[{"points": curve_a, "color": (0.1, 0.4, 0.1), "label": "Cohort"}],
        risk_rows=[("Cohort", nr_a)],
        annotations=["Total of 12 deaths"],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert any(h["subrule"] == "km_implied_events_exceed_stated" for h in hits)


def test_km_t0_exceeds_table1_arm_n(tmp_path: Path):
    _, curve_a, rt, nr_a = _simulate_km(140, rate=0.03, seed=5)
    _, curve_b, _, nr_b = _simulate_km(100, rate=0.04, seed=6)
    pdf = _make_km_pdf(
        tmp_path / "km_t0_t1.pdf",
        x_ticks=rt,
        curves=[
            {"points": curve_a, "color": (0.1, 0.2, 0.8), "label": "Drug A"},
            {"points": curve_b, "color": (0.8, 0.1, 0.1), "label": "Placebo"},
        ],
        risk_rows=[("Drug A", nr_a), ("Placebo", nr_b)],
    )
    xml = _make_jats_xml(
        tmp_path / "km_t0_t1.xml",
        abstract="A total of 200 patients were randomly assigned (100 to Drug A and 100 to Placebo).",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline characteristics of randomized patients</p></caption>
          <table>
            <thead><tr><th>Characteristic</th><th>Drug A (n=100)</th><th>Placebo (n=100)</th></tr></thead>
            <tbody><tr><td>Age, mean</td><td>61.2</td><td>62.0</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    hits = cmc.scan_paper(pdf_path=pdf, xml_path=xml)
    assert any(h["subrule"] == "km_t0_contradicts_table1" for h in hits)


def test_km_hr_direction_inversion(tmp_path: Path):
    # Drug A stays strictly ABOVE Placebo (much better survival => HR(Drug A vs Placebo) < 1)
    # Yet panel prints HR (Drug A vs Placebo) = 1.85 (95% CI 1.32-2.59)!
    _, curve_a, rt, nr_a = _simulate_km(140, rate=0.02, seed=10)
    _, curve_b, _, nr_b = _simulate_km(140, rate=0.07, seed=20)
    pdf = _make_km_pdf(
        tmp_path / "km_hr_inv.pdf",
        x_ticks=rt,
        curves=[
            {"points": curve_a, "color": (0.0, 0.3, 0.8), "label": "Drug A"},
            {"points": curve_b, "color": (0.8, 0.1, 0.1), "label": "Placebo"},
        ],
        risk_rows=[("Drug A", nr_a), ("Placebo", nr_b)],
        annotations=["HR (Drug A vs Placebo) = 1.85 (95% CI 1.32-2.59)"],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert any(h["subrule"] == "km_hr_direction_inversion" for h in hits)


def test_km_guyot_logrank_contradiction_sig_to_ns(tmp_path: Path):
    # Two overlapping survival curves from identical hazard (true p > 0.40),
    # yet figure prints "log-rank p = 0.0004"
    ipd_a, curve_a, rt, nr_a = _simulate_km(120, rate=0.04, seed=1)
    ipd_b, curve_b, _, nr_b = _simulate_km(120, rate=0.04, seed=2)
    assert cmc.logrank_test(ipd_a, ipd_b)["p_value"] > 0.30
    pdf = _make_km_pdf(
        tmp_path / "km_lr_sig_ns.pdf",
        x_ticks=rt,
        curves=[
            {"points": curve_a, "color": (0.0, 0.3, 0.8), "label": "Arm A"},
            {"points": curve_b, "color": (0.8, 0.1, 0.1), "label": "Arm B"},
        ],
        risk_rows=[("Arm A", nr_a), ("Arm B", nr_b)],
        annotations=["log-rank p = 0.0004"],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert any(h["subrule"] == "km_guyot_logrank_contradiction" for h in hits)


def test_km_guyot_logrank_contradiction_ns_to_sig(tmp_path: Path):
    # Strongly separated curves (true p < 1e-6), yet figure prints "p = 0.48"
    ipd_a, curve_a, rt, nr_a = _simulate_km(150, rate=0.015, seed=31)
    ipd_b, curve_b, _, nr_b = _simulate_km(150, rate=0.075, seed=32)
    assert cmc.logrank_test(ipd_a, ipd_b)["p_value"] < 1e-6
    pdf = _make_km_pdf(
        tmp_path / "km_lr_ns_sig.pdf",
        x_ticks=rt,
        curves=[
            {"points": curve_a, "color": (0.0, 0.3, 0.8), "label": "Arm A"},
            {"points": curve_b, "color": (0.8, 0.1, 0.1), "label": "Arm B"},
        ],
        risk_rows=[("Arm A", nr_a), ("Arm B", nr_b)],
        annotations=["log-rank p = 0.48"],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert any(h["subrule"] == "km_guyot_logrank_contradiction" for h in hits)


# ---------------------------------------------------------------------------
# TRUE POSITIVES: Pillar 5B — cross_modal_consort_table_closure
# ---------------------------------------------------------------------------


def test_consort_table1_exceeds_randomized(tmp_path: Path):
    xml = _make_jats_xml(
        tmp_path / "consort_t1.xml",
        abstract="A total of 200 patients were randomly assigned (100 to Drug A and 100 to Placebo).",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline demographic and clinical characteristics</p></caption>
          <table>
            <thead><tr><th>Variable</th><th>Drug A (n=118)</th><th>Placebo (n=100)</th></tr></thead>
            <tbody><tr><td>Male, n</td><td>55</td><td>49</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    hits = cmc.scan_paper(xml_path=xml)
    assert any(h["subrule"] == "consort_table1_exceeds_randomized" for h in hits)
    assert all(h["scanner_name"] == cmc.SCANNER_CONSORT for h in hits)


def test_consort_efficacy_table_exceeds_table1(tmp_path: Path):
    xml = _make_jats_xml(
        tmp_path / "consort_t2.xml",
        abstract="We randomized 200 patients to Drug A (n=100) or Placebo (n=100).",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline characteristics</p></caption>
          <table>
            <thead><tr><th>Characteristic</th><th>Drug A (n=100)</th><th>Placebo (n=100)</th></tr></thead>
            <tbody><tr><td>Age</td><td>60</td><td>61</td></tr></tbody>
          </table>
        </table-wrap>
        <table-wrap>
          <label>Table 2</label>
          <caption><p>Primary efficacy outcomes at 12 months</p></caption>
          <table>
            <thead><tr><th>Outcome</th><th>Drug A (n=115)</th><th>Placebo (n=100)</th></tr></thead>
            <tbody><tr><td>Response</td><td>62</td><td>31</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    hits = cmc.scan_paper(xml_path=xml)
    assert any(h["subrule"] == "consort_efficacy_exceeds_baseline" for h in hits)


def test_consort_flow_box_arithmetic_failures(tmp_path: Path):
    # Failure 1: Assessed (500) - Excluded (200) = 300 != Randomized (260)
    # Failure 2: Randomized (260) != Allocated A (140) + Allocated B (135) = 275
    # Failure 3: Arm A Analyzed (150) > Allocated (140)
    # Failure 4: Arm B Allocated (135) - Excluded from analysis (10) = 125 != Analyzed (112)
    pdf = _make_consort_pdf(
        tmp_path / "consort_bad.pdf",
        boxes=[
            ((200, 60, 410, 95), "Assessed for eligibility (n = 500)"),
            ((390, 120, 560, 165), "Excluded (n = 200)\n120 ineligible\n80 declined"),
            ((200, 190, 410, 225), "Randomized (n = 260)"),
            ((70, 260, 260, 300), "Allocated to Drug A (n = 140)"),
            ((340, 260, 530, 300), "Allocated to Placebo (n = 135)"),
            ((340, 330, 530, 370), "Excluded from analysis (n = 10)"),
            ((70, 405, 260, 445), "Analyzed (n = 150)"),
            ((340, 405, 530, 445), "Analyzed (n = 112)"),
        ],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    checks = {h["evidence"]["check"] for h in hits}
    assert "consort_screening_arithmetic" in checks
    assert "consort_randomized_vs_allocated_sum" in checks
    assert "consort_analyzed_exceeds_allocated" in checks
    assert "consort_allocated_minus_excluded_vs_analyzed" in checks


# ---------------------------------------------------------------------------
# NEGATIVE CONTROLS: Must produce 0 hits!
# ---------------------------------------------------------------------------


def test_negative_valid_km_matching_guyot_and_hr(tmp_path: Path):
    ipd_a, curve_a, rt, nr_a = _simulate_km(150, rate=0.020, seed=101)
    ipd_b, curve_b, _, nr_b = _simulate_km(150, rate=0.055, seed=202)
    lr = cmc.logrank_test(ipd_a, ipd_b)
    hr = lr["hr_a_vs_b"]
    pdf = _make_km_pdf(
        tmp_path / "km_valid.pdf",
        x_ticks=rt,
        curves=[
            {"points": curve_a, "color": (0.0, 0.3, 0.8), "label": "Drug A"},
            {"points": curve_b, "color": (0.8, 0.1, 0.1), "label": "Placebo"},
        ],
        risk_rows=[("Drug A", nr_a), ("Placebo", nr_b)],
        annotations=[
            f"HR (Drug A vs Placebo) = {hr:.2f} (95% CI {hr*0.75:.2f}-{hr*1.30:.2f})",
            f"log-rank p = {lr['p_value']:.4f}",
        ],
    )
    xml = _make_jats_xml(
        tmp_path / "km_valid.xml",
        abstract="A total of 300 patients were randomly assigned (150 to Drug A and 150 to Placebo).",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline characteristics</p></caption>
          <table>
            <thead><tr><th>Var</th><th>Drug A (n=150)</th><th>Placebo (n=150)</th></tr></thead>
            <tbody><tr><td>Age</td><td>62</td><td>63</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    hits = cmc.scan_paper(pdf_path=pdf, xml_path=xml)
    assert hits == []


def test_negative_km_delayed_entry_caption(tmp_path: Path):
    _, curve_a, rt, _ = _simulate_km(100, rate=0.03, seed=15)
    # Increasing risk set is legitimate under delayed entry / left truncation!
    nr_delayed = [60, 75, 82, 74, 62, 50, 38]
    pdf = _make_km_pdf(
        tmp_path / "km_delayed.pdf",
        x_ticks=rt,
        curves=[{"points": curve_a, "color": (0.1, 0.2, 0.8), "label": "Cohort"}],
        risk_rows=[("Cohort", nr_delayed)],
        caption="Figure 3. Delayed entry (left-truncated) Kaplan-Meier survival analysis.",
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []



def test_negative_km_stratified_logrank_guard(tmp_path: Path):
    # Overlapping curves but p-value is explicitly labeled "Stratified weighted log-rank p = 0.004"
    _, curve_a, rt, nr_a = _simulate_km(120, rate=0.04, seed=1)
    _, curve_b, _, nr_b = _simulate_km(120, rate=0.04, seed=2)
    pdf = _make_km_pdf(
        tmp_path / "km_strat.pdf",
        x_ticks=rt,
        curves=[
            {"points": curve_a, "color": (0.0, 0.3, 0.8), "label": "Arm A"},
            {"points": curve_b, "color": (0.8, 0.1, 0.1), "label": "Arm B"},
        ],
        risk_rows=[("Arm A", nr_a), ("Arm B", nr_b)],
        annotations=["Stratified log-rank p = 0.004"],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []



def test_negative_km_cumulative_incidence_ascending(tmp_path: Path):
    # Ascending cumulative incidence curve (1 - KM) + rising Cumulative events row
    _, curve_a, rt, nr_a = _simulate_km(120, rate=0.03, seed=9)
    cuminc_pts = [(t, 1.0 - s) for t, s in curve_a]
    cum_events = [0, 18, 34, 48, 60, 70, 78]
    pdf = _make_km_pdf(
        tmp_path / "km_cuminc.pdf",
        x_ticks=rt,
        y_label="Cumulative incidence (%)",
        y_scale=100.0,
        curves=[{"points": cuminc_pts, "color": (0.7, 0.1, 0.1), "label": "Event rate"}],
        risk_rows=[("Number at risk", nr_a), ("Cumulative events", cum_events)],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []



def test_negative_km_multi_panel_no_cross_contamination(tmp_path: Path):
    _, curve_os, rt, nr_os = _simulate_km(120, rate=0.02, seed=41)
    _, curve_pfs, _, nr_pfs = _simulate_km(80, rate=0.04, seed=42)
    doc = pymupdf.open()
    page = doc.new_page(width=792, height=612)
    _draw_km_panel(
        page,
        origin_x=75.0,
        top_y=70.0,
        width=280.0,
        height=160.0,
        x_ticks=rt,
        curves=[{"points": curve_os, "color": (0.0, 0.0, 0.0), "label": "OS"}],
        risk_rows=[("OS", nr_os)],
    )
    _draw_km_panel(
        page,
        origin_x=445.0,
        top_y=70.0,
        width=280.0,
        height=160.0,
        x_ticks=rt,
        curves=[{"points": curve_pfs, "color": (0.0, 0.0, 0.0), "label": "PFS"}],
        risk_rows=[("PFS", nr_pfs)],
    )
    pdf = tmp_path / "km_multipanel.pdf"
    doc.save(pdf)
    doc.close()
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []



def test_negative_consort_valid_multistage_and_itt(tmp_path: Path):
    # Real Lancet pattern: multi-stage screening + ITT where discontinued patients remain in ITT analysis!
    pdf = _make_consort_pdf(
        tmp_path / "consort_valid.pdf",
        boxes=[
            ((190, 40, 410, 72), "1161 medical ICU patients screened"),
            ((380, 82, 570, 122), "343 patients did not meet eligibility criteria"),
            ((190, 132, 410, 164), "818 patients eligible for enrolment"),
            ((380, 174, 570, 214), "714 patients excluded"),
            ((190, 224, 410, 256), "104 patients enrolled and randomised"),
            ((70, 280, 260, 320), "49 patients assigned to intervention"),
            ((340, 280, 530, 320), "55 patients assigned to control"),
            ((70, 336, 260, 376), "6 discontinued intervention\n2 lost to follow-up"),
            ((340, 336, 530, 376), "4 discontinued intervention\n1 lost to follow-up"),
            ((70, 395, 260, 430), "49 analysed in ITT population"),
            ((340, 395, 530, 430), "55 analysed in ITT population"),
        ],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []



def test_negative_consort_itt_vs_per_protocol_subset(tmp_path: Path):
    xml = _make_jats_xml(
        tmp_path / "consort_pp.xml",
        abstract="A total of 200 patients were randomly assigned (100 to Drug A and 100 to Placebo).",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline characteristics (intention-to-treat population)</p></caption>
          <table>
            <thead><tr><th>Variable</th><th>Drug A (n=100)</th><th>Placebo (n=100)</th></tr></thead>
            <tbody><tr><td>Age</td><td>61</td><td>60</td></tr></tbody>
          </table>
        </table-wrap>
        <table-wrap>
          <label>Table 2</label>
          <caption><p>Per-protocol efficacy outcomes</p></caption>
          <table>
            <thead><tr><th>Outcome</th><th>Drug A (n=88)</th><th>Placebo (n=91)</th></tr></thead>
            <tbody><tr><td>Response</td><td>50</td><td>24</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    hits = cmc.scan_paper(xml_path=xml)
    assert hits == []


def test_negative_consort_documented_crossover_extension(tmp_path: Path):
    xml = _make_jats_xml(
        tmp_path / "consort_xover.xml",
        abstract="We randomized 200 patients to Drug A (n=100) or Placebo (n=100).",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline characteristics</p></caption>
          <table>
            <thead><tr><th>Characteristic</th><th>Drug A (n=100)</th><th>Placebo (n=100)</th></tr></thead>
            <tbody><tr><td>Age</td><td>60</td><td>61</td></tr></tbody>
          </table>
        </table-wrap>
        <table-wrap>
          <label>Table 2</label>
          <caption><p>Outcomes during open-label extension including crossover patients</p></caption>
          <table>
            <thead><tr><th>Outcome</th><th>Drug A (n=135)</th><th>Placebo (n=65)</th></tr></thead>
            <tbody><tr><td>Response</td><td>80</td><td>20</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    hits = cmc.scan_paper(xml_path=xml)
    assert hits == []


def test_negative_consort_multi_reason_overlap(tmp_path: Path):
    pdf = _make_consort_pdf(
        tmp_path / "consort_overlap.pdf",
        boxes=[
            ((200, 60, 410, 95), "Assessed for eligibility (n = 500)"),
            (
                (380, 120, 580, 175),
                "Excluded (n = 210)\nCategories are not mutually exclusive; patients could have more than one reason",
            ),
            ((200, 195, 410, 230), "Randomized (n = 300)"),
            ((70, 265, 260, 300), "Allocated to Drug A (n = 150)"),
            ((340, 265, 530, 300), "Allocated to Placebo (n = 150)"),
            ((70, 340, 260, 375), "Analyzed (n = 150)"),
            ((340, 340, 530, 375), "Analyzed (n = 150)"),
        ],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []



def test_negative_lancet_space_grouped_thousands(tmp_path: Path):
    """Lancet house style uses space-separated thousands (e.g., 21 977, 14 964)."""
    xml = _make_jats_xml(
        tmp_path / "lancet_spaces.xml",
        abstract="Between Sept 7 and Nov 24, 21 977 participants were randomly assigned to receive vaccine or placebo.",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline characteristics of participants included in primary outcome analysis</p></caption>
          <table>
            <thead><tr><th>Characteristic</th><th>Vaccine (n=14 964)</th><th>Placebo (n=4902)</th></tr></thead>
            <tbody><tr><td>Age</td><td>45.3</td><td>45.3</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    pdf = _make_consort_pdf(
        tmp_path / "lancet_spaces.pdf",
        boxes=[
            ((190, 40, 410, 72), "35 963 individuals screened"),
            ((380, 82, 570, 122), "13 986 excluded or not eligible"),
            ((190, 132, 410, 164), "21 977 randomised"),
            ((70, 200, 260, 240), "16 501 assigned to vaccine group"),
            ((340, 200, 530, 240), "5476 assigned to placebo group"),
            ((70, 280, 260, 315), "14 964 analysed in primary analysis"),
            ((340, 280, 530, 315), "4902 analysed in primary analysis"),
        ],
    )
    hits = cmc.scan_paper(pdf_path=pdf, xml_path=xml)
    assert hits == []


def test_negative_consort_did_not_receive_randomly_assigned_in_error(tmp_path: Path):
    """Sub-arm box 'Did not receive study treatment (n=3) / Randomly assigned in error' must not be parsed as top-level randomized."""
    pdf = _make_consort_pdf(
        tmp_path / "consort_error_box.pdf",
        boxes=[
            ((200, 50, 410, 85), "Patients assessed for eligibility (N = 808)"),
            ((350, 95, 550, 135), "Did not meet eligibility criteria (n = 275)"),
            ((100, 195, 280, 230), "Assigned to receive acalabrutinib (n = 268)"),
            ((330, 195, 510, 230), "Assigned to receive ibrutinib (n = 265)"),
            (
                (100, 265, 280, 315),
                "Did not receive study treatment (n = 3)\nRandomly assigned in error (n = 2)\nPneumonia (n = 1)",
            ),
            ((330, 265, 510, 305), "Did not receive study treatment (n = 1)\nWithdrew consent (n = 1)"),
            ((100, 350, 280, 385), "Analyzed in ITT (n = 268)"),
            ((330, 350, 510, 385), "Analyzed in ITT (n = 265)"),
        ],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []


def test_negative_prevalence_plot_without_km_step_curve(tmp_path: Path):
    """Cross-sectional annual prevalence plot with 'No. at risk' denominator (no KM step curve) must not trigger monotonicity."""
    rt = [1.0, 2.0, 3.0, 4.0, 5.0]
    pdf = _make_km_pdf(
        tmp_path / "prevalence_non_km.pdf",
        x_ticks=rt,
        y_scale=100.0,
        y_label="Patients (%)",
        curves=[],  # Not a KM step curve (e.g., cross-sectional bar/prevalence plot)
        risk_rows=[("30 Gy", [274, 286, 288, 276, 266])],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []


def test_negative_consort_phase1b_rollin_and_nested_table1(tmp_path: Path):
    """Phase 1b roll-in in analyzed box and nested biomarker subgroup + all-randomized Table 1 must not trigger."""
    pdf = _make_consort_pdf(
        tmp_path / "consort_rollin.pdf",
        boxes=[
            ((200, 50, 410, 82), "Assessed for eligibility (n = 130)"),
            ((430, 60, 570, 95), "Excluded (n = 31)"),
            ((200, 110, 410, 142), "Randomized (n = 99)"),
            ((60, 170, 220, 205), "Allocated to Arm A (n = 37)"),
            ((240, 170, 390, 205), "Allocated to Arm B (n = 31)"),
            ((410, 170, 560, 205), "Allocated to Arm C (n = 31)"),
            ((240, 250, 390, 295), "Analyzed for efficacy (n = 36)\nIncluded from phase 1b (n = 6)"),
        ],
    )
    xml = _make_jats_xml(
        tmp_path / "nested_t1.xml",
        abstract="A total of 1581 patients were randomly assigned to nivolumab plus chemotherapy or chemotherapy.",
        tables_xml="""
        <table-wrap>
          <label>Table 1</label>
          <caption><p>Baseline demographics and clinical characteristics</p></caption>
          <table>
            <thead>
              <tr>
                <th>Var</th>
                <th>PD-L1 CPS >=5 Nivo+Chemo (n=473)</th>
                <th>PD-L1 CPS >=5 Chemo (n=482)</th>
                <th>All Randomly Assigned Nivo+Chemo (n=789)</th>
                <th>All Randomly Assigned Chemo (n=792)</th>
              </tr>
            </thead>
            <tbody><tr><td>Age</td><td>61</td><td>62</td><td>61</td><td>62</td></tr></tbody>
          </table>
        </table-wrap>
        """,
    )
    hits = cmc.scan_paper(pdf_path=pdf, xml_path=xml)
    assert hits == []


def test_negative_consort_multi_step_arm_exclusions(tmp_path: Path):
    """Arm with both post-allocation '47 ineligible' and '245 excluded from analysis' closes: 12821 - 47 - 245 = 12529."""
    pdf = _make_consort_pdf(
        tmp_path / "consort_panoramic.pdf",
        boxes=[
            ((190, 40, 390, 70), "112 748 people screened for eligibility"),
            ((280, 82, 460, 112), "44 246 ineligible"),
            ((190, 180, 390, 210), "26 411 randomly assigned"),
            ((45, 240, 180, 270), "12 821 assigned to Drug A"),
            ((210, 240, 345, 270), "12 962 assigned to Usual care"),
            ((375, 240, 510, 270), "628 assigned to Other"),
            ((115, 290, 245, 320), "47 ineligible"),
            ((115, 340, 245, 385), "245 excluded from analysis\n122 withdrew consent\n123 lost to follow-up"),
            ((45, 415, 180, 445), "12 529 included in primary analysis"),
            ((268, 290, 395, 320), "28 ineligible"),
            ((268, 340, 395, 385), "409 excluded from analysis\n226 withdrew consent\n183 lost to follow-up"),
            ((210, 415, 345, 445), "12 525 included in primary analysis"),
        ],
    )
    hits = cmc.scan_paper(pdf_path=pdf)
    assert hits == []


def test_negative_consort_not_randomly_assigned_and_pre_allocation_withdrawal(tmp_path: Path):
    """'n = 261 patients not randomly assigned' is excluded (not randomized); pre-allocation withdrawals explain Randomized - sum(Allocated)."""
    pdf1 = _make_consort_pdf(
        tmp_path / "consort_not_ra.pdf",
        boxes=[
            ((220, 50, 360, 80), "N = 483 patients assessed for eligibility"),
            ((300, 95, 480, 145), "n = 261 patients not randomly assigned\nn = 55 ineligible\nn = 206 EGFR wild-type"),
            ((140, 210, 270, 240), "n = 111 assigned to Arm A"),
            ((300, 210, 430, 240), "n = 111 assigned to Arm B"),
        ],
    )
    assert cmc.scan_paper(pdf_path=pdf1) == []

    pdf2 = _make_consort_pdf(
        tmp_path / "consort_pre_alloc_wd.pdf",
        boxes=[
            ((150, 50, 310, 75), "Patients screened (N = 173)"),
            ((240, 85, 360, 110), "Excluded (n = 42)"),
            ((150, 125, 310, 150), "Patients randomized (N = 131)"),
            ((240, 165, 360, 190), "Withdrew (n = 5)"),
            ((50, 240, 200, 270), "Randomized to Drug A (n = 63)"),
            ((230, 240, 380, 270), "Randomized to Placebo (n = 62)"),
        ],
    )
    assert cmc.scan_paper(pdf_path=pdf2) == []
