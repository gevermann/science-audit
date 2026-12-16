"""Unit tests for batch_v7 XML table forensics, workbook detectors and v6.2 FP filters."""

import csv
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
from openpyxl import Workbook

from batch_scanner import worker
from batch_scanner.detectors import source_data_forensics as sdf
from batch_scanner.detectors import xml_forensics_v7 as v7

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _table(header_rows, *rows, caption="", foot=""):
    def tr(row, tag):
        return "<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in row) + "</tr>"

    if header_rows and not isinstance(header_rows[0], (list, tuple)):
        header_rows = [header_rows]
    head = "".join(tr(r, "th") for r in header_rows)
    body = "".join(tr(r, "td") for r in rows)
    return (
        f"<table-wrap><caption><p>{caption}</p></caption>"
        f"<table><thead>{head}</thead><tbody>{body}</tbody></table>"
        f"<table-wrap-foot><p>{foot}</p></table-wrap-foot></table-wrap>"
    )


def _scan(tmp_path, *tables, name="article.nxml"):
    path = tmp_path / name
    path.write_text(f'<article xmlns="urn:jats"><body>{"".join(tables)}</body></article>')
    return v7.scan_xml(path)


def _rules(hits):
    return [h["rule"] for h in hits]


def _one(hits, rule):
    found = [h for h in hits if h["rule"] == rule]
    assert len(found) == 1, _rules(hits)
    return found[0]["evidence"]


def _write_xlsx(path: Path, sheets_data: dict[str, list[list]]):
    wb = Workbook()
    for i, (name, rows) in enumerate(sheets_data.items()):
        ws = wb.active if i == 0 else wb.create_sheet(title=name)
        ws.title = name
        for r in rows:
            ws.append(r)
    wb.save(path)


def _inject_cached(path: Path, cached: dict[str, dict[str, float]]):
    """Store cached <v> results for formula cells, as Excel does: {sheet_xml: {A1: value}}."""
    ET.register_namespace("", SHEET_NS)
    with zipfile.ZipFile(path) as z:
        items = {n: z.read(n) for n in z.namelist()}
    for sheet_xml, values in cached.items():
        root = ET.fromstring(items[sheet_xml])
        for c in root.iter(f"{{{SHEET_NS}}}c"):
            if c.attrib["r"] in values:
                c.attrib.pop("t", None)
                v = c.find(f"{{{SHEET_NS}}}v")
                if v is None:
                    v = ET.SubElement(c, f"{{{SHEET_NS}}}v")
                v.text = repr(float(values[c.attrib["r"]]))
        items[sheet_xml] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(path, "w") as z:
        for n, data in items.items():
            z.writestr(n, data)


# ---------------------------------------------------------------------------
# 1. youden_mismatch
# ---------------------------------------------------------------------------


def test_youden_mismatch_flags_wrong_j_on_both_scales(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Model", "AUC", "Sensitivity (%)", "Specificity (%)", "Youden index"],
            ["Model A", "0.91", "85.2", "90.1", "0.753"],
            ["Model B", "0.80", "80.0", "70.0", "0.70"],  # expected 0.50
            ["Model C", "0.77", "75.0", "72.0", "47.0"],  # J in %, correct
        ),
    )
    ev = _one(hits, "youden_mismatch")
    assert ev["n_failed"] == 1
    assert ev["rows"][0]["row"] == "Model B"
    assert ev["rows"][0]["expected"] == 0.5
    assert worker.scanner_name({"rule": "youden_mismatch", "module": "xml_v7"}) == "batch_v7/youden_mismatch"


def test_youden_guards_rounding_ci_columns_pvalue_rows_and_cutoffs(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Marker", "Sensitivity, % (95% CI)", "Specificity, % (95% CI)", "Youden's J", "Youden cut-off"],
            ["A", "85 (80-89)", "90 (86-93)", "0.77", "3.2"],  # 0.75 +/- 0.01 rounding + 0.02 <= 0.025
            ["B", "0.85", "0.90", "0.75", "12.5"],  # fraction scale
            ["C", "0.452", "0.427", "0.121", "7.1"],  # inverted direction prints |J|
            ["P value", "0.03", "0.04", "0.21", ""],
        ),
        _table(
            [["", "Sensitivity", "Sensitivity", "Specificity", "Specificity", "Youden"],
             ["Model", "Estimate", "95% CI", "Estimate", "95% CI", ""]],
            ["X", "0.81", "0.70-0.90", "0.66", "0.55-0.75", "0.47"],
        ),
    )
    assert "youden_mismatch" not in _rules(hits)


