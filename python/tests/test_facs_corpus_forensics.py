"""Controlled fixtures for Wave 15. No network access or database mutation."""

import itertools
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import facs_corpus_forensics_scanner as f


def plot(seed, edit=False, shift=(0, 0), scale=1.0, jpeg=False):
    rng = np.random.default_rng(seed)
    image = np.full((220, 220, 3), 255, np.uint8)
    for i in (10, 110, 209):
        cv.line(image, (10, i), (209, i), (0, 0, 0))
        cv.line(image, (i, 10), (i, 209), (0, 0, 0))
    for center in ((76, 144), (134, 79), (83, 90), (144, 142)):
        for point in rng.normal(center, (16, 15), (170, 2)):
            x, y = np.rint((point - 110) * scale + 110 + shift).astype(int)
            if 15 < x < 205 and 15 < y < 205:
                image[y, x] = (181, 60, 55) if edit else (20, 10, 230)
    for x, y in [(16, 32), (151, 32), (16, 199), (151, 199)]:
        cv.putText(
            image,
            "40.1%" if edit else "17.2%",
            (x, y),
            cv.FONT_HERSHEY_SIMPLEX,
            0.39,
            (0, 0, 0),
        )
    if jpeg:
        image = cv.imdecode(
            cv.imencode(".jpg", image, [cv.IMWRITE_JPEG_QUALITY, 84])[1], 1
        )
    return image


def detect(img):
    panels = list(f.extract(img, True))
    assert len(panels) == 1, len(panels)
    return panels[0][1]


def compare(a, b):
    desc = np.stack([f.descriptor(c[0]) for c in (a, b)])
    jobs = list(
        f.candidate_jobs(
            [{"path": str(i), "pmc": str(i)} for i in range(2)],
            desc,
            [f.high(f.resize(x[0], 56)) for x in (a, b)],
            {"within": 0, "cross": 0, "coarse": 0, "verified_pairs": 0},
        )
    )
    result = f.verify(a, b) if jobs else None
    if result and f.distinctive(result[0], f.texture(*result[1:])):
        return result


