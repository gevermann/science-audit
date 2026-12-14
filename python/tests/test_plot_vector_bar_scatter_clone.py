"""End-to-end controls. Each case reads a serialized vector PDF."""

import unittest

import numpy as np
import pymupdf as fitz

from tools.scanners.plot_vector_bar_scatter_clone_scanner import scan


def run_case(case):
    rng = np.random.default_rng(420)
    with fitz.open() as doc:
        page = doc.new_page()
        x = np.linspace(0, 1, 257)
        y = np.exp(-(((x - 0.38) / 0.14) ** 2)) + 0.09 * rng.normal(size=x.size)
        dots = rng.uniform(0, 1, (15, 2))
        heights = np.array([43, 65, 23, 59, 37, 81, 49])
        for i in range(2):
            left = 55 + 260 * i
            scale = 1 + 0.27 * i
            if case in (
                "trace",
                "overlay",
                "decay",
                "independent",
                "sigmoid",
                "smooth peak",
                "same color",
                "different color",
            ):
                if case == "trace" and i:
                    page = doc.new_page()
                if case == "decay":
                    y = np.exp(-(2 + i) * x)
                if case == "sigmoid":
                    y = 1 / (1 + np.exp(-17 * (x - 0.5)))
                if case == "smooth peak":
                    y = np.exp(-(((x - 0.38) / 0.14) ** 2))
                if case == "independent" and i:
                    y += rng.normal(size=x.size) * 0.07
                if case in ("overlay", "same color", "different color"):
                    left, scale = 55, 1
                pts = list(
                    zip(
                        left + 170 * scale * x,
                        255 - 80 * scale * y + (i * 7 if "color" in case else 0),
                    )
                )
                page.draw_polyline(
                    pts,
                    color=(1, 0, 0)
                    if i and case in ("different color", "overlay")
                    else (0, 0, 0),
                    fill=(1, 0, 0) if i and case == "overlay" else None,
                )
            elif case in ("bars", "horizontal", "ladder", "other bars", "table"):
                if case == "ladder":
                    heights = np.arange(1, 8) * 10
                if case == "other bars" and i:
                    heights = rng.uniform(20, 90, 7)
                if case == "table":
                    heights = np.full(7, 20)
                for j, h in enumerate(heights * scale):
                    k = 22 * j
                    if case == "horizontal":
                        page.draw_rect(
                            (left, 80 + k, left + h, 96 + k), fill=(0, 0.4, 0.8)
                        )
                    else:
                        page.draw_rect(
                            (left + k, 200 - h, left + k + 15, 200), fill=(0, 0.4, 0.8)
                        )
                        page.draw_line(
                            (left + k + 7.5, 200 - h),
                            (left + k + 7.5, 200 - h - 4 * scale),
                        )
            else:
                if case == "grid":
                    dots = np.array(
                        [(a / 4, b / 4) for a in range(5) for b in range(5)]
                    )
                if case == "noisy" and i:
                    dots = rng.uniform(0, 1, (15, 2))
                if case == "legend":
                    dots = dots[:4]
                if case == "discrete":
                    dots[:, 1] = np.round(dots[:, 1] * 3) / 3
                for u, v in dots:
                    a = left + (0 if case == "strip" else u * 135) * scale
                    b = 100 + 115 * scale * v
                    if case == "square":
                        page.draw_rect((a - 2, b - 2, a + 2, b + 2), fill=(0, 0, 0))
                    elif case == "triangle":
                        page.draw_polyline(
                            [(a, b - 2), (a - 2, b + 2), (a + 2, b + 2)],
                            closePath=True,
                            fill=(0, 0, 0),
                        )
                    elif case == "diamond":
                        page.draw_polyline(
                            [(a, b - 2), (a - 2, b), (a, b + 2), (a + 2, b)],
                            closePath=True,
                            fill=(0, 0, 0),
                        )
                    else:
                        page.draw_circle((a, b), 2, fill=(0.1, 0.4, 0.8))
        raw = doc.tobytes()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        return scan(doc)


POSITIVES = {
    "trace": "VP1",
    "different color": "VP1",
    "scatter": "VP2",
    "square": "VP2",
    "diamond": "VP2",
    "triangle": "VP2",
    "strip": "VP2",
    "bars": "VP3",
    "horizontal": "VP3",
}
NEGATIVES = (
    "overlay",
    "same color",
    "decay",
    "sigmoid",
    "smooth peak",
    "independent",
    "legend",
    "grid",
    "noisy",
    "discrete",
    "ladder",
    "other bars",
    "table",
)


class TestVector(unittest.TestCase):
    def test_positive(self):
        for case, expected in POSITIVES.items():
            with self.subTest(case=case):
                hits = run_case(case)
                self.assertEqual([m["a"]["kind"] for m in hits], [expected])
                self.assertLess(hits[0]["stats"]["max_distance"], 0.005)
                if case == "bars":
                    self.assertLess(hits[0]["stats"]["error_rmse"], 0.001)

    def test_negative(self):
        for case in NEGATIVES:
            with self.subTest(case=case):
                self.assertEqual(len(run_case(case)), 0)

    def test_replay(self):
        self.assertEqual(run_case("scatter"), run_case("scatter"))
