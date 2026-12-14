"""Synthetic fields and controls independent of the archived sweep."""

import tempfile
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners.intrapaper_image_forensics_scanner import (
    confirm,
    disjoint,
    extract,
    fits,
    photo_mask,
    scan,
    scan_paths,
)


def field(seed=73):
    rng = np.random.default_rng(seed)
    y = rng.normal(164, 22, (192, 288)).astype(np.float32)
    for x, v in rng.integers((0, 0), (288, 192), size=(290, 2)):
        cv.ellipse(
            y,
            (int(x), int(v)),
            (7, 4),
            int(rng.integers(180)),
            0,
            360,
            float(rng.integers(40, 142)),
            -1,
        )
    return cv.GaussianBlur(y, (5, 5), 0.9).clip(0, 255).astype(np.uint8)


def panel(a, b):
    image = np.full((244, 460), 255, np.uint8)
    image[24:216, 12:204] = a
    image[24:216, 248:440] = b
    cv.putText(image, "Control              Test", (12, 18), 0, 0.6, 0, 1)
    return image


def charts():
    for kind in ["bars", "lines", "grid", "schematic"]:
        im = np.full((192, 192), 255, np.uint8)
        cv.line(im, (18, 12), (18, 165), 0, 2)
        cv.line(im, (18, 165), (180, 165), 0, 2)
        cv.putText(im, "Group A", (96, 18), 0, 0.48, 0, 1, cv.LINE_AA)
        pts = []
        for i, x in enumerate(range(32, 180, 24)):
            y = 150 - (i % 3) * 48
            if kind == "bars":
                cv.rectangle(im, (x - 7, y), (x + 7, 163), 112, -1)
            elif kind == "lines":
                cv.circle(im, (x, y), 4, 0, -1)
                pts.append((x, y))
            elif kind == "grid":
                cv.line(im, (x, 24), (x, 165), 120, 1)
                cv.line(im, (18, x), (180, x), 120, 1)
            else:
                cv.rectangle(im, (x - 10, y - 10), (x + 10, y + 10), 170, -1)
                cv.arrowedLine(im, (x, y - 10), (x + 17, y - 33), 20, 2)
        if pts:
            cv.polylines(im, [np.int32(pts)], False, 20, 2, cv.LINE_AA)
        yield kind, im


class TestIntrapaper(unittest.TestCase):
    def test_transformations(self):
        wide = field()
        a = wide[:, :192]
        for name, b, flip, angle in [
            ("exact", a, False, 0),
            ("mirror", cv.flip(a, 1), True, 0),
            ("vertical", cv.flip(a, 0), True, 180),
            ("half-turn", np.rot90(a, 2), False, 180),
            ("quarter-turn", np.rot90(a), False, -90),
            ("half-overlap", wide[:, 96:], False, 0),
            ("contrast", cv.convertScaleAbs(a, alpha=0.78, beta=38), False, 0),
        ]:
            for same in [True, False]:
                with self.subTest(name=name, same=same):
                    figures = (
                        [extract("ab", panel(a, b))]
                        if same
                        else [extract("a", a), extract("b", b)]
                    )
                    hits = scan(figures)
                    self.assertEqual(len(hits), 1)
                    h = hits[0]
                    self.assertEqual(h["horizontal_flip"], flip)
                    self.assertLess(
                        abs((h["clockwise_deg"] - angle + 180) % 360 - 180), 1
                    )
                    self.assertGreaterEqual(h["delta"], 0.45)
                    self.assertGreaterEqual(h["ncc"], 0.72)
                    self.assertAlmostEqual(
                        h["max_abs_control"], max(map(abs, h["controls"].values()))
                    )
                    if same:
                        self.assertTrue(disjoint(h["source_box"], h["target_box"]))
                        self.assertLess(h["source_box"][0], 205)
                        self.assertGreaterEqual(h["target_box"][0], 248)
                    else:
                        self.assertEqual((h["source"], h["target"]), ("a", "b"))

    def test_scale_and_overlay(self):
        a = field()
        with tempfile.TemporaryDirectory() as folder:
            hits = scan(
                [extract("a", a), extract("b", cv.resize(a, None, fx=1.35, fy=1.35))],
                Path(folder),
            )
            self.assertEqual(len(hits), 1)
            self.assertAlmostEqual(hits[0]["scale"], 1.35, places=2)
            self.assertIsNotNone(cv.imread(hits[0]["overlay"]))

    def test_negative_controls(self):
        for kind, im in [*charts(), ("independent", field()[:, :192])]:
            with self.subTest(kind=kind):
                b = field(99)[:, :192] if kind == "independent" else im
                if kind != "independent":
                    self.assertFalse(photo_mask(im).any())
                self.assertEqual(scan([extract("ab", panel(im, b))]), [])
                self.assertEqual(scan([extract("a", im), extract("b", b)]), [])

    def test_geometry(self):
        p = np.float32([(x, y) for x in range(0, 101, 25) for y in range(0, 101, 25)])
        for other in [p + 40, p * 2.1 + 300, p * 0.4 + 300, p * [1.0, 1.7] + 300]:
            self.assertFalse(list(fits(p, np.float32(other), False, True)))
        points = p[:5].repeat(3, axis=0)
        self.assertFalse(list(fits(points, points + 300, False, True)))

    def test_periodic_texture_null(self):
        im = np.tile(
            np.random.default_rng(8).integers(30, 210, (13, 13), dtype=np.uint8),
            (10, 10),
        )
        fig = extract("periodic", im)
        self.assertTrue(fig.mask.any())
        corners = np.float32([[0, 0], [129, 0], [129, 129], [0, 129]])
        self.assertIsNone(confirm(fig, fig, np.eye(2, 3), (0, 0, 130, 130), corners))

    def test_jats_schematic_abstention(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mixed.jpg"
            a = field()[:, :192]
            cv.imwrite(str(path), panel(a, a))
            result = scan_paths(
                [path], folder, {path: "A schematic model of tumor cell movement."}
            )
            self.assertEqual(result, {"features": {}, "hits": []})
            mixed = scan_paths(
                [path], folder, {path: "Invasion assay. Panel C is a schematic model."}
            )
            self.assertEqual(len(mixed["hits"]), 1)

    def test_multiple_transforms(self):
        a, b = field(4)[:, :192], field(56)[:, :192]
        source = panel(a, b)
        other = panel(np.rot90(a, 2), cv.flip(b, 1))
        hits = scan([extract("one", source), extract("two", other)])
        self.assertEqual(len(hits), 2)
        self.assertEqual({x["horizontal_flip"] for x in hits}, {False, True})
        self.assertTrue(
            all(x["source"] == "one" and x["target"] == "two" for x in hits)
        )

    def test_repeatable_textured_blot(self):
        rng = np.random.default_rng(12)
        blot = rng.normal(173, 13, (82, 245)).astype(np.float32)
        for x in range(16, 234, 30):
            for y in (23, 58):
                cv.ellipse(
                    blot,
                    (x, y),
                    (12, int(rng.integers(3, 9))),
                    0,
                    0,
                    360,
                    float(rng.integers(20, 120)),
                    -1,
                )
        blot = cv.GaussianBlur(blot, (5, 5), 0.8).clip(0, 255).astype(np.uint8)
        pair = np.vstack([blot, np.full((26, 245), 255, np.uint8), cv.flip(blot, 1)])
        matches = scan([extract("blot", pair)])
        self.assertTrue(any(x["horizontal_flip"] for x in matches))
