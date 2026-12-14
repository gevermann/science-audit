"""Regression checks using actual OOXML and deterministic planted examples."""

import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from openpyxl import Workbook

from tools.scanners import displaced_peak_and_synthetic_series_scanner as sc


def book(columns, name="Animal weights", formula=False):
    w = Workbook()
    s = w.active
    s.title = name
    s.append(list(columns))
    for row in zip(*columns.values()):
        s.append([float(x) for x in row])
    data = BytesIO()
    w.save(data)
    if formula:
        output = BytesIO()
        import re

        with ZipFile(data) as z, ZipFile(output, "w") as dest:
            for path in z.namelist():
                raw = z.read(path)
                if path.endswith("sheet1.xml"):
                    raw = re.sub(
                        rb'(<c r="B(\d+)" t="n">)<v>', rb"\1<f>A\2+4</f><v>", raw
                    )
                dest.writestr(path, raw)
        return output
    return data


def screen(*args, **kw):
    return sc.scan(sc.worksheets(book(*args, **kw)))


def traces(mode="empirical", shifts=(6, -4)):
    t = np.arange(-20, 21, dtype=float)
    a = np.ones(160)
    b = np.ones(160) * 7
    for j, (i, dx) in enumerate(zip((35, 116), shifts)):
        q = ((t - 0.26) / (3.5 + j)) ** 2
        v = np.exp(-q) if mode == "gaussian" else 1 / (1 + q)
        if mode not in ("gaussian", "lorentzian"):
            v *= 1 + 0.28 * np.tanh(t / 3) + 0.018 * np.sin(t * 2.47 + j)
        if mode == "plateau":
            v = np.minimum(v, 0.8)
        if mode == "quantized":
            v = np.round(v, 1)
        a[i - 20 : i + 21] += v
        b[i + dx - 20 : i + dx + 21] += (1.8 + j) * v
    return {"Wavelength (nm)": np.arange(160) * 0.25, "Sample A": a, "Sample B": b}


