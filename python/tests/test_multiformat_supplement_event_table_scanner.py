"""Planted and deliberately confounded supplement tables."""

import csv
import io
import random
import zipfile
from pathlib import Path

import pytest
import xlwt
from openpyxl import Workbook

from tools.scanners.multiformat_supplement_event_table_scanner import scan_paper


def table(rows, sep=","):
    out = io.StringIO()
    csv.writer(out, delimiter=sep).writerows(rows)
    return out.getvalue()


def data(n=32):
    rng = random.Random(1237)
    return [[rng.uniform(0.1, 50) for _ in range(4)] for _ in range(n)]


def run(tmp_path, rows, ext="csv", xml=None):
    p = tmp_path / ("trial." + ext)
    if ext == "xls":
        w = xlwt.Workbook()
        s = w.add_sheet("Raw")
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                s.write(i, j, v)
        w.save(str(p))
    elif ext == "xlsx":
        w = Workbook()
        for row in rows:
            w.active.append(row)
        w.save(p)
    else:
        p.write_text(table(rows, "," if ext == "csv" else "\t"))
    result = scan_paper([p], xml)
    assert not result["errors"]
    return result["hits"]


@pytest.mark.parametrize("permuted", [True, False])
def test_event_zip(tmp_path, permuted):
    p = tmp_path / "supp.zip"
    a = data()
    with zipfile.ZipFile(p, "w") as z:
        for name, values, sep in [
            ("low.csv", a, ","),
            ("high.tsv", a[::-1] if permuted else a, "\t"),
        ]:
            z.writestr(
                name,
                table(
                    [["time", "m/z", "FSC-A", "SSC-A"]]
                    + [[i, i * 3, x, y] for i, (x, y, *_) in enumerate(values)],
                    sep,
                ),
            )
    result = scan_paper([p])
    assert result == scan_paper([p])
    (h,) = result["hits"]
    assert (h["kind"], h["ordered"], h["n"]) == ("M1", not permuted, 32)
    assert h["left"]["fields"] == ["fsc a", "ssc a"]


@pytest.mark.parametrize("n", [19, 20])
def test_threshold_and_padding(tmp_path, n):
    a = data(n) + [[0] * 4] * 40
    rows = [["dose", "frame", "amplitude", "duration"]] + [
        [dose, i, x, y] for dose in (1, 2) for i, (x, y, *_) in enumerate(a)
    ]
    hits = run(tmp_path, rows, "txt")
    assert [h["n"] for h in hits] == ([20] if n == 20 else [])


@pytest.mark.parametrize("ext", ["csv", "tsv", "xlsx", "xls"])
@pytest.mark.parametrize("scale", [1, -3])
def test_abundance(tmp_path, ext, scale):
    rows = [
        ["protein", "LFQ intensity sample A", "LFQ intensity sample B", "TMT 127N"]
    ] + [
        [i, x, x if scale == 1 else scale * x + 7, z]
        for i, (x, y, z, w) in enumerate(data())
    ]
    (h,) = run(tmp_path, rows, ext)
    assert h["kind"] == "M2" and h["n"] == 32 and h["exact"] == (scale == 1)
    assert h["residual"] < 1e-10 and h["slope"] == pytest.approx(1 / scale)


@pytest.mark.parametrize(
    "confound",
    ["grid", "normalized", "axis", "near", "taxonomy", "calibration", "summary"],
)
def test_matrix_negatives(tmp_path, confound):
    names = {
        "normalized": "sample 2 normalized",
        "summary": "sample 2 mean",
        "axis": "sample 2 retention time",
        "taxonomy": "root;k bacteria;f S24-7;g",
    }
    rows = [
        [
            "sample 1",
            names.get(confound, "sample 2"),
            "m/z",
            "wavelength",
            "time",
            "x coordinate",
        ]
    ]
    for i, (x, y, z, w) in enumerate(data()):
        if confound == "grid":
            x = i * 0.012345
        rows.append(
            [x, x + (0.0001 if confound == "near" and i == 18 else 0), y, y, y, y]
        )
    if confound == "calibration":
        rows.insert(0, ["Synthetic calibration ladder"])
    assert not run(tmp_path, rows)


def test_formula_cached_values(tmp_path):
    p = tmp_path / "derived.xlsx"
    w = Workbook()
    w.active.append(["sample A", "sample B"])
    for i, (x, *_) in enumerate(data(), 2):
        w.active.append([x, f"=A{i}"])
    w.save(p)
    with (
        zipfile.ZipFile(p) as src,
        zipfile.ZipFile(tmp_path / "cache.xlsx", "w") as dst,
    ):
        for name in src.namelist():
            b = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                for x, *_ in data():
                    b = b.replace(b"</f><v></v>", f"</f><v>{x:.16g}</v>".encode(), 1)
            dst.writestr(name, b)
    result = scan_paper([tmp_path / "cache.xlsx"])
    assert not result["hits"] and result["stats"]["formula_exclusions"] >= 1


@pytest.mark.parametrize(
    "mode", ["cloned", "visits", "same arm", "quantized", "independent"]
)
def test_ipd(tmp_path, mode):
    a = data()
    if mode != "independent":
        a[-1] = a[0]
    rows = [["patient_id", "arm", "creatinine", "insulin", "glucose", "troponin"]]
    for i, row in enumerate(a):
        if mode == "quantized":
            row = [round(x) % 6 for x in row]
        rows.append(
            [
                0 if mode == "visits" and i == 31 else i,
                "A" if i < 16 or (mode == "same arm" and i == 31) else "B",
                *row,
            ]
        )
    hits = run(tmp_path, rows, "tsv")
    assert [h["kind"] for h in hits] == (["M3"] if mode == "cloned" else [])


