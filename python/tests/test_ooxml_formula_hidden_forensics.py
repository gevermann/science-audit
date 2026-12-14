"""Round-trip synthetic workbooks through actual OOXML, including Excel caches."""

import json
import time
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from lxml import etree as ET
from openpyxl import Workbook

from tools.scanners.ooxml_formula_hidden_forensics_scanner import (
    OUT,
    evaluate,
    scan_book,
)


def book(name):
    w = Workbook()
    w.active.title = name
    return w


def run(w, cache=None, shared=False):
    with TemporaryDirectory() as d:
        p = Path(d) / "test.xlsx"
        w.save(p)
        if cache or shared:
            old = p.read_bytes()
            from io import BytesIO

            with ZipFile(BytesIO(old)) as src, ZipFile(p, "w", ZIP_DEFLATED) as z:
                for key in src.namelist():
                    data = src.read(key)
                    if key == "xl/worksheets/sheet1.xml":
                        root = ET.fromstring(data)
                        for cell in root.iter("{*}c"):
                            a = cell.get("r")
                            if a in (cache or {}):
                                cell.find("{*}v").text = cache[a]
                            if (
                                shared
                                and a.startswith("E")
                                and (f := cell.find("{*}f")) is not None
                            ):
                                f.set("t", "shared")
                                f.set("si", "0")
                                if a != "E2":
                                    f.text = None
                                else:
                                    f.set("ref", "E2:E10")
                        data = ET.tostring(root)
                    z.writestr(key, data)
        return scan_book(p)


def f1(name, label, formula, axis="Sample"):
    w = book(name)
    w.active.append([axis, "Control", label])
    w.active.append(["A", 2.55, "=" + formula])
    w.create_sheet("Fig 2a")["C4"] = 1.24
    return run(w)


def f2(hidden, transpose=False, helper=False):
    w = book("Raw measurements")
    s = w.active
    data = [["Condition"] + ["Rep " + str(i) for i in range(1, 9)]]
    for i in range(6):
        data.append(
            ["Drug " + str(i)]
            + [
                1000.12 + j if i == 2 and hidden else 10.3 + j + i / 10
                for j in range(8)
            ]
        )
    for row in zip(*data) if transpose else data:
        s.append(list(row))
    if helper:
        s.title = "Chart helper"
    if transpose:
        s.column_dimensions["D"].hidden = True
    else:
        s.row_dimensions[4].hidden = True
        if hidden:
            s["B9"] = "=AVERAGE(B2:B3,B5:B7)"
    return run(w)


def tab(state, name):
    w = book(name)
    s = w.active
    s.append(["Treatment", "Rep 1", "Rep 2", "Rep 3"])
    for i in range(3):
        s.append(["Drug " + str(i), i + 2.3, i + 3.4, i + 4.56])
    w.create_sheet("Visible")
    s.sheet_state = state
    return run(w)


def f3(value, cache, shared=False, fn="AVERAGE(B@:D@)"):
    w = book("Summaries")
    s = w.active
    s.append(["ID", "A", "B", "C", "Mean"])
    for i in range(2, 11):
        s.append(
            [i, 1.21, 2.25, 3.47, value if i == 6 else "=" + fn.replace("@", str(i))]
        )
    return run(w, {"E4": cache}, shared)


def f4(values, label="Treated", transpose=False):
    w = book("Raw replicates")
    data = [
        ["Treatment"] + ["Replicate " + str(i + 1) for i in range(len(values))],
        ["Control", *values],
        [label, *values],
    ]
    for row in zip(*data) if transpose else data:
        w.active.append(list(row))
    return run(w)


def inverse(groups):
    from openpyxl.utils import get_column_letter
    from scipy.stats import t

    w = book("Raw measurements")
    cache = {}
    for i in range(1, groups + 1):
        c = get_column_letter(i)
        p = 0.049 if i == 1 else 0.032
        critical = t.isf(p / 2, 9)
        spread = 2 * 10**0.5 / critical
        for r, value in enumerate(
            [p, i + 2, i, f"=_xlfn.T.INV.2T({c}1,9)", f"=ABS({c}2-{c}3)*SQRT(10)/{c}4"],
            1,
        ):
            w.active[c + str(r)] = value
        cache[c + "4"] = str(critical)
        cache[c + "5"] = str(spread)
        for j in range(10):
            z = (0.9**0.5) * (-1 if j < 5 else 1)
            w.active[c + str(j + 6)] = z
            a = c + str(j + 16)
            w.active[a] = f"={c}2+{c}5*{c}{j + 6}"
            cache[a] = str(i + 2 + spread * z)
    return run(w, cache)


def whole_column():
    w = book("Counts")
    w.active.append(["x", "=COUNT(A:A)", "=AVERAGE(A:A)"])
    w.active.append([2])
    w.active.append([4])
    return run(w, {"B1": "2", "C1": "3"})


def unlabeled_reps(delta):
    w = book("Raw measurements")
    w.active.append(["Control", "Drug X"])
    for x in [2.456, 3.678, 9.654]:
        w.active.append([x, x + delta])
    return run(w)


def capped():
    w = book("Tests")
    w.active.append(["P", "Bonferroni adjusted P-value"])
    for i in range(2, 10):
        w.active.append([0.58 if i == 5 else 0.01, 1 if i == 5 else f"=A{i}*6"])
    return run(w)