# ---------------------------------------------------------------------------
# 2. lr_inconsistent
# ---------------------------------------------------------------------------


def test_lr_inconsistent_flags_dropped_digit_and_shifted_decimal(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Test", "Sensitivity", "Specificity", "LR+", "LR-"],
            ["Index test", "0.92", "0.91", "1.10", "0.088"],  # LR+ should be 10.2
            ["Reference", "0.92", "0.90", "9.20", "0.9"],  # LR- should be 0.089
            ["Other", "0.80", "0.75", "3.20", "0.27"],  # consistent
        ),
    )
    ev = _one(hits, "lr_inconsistent")
    assert ev["n_failed"] == 2
    assert {(r["row"], r["ratio"]) for r in ev["rows"]} == {("Index test", "LR+"), ("Reference", "LR-")}


def test_lr_inconsistent_transposed_table(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Metric", "CT", "MRI"],
            ["Sensitivity (%)", "92.0", "80.0"],
            ["Specificity (%)", "91.0", "75.0"],
            ["Positive likelihood ratio", "1.10", "3.20"],
        ),
    )
    ev = _one(hits, "lr_inconsistent")
    assert ev["rows"][0]["row"] == "CT"


def test_lr_guards_rounding_high_specificity_small_gaps_and_pooled(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Test", "Sens (%)", "Spec (%)", "PLR", "NLR"],
            ["A", "95", "98", "47.5", "0.05"],  # spec rounding 97.5-98.5 => 38-63
            ["B", "90.0", "99.5", "2.0", "0.10"],  # spec >= 0.99: LR+ skipped
            ["C", "60.0", "70.0", "2.3", "0.57"],  # 2.0 expected, rel 13%
            ["D", "99.5", "50.0", "1.99", "0.30"],  # sens >= 0.99: LR- skipped
        ),
        _table(
            ["Study", "Sensitivity", "Specificity", "LR+"],
            ["Pooled (bivariate)", "0.80", "0.90", "6.0"],  # 8.0 expected, 25% < 50% pooled bar
            caption="Pooled diagnostic accuracy from a bivariate random-effects meta-analysis",
        ),
    )
    assert "lr_inconsistent" not in _rules(hits)


def test_lr_guards_heterogeneity_fold_means_and_mislabelled_columns(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Model", "Sensitivity", "Specificity", "LR+", "LR-"],
            ["Fold mean", "0.84", "0.95", "10.20", "0.17"],  # mean of ratios != ratio of means
            ["Internal validation", "0.80 (0.05)", "0.83 (0.13)", "8.15 (5.58)", "0.24 (0.1)"],
            ["I2 (%)", "77.05", "94.34", "88.1", "77.29"],
        ),
        _table(
            ["Subgroup", "Sensitivity (%)", "Specificity (%)", "LR+", "LR-"],
            ["Age < 60", "86.43", "85.71", "80.90", "93.38"],  # percentage columns labelled LR
        ),
        _table(
            [["Interval", "Shorter", "Shorter", "Longer", "Longer"], ["", "PIB", "P", "PIB", "P"]],
            ["Sensitivity", "94 [71-100]", "0.56", "96 [82-100]", "0.01"],
            ["Specificity", "85 [68-96]", "0.32", "87 [66-97]", "0.65"],
            ["Negative likelihood ratio", "0.07 [0.01-0.45]", "0.51", "0.04 [0.01-0.3]", "0.04"],
        ),
        _table(
            ["Study", "Sensitivity", "Specificity", "LR+"],
            ["Treglia 2019", "95% (89-98)", "91% (78-97)", "4.7 (2.9-7.7)"],
            caption="Major performance values of published meta-analyses",
        ),
        _table(
            ["Study", "Sensitivity", "Specificity", "LR-"],
            ["Liu 2020", "0 .751(0. 687,0. 806)", "0.804(0.766, 0.838)", "0.237"],
        ),
    )
    assert "lr_inconsistent" not in _rules(hits)


# ---------------------------------------------------------------------------
# 3. tp_fp_tn_fn_rate_mismatch
# ---------------------------------------------------------------------------


