"""Unit tests for batch_v5 source-data, XML stats/regression, and routing upgrades.

Covers real positive and negative fixtures distilled from Waves 27-35.
"""

import csv

import numpy as np
import openpyxl

from batch_scanner import worker
from batch_scanner.detectors import source_data_forensics as source
from batch_scanner.detectors import xml_forensics_v4 as v4
from batch_scanner.detectors import xml_forensics_v5 as v5


def _article(tmp_path, content, name="article.nxml"):
    path = tmp_path / name
    path.write_text(f'<article xmlns="urn:jats"><body>{content}</body></article>')
    return path


def _table(headers, *rows, caption=""):
    def tr(row):
        return "<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>"

    return f"<table-wrap><caption>{caption}</caption><table>{tr(headers)}{''.join(map(tr, rows))}</table></table-wrap>"


# ---------------------------------------------------------------------------
# 1. Source-data v5: exact_midpoint precision overhaul + affine/offset rules
# ---------------------------------------------------------------------------


def test_nature_3651_six_decimal_hardcoded_midpoints_detected(tmp_path):
    """#3651 (Nature PMC9200633): 6 hardcoded 6-decimal erfVII third replicates."""
    path = tmp_path / "erfvii.csv"
    rows = [
        ["erfVII_1", "erfVII_2", "erfVII_3"],
        ["0.218912", "0.219893", "0.219403"],
        ["0.354110", "0.312840", "0.333475"],
        ["0.412301", "0.498114", "0.455207"],
        ["0.521009", "0.460122", "0.490565"],
        ["0.610400", "0.688210", "0.649305"],
        ["0.731105", "0.640880", "0.685992"],
    ]
    with path.open("w", newline="") as f:
        csv.writer(f).writerows(rows)
    hits = source.scan(path)
    assert any(h["rule"] == "exact_midpoint" for h in hits)


def test_near_zero_tolerance_artifact_suppressed(tmp_path):
    """Waves 27/29/32/35: near-zero values (~1e-11) must NOT trigger exact_midpoint."""
    path = tmp_path / "currents.csv"
    rng = np.random.default_rng(42)
    a = rng.uniform(-5e-11, 5e-11, 20)
    b = rng.uniform(-5e-11, 5e-11, 20)
    c = rng.uniform(-5e-11, 5e-11, 20)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["TraceA", "TraceB", "TraceC"])
        for x, y, z in zip(a, b, c):
            w.writerow([f"{x:.15e}", f"{y:.15e}", f"{z:.15e}"])
    assert not any(h["rule"] == "exact_midpoint" for h in source.scan(path))


def test_ma_plot_identity_suppressed(tmp_path):
    """Wave 35 (#30488): MA plot where A=(E+F)/2 and M=F-E must be suppressed."""
    path = tmp_path / "ma.csv"
    rng = np.random.default_rng(7)
    x = rng.uniform(2.0, 12.0, 20)
    y = rng.uniform(2.0, 12.0, 20)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["CondE", "CondF", "A_val", "M_val"])
        for a, b in zip(x, y):
            w.writerow([a, b, (a + b) / 2, b - a])
    assert not any(h["rule"] == "exact_midpoint" for h in source.scan(path))


def test_adjacent_sd_and_subtable_header_reset_suppressed(tmp_path):
    """Wave 30/35 (#28096, #30527): column next to SD or under embedded ALL1/ave header suppressed."""
    path = tmp_path / "subtables.xlsx"
    book = openpyxl.Workbook()
    s = book.active
    s.append(["C1", "C2", "C2R1", "SD"])
    rng = np.random.default_rng(11)
    vals = rng.normal(5.0, 1.5, size=(12, 2))
    for a, b in vals:
        s.append([float(a), float(b), float((a + b) / 2), float(abs(a - b) / 2)])
    # Embedded sub-table with summary header ALL1 in col C (no SD column)
    s.append(["SampleA", "SampleB", "ALL1", "Notes"])
    for a, b in vals:
        s.append([float(a + 1), float(b + 1), float((a + b) / 2 + 1), None])
    book.save(path)
    hits = source.scan(path)
    assert not any(h["rule"] == "exact_midpoint" for h in hits)


