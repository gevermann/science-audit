"""End-to-end raster fixtures including localization, registration and scoring."""

import tempfile
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np
from lxml import etree

from tools.scanners import western_blot_flow_forensics_scanner as wb


def gel(seed, n=4, noise=7):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[:40, : 50 * n]
    a = 209 + rng.normal(0, noise, x.shape)
    for i in range(n):
        center = 25 + i * 50
        offset = rng.uniform(-3, 3)
        norm = ((x - center) / rng.uniform(13, 18)) ** 6 + (
            (y - 20 - offset - 0.055 * (x - center)) / rng.uniform(4, 6)
        ) ** 4
        a -= rng.uniform(90, 175) * np.exp(-norm)
    return np.clip(a, 0, 255).astype("uint8")


def canvas(*strips):
    a = np.full(
        (
            sum(s.shape[0] + 24 for s in strips),
            max(s.shape[1] for s in strips) + 40,
            *strips[0].shape[2:],
        ),
        255,
        "uint8",
    )
    y = 10
    for s in strips:
        a[y : y + len(s), 20 : 20 + s.shape[1]] = s
        y += len(s) + 24
    return a


def dots(seed, dx=0, dy=0, color=(0, 0, 0)):
    rng = np.random.default_rng(seed)
    a = np.full((180, 180, 3), 255, "uint8")
    for x, y in [(54, 118), (125, 60)]:
        pts = rng.normal((x + dx, y + dy), (14, 12), (390, 2)).astype(int)
        a[pts[:, 1], pts[:, 0]] = color
    cv.rectangle(a, (1, 1), (178, 178), (0, 0, 0), 2)
    for start, end in [((90, 0), (90, 179)), ((0, 90), (179, 90))]:
        cv.line(a, start, end, (60, 60, 60))
    for x, y in [(5, 17), (132, 17), (5, 170), (132, 170)]:
        cv.putText(a, "24.4%", (x, y), cv.FONT_HERSHEY_SIMPLEX, 0.43, (0, 0, 0), 1)
    return a