def test_tp_count_rate_mismatch_aggregates_rows(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Study", "TP", "FP", "FN", "TN", "Sensitivity (%)", "Specificity (%)", "PPV (%)"],
            ["Smith 2020", "45", "10", "5", "90", "90.0", "90.0", "81.8"],
            ["Lee 2021", "30", "5", "10", "55", "85.0", "91.7", "85.7"],  # sens 75.0
            ["Chen 2022", "1,200", "300", "100", "2,400", "92.3", "70.0", "80.0"],  # spec 88.9
            ["Pooled", "1275", "315", "115", "2545", "82.0", "60.0", "70.0"],  # skipped
        ),
    )
    ev = _one(hits, "tp_fp_tn_fn_rate_mismatch")
    assert ev["n_failed"] == 2 and ev["rows_checked"] == 3
    worst = ev["rows"][0]
    assert worst["row"] == "Chen 2022" and worst["metric"] == "spec" and worst["exact_pct"] == 88.89


def test_tp_count_guards_rounding_continuity_and_swapped_labels(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Study", "TP", "FP", "FN", "TN", "Sensitivity", "Specificity"],
            ["A", "45", "10", "5", "90", "0.90", "0.90"],
            ["B", "5", "3", "0", "40", "0.92", "0.93"],  # continuity-corrected 5.5/6, 40.5/44
            ["C", "17", "4", "3", "36", "0.84", "0.91"],  # within 2 pp
        ),
        # FP and FN columns swapped consistently in the header: labelling slip.
        _table(
            ["Study", "TP", "FN", "FP", "TN", "Sens (%)", "Spec (%)"],
            ["D", "40", "20", "10", "80", "80.0", "80.0"],
            ["E", "30", "5", "15", "50", "66.7", "90.9"],
        ),
    )
    assert "tp_fp_tn_fn_rate_mismatch" not in _rules(hits)


def test_tp_count_guards_permuted_columns_ppv_npv_swap_sections_and_stacked_cells(tmp_path):
    hits = _scan(
        tmp_path,
        # Header says TP FP FN TN but the columns hold TP FN TN FP.
        _table(
            ["Study", "TP", "FP", "FN", "TN", "Sensitivity (%)", "Specificity (%)"],
            ["Eggebrecht", "16", "0", "58", "22", "100", "73"],
            ["Akutsu", "30", "0", "26", "22", "100", "54"],
            ["Hazui", "27", "2", "45", "4", "93.1", "91.8"],
        ),
        # PPV and NPV headers swapped.
        _table(
            ["Biomarker", "NPV (%)", "PPV (%)", "TP", "TN", "FP", "FN"],
            ["Procalcitonin", "57.14", "86.96", "8", "40", "6", "6"],
            ["sCD14", "47.62", "89.74", "10", "35", "11", "4"],
        ),
        # Two sections with different (each internally consistent) column use.
        _table(
            ["Cut-off", "TP", "FP", "FN", "TN", "Sensitivity", "Specificity"],
            ["Total score", "Total score", "Total score", "Total score", "Total score", "Total score", "Total score"],
            ["30", "45", "13", "15", "36", "0.75", "0.73"],
            ["Subscale", "Subscale", "Subscale", "Subscale", "Subscale", "Subscale", "Subscale"],
            ["12", "40", "20", "8", "39", "0.67", "0.83"],  # FP/FN swapped in this section only
        ),
        # Stacked values separated by <break/> must not concatenate into one count.
        _table(
            ["Study", "TP", "FP", "FN", "TN", "Accuracy"],
            ["Diciolla", "177<break/>175", "35<break/>63", "64<break/>66", "764<break/>736", "0.901"],
            ["Cheng", "<p>7376</p><p>80</p>", "<p>5748</p><p>45</p>", "<p>5956</p><p>52</p>",
             "<p>7584</p><p>87</p>", "0.662"],
        ),
    )
    assert "tp_fp_tn_fn_rate_mismatch" not in _rules(hits)


# ---------------------------------------------------------------------------
# 4. fraction_pct_mismatch
# ---------------------------------------------------------------------------


def test_fraction_pct_mismatch_and_impossible_percentages(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Characteristic", "Cases", "Controls"],
            ["Female", "69/93 (64.5%)", "40/80 (50.0%)"],  # 74.2%
            ["Smoker", "2/10 (80%)", "64.0% (32/50)"],  # 20%
        ),
        _table(
            ["Reader", "Sensitivity (%)", "Specificity (%)", "Accuracy (%)"],
            ["Reader 1", "1003", "95.8", "96.0"],
            ["Reader 2", "92.1", "9582", "93.3"],
        ),
    )
    found = [h for h in hits if h["rule"] == "fraction_pct_mismatch"]
    assert len(found) == 2
    kinds = sorted(r["kind"] for h in found for r in h["evidence"]["rows"])
    assert kinds == ["fraction_percent", "fraction_percent", "impossible_percentage", "impossible_percentage"]