def test_nat_commun_3649_affine_formulas_and_hardcoded_offset(tmp_path):
    """#3649 (Nat Commun PMC12032082): =K+54, =(P+Q)/2+54 formulas & hardcoded offset midpoint."""
    # Part A: live formulas via openpyxl (note openpyxl doesn't compute cached values,
    # so write a second workbook or test cached values via XML? Wait: verify BOTH:
    # 1) Hardcoded constant_offset_midpoint in CSV/XLSX
    # 2) Live formula affine_replicate_formula using a patched cached workbook)
    path_hc = tmp_path / "offset_hardcoded.csv"
    rng = np.random.default_rng(99)
    p = rng.uniform(100.0, 400.0, 20)
    q = rng.uniform(100.0, 400.0, 20)
    with path_hc.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["50nt_1", "50nt_2", "50nt_3"])
        for a, b in zip(p, q):
            w.writerow([round(float(a), 3), round(float(b), 3), round(float((a + b) / 2 + 54.0), 3)])
    hits_hc = source.scan(path_hc)
    cm_hits = [h for h in hits_hc if h["rule"] == "constant_offset_midpoint"]
    assert len(cm_hits) == 1
    assert cm_hits[0]["offset"] == 54.0
    assert worker.scanner_name(cm_hits[0]) == "batch_v5/constant_offset_midpoint"

    # Part B: live Excel formulas (=B2+54 and =(D2+E2)/2+50) with cached values populated
    path_xl = tmp_path / "formulas_3649.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["30nt_1", "30nt_2", "30nt_3", "gRNA_1", "gRNA_2", "gRNA_3"])
    for r_i, (a, b) in enumerate(zip(p, q), 2):
        ws.append([float(a), float(b), f"=B{r_i}+54", float(a + 10), float(b + 10), f"=(D{r_i}+E{r_i})/2+50"])
    wb.save(path_xl)
    # Inject cached <v> values into the saved xlsx XML so openpyxl data_only=True reads them
    import zipfile
    from xml.etree import ElementTree as ET

    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", ns)
    with zipfile.ZipFile(path_xl, "r") as zin:
        items = {name: zin.read(name) for name in zin.namelist()}
    root = ET.fromstring(items["xl/worksheets/sheet1.xml"])
    for row_el in root.findall(f".//{{{ns}}}row"):
        r_num = int(row_el.attrib["r"])
        if r_num < 2:
            continue
        a_v, b_v = float(p[r_num - 2]), float(q[r_num - 2])
        for c_el in row_el.findall(f"{{{ns}}}c"):
            ref = c_el.attrib["r"]
            if ref.startswith("C"):
                c_el.attrib.pop("t", None)
                v_el = c_el.find(f"{{{ns}}}v")
                if v_el is None:
                    v_el = ET.SubElement(c_el, f"{{{ns}}}v")
                v_el.text = str(b_v + 54.0)
            elif ref.startswith("F"):
                c_el.attrib.pop("t", None)
                v_el = c_el.find(f"{{{ns}}}v")
                if v_el is None:
                    v_el = ET.SubElement(c_el, f"{{{ns}}}v")
                v_el.text = str((a_v + b_v + 20.0) / 2.0 + 50.0)
    items["xl/worksheets/sheet1.xml"] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(path_xl, "w") as zout:
        for name, data in items.items():
            zout.writestr(name, data)

    hits_xl = source.scan(path_xl)
    aff = [h for h in hits_xl if h["rule"] == "affine_replicate_formula"]
    assert {h["kind"] for h in aff} == {"shifted_sibling", "shifted_midpoint"}
    assert all(worker.scanner_name(h) == "batch_v5/affine_replicate_formula" for h in aff)


# ---------------------------------------------------------------------------
# 2. XML v5: regression table-formula sign flip, reciprocal HR, CI, statcheck
# ---------------------------------------------------------------------------