class Synthetic(unittest.TestCase):
    def setUp(self):
        self.x = np.random.default_rng(1609).uniform(14, 25, 18)

    def test_displaced(self):
        (hit,) = screen(traces(), "Raman")["hits"]
        self.assertEqual(hit["kind"], "D1")
        self.assertEqual([p["dx"] for p in hit["peaks"]], [1.5, -1])
        for p in hit["peaks"]:
            self.assertGreaterEqual(p["n"], 15)
            self.assertGreater(p["curvature_r"], 0.9999)
            self.assertLess(p["max_abs"], 1e-12)
            self.assertGreater(p["profile_cosine"], 0.9999)

    def test_single_named_samples(self):
        cols = traces()
        (hit,) = screen({k: v[:75] for k, v in cols.items()}, "Raman")["hits"]
        self.assertEqual(len(hit["peaks"]), 1)
        self.assertEqual(hit["peaks"][0]["dx"], 1.5)

    def test_peak_guards(self):
        for mode in ("gaussian", "lorentzian", "plateau", "quantized"):
            with self.subTest(mode=mode):
                self.assertFalse(screen(traces(mode), "XRD")["hits"])
        self.assertFalse(screen(traces(shifts=(3, 3)), "FTIR")["hits"])

    def test_arms(self):
        for name, y, kind in [
            ("Body weight", self.x + 4, "D2a"),
            ("Tumor volume", self.x * 1.1, "D2b"),
        ]:
            (h,) = screen({"Arm A": self.x, "Arm B": y}, name)["hits"]
            self.assertEqual((h["kind"], h["n"]), (kind, 18))
            self.assertLess(h["max_abs"], 1e-12)

    def test_geometric(self):
        y = 1.123 * 1.12 ** np.arange(8)
        for t, unequal in [
            (np.arange(8), False),
            ([0, 3, 7, 14, 21, 22, 24, 30], True),
        ]:
            (h,) = screen({"Time (days)": t, "Mouse A": y}, "Tumor growth")["hits"]
            self.assertEqual((h["kind"], h["unequal_time"]), ("D2c", unequal))
            self.assertLess(h["cv"], 1e-12)

    def test_units_dilutions(self):
        for k in (2, 10, 100, 1000, 0.5, 0.001):
            self.assertFalse(screen({"Arm A": self.x, "Arm B": self.x * k})["hits"])
        self.assertFalse(screen({"A": self.x, "B": self.x + 273.15})["hits"])
        for k in (2.0, 10.0, 0.5, 1.1):
            x = 1.111 * k ** np.arange(14)
            self.assertFalse(
                screen({"Concentration": x, "Time": x, "Wavelength": x}, "ELISA")[
                    "index"
                ]
            )
            self.assertFalse(
                screen({"Concentration": x, "Time": x, "Wavelength": x}, "ELISA")[
                    "hits"
                ]
            )

    def test_derived(self):
        out = screen({"Animal A": self.x, "Animal B": self.x + 4}, formula=True)
        self.assertEqual(out["stats"]["formulas"], 18)
        self.assertFalse(out["hits"])
        self.assertEqual(len(out["index"]), 1)
        self.assertFalse(
            screen({"Animal A": self.x, "Normalized to control": self.x * 1.1})["hits"]
        )

    def test_noise_and_counters(self):
        self.assertFalse(screen({"Animal A": self.x, "Animal B": self.x[::-1]})["hits"])
        self.assertFalse(
            screen(
                {"Animal A": self.x, "Animal B": self.x + 4 + np.linspace(0, 0.001, 18)}
            )["hits"]
        )
        self.assertFalse(screen({"A": np.arange(16), "B": np.arange(16) + 5})["hits"])
        self.assertFalse(screen({"A": self.x[:9], "B": self.x[:9] + 4})["hits"])

    def test_dynamic_range(self):
        x = np.r_[1.0, np.arange(1.0, 15.0) * 1e-20]
        y = x.copy()
        y[2:] *= 2
        self.assertFalse(sc.affine(x, y))

    def test_cross_paper(self):
        for target in (self.x, self.x * 2.321 - 8):
            values = [self.x, target, self.x[::-1]]
            books = [
                {"pid": pid, "value": v}
                for pid, v in zip(["PMC1", "PMC2", "PMC3"], values)
            ]
            records = [screen({"Raw": v})["index"] for v in values]
            with patch.object(
                sc,
                "vector",
                lambda b, _: (b["value"], {"pmcid": b["pid"], "header": "Raw"}),
            ):
                (h,) = sc.cross_paper(books, records)
                self.assertEqual(
                    (h["source"]["pmcid"], h["target"]["pmcid"]), ("PMC1", "PMC2")
                )
                self.assertLess(h["max_abs"], 1e-12)
                books[1]["pid"] = "PMC1"
                self.assertFalse(list(sc.cross_paper(books, records)))
            self.assertFalse(sc.affine(self.x, target + np.linspace(0, 0.01, 18)))
        for y in (np.arange(50) * 0.01, np.geomspace(0.1, 100, 30), self.x[:11]):
            self.assertFalse(sc.empirical(y))


class Historical(unittest.TestCase):
    def test_pmc11790874(self):
        path = Path("data/sweeps/biomed_xlsx_w14/books/PMC11790874.xlsx")
        if not path.exists():
            self.skipTest("source workbook unavailable")
        self.assertEqual(
            sc.sha(path.read_bytes()),
            "6a8961f87b5a19fbbba046238b0ca4c6b7312a5047e46946e7effd99af6d51c3",
        )
        hits = sc.scan(sc.worksheets(path))["hits"]
        weights = [
            h
            for h in hits
            if h["kind"] == "D2a"
            and h["source"]["sheet"] == "Figure 5f"
            and h["target"]["sheet"] == "Figure 5k"
        ]
        self.assertEqual(
            (sum(h["n"] for h in weights), sum(h["paired"] for h in weights)), (57, 58)
        )
        for h in weights:
            self.assertAlmostEqual(h["offset"], 4)
            self.assertLess(h["max_abs"], 1e-12)
        (v,) = [
            h
            for h in hits
            if h["kind"] == "D2b"
            and h["source"]["sheet"] == "Figure 5h"
            and h["target"]["sheet"] == "Figure 5c"
        ]
        self.assertAlmostEqual(v["gain"], 1.1)
        self.assertLess(v["max_abs"], 2e-13)
        for key in ("source", "target"):
            self.assertEqual(
                v[key]["cells"][-35:],
                [f"{c}{i}" for i in range(4, 11) for c in "MNOPQ"],
            )