def test_fraction_pct_guards_rounding_small_n_weighted_dates_and_fold_change(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Characteristic", "Cases", "Controls"],
            ["Female", "80/85 (94.1%)", "41/80 (51%)"],  # 51.25 within rounding
            ["Rare", "3/4 (50%)", "0/12 (0%)"],  # n < 5, k = 0
            ["Visit date", "12/15 (2019)", "11/20 (55%)"],
            ["Ratio", "3/7 (90%)", "1/6 (17%)"],
            ["CN/a-MCI, n (% a-MCI)", "4/14 (77.8%)", "5/15 (75.0%)"],  # category ratio
        ),
        _table(
            ["Marker", "Cases (n = 50) methylated (high / low)", "Acute resection (%) n = 1774"],
            ["AGTR1", "48% (37/40)", "936/1860 (52.8)"],  # category ratio; % of column N
        ),
        _table(
            ["Stage", "Stoma (%)", "Resection (%)"],
            ["pN1-2", "27/42 (65.9)", "30/50 (40.0)"],
            foot="Percentage of row total in each column.",
        ),
        _table(
            ["Group", "Cases", "Controls"],
            ["Female", "69/93 (64.5%)", "40/80 (40.0%)"],
            caption="Survey-weighted percentages (NHANES)",
        ),
        _table(
            ["Biomarker", "Sensitivity (%)", "Specificity (%)", "Fold change (%)"],
            ["IL-6", "88.0", "91.0", "250%"],
        ),
    )
    assert "fraction_pct_mismatch" not in _rules(hits)


# ---------------------------------------------------------------------------
# 5. pooled_outside_subgroups
# ---------------------------------------------------------------------------


def test_pooled_outside_subgroups_mean_and_sd(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Characteristic", "Total (n = 200)", "Cases (n = 100)", "Controls (n = 100)", "P value"],
            ["Age, years", "61.2 ± 9.1", "54.3 ± 8.2", "55.1 ± 8.9", "0.51"],  # mean outside
            ["BMI, kg/m2", "26.1 ± 2.0", "25.8 ± 4.1", "26.4 ± 4.4", "0.32"],  # SD < 0.8 * min
            ["SBP, mmHg", "131 ± 15", "128 ± 14", "134 ± 16", "0.01"],  # fine
            ["HbA1c, %", "5.9 ± 0.4", "5.7 ± 0.9", "6.1 ± 1.0", "0.20"],  # SD below groups
            ["Smokers, n (%)", "50 (25.0)", "30 (30.0)", "20 (20.0)", "0.10"],  # counts skipped
        ),
    )
    ev = _one(hits, "pooled_outside_subgroups")
    assert {r["kind"] for r in ev["rows"]} == {"mean_outside", "sd_below_groups"}
    assert {r["row"] for r in ev["rows"]} == {"Age, years", "BMI, kg/m2", "HbA1c, %"}


def test_pooled_guards_median_counts_se_partitions_and_extra_groups(tmp_path):
    hits = _scan(
        tmp_path,
        _table(
            ["Characteristic", "Total", "Men", "Women"],
            ["Age, median (IQR)", "70 (12)", "50 (10)", "52 (11)"],
            ["Diabetes, n (%)", "90 (45.0)", "20 (20.0)", "30 (30.0)"],
            ["HbA1c, %", "6.4 ± 0.9", "5.7 ± 0.9", "6.1 ± 1.0"],  # within the 0.5 absolute margin
        ),
        _table(
            ["Characteristic", "Overall", "Arm A", "Arm B"],
            ["Weight, kg", "75.0 ± 1.1", "74.0 ± 9.0", "76.0 ± 9.5"],
            foot="Values are mean ± SEM.",
        ),
        _table(
            ["Characteristic", "Total (n = 300)", "Group A (n = 100)", "Group B (n = 100)"],
            ["Age, years", "70.0 ± 9.0", "50.0 ± 8.0", "52.0 ± 8.5"],  # Ns do not sum
        ),
        _table(
            ["Characteristic", "All", "Low", "Mid", "High"],
            ["Age, years", "70.0 ± 2.0", "50.0 ± 8.0", "52.0 ± 8.5", "54.0 ± 9.0"],
        ),
    )
    assert "pooled_outside_subgroups" not in _rules(hits)