class Scanner(unittest.TestCase):
    def scan(self, *images, caption=""):
        with tempfile.TemporaryDirectory() as tmp:
            figures = {}
            for i, im in enumerate(images):
                path = str(Path(tmp) / f"{i}.png")
                self.assertTrue(cv.imwrite(path, im))
                figures[path] = str(i)
            out = wb.scan(
                {"pmcid": "test", "figures": figures, "captions": {"0": caption}}, tmp
            )
            for h in out["hits"]:
                self.assertIsNotNone(cv.imread(h["overlay"]))
                self.assertGreaterEqual(h["margin"], 0.35)
                self.assertGreaterEqual(
                    h["hp_ncc"], 0.82 if h["detector"] == "B2" else 0.78
                )
                if h["detector"] == "B1":
                    self.assertGreaterEqual(h["zncc"], 0.88)
                    self.assertGreaterEqual(max(h["grain_ncc"], h["edge_ncc"]), 0.78)
            return out

    def test_copy(self):
        a = gel(1)
        hit = self.scan(canvas(a, a))["hits"][0]
        self.assertEqual(hit["transform"], "normal")
        self.assertAlmostEqual(hit["zncc"], 1, 5)

    def test_mirror_across_figures(self):
        a = gel(4)
        self.assertEqual(
            self.scan(canvas(a), canvas(a[:, ::-1]))["hits"][0]["transform"], "mirror"
        )

    def test_rotation(self):
        a = gel(3)
        self.assertEqual(
            self.scan(canvas(a, a[::-1, ::-1]))["hits"][0]["transform"], "180"
        )

    def test_contrast(self):
        a = gel(3)
        self.assertTrue(self.scan(canvas(a, (a * 0.71 + 22).astype("uint8")))["hits"])

    def test_splice(self):
        a = gel(7, 7)
        a[:, 200:300] = a[:, 50:150]
        hit = self.scan(canvas(a))["hits"][0]
        self.assertEqual(wb.intersection(*hit["boxes"]), 0)
        self.assertLess(hit["boxes"][0][2], 150)

    def test_scale(self):
        a = gel(4)
        b = cv.resize(a, None, fx=1.1, fy=1.1)
        self.assertEqual(self.scan(canvas(a, b))["hits"][0]["scale"], 1.1)

    def test_disclosed(self):
        a = gel(2)
        hit = self.scan(
            canvas(a, a),
            caption="The same membrane was stripped and re-probed. GAPDH was reused.",
        )["hits"][0]
        self.assertEqual(hit["review"], "exclude_pending_control_review")

    def test_independent_gels(self):
        self.assertFalse(self.scan(canvas(*(gel(i) for i in range(12))))["hits"])

    def test_similar_outlines(self):
        a = gel(3, 2, 0).astype(float)
        rng = np.random.default_rng(32)
        copies = [(a + rng.normal(0, 6, a.shape)).astype("uint8") for _ in range(5)]
        self.assertFalse(self.scan(canvas(*copies))["hits"])

    def test_single_band(self):
        a = gel(1, 1)
        a = np.pad(a, ((0, 0), (32, 32)), constant_values=210)
        self.assertFalse(self.scan(canvas(a, a, a[:, ::-1]))["hits"])

    def test_blank(self):
        a = np.full((40, 190), 214, "uint8")
        self.assertFalse(self.scan(canvas(a, a, a - 4))["hits"])

    def test_chart(self):
        a = np.full((100, 270), 255, "uint8")
        for x in range(12, 250, 40):
            cv.rectangle(a, (x, 20 + x % 30), (x + 20, 90), 145, -1)
        cv.rectangle(a, (0, 0), (269, 99), 0, 2)
        self.assertFalse(self.scan(canvas(a, a))["hits"])

    def test_flow_copy(self):
        a = dots(4)
        self.assertEqual(self.scan(canvas(a, a))["hits"][0]["detector"], "B2")

    def test_flow_shift_color(self):
        hit = self.scan(canvas(dots(2)), canvas(dots(2, 3, -2, (230, 0, 35))))["hits"][
            0
        ]
        self.assertEqual(hit["shift"], [3, -2])

    def test_flow_flip(self):
        a = dots(4)
        self.assertEqual(
            self.scan(canvas(a, a[:, ::-1]))["hits"][0]["transform"], "mirror"
        )

    def test_distinct_clouds_same_frame(self):
        out = self.scan(canvas(*(dots(i) for i in range(8))))
        self.assertEqual(len(out["plots"]), 8)
        self.assertFalse(out["hits"])


class Closure(unittest.TestCase):
    def check_xml(self, xml):
        return list(wb.quadrant_checks(etree.ElementTree(etree.fromstring(xml))))

    def caption(self, text):
        return self.check_xml(f"<fig><caption>Flow cytometry. {text}</caption></fig>")

    def test_high(self):
        self.assertEqual(
            self.caption("Drug A Q1=10%, Q2=12%, Q3=15%, Q4=80%.")[0]["total"], 117
        )

    def test_low(self):
        self.assertEqual(
            self.caption(
                "Drug B viable 40%, early apoptotic 25%, late apoptotic 15%, and necrotic 2%."
            )[0]["total"],
            82,
        )

    def test_table(self):
        xml = (
            "<table-wrap><caption>Annexin V</caption><table><tr><th>Group</th>"
            + "".join(f"<th>Q{i} (%)</th>" for i in range(1, 5))
            + "</tr><tr><td>control</td>"
            + 4 * "<td>26</td>"
            + "</tr></table></table-wrap>"
        )
        self.assertEqual(self.check_xml(xml)[0]["total"], 104)
        self.assertFalse(self.check_xml(xml.replace(" (%)", "")))

    def test_abstain(self):
        for s in [
            "Q1 23%, Q2 50%, Q3 17%, Q4 5%",
            "Q1 23%, Q2 50%, Q3 17%, Q4 13%",
            "Q1 3%, Q2 4%, Q3 5%",
            "Q1 1%, Q2 3%, Group B Q3 6%, Q4 5%",
            "Q1 1%, Q2 3%, Q3 6%, Q3 5%",
        ]:
            self.assertFalse(self.caption(s))
