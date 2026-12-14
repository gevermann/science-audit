"""Deterministic positives and counterexamples for each screen."""

import unittest
from collections import Counter

import numpy as np

from tools.scanners import preclinical_workbook_physics_scanner as s


def table(headers, rows, xml=b"<article/>"):
    labels = [[1, i, v] for i, v in enumerate(headers, 1)]
    cells = []
    for i, row in enumerate(rows, 2):
        for j, v in enumerate(row, 1):
            if isinstance(v, str):
                labels.append([i, j, v])
            elif v is not None:
                cells.append((i, j, v))
    r, c, x = map(np.array, zip(*cells))
    return s.sheet_checks(labels, r, c, x, s.claims(xml), Counter())


class TestCt(unittest.TestCase):
    def test_calibrator(self):
        header = ["Group", "Target Ct", "GAPDH Ct", "ΔCt", "ΔΔCt", "Fold change"]
        rows = [
            ["Control", 26.123, 20.123, 6.0, 0.0, 1.0],
            ["Drug", 24.123, 20.123, 4.0, -2.0, 4.0],
        ]
        self.assertEqual(table(header, rows), [])
        rows[1][-1] = 0.25
        self.assertEqual(table(header, rows)[-1]["cell"], "F3")
        rows[1][-3] = 8.0
        rows[1][-2] = 2.0
        self.assertTrue(
            {"delta", "dd", "fold"} <= {v["kind"] for v in table(header, rows)}
        )

    def test_mean_orders(self):
        pairs = [
            ((f"B{i}", x + i * 0.01), (f"C{i}", 20.123 + i * 0.01))
            for i, x in enumerate([23.123, 25.123, 24.123])
        ]
        ref = [(("B5", 26.123), ("C5", 20.123))]
        for f in (4.0, 4.667):
            self.assertFalse(s.qpcr(pairs, ref, fold=("D2", f)))
        self.assertEqual(s.qpcr(pairs, ref, fold=("D2", 9.0))[0]["kind"], "fold")

    def test_constant_review(self):
        raw = [((f"A{i}", 20.12345), (f"B{i}", 15.123 + i)) for i in range(3)]
        self.assertEqual(len(s.qpcr(raw)), 1)
        self.assertFalse(s.qpcr([(("A1", 20.0), ("B1", 15.0))] * 3))

    def test_summary(self):
        h = ["Ct rep 1", "Ct rep 2", "Ct rep 3", "mean", "SD", "SEM"]
        self.assertFalse(table(h, [[20.111, 21.111, 22.111, 21.111, 1.0, 0.577]]))
        self.assertEqual(
            len(table(h, [[20.111, 21.111, 22.111, 23.345, 3.33, 1.44]])), 3
        )

    def test_partial_data(self):
        self.assertFalse(table(["ΔΔCt", "Fold change"], [[-1.98, 3.94]]))
        self.assertTrue(table(["ΔΔCt", "Fold change"], [[-1.98, 7.94]]))


class TestHill(unittest.TestCase):
    def test_fitted(self):
        h = ["dose (µM)", "A fitted viability", "A IC50 (µM)", "top", "bottom"]
        data = [[d, 100 / (1 + d / 10), 10, 100, 0] for d in [0.1, 1, 10, 100]]
        self.assertFalse(table(h, data))
        data[2][1] = 90.0
        self.assertEqual(table(h, data)[0]["kind"], "Hill fit infeasible")
        self.assertFalse(s.bracket([(1, [95]), (5, [20]), (10, [90])]))

    def test_xml(self):
        xml = (
            b"<article><body><p>ArmX IC<sub>50</sub> was 2000 nM.</p></body></article>"
        )
        h = [
            "Dose (μM)",
            "ArmX viability rep 1",
            "ArmX viability rep 2",
            "ArmX viability rep 3",
            "mean",
            "SD",
        ]
        data = [[d, y - 1, y, y + 1, y, 1] for d, y in [(1, 93), (5, 88), (10, 81)]]
        hits = table(h, data, xml)
        self.assertEqual(hits[0]["curve"]["claim"], 2)
        self.assertFalse(table(h, data, xml.replace(b"2000", b"20000")))
        self.assertFalse(table(h, data, xml.replace(b"nM", b"mg/mL")))
        data[1][-2:] = [52, 11]
        self.assertEqual({x["kind"] for x in table(h, data)}, {"mean", "sd"})

    def test_rank(self):
        h = ["concentration nM", "A viability", "B viability", "A IC50 nM", "B IC50 nM"]
        data = [
            [1, 99, 80, 2, 14],
            [5, 88, 22, 2, 14],
            [10, 81, 10, 2, 14],
            [20, 22, 5, 2, 14],
        ]
        self.assertIn("rank reversal review", [v["kind"] for v in table(h, data)])
        self.assertFalse(table(h, [row[:3] + [14, 2] for row in data]))

    def test_inhibition_and_table(self):
        xml = b"<article><body><table><tr><th>Arm</th><th>EC50 (mg/mL)</th></tr><tr><td>DrugA</td><td>8.01</td></tr></table></body></article>"
        h = ["conc (mg/mL)", "DrugA inhibition"]
        data = [[1, 10], [4, 80], [8, 88]]
        self.assertTrue(table(h, data, xml))
        self.assertFalse(table(h, data, xml.replace(b"8.01", b"2.01")))