def test_v7_xml_scan_survives_malformed_xml(tmp_path):
    path = tmp_path / "broken.nxml"
    path.write_text("<article><body><table>")
    assert v7.scan_xml(path) == []


# ---------------------------------------------------------------------------
# 6. workbook_formula_override
# ---------------------------------------------------------------------------


def _sum_sheet(path, literal_rows, literal_values, empty_rows=()):
    rng = np.random.default_rng(3780)
    inputs = np.round(rng.uniform(4.0, 6.0, size=(22, 3)), 3)
    rows = [["Rep1", "Rep2", "Rep3", "Sum"]]
    cached = {}
    for i, (a, b, c) in enumerate(inputs):
        r = i + 2
        if r in empty_rows:
            rows.append([None, None, None, literal_values.get(r, f"=SUM(A{r}:C{r})")])
            continue
        if r in literal_rows:
            rows.append([float(a), float(b), float(c), literal_values[r]])
        else:
            rows.append([float(a), float(b), float(c), f"=SUM(A{r}:C{r})"])
            cached[f"D{r}"] = float(a + b + c)
    _write_xlsx(path, {"Fig 3": rows})
    _inject_cached(path, {"xl/worksheets/sheet1.xml": cached})


def test_workbook_formula_override_catches_hardcoded_zero(tmp_path):
    path = tmp_path / "override.xlsx"
    _sum_sheet(path, {12}, {12: 0})
    hits = [h for h in sdf.scan(path) if h["rule"] == "workbook_formula_override"]
    assert len(hits) == 1
    hit = hits[0]
    assert hit["column"][:2] == ["Fig 3", "D"]
    assert hit["overrides"][0]["row"] == 12 and hit["overrides"][0]["literal"] == 0
    assert hit["template"] == "SUM(R[0]C[-3]:R[0]C[-1])".join(("=", ""))
    assert hit["module"] == "source_data_v7"
    assert worker.scanner_name(hit) == "batch_v7/workbook_formula_override"


def test_workbook_formula_override_guards(tmp_path):
    # Last-row total, a plausible literal, and an empty input row are all benign.
    cases = {
        "total.xlsx": ({23}, {23: 999.0}, ()),
        "plausible.xlsx": ({12}, {12: 15.1}, ()),
        "empty_row.xlsx": ({12}, {12: 0}, (12,)),
    }
    for name, (rows, values, empty) in cases.items():
        path = tmp_path / name
        _sum_sheet(path, rows, values, empty)
        assert "workbook_formula_override" not in {h["rule"] for h in sdf.scan(path)}, name
    # Zero input under =LOG10 (Excel gives #NUM!) and a restarted dilution chain.
    path = tmp_path / "log_zero.xlsx"
    rows, cached = [["CFU", "log10 CFU"]], {}
    for i in range(20):
        r = i + 2
        cfu = 0.0 if r == 11 else float(10 ** (4 + (i % 5) * 0.3))
        rows.append([cfu, 0 if r == 11 else f"=LOG10(A{r})"])
        if r != 11:
            cached[f"B{r}"] = np.log10(cfu)
    _write_xlsx(path, {"S": rows})
    _inject_cached(path, {"xl/worksheets/sheet1.xml": cached})
    assert "workbook_formula_override" not in {h["rule"] for h in sdf.scan(path)}
    path = tmp_path / "dilution.xlsx"
    rows, cached, value = [["NTP uM"], [1000.0]], {}, 1000.0
    for r in range(3, 26):
        if r == 14:
            rows.append([500.0])
            value = 500.0
            continue
        value /= 2
        rows.append([f"=A{r - 1}/2"])
        cached[f"A{r}"] = value
    _write_xlsx(path, {"S": rows})
    _inject_cached(path, {"xl/worksheets/sheet1.xml": cached})
    assert "workbook_formula_override" not in {h["rule"] for h in sdf.scan(path)}
    # Without cached formula results there is nothing to compare against.
    path = tmp_path / "no_cache.xlsx"
    rows = [["Rep1", "Rep2", "Sum"]] + [
        [1.0 + r, 2.0 + r, f"=SUM(A{r + 2}:B{r + 2})" if r != 8 else 0] for r in range(20)
    ]
    _write_xlsx(path, {"S": rows})
    assert "workbook_formula_override" not in {h["rule"] for h in sdf.scan(path)}


