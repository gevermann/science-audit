import unittest

import cv2 as cv
import numpy as np

from tools.scanners import blot_band_clone_v2_scanner as v


def film(seed=3, n=6):
    rng = np.random.default_rng(seed)
    h, w = 32, 32 * n
    y, x = np.mgrid[:h, :w]
    a = 195 + 5 * np.sin(x / 29) + rng.normal(0, 7, (h, w))
    for i in range(n):
        cy = rng.uniform(14, 18)
        dx = x - (16 + i * 32 + rng.uniform(-2, 2))
        dy = y - cy - 0.9 * np.sin(dx * 0.27 + i)
        a -= rng.uniform(80, 165) * np.exp(
            -((dx / rng.uniform(9, 12)) ** 4 + (dy / rng.uniform(3.5, 5)) ** 2)
        )
    return a.clip(0, 255).astype("uint8")


class TestBlots(unittest.TestCase):
    def check(self, a, b, cross=False):
        rows = v.extract(a, "P", "f1") + v.extract(b, "Q" if cross else "P", "f2")
        self.assertEqual(len(rows), 2)
        hits = v.scan(rows)
        self.assertEqual(len(hits), 1)
        hit = hits[0]
        for key, t in [
            ("zncc", 0.90),
            ("hp_ncc", 0.72),
            ("margin", 0.38),
            ("coverage", 0.45),
        ]:
            self.assertGreaterEqual(hit[key], t)
        return hit

    def test_transforms(self):
        a = film()
        for op, b in [
            ("normal", a.copy()),
            ("horizontal", a[:, ::-1]),
            ("vertical", a[::-1]),
            ("180", a[::-1, ::-1]),
        ]:
            with self.subTest(op=op):
                self.assertEqual(self.check(a, b)["transform"], op)

    def test_scale(self):
        a = film()
        for sx in (0.75, 1.25, 1.35):
            with self.subTest(scale=sx):
                self.assertAlmostEqual(
                    self.check(a, cv.resize(a, None, fx=sx, fy=1))["stretch"],
                    sx,
                    delta=0.006,
                )

    def test_cross_paper(self):
        self.check(film(), film()[:, ::-1], True)

    def test_shift_and_vertical_stretch(self):
        a = film()
        self.check(a, cv.resize(a, None, fx=1, fy=1.25))
        self.check(a, np.roll(a, 2, axis=0))
        self.check(a, np.roll(a, 3, axis=1))

    def test_cross_paper_index_with_decoys(self):
        a = film()
        rows = v.extract(a, "A")
        for seed in range(50, 80):
            rows.extend(v.extract(film(seed), str(seed)))
        rows.extend(v.extract(cv.resize(a[:, ::-1], None, fx=1.25, fy=1), "B"))
        hits = v.scan(rows)
        self.assertEqual(
            [(rows[h["i"]].paper, rows[h["j"]].paper, h["transform"]) for h in hits],
            [("A", "B", "horizontal")],
        )

    def test_generic_bands(self):
        # Even a perfect shape match without textured film is insufficient.
        y, x = np.mgrid[:32, :128]
        smooth = np.full(x.shape, 205.0)
        for i in range(4):
            smooth -= (125 + 5 * i) * np.exp(
                -(((x - 16 - i * 32) / 10) ** 2) - ((y - 15) / 4) ** 2
            )
        a = smooth.astype("uint8")
        self.assertIsNone(v.score(a, a))
        repeated = np.tile(film(n=3)[:, :32], (1, 4))
        self.assertIsNone(v.score(repeated, repeated))

    def test_crop(self):
        a = film()
        self.check(a, a[:, 64:128])
        self.check(a[:, :128], a[:, 64:])

    def test_gamma_and_inversion(self):
        a = film()
        self.check(a, (25 + 210 * (a / 255) ** 1.45).astype("uint8"))
        self.check(a, 255 - a)

    def test_embedded(self):
        a = film()
        image = np.full((160, 260, 3), 255, "uint8")
        image[30:62, 30:222] = a[:, :, None]
        image[90:122, 30:222] = a[:, ::-1, None]
        rows = v.extract(image)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(v.scan(rows)), 1)

    def test_lookalikes(self):
        rows = []
        for n in (3, 4):
            for i in range(12):
                rows.extend(v.extract(film(i, n), "P", str((n, i))))
        self.assertEqual(len(rows), 24)
        self.assertEqual(v.scan(rows), [])
        a = film().astype(float)
        b = a + np.random.default_rng(133).normal(0, 10, a.shape)
        self.assertGreater(v.ncc(a, b), 0.9)
        self.assertIsNone(v.score(a.astype("uint8"), b.clip(0, 255).astype("uint8")))

    def test_reject(self):
        empty = np.full((40, 180), 210, "uint8")
        bars, table, text, one = [empty.copy() for _ in range(4)]
        for i in range(4):
            cv.rectangle(bars, (10 + 40 * i, 9 + 3 * i), (30 + 40 * i, 37), 20, -1)
            cv.line(table, (10 + 40 * i, 0), (10 + 40 * i, 39), 30, 2)
        for i in range(3):
            cv.line(table, (0, 2 + i * 16), (179, 2 + i * 16), 30, 1)
        cv.putText(text, "BETA ACTIN", (2, 25), cv.FONT_HERSHEY_SIMPLEX, 0.8, 25, 2)
        cv.ellipse(one, (80, 20), (25, 6), 0, 0, 360, 30, -1)
        for a in (empty, bars, table, text, cv.GaussianBlur(one, (7, 7), 2)):
            self.assertFalse(v.extract(a))
            self.assertFalse(v.extract(255 - a))


if __name__ == "__main__":
    unittest.main()
