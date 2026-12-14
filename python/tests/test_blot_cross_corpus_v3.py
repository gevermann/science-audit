"""Seeded validation of correspondence, independent of publication labels."""

import unittest

import cv2 as cv
import numpy as np

from tests.test_blot_band_clone_v2 import film
from tools.scanners import blot_cross_corpus_v3_scanner as v3

extract = v3.film.extract


class BlotIndex(unittest.TestCase):
    def test_plants(self):
        a = film()
        jpeg = cv.imdecode(cv.imencode(".jpg", a, [cv.IMWRITE_JPEG_QUALITY, 80])[1], 0)
        variants = [
            ("normal", a, 1),
            ("horizontal", a[:, ::-1], 1),
            ("180", a[::-1, ::-1], 1),
            ("normal", (25 + 210 * (a / 255) ** 1.45).astype("uint8"), 1),
            ("normal", a[:, 64:128], 1),
            ("normal", jpeg, 1),
            *[("normal", cv.resize(a, None, fx=k, fy=1), k) for k in (0.8, 1.25)],
        ]
        for paper in ["P", "Q"]:
            for mode, b, k in variants:
                with self.subTest(paper=paper, mode=mode, scale=k, width=b.shape[1]):
                    rows = extract(a, "P", "f1") + extract(b, paper, "f2")
                    hits = v3.scan(rows)
                    self.assertEqual(len(hits), 1)
                    h = hits[0]
                    self.assertEqual(h["transform"], mode)
                    self.assertAlmostEqual(h["stretch"], k, delta=0.006)
                    self.assertGreaterEqual(h["zncc"], 0.92)
                    self.assertGreaterEqual(
                        h["zncc"] - max(map(abs, h["shifted"])), 0.16
                    )

    def test_combined(self):
        for seed in range(3, 9):
            a = film(seed)
            for k in (0.8, 1.25):
                stretched = cv.resize(a[:, ::-1], None, fx=k, fy=1)
                b = (25 + 210 * (stretched[:, 6:-6] / 255) ** 1.3).astype("uint8")
                b = cv.imdecode(
                    cv.imencode(".jpg", b, [cv.IMWRITE_JPEG_QUALITY, 90])[1], 0
                )
                for paper in ("P", "Q"):
                    with self.subTest(seed=seed, scale=k, paper=paper):
                        hits = v3.scan(extract(a, "P", "a") + extract(b, paper, "b"))
                        self.assertEqual(len(hits), 1)
                        self.assertEqual(hits[0]["transform"], "horizontal")
                        self.assertAlmostEqual(hits[0]["stretch"], k, delta=0.01)

    def test_distractors(self):
        # >128 anchors activates approximate search. All 276 distinct pairs
        # are also eligible for exact local search in the single-paper arm.
        for cross in [True, False]:
            rows = [
                s
                for i in range(24)
                for s in extract(film(40 + i), str(i) if cross else "0", str(i))
            ]
            self.assertEqual(len(rows), 24)
            self.assertEqual(v3.scan(rows), [])
            a = cv.resize(film(40)[:, ::-1], None, fx=1.25, fy=1)
            rows += extract(a, "other" if cross else "0", "last")
            hits = v3.scan(rows)
            self.assertEqual(
                [(h["i"], h["j"], h["transform"]) for h in hits],
                [(0, 24, "horizontal")],
            )

    def test_exclusion(self):
        rows = extract(film(), "P", "a") + extract(film(), "P", "b")
        self.assertEqual(v3.scan(rows, {"P"}), [])
        rows[1].paper = "Q"
        self.assertEqual(len(v3.scan(rows, {"P", "Q"})), 1)

    def test_generic(self):
        for i in range(12):
            rng = np.random.default_rng(i)
            y, x = np.mgrid[:32, :160]
            a = (
                198
                + rng.normal(0, 4, x.shape)
                - 150 * np.exp(-(((x - 78) / 22) ** 2) - ((y - 16) / 4) ** 2)
            )
            a = a.astype("uint8")
            self.assertFalse(extract(a))
            self.assertFalse(extract(a[:, ::-1]))
        for a in [
            np.tile(film()[:, :32], (1, 5)),
            np.where(film() < 160, 0, 240).astype("uint8"),
        ]:
            self.assertIsNone(v3.score(a, a))

    def test_adjacent_lanes(self):
        a = film()
        a[:, 128:] = a[:, :64]
        rows = extract(a, "P", "f")
        self.assertEqual(len(rows), 1)
        hits = v3.scan(rows)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["shift"], [128, 0])


if __name__ == "__main__":
    unittest.main()