def test_3659_table_formula_sign_flip_and_reciprocal_hr(tmp_path):
    """#3659 (Cell Death Dis PMC5833418): AATBC reciprocal HR + LINC00937 sign flip."""
    xml = (
        _table(
            ["lncRNA", "β", "HR", "P"],
            ["AATBC", "0.7521141", "0.471369", "0.001"],
            ["NCK1-AS1", "1.053120", "2.866581", "0.002"],
            ["LINC00937", "-1.0104329", "0.3640613", "0.000"],
            ["LINC00173", "-0.479261", "0.619241", "0.010"],
        )
        + "<p>The prognostic risk score = (0.7521141 × expression of AATBC) "
        "+ (1.053120 × expression of NCK1-AS1) "
        "+ (1.0104329 × expression of LINC00937) "
        "+ (-0.479261 × expression of LINC00173). High-risk patients had worse survival.</p>"
    )
    hits = v5.scan_xml(_article(tmp_path, xml))
    by_rule = {h["rule"]: h for h in hits}
    assert "table_formula_sign_flip" in by_rule
    assert by_rule["table_formula_sign_flip"]["evidence"]["flips"][0]["predictor"] == "LINC00937"
    assert "regression_reciprocal_hr" in by_rule
    assert by_rule["regression_reciprocal_hr"]["evidence"]["term"] == "AATBC"
    assert all(worker.scanner_name(h) == "batch_v5/" + h["rule"] for h in hits)


def test_3642_cell_malformed_ci_token_and_reversed_bounds(tmp_path):
    """#3642 (Cell PMC11844349): dropped decimal '085' and reversed split CI bounds."""
    xml = _table(
        ["Variant", "OR", "Lower 95% CI", "Upper 95% CI"],
        ["rs1", "0.82", "0.75", "0.90"],
        ["rs2", "0.88", "0.80", "0.97"],
        ["rs34957764", "1.75", "1.97", "1.56"],
        ["rs1666698", "0.80", "085", "0.74"],
    )
    hits = v5.scan_xml(_article(tmp_path, xml))
    reasons = {h["evidence"]["reason"] for h in hits if h["rule"] == "malformed_ci_token"}
    assert reasons == {"dropped_decimal", "reversed_ci_bounds"}


def test_3654_cross_model_digit_drop(tmp_path):
    """#3654 (Crit Care PMC2206516): Model C 0.09 (1.05-1.13) vs Model E 1.09 (1.05-1.13)."""
    xml = _table(
        ["Predictor", "Model C OR", "Model C 95% CI", "Model E OR", "Model E 95% CI"],
        ["APACHE II", "0.09", "1.05–1.13", "1.09", "1.05–1.13"],
    )
    hits = v5.scan_xml(_article(tmp_path, xml))
    assert [h["rule"] for h in hits] == ["cross_model_digit_drop"]
    assert hits[0]["evidence"]["bad_ratio"] == "0.09"
    assert hits[0]["evidence"]["sibling_ratio"] == "1.09"


def test_3656_repeated_stat_collision_and_adjusted_negative(tmp_path):
    """#3656 (PNAS PMC9894236): identical F(3,35)=6.28 with p=0.08 vs p=0.34."""
    xml = "<p>In CA1, F(3, 35) = 6.28, p = 0.08; in CA3, F(3, 35) = 6.28, p = 0.34.</p>"
    hits = v5.scan_xml(_article(tmp_path, xml))
    assert any(h["rule"] == "repeated_stat_collision" for h in hits)

    # Negative: raw p vs Bonferroni adjusted p on the same stat must NOT trigger
    neg = "<p>Primary test F(3, 35) = 6.28, p = 0.002 (Bonferroni adjusted p = 0.04, F(3, 35) = 6.28, p = 0.04).</p>"
    assert not any(h["rule"] == "repeated_stat_collision" for h in v5.scan_xml(_article(tmp_path, neg)))


def test_3653_statcheck_caption_cluster_and_29533_variance_test_guard(tmp_path):
    """#3653 (Nat Commun): >=3 severe F/p discrepancies; #29533 two-tailed variance test suppressed."""
    xml = (
        "<p>Figure 8a: F(4, 47) = 33.456, p = 0.043; "
        "Figure 8b: F(4, 49) = 41.46, p = 0.038; "
        "Figure 8c: F(3, 35) = 45.455, p = 0.003.</p>"
    )
    hits = v5.scan_xml(_article(tmp_path, xml))
    cluster = [h for h in hits if h["rule"] == "statcheck_caption_cluster"]
    assert len(cluster) == 1 and cluster[0]["evidence"]["count"] == 3

    # Negative (#29533 pattern): explicit two-tailed F-test for equality of variances
    var_xml = (
        "<p>A two-tailed F-test for equality of variances gave F(12, 12) = 0.28, p = 0.036, "
        "and a second variance test gave F(15, 15) = 0.16, p = 0.001.</p>"
    )
    assert not v5.scan_xml(_article(tmp_path, var_xml))
    assert not v4.scan_xml(_article(tmp_path, var_xml))