# ---------------------------------------------------------------------------
# 7. cross_sheet_column_scale
# ---------------------------------------------------------------------------


def _capacity_book(path, factor, *, extra_b=None, monotonic=False, n=30, exact=False):
    """Fig 5D repeats Fig 4E divided by a factor: rounded to 5 dp and truncated, unless exact."""
    rng = np.random.default_rng(1205)
    a = np.round(rng.uniform(150.0, 210.0, n), 4)
    if monotonic:
        a = np.sort(a)
    other = np.round(rng.uniform(0.5, 2.0, n), 4)
    b = a / factor if exact else np.round(a[: n - 4] / factor, 5)
    rows_a = [["Cycle capacity", "Coulombic efficiency"]] + [[float(x), float(y)] for x, y in zip(a, other)]
    rows_b = [["Discharge capacity", "Extra"]] + [
        [float(x), float(extra_b[i]) if extra_b is not None else None] for i, x in enumerate(b)
    ]
    _write_xlsx(path, {"Fig 4E": rows_a, "Fig 5D": rows_b})
    return a, b


def test_cross_sheet_column_scale_catches_divided_copy(tmp_path):
    path = tmp_path / "capacity.xlsx"
    _capacity_book(path, 1.05)
    hits = [h for h in sdf.scan(path) if h["rule"] == "cross_sheet_column_scale"]
    assert len(hits) == 1
    hit = hits[0]
    assert hit["a"][:2] == ["Fig 4E", "A"] and hit["b"][:2] == ["Fig 5D", "A"]
    assert abs(hit["factor"] - 1 / 1.05) < 1e-6 and hit["max_rel_err"] <= 1e-4
    assert (hit["len_a"], hit["len_b"]) == (30, 26)
    assert worker.scanner_name(hit) == "batch_v7/cross_sheet_column_scale"


def test_cross_sheet_column_scale_defers_to_existing_exact_copy_rule(tmp_path):
    path = tmp_path / "exact.xlsx"
    _capacity_book(path, 1.05, exact=True)
    rules = [h["rule"] for h in sdf.scan(path)]
    assert "multiplicative_offset" in rules and "cross_sheet_column_scale" not in rules


def test_cross_sheet_column_scale_guards(tmp_path):
    # Unit conversion, short series and a monotonic axis are benign.
    for name, kwargs in {
        "unit.xlsx": dict(factor=1000.0),
        "short.xlsx": dict(factor=1.05, n=15),
        "axis.xlsx": dict(factor=1.05, monotonic=True),
    }.items():
        path = tmp_path / name
        _capacity_book(path, **kwargs)
        assert "cross_sheet_column_scale" not in {h["rule"] for h in sdf.scan(path)}, name
    # Normalisation to a control mean: the factor equals a column mean in the source sheet.
    rng = np.random.default_rng(9)
    control = np.round(rng.uniform(0.8, 1.6, 30), 5)
    treated = np.round(rng.uniform(1.0, 3.0, 30), 5)
    mean_c = float(np.mean(control))
    path = tmp_path / "normalised.xlsx"
    _write_xlsx(
        path,
        {
            "Raw": [["Control", "Treated"]] + [[float(c), float(t)] for c, t in zip(control, treated)],
            "Plot": [["Treated plot"]] + [[float(t / mean_c)] for t in treated],
        },
    )
    assert "cross_sheet_column_scale" not in {h["rule"] for h in sdf.scan(path)}
    # Per-gene renormalisation: two columns copied with different factors.
    g1 = np.round(rng.uniform(0.5, 3.0, 30), 6)
    g2 = np.round(rng.uniform(0.5, 3.0, 30), 6)
    path = tmp_path / "renormalised.xlsx"
    _write_xlsx(
        path,
        {
            "Fig 1c": [["Cxcl10", "Apol9b"]] + [[float(a), float(b)] for a, b in zip(g1, g2)],
            "Fig S15": [["Cxcl10", "Apol9b"]]
            + [[float(a * 0.963), float(b * 1.242)] for a, b in zip(g1[:26], g2[:26])],
        },
    )
    assert "cross_sheet_column_scale" not in {h["rule"] for h in sdf.scan(path)}


# ---------------------------------------------------------------------------
# 8. v6.2 filters
# ---------------------------------------------------------------------------


