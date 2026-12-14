"""Round trip synthetic Source Data using actual Excel archives."""

import unittest
from io import BytesIO
from math import sqrt

import numpy as np
from openpyxl import Workbook

from tools.scanners.workbook_recompute_audit_scanner import scan_book
from tools.scanners.workbook_recompute_audit_scanner import tests as all_tests

A = [1, 4, 7, 3, 6, 2, 5, 8]
B = [2, 5, 6, 1, 8, 4, 3, 7]
X = [1.234, 2.342, 1.523, 1.214, 1.955, 1.752]


def workbook(rows, title="Experiment", transpose=False):
    w = Workbook()
    w.active.title = title
    for row in zip(*rows, strict=True) if transpose else rows:
        w.active.append(list(row))
    f = BytesIO()
    w.save(f)
    return scan_book(f)


def two(x, y, p):
    return [["Control", "Treatment", "P value"]] + [
        [a, b, p if not i else None] for i, (a, b) in enumerate(zip(x, y, strict=True))
    ]


def groups(rows):
    return [["Group"] + ["Rep " + str(i + 1) for i in range(len(rows[0]))]] + [
        [f"G{i}", *v] for i, v in enumerate(rows)
    ]


class Cases(unittest.TestCase):
    def assert_hits(self, rows, kinds, **kwargs):
        hits = workbook(rows, **kwargs)
        self.assertCountEqual([h["kind"] for h in hits], kinds)
        return hits

    def test_summary(self):
        for label in [
            "Mean",
            "Average",
            "Avg",
            "SD",
            "StDev",
            "SEM",
            "SE",
            "Sum",
            "Total",
        ]:
            for transpose in [True, False]:
                with self.subTest(label=label, transpose=transpose):
                    h = self.assert_hits(
                        [
                            ["Mouse 1", "Mouse 2", "Mouse 3", label],
                            [2.345, 3.242, 2.934, 97.324],
                        ],
                        ["summary"],
                        transpose=transpose,
                    )
                    self.assertEqual(
                        h[0]["rows"][0]["cell"], "B4" if transpose else "D2"
                    )
                    self.assertEqual(len(h[0]["rows"][0]["estimates"]), 6)

    def test_clean_conventions(self):
        h = ["n1", "n2", "n3", "Mean", "Sum", "SD", "SEM"]
        for sd in [1, sqrt(2 / 3), 1 / sqrt(3), sqrt(2) / 3]:
            self.assert_hits([h, [1, 2, 3, 2, 6, sd, sd]], [])
        self.assert_hits([h, [1.111, 4.333, 6.411, 4.0, 11.9, 2.7, 1.5]], [])
        for t in ["Geometric mean", "Weighted means", "Median", "Trimmed mean"]:
            self.assert_hits([h, [1, 2, 3, 89, 6, 1, 1]], [], title=t)
        self.assert_hits([["n1", "n2", "n4", "Mean"], [1, 2, 3, 89]], [])

    def test_implicit(self):
        self.assert_hits(
            [
                ["Control", None, None, "Mean"],
                [1, 2, 3, 2],
                [3, 4, 5, 4],
                [3, 4, 5, 73],
            ],
            ["summary"],
        )
        self.assert_hits(
            [
                ["Weight (g)-Control", None, None, None, "Mean", "SD"],
                [28.5, 29.1, 27.6, 28.3, 28.375, 0.61847],
                [24.1, 25.6, 25.3, 25.8, 25.2, 0.76158],
            ],
            [],
        )

    def test_changes(self):
        for h in [
            ["Baseline", "Follow-up", "Change"],
            ["Pre", "Post", "Delta"],
            ["VAS_Pre", "VAS_Post", "Mdiff_VAS"],
        ]:
            self.assert_hits([h, [23, 13, 10], [21, 41, 20]], [])
            self.assert_hits([h, [13, 31, 29], [14, 41, 99]], ["change"])
            self.assert_hits([h, [13, 31, 29], [14, 41, 27]], [])

    def test_p_low(self):
        for transpose in [False, True]:
            h = self.assert_hits(two(A, B, "<0.01"), ["p_flip"], transpose=transpose)
            self.assertEqual(len(h[0]["two_sided"]), 5)
            self.assertEqual(min(h[0]["half_p"].values()), 0.5)
        self.assert_hits(
            [
                [
                    "A Rep 1",
                    "A Rep 2",
                    "A Rep 3",
                    "B Rep 1",
                    "B Rep 2",
                    "B Rep 3",
                    "p-value",
                ],
                [1, 3, 2, 2, 1, 3, 0.001],
            ],
            ["p_flip"],
        )
        self.assert_hits(
            [
                ["A", "B", "P-value"],
                [2, 3, 0.001],
                [4, 5, None],
                [6, 1, None],
                [None, 3, None],
            ],
            ["p_flip"],
        )

    def test_footer(self):
        self.assert_hits(
            [["A", "B"], *zip(A, B, strict=True), ["p value", 0.001]], ["p_flip"]
        )

    def test_formats(self):
        book = Workbook()
        book.active.append(["Rep1", "Rep2", "Rep3", "Average"])
        book.active.append([1.123, 1.256, 1.436, 2.387])
        book.active["D2"].number_format = "0"
        buf = BytesIO()
        book.save(buf)
        self.assertEqual(scan_book(buf), [])
        book.active["D2"].number_format = r"0.00_);[Red]\(0.00\)"
        buf = BytesIO()
        book.save(buf)
        self.assertEqual([h["kind"] for h in scan_book(buf)], ["summary"])

    def test_p_high(self):
        a = list(range(1, 14))
        b = [i * 2 + 84 for i in a]
        self.assert_hits(two(a, b, 0.55), ["p_flip"])
        self.assert_hits(two(a, b, 0.001), [])
        self.assert_hits(two(a[:5], b[:5], 0.7), [])  # small exact ranks veto
        self.assert_hits(two(A, B, 0.25), [])
        self.assert_hits(two(A, B, 0.01), [])
        self.assert_hits(two(A, B, 1.0), [])
        self.assert_hits(two(A[:2], B[:2], 0.001), [])
        shifted = [i + 1 for i in B]
        p = all_tests(A, shifted)
        self.assertGreater(min(p.values()), 0.1)
        self.assertLess(min(p.values()), 0.2)
        self.assert_hits(two(A, shifted, 0.001), [])

    def test_p_exclusions(self):
        for label in [
            "Tukey post-hoc",
            "ANOVA",
            "Dunnett",
            "Bonferroni",
            "BH adjusted",
            "FDR",
        ]:
            self.assert_hits([*two(A, B, 0.001), [label]], [])
        self.assert_hits(
            [["A", "B", "C", "p value"]]
            + [
                [a, b, a, 0.001 if i == 0 else None]
                for i, (a, b) in enumerate(zip(A, B, strict=True))
            ],
            [],
        )
        rows = two(A, B, 0.001)
        rows[2][2] = 0.007
        self.assert_hits(rows, [])

    def test_symmetric(self):
        rows = [
            [1.234 + i, 1.234 + i + d, 1.234 + i + 2 * d]
            for i, d in enumerate([0.123, 0.231, 0.323, 0.414])
        ]
        self.assert_hits(groups(rows), ["symmetric"])
        self.assert_hits(groups(rows[:3]), [])
        for title in [
            "Linear calibration standards",
            "Wavelength grid",
            "Time (min)",
            "Normalized to baseline",
        ]:
            self.assert_hits(groups(rows), [], title=title)
        self.assert_hits(groups([[i, i + 1, i + 2] for i in range(1, 5)]), [])
        self.assert_hits(groups([[1, 1.234 + i, 1.468 + 2 * i] for i in range(4)]), [])

    def test_identical_sd(self):
        self.assert_hits(
            groups([[1.123 + i, 1.345 + i, 1.765 + i] for i in range(4)]),
            ["identical_sd"],
        )
        self.assert_hits(groups([[1.123, 1.345, 1.765]] * 4), [])

    def test_relations(self):
        y = [v + 0.711 for v in X]
        self.assert_hits(groups([X, y]), ["offset"])
        self.assert_hits([["Vehicle", "Drug"], *zip(X, y, strict=True)], ["offset"])
        self.assert_hits(groups([X, [v * 1.43 for v in X]]), ["ratio"])
        for f in [1, 1000, 100, 0.01, 0.001]:
            self.assert_hits(groups([X, [v * f for v in X]]), [])
        self.assert_hits(groups([X, y]), [], title="Normalized values")
        self.assert_hits(groups([sorted(X), sorted(y)]), [])
        y[-1] += 0.0001
        self.assert_hits(groups([X, y]), [])

    def test_idea3(self):
        x = 1 + np.arange(64) ** 2 / 200
        z = np.random.Generator(np.random.Philox(42)).standard_normal(64)
        y = np.round(x + 0.1 * z, 6)

        def data():
            return [["Sample ID", "Baseline", "Assay"]] + [
                [i + 1, x[i], y[i]] for i in range(64)
            ]

        self.assert_hits(data(), ["seed_replay"])
        y[-1] += 0.000001
        self.assert_hits(data(), [])


if __name__ == "__main__":
    unittest.main()