@pytest.mark.parametrize("wrong", [True, False])
def test_jats(tmp_path, wrong):
    p = tmp_path / "article.xml"
    p.write_text(f"""<article><table-wrap id="T1"><table>
    <tr><th>Variable</th><th>A (n={5 if wrong else 3})</th><th>B (n=3)</th></tr>
    <tr><td>GLU, mean (SD)</td><td>{"5.7 (2.0)" if wrong else "2.0 (1.0)"}</td><td>2.0 (1.0)</td></tr>
    <tr><td>Death, n (%)</td><td>{2 if wrong else 1} (33%)</td><td>1 (33%)</td></tr>
    </table></table-wrap></article>""")
    rows = [["animal ID", "arm", "GLU", "Death"]] + [
        [i, "AB"[i // 3], i % 3 + 1.01, int(i % 3 == 0)] for i in range(6)
    ]
    assert {h["metric"] for h in run(tmp_path, rows, xml=p)} == (
        {"n", "mean", "sd", "events"} if wrong else set()
    )


@pytest.mark.parametrize(
    "name", ["../escape.csv", "/escape.tsv", "C:\\evil.xls", "inside/../../x.csv"]
)
def test_archive_rejected(tmp_path, name):
    p = tmp_path / "supp.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(name, b"1,2")
    assert "unsafe" in scan_paper([p])["errors"][0][1]


def test_bomb(tmp_path):
    p = tmp_path / "bomb.zip"
    with zipfile.ZipFile(p, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("data.csv", b"0" * 2**21)
    assert "unsafe" in scan_paper([p])["errors"][0][1]


def test_history():
    p = next(
        Path(
            "data/sweeps/contagion_portfolio_w21/portfolios/PMC11017241/PMC10978931"
        ).glob("*.xlsx"),
        None,
    )
    if not p:
        pytest.skip("historical workbook not cached")
    result = scan_paper([p])
    assert not result["errors"]
    assert sorted(
        h["n"] for h in result["hits"] if h["kind"] == "M1" and h["ordered"]
    ) == [866, 901, 1268]
    assert len(result["hits"]) == 3


def test_numeric_labels_are_format_independent(tmp_path):
    a = data()
    for suffix, group in [("csv", "0"), ("tsv", "0.0")]:
        (tmp_path / f"arm.{suffix}").write_text(
            table(
                [["arm", "amplitude", "duration"]] + [[group, x, y] for x, y, *_ in a]
            )
        )
    assert not scan_paper(tmp_path.iterdir())["hits"]


def test_ipd_additional_endpoint_differs(tmp_path):
    a = data()
    a[-1] = a[0]
    rows = [["animal id", "group", "a", "b", "c", "d", "other"]] + [
        [i, i % 2, *values, data()[i][2] ** 2] for i, values in enumerate(a)
    ]
    (h,) = run(tmp_path, rows)
    assert h["fields"] == ["a", "b", "c", "d"]


def test_figure_labels_alone_do_not_define_samples(tmp_path):
    for name in ["Fig. 1a", "SI Fig 17a"]:
        (tmp_path / (name + ".csv")).write_text(
            table([["amplitude", "duration"]] + [row[:2] for row in data()])
        )
    assert not scan_paper(tmp_path.iterdir())["hits"]


def test_ods(tmp_path):
    p = tmp_path / "matrix.ods"
    from odf.opendocument import OpenDocumentSpreadsheet
    from odf.table import Table, TableCell, TableRow
    from odf.text import P

    doc = OpenDocumentSpreadsheet()
    sheet = Table(name="Raw")
    doc.spreadsheet.addElement(sheet)
    for values in [["sample A", "sample B"]] + [[x, x] for x, *_ in data()]:
        row = TableRow()
        sheet.addElement(row)
        for v in values:
            cell = (
                TableCell(valuetype="string")
                if isinstance(v, str)
                else TableCell(valuetype="float", value=v)
            )
            cell.addElement(P(text=str(v)))
            row.addElement(cell)
    doc.save(str(p))
    result = scan_paper([p])
    assert result["errors"] == []
    assert [h["kind"] for h in result["hits"]] == ["M2"]


@pytest.mark.parametrize("same", [True, False])
def test_wave_is_only_an_alignment_key(tmp_path, same):
    rows = [["Dose 1", "", "Dose 2", ""], ["#Wave", "#Intensity"] * 2]
    rows.extend([[z, x, z, x if same else y] for x, y, z, _ in data()])
    assert [h["kind"] for h in run(tmp_path, rows)] == (["M2"] if same else [])


def test_nested_time_is_not_a_sample(tmp_path):
    rows = [["wt", "ctrl"], ["Time (h)", "Time (h)"]] + [[x, x] for x, *_ in data()]
    assert not run(tmp_path, rows)


def test_region_id_is_not_subject(tmp_path):
    rows = [["Name", "Group", "ID", "homecage 1", "homecage 2", "ISO 1", "ISO 2"]]
    a = data()
    a[-1] = a[0]
    rows.extend([[f"region{i}", i % 2, i, *values] for i, values in enumerate(a)])
    assert not run(tmp_path, rows)