def test_exact_midpoint_requires_scale_relative_separation(tmp_path):
    """Near-identical A and B (relative gap 1e-7) make any C between them a 'midpoint'."""
    path = tmp_path / "near_identical.csv"
    rng = np.random.default_rng(5)
    a = rng.uniform(1.0, 9.0, 20)
    sign = np.where(np.arange(20) % 2 == 0, 1.0, -1.0)
    b = a * (1 + sign * rng.uniform(1e-7, 3e-7, 20))
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Run1", "Run2", "Run3"])
        for x, y in zip(a, b):
            w.writerow([repr(float(x)), repr(float(y)), repr(float((x + y) / 2))])
    assert "exact_midpoint" not in {h["rule"] for h in sdf.scan(path)}
    # A genuine hardcoded midpoint at the same scale is still caught.
    path2 = tmp_path / "midpoint.csv"
    b2 = a + sign * rng.uniform(0.5, 1.5, 20)
    with path2.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Run1", "Run2", "Run3"])
        for x, y in zip(a, b2):
            w.writerow([repr(float(x)), repr(float(y)), repr(float((x + y) / 2))])
    assert "exact_midpoint" in {h["rule"] for h in sdf.scan(path2)}


def _scaled_pair_book(path, b_cells, header_b="Mutant A", cached_b=None):
    rng = np.random.default_rng(62)
    a = np.round(rng.uniform(10.0, 50.0, 30), 4)
    rows = [["Control GFP", header_b]]
    for i, x in enumerate(a):
        rows.append([float(x), b_cells(i, x) if i < 24 else None])
    _write_xlsx(path, {"GFP": rows})
    if cached_b:
        _inject_cached(path, {"xl/worksheets/sheet1.xml": {f"B{i + 2}": 1.37 * x for i, x in enumerate(a[:24])}})


def test_partial_scale_skips_formula_normalised_and_benign_headers(tmp_path):
    hard = tmp_path / "hardcoded.xlsx"
    _scaled_pair_book(hard, lambda i, x: float(1.37 * x))
    assert "partial_column_scale" in {h["rule"] for h in sdf.scan(hard)}

    live = tmp_path / "formula.xlsx"
    _scaled_pair_book(live, lambda i, x: f"=A{i + 2}*1.37", cached_b=True)
    assert "partial_column_scale" not in {h["rule"] for h in sdf.scan(live)}

    linked = tmp_path / "linked.xlsx"
    _scaled_pair_book(linked, lambda i, x: f"=A{i + 2}*$D$1", cached_b=True)
    assert "partial_column_scale" not in {h["rule"] for h in sdf.scan(linked)}

    for header in ("Expected", "Probability", "CFI", "Adjusted R2", "Fraction bound"):
        path = tmp_path / f"{header}.xlsx"
        _scaled_pair_book(path, lambda i, x: float(1.37 * x), header_b=header)
        assert "partial_column_scale" not in {h["rule"] for h in sdf.scan(path)}, header


# ---------------------------------------------------------------------------
# 9. Worker routing
# ---------------------------------------------------------------------------


def test_worker_routes_v7_rules_and_rescan_mode(monkeypatch, tmp_path):
    assert worker.scanner_name({"rule": "pooled_outside_subgroups", "module": "xml_v7"}) == "batch_v7/pooled_outside_subgroups"
    assert worker.scanner_name({"rule": "cross_sheet_column_scale"}) == "batch_v7/cross_sheet_column_scale"
    assert worker.scanner_name({"rule": "partial_column_scale", "module": "source_data_v6"}) == "batch_v6/partial_column_scale"
    monkeypatch.setenv("BATCH_SCAN_MODE", "v7_rescan")
    assert worker.rescan_mode() and worker.v7_rescan_mode() and not worker.v6_rescan_mode()

    (tmp_path / "article.nxml").write_text(
        '<article xmlns="urn:jats"><body>'
        + _table(
            ["Test", "Sensitivity", "Specificity", "LR+"],
            ["A", "0.92", "0.91", "1.10"],
        )
        + "</body></article>"
    )
    _capacity_book(tmp_path / "source.xlsx", 1.05)
    monkeypatch.setattr(worker, "rust", lambda *a, **k: [])
    rules = {h["rule"] for h in worker.scan(tmp_path)}
    assert rules == {"lr_inconsistent", "cross_sheet_column_scale"}