def repeated_heading():
    w = book("Fig 4d")
    s = w.active
    s["I1"] = "Relative tumour volume (V/V0)"
    s["I44"] = "PBS +"
    s["B56"] = 1972.6
    s["I56"] = "=B56/43.9"
    return run(w)


def examples():
    yield "F1", None, repeated_heading, ()
    yield "F1", "scale_or_offset", f1, ("Raw traces", "Treatment", "B2*1.25", "Time")
    yield "F1", None, f1, ("Raw measurements", "Primary ID", "RAND()*100")
    yield "F3", None, capped, ()
    yield "F1", "inverse", inverse, (2,)
    yield "F1", None, inverse, (1,)
    yield "F1", None, f1, ("Fig 2h", "OD600nm (1/4)", "B2*4")
    yield "F1", None, f1, ("Fig 2h", "Treatment week", "B2-8")
    yield "F3", None, whole_column, ()
    yield "F4", "vector", unlabeled_reps, (0.0000009,)
    yield "F4", None, unlabeled_reps, (0.0000011,)
    for f, kind in [
        ("RAND()", "rng"),
        ("RANDBETWEEN(1,9)", "rng"),
        ("_xlfn.RANDARRAY(1,1)", "rng"),
        ("NORM.INV(RAND(),1,2)", "rng"),
        ("B2*1.2", "scale_or_offset"),
        ("B2+3000", "scale_or_offset"),
        ("'Fig 2a'!C4", "copy"),
        ("B2", "copy"),
    ]:
        yield "F1", kind, f1, ("Raw measurements", "Treated", f)
    for name in ["Simulation", "Bootstrap", "Model", "Randomization", "Monte Carlo"]:
        yield "F1", None, f1, (name, "Treated", "RAND()")
    for label in [
        "Normalized",
        "Fold change",
        "Unit conversion",
        "Mean",
        "SD",
        "SEM",
        "Ratio",
        "Relative",
        "%",
        "Delta",
        "dCt",
        "ddCt",
        "Log",
        "AUC",
        "Fit",
        "Calibration",
        "Corrected",
        "Shifted for display",
        "Baseline-subtracted",
        "Time",
        "Wavelength",
    ]:
        yield "F1", None, f1, ("Raw", label, "B2*1000")
    for tr in [False, True]:
        yield "F2", "columns" if tr else "rows", f2, (True, tr)
        yield "F2", None, f2, (False, tr)
        yield "F2", None, f2, (True, tr, True)
    for state in ["hidden", "veryHidden"]:
        yield "F2", "worksheet", tab, (state, "Raw measurements")
        yield "F2", None, tab, (state, "Chart helper")
    for shared in [False, True]:
        yield "F3", "override", f3, (11.23, "2.31", shared)
        yield "F3", "cache", f3, (2.31, "7.42", shared)
        yield "F3", None, f3, (2.3, "2.3", shared)
        yield "F3", None, f3, (2, "2", shared)
    yield "F3", "override", f3, (9.94, "0.538", False, "B@/C@")
    for tr in [False, True]:
        yield "F4", "vector", f4, ([1.235, 4.356, 9.847], "Treated", tr)
        yield "F4", None, f4, ([1.235, 4.356, 9.847], "Control", tr)
        yield "F4", None, f4, ([111, 123, 124], "Drug", tr)
        yield "F4", None, f4, ([0, 1, 100], "Drug", tr)
        yield "F4", None, f4, ([1.2, 3.4, 1.1], "Drug", tr)


class Fixtures(unittest.TestCase):
    def test_plants(self):
        stats = {k: Counter() for k in ["F1", "F2", "F3", "F4"]}
        for rule, kind, fn, args in examples():
            with self.subTest(rule=rule, args=args):
                tic = time.perf_counter()
                hits = fn(*args)
                stats[rule]["seconds"] += time.perf_counter() - tic
                self.assertEqual(
                    [(h["rule"], h["kind"]) for h in hits],
                    [(rule, kind)] if kind else [],
                )
                stats[rule]["plants" if kind else "clean"] += 1
                if kind == "rows":
                    self.assertEqual(hits[0]["summary"]["cell"], "B9")
                if kind == "cache":
                    self.assertAlmostEqual(hits[0]["expected"], 2.31)
                if kind == "override":
                    self.assertEqual(hits[0]["cell"], "E6")
        if __name__ == "__main__":
            (OUT / "synthetic.json").write_text(json.dumps(stats, indent=1))

    def test_math(self):
        for fn, n in [
            ("SUM", 6),
            ("AVERAGE", 2),
            ("STDEV", 1),
            ("STDEV.S", 1),
            ("STDEV.P", (2 / 3) ** 0.5),
            ("MIN", 1),
            ("MAX", 3),
            ("MEDIAN", 2),
            ("COUNT", 3),
        ]:
            self.assertAlmostEqual(
                evaluate(fn + "($A$1:A3)", {"A1": "1", "A2": "2", "A3": "3"})[0], n
            )
        self.assertEqual(evaluate("2^3+((6-2)*3)/2", {})[0], 14)
        with self.assertRaises(ValueError):
            evaluate('WEBSERVICE("url")', {})
        with self.assertRaises(KeyError):
            evaluate("SUM(A1:A3)", {"A1": "1"})


if __name__ == "__main__":
    unittest.main()