class TestReuse(unittest.TestCase):
    def test_cross(self):
        x = np.random.default_rng(14).normal(size=60)
        for name, a, b in [("exact", 1, 0), ("offset", 1, 9), ("affine", 3, -5)]:
            idx = s.SeriesIndex()
            idx.add((0, "Data", False, 2, 1), x)
            idx.add((1, "Data", True, 4, 2), a * x[7:22] + b)
            (pair,) = idx.matches()
            self.assertEqual(pair["transform"], name)
            self.assertEqual(pair["a"]["cells"], "B8:B22")
            self.assertEqual(pair["b"]["cells"], "B4:P4")

    def test_split(self):
        x = np.random.default_rng(17).normal(size=50)
        idx = s.SeriesIndex()
        for i, y in enumerate([x, x[:25], x[25:]]):
            idx.add((0, str(i), False, 2, 1), y)
        self.assertEqual(len(list(s.splices(list(idx.matches())))), 1)

    def test_grids(self):
        for a in (
            np.linspace(0, 100, 100),
            np.geomspace(0.01, 100, 100),
            np.arange(100),
            np.tile([0.1, 0.2, 0.5], 100),
        ):
            self.assertEqual(len(s.fingerprints(a)[0]), 0)

    def test_negatives(self):
        idx = s.SeriesIndex()
        rng = np.random.default_rng(111)
        x = rng.normal(size=100)
        for i, y in enumerate(
            [x, -x, rng.normal(size=100), np.r_[x[:14], rng.normal(size=80)]]
        ):
            idx.add((i, "data", True, 1, 1), y)
        self.assertFalse(list(idx.matches()))
        self.assertFalse(list(s.runs(np.r_[1:10, 11:20], np.ones(18), x[:18])))


class TestReplayGuards(unittest.TestCase):
    def test_mean_label_not_dd(self):
        self.assertFalse(
            table(["ΔT", "2^-ΔΔCt", "Mean (2^-ΔΔCt)"], [[16.4, 1.1e-5, 1.5e-5]])
        )

    def test_paired_direction(self):
        header = {
            1: "Sample ID",
            2: "Group",
            3: "Gene",
            4: "Target Ct",
            5: "ACTB",
            6: "ΔCt",
            7: "ΔΔCt",
            8: "Relative Expression",
        }
        body = []
        for i in range(3):
            for group, values in [
                ("Normal", [22.123, 20.123, 2, 0, 1]),
                ("Cancer", [24.123, 20.123, 4, 2, 0.25]),
            ]:
                body.append(
                    (
                        {
                            j: (f"{s.letter(j)}{len(body) + 2}", v)
                            for j, v in enumerate(values, 4)
                        },
                        {1: str(i), 2: group, 3: "XYZ"},
                    )
                )
        self.assertFalse(
            s.qtable(header, body, Counter(), "XYZ was downregulated in tumor tissues.")
        )
        self.assertEqual(
            s.qtable(header, body, Counter(), "XYZ was upregulated in tumor tissues.")[
                0
            ]["gene"],
            "XYZ",
        )

    def test_caption_link(self):
        xml = b"<article><body><p>IC50 values were 1,200 nM for AX1 and 350 nM for BX1.</p><fig><label>Fig. 2</label><caption>Concentration-dependent inhibition of a, AX1 and b BX1. IC50 indicated.</caption></fig></body></article>"
        self.assertEqual(
            {k: v[1] for k, v in s.panel_claims(xml).items()}, {"2a": 1200, "2b": 350}
        )

    def test_duplicate_matrix(self):
        labels = {
            1: {1: "Experiment_1", 5: "EC50 (nM)"},
            2: {2: "%inhibition (n=2)", 6: "Compound 1"},
            3: {1: "Concentration (nM)", 2: "Compound 1", 5: "Experiment_1"},
        }
        data = [
            (i, j, float(v))
            for i, row in enumerate([[1, 15, 10], [2, 80, 85], [4, 95, 90]], 4)
            for j, v in enumerate(row, 1)
        ]

        def run(value):
            return s.experiment_checks(
                labels, *map(np.array, zip(*data, (3, 6, value))), Counter()
            )

        self.assertFalse(run(1.5))
        self.assertTrue(run(9))

    def test_swept_axis(self):
        x = np.tile(np.r_[np.arange(30), np.arange(30, 0, -1)] * 0.03, 3)
        idx = s.SeriesIndex()
        for j in range(2):
            idx.add((j, "a", False, 1, 1), x + j)
        self.assertFalse(list(idx.matches()))