class TestFlow(unittest.TestCase):
    def test_clones(self):
        for seed in range(5):
            a = detect(plot(seed))
            for shift, scale, jpeg in [
                ((0, 0), 1, False),
                ((3, -4), 1, True),
                ((-2, 3), 0.96, True),
                ((2, 1), 1.04, True),
            ]:
                with self.subTest(seed=seed, scale=scale, jpeg=jpeg):
                    result = compare(a, detect(plot(seed, True, shift, scale, jpeg)))
                    self.assertIsNotNone(result)
                    self.assertGreater(result[0]["margin"], 0.42)

    def test_brightness_crop(self):
        for seed in range(5):
            source = plot(seed)
            changed = cv.convertScaleAbs(
                plot(seed, edit=True)[6:-3, 3:-5], alpha=0.9, beta=19
            )
            self.assertIsNotNone(compare(detect(source), detect(changed)))

    def test_counts(self):
        rows = [
            ["total events", "CD3+ (% of total)", "CD4+ (% of CD3+)", "CD4+ count"],
            ["1000", "33.4", "50.0", "166"],
            ["1000", "33.4", "50.0", "167"],
        ]
        self.assertEqual([h["row"] for h in f.table(rows)], [2])
        self.assertTrue(
            f.table([["panel 1", "panel 2", "bar sum"], ["10", "20", "35"]], "FACS")
        )
        self.assertFalse(
            f.table([["panel 1", "panel 2", "bar sum"], ["10", "20", "30"]], "FACS")
        )

    def test_independent(self):
        for a, b in itertools.combinations(
            [detect(plot(seed)) for seed in range(12)], 2
        ):
            self.assertIsNone(compare(a, b))

    def test_empty(self):
        self.assertFalse(list(f.extract(np.full((220, 220, 3), 255, np.uint8), True)))

    def test_historical(self):
        folder = Path("data/sweeps/blot_flow_w9/figures/PMC6660674")
        if not folder.exists():
            self.skipTest("local historical fixture unavailable")
        panels = list(
            f.extract(f.load_image(str(next(folder.glob("*Fig5*jpg")))), True)
        )
        matches = [
            (x, y, z[0])
            for (x, a), (y, b) in itertools.combinations(panels, 2)
            if (z := compare(a, b))
        ]
        matches = [m for m in matches if min(m[0][1], m[1][1]) > 580]
        self.assertEqual(len(matches), 1)
        x, y, z = matches[0]
        self.assertEqual(sorted([x[0], y[0]]), [61, 429])
        self.assertAlmostEqual(z["zncc"], 0.9642, places=3)
        self.assertLess(max(z["controls"]), 0.2)

    def test_closure(self):
        for kind, bad, good in [
            ("quadrants", "25.0 25.0 25.0 25.6", "25.0 25.0 25.0 25.5"),
            ("apoptosis", "3.1 4.2 7.9", "3.1 4.2 7.4"),
            ("bar_sum", "2.0 4.0 6.4", "2.0 4.0 6.0"),
            ("bar_mean", "2.0 4.0 3.4", "2.0 4.0 3.0"),
        ]:
            self.assertTrue(f.closure(bad.split(), kind))
            self.assertFalse(f.closure(good.split(), kind))
        self.assertFalse(f.closure(["25", "25", "25", "24"], "quadrants"))

    def test_sources(self):
        self.assertTrue(f.prose("Flow cytometry Q1 23%, Q2 25%, Q3 25%, Q4 15%"))
        self.assertFalse(f.prose("Flow cytometry Q1 23%, Q2 25%, Q3 25%"))
        self.assertTrue(
            f.prose(
                "Annexin V early apoptosis 10%, late apoptosis 15%, total apoptosis 35%"
            )
        )
        self.assertFalse(
            f.prose(
                "Mean Annexin V early apoptosis 10%, late apoptosis 15%, total apoptosis 35%"
            )
        )
        self.assertTrue(
            f.table([["panel 1", "panel 2", "bar mean"], ["10", "20", "22"]], "FACS")
        )
        self.assertTrue(
            f.table(
                [
                    ["total events", "CD3+ (% of total)", "CD4+ (% of CD3+)"],
                    ["1000", "33.3", "50.0"],
                ]
            )
        )
        self.assertTrue(
            f.prose("Total events: 1000, CD3+ 33.3% of total, CD4+ 50.0% of CD3+")
        )

    def test_files(self):
        from tempfile import TemporaryDirectory

        from openpyxl import Workbook

        f.OUT.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=f.OUT) as temp:
            book = Workbook()
            sheet = book.active
            sheet.append(["Q1 (%)", "Q2 (%)", "Q3 (%)", "Q4 (%)"])
            for last in [0.25, 0.27]:
                sheet.append([0.25, 0.25, 0.25, last])
                for cell in sheet[sheet.max_row]:
                    cell.number_format = "0.00%"
            path = Path(temp) / "FACS.xlsx"
            book.save(path)
            hits, error = f.text_job({"kind": "xlsx", "path": str(path)})
            self.assertIsNone(error)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["residual"], "2")
            path = Path(temp) / "paper.xml"
            path.write_text(
                "<article><body><p>Flow cytometry Q1 23%, Q2 25%, Q3 25%, Q4 15%</p><table-wrap><caption>Annexin V</caption><table><tr><th>Early apoptosis</th><th>Late apoptosis</th><th>Total apoptosis</th></tr><tr><td>3.5</td><td>6.5</td><td>15</td></tr></table></table-wrap></body></article>"
            )
            hits, error = f.text_job({"kind": "xml", "path": str(path)})
            self.assertIsNone(error)
            self.assertEqual([h["kind"] for h in hits], ["quadrants", "apoptosis"])

    def test_rounding_conventions(self):
        tree = {"children": [{"pct": "33", "count": 2}]}
        self.assertTrue(f.gate_proof(tree, total=6)["feasible"])
        tree = {"children": [{"pct": "66", "count": 2}]}
        self.assertFalse(f.gate_proof(tree, total=3, modes=("nearest",))["feasible"])
        self.assertTrue(f.gate_proof(tree, total=3)["feasible"])
        self.assertFalse(
            f.gate_proof(
                {"children": [{"pct": "49", "count": 1}]}, total=2, modes=("truncate",)
            )["feasible"]
        )
        self.assertTrue(
            f.prose("Total events ≤ 7, CD3+ 12.5% of total, CD4+ 50% of CD3+")
        )

    def test_integer(self):
        for pct, expected in [("33.3", False), ("33.4", True), ("33.5", False)]:
            tree = {"children": [{"pct": pct, "children": [{"pct": "50.0"}]}]}
            self.assertIs(f.gate_proof(tree, total=1000)["feasible"], expected)
        self.assertTrue(
            f.gate_proof({"children": [{"pct": "13"}]}, total=8)["feasible"]
        )
        self.assertFalse(
            f.gate_proof({"children": [{"pct": "12.5"}]}, maximum=7)["feasible"]
        )
        self.assertTrue(
            f.gate_proof({"children": [{"pct": "12.5"}]}, maximum=8)["feasible"]
        )
        self.assertFalse(
            f.gate_proof(
                {"children": [{"count": 0, "children": [{"pct": "0"}]}]}, total=8
            )["feasible"]
        )
        self.assertIsNone(f.gate_proof({"children": [{}]}, total=60000)["feasible"])

    def test_partition(self):
        for rule, counts, result in [
            ("overlap", [6, 7], True),
            ("disjoint", [6, 7], False),
            ("disjoint", [2, 3], True),
            ("exhaustive", [2, 3], False),
            ("exhaustive", [3, 7], True),
        ]:
            tree = {"partition": rule, "children": [{"count": m} for m in counts]}
            self.assertIs(f.gate_proof(tree, total=10)["feasible"], result)
        tree = {
            "children": [
                {"count": 5, "children": [{"count": 3, "pct": "30", "basis": "either"}]}
            ]
        }
        self.assertTrue(f.gate_proof(tree, total=10)["feasible"])


if __name__ == "__main__":
    unittest.main()
