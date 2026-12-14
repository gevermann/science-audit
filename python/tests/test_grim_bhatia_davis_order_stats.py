"""Synthetic controls and exhaustive small-support oracle."""

import itertools
import unittest
from fractions import Fraction as F

from tools.scanners.grim_bhatia_davis_order_stats_scanner import (
    SCALES,
    age_bounds,
    attainable,
    bounded,
    grim,
    interval,
    norm,
    scale,
    scan_table,
)


def screen(label, value, kind="Mean ± SD", n=30, methods="", extra=""):
    m = norm(methods)
    return scan_table(
        [
            "1.1",
            "T1",
            "Table 1",
            kind + extra,
            ["Variable", f"Arm (n={n})"],
            [[label, value]],
        ],
        m,
        age_bounds(m),
    )


def cases():
    for label, mean, sd in [
        ("MMSE", 29, 8),
        ("MoCA", 28, 10),
        ("EPDS", 29, 10),
        ("PHQ-9", 26, 8),
        ("Apgar", 9, 5),
        ("NIHSS", 1, 8),
        ("GAD-7", 20, 7),
        ("GCS", 14, 6),
        ("Barthel", 99, 14),
        ("ECOG", 4, 4),
        ("KPS", 1, 20),
        ("mRS score", 5, 4),
        ("HADS-A", 20, 7),
        ("HADS-D", 20, 7),
        ("HADS-Total", 41, 10),
        ("PANSS-Pos", 8, 10),
        ("PANSS-Neg", 8, 10),
        ("PANSS-Total", 31, 20),
        ("LVEF %", 98, 20),
        ("SpO₂ (%)", 99, 20),
        ("Pain VAS (0–10)", 9, 5),
        ("Pain NRS (0–10)", 9, 5),
    ]:
        yield "G1", screen(label, f"{mean}.0 ± {sd}.0")
    yield "G1", screen("PHQ-9", "28.0", "Mean")
    yield "G1", screen("Pain VAS", "21.0 ± 2", methods="VAS ranged from 0 to 10")
    yield (
        "G1",
        screen(
            "Age (years)",
            "63.4 ± 12.2",
            methods="Eligible patients were aged 18–65 years.",
        ),
    )
    for s in ("10 (12–14)", "14 [3, 10]", "-5 (-3.9 to -1.8)", "-1 (-4--3)"):
        yield "G2.order", screen("Measure", s, "Median (IQR)")
    yield "G2.order", screen("Measure", "30 (1–20)", "Median (Min–Max)")
    yield "G2.order", screen("Measure", "5 (4–7) [1–6.0]", "Median (Q1–Q3) [min–max]")
    yield "G2.range", screen("Measure", "5.0 ± 7.0 (0.0–10.0)", "Mean ± SD (Min–Max)")
    yield "G2.range", screen("Measure", "1.2 (3.0–12.2)", "Mean (Range)")
    yield "G2.nonnegative", screen("Length of stay", "0.10 ± 0.80")
    yield "G3", screen("MoCA", "22.60 (3.40)", n=10)
    for label in [
        "Change from baseline EPDS",
        "EPDS change-from-baseline",
        "EPDS (0–100)",
        "VAS Pain",
        "VAS pain, mm (0–100)",
        "GAD-7 normalized",
        "GAD-7 z-score",
        "log weight",
        "Body temperature °C",
        "Age group, n (%)",
        "LVEF change %",
        "Weight loss, change",
        "PHQ-9 item average",
    ]:
        yield None, screen(label, "50.00 ± 80.0")
    for header in [
        "Mean ± 2SD",
        "Mean ± 2 SD",
        "Mean (IQR)",
        "Median (IQR)",
        "Mean (Range)",
        "Mean (Variance)",
        "Mean ± SEM",
        "LS-means ± SD",
        "ANCOVA mean (SD)",
        "Weighted mean ± SD",
        "Mean ± standard error",
        "Adjusted means (SD)",
    ]:
        yield None, screen("EPDS", "29.00 (20.00)", header, n=10)
    for s in ["5 (12)", "-2 (-3.9 to -1.8)", "5 (4–6)", "4 (5–6)"]:
        yield None, screen("EPDS", s, "Median (IQR)")
    for extra in [
        " Missing data",
        " Repeated measures",
        " item-averaged",
        " imputed values",
        " weighted",
        " ANCOVA",
    ]:
        yield None, screen("MoCA", "22.60 (3.40)", n=10, extra=extra)
    yield (
        None,
        screen(
            "MoCA", "22.60 (3.40)", n=10, methods="Analysis of covariance was used."
        ),
    )
    yield None, screen("MoCA", "22.60 (3.40)", n=100)
    yield None, screen("MMSE", "10.13 (0.35)", n=9)
    yield None, screen("MMSE", "10.12 (0.35)", n=10)
    yield None, screen("MMSE", "10.12 (0.33)", n=8)
    yield None, screen("MMSE", "15.00 ± 21.21", n=2)
    yield None, screen("EPDS", "15.00 ± 17.32", n=4)
    yield None, screen("Weight", "0.25 ± 0.50", n=4)
    yield None, screen("Measure", "5.0 ± 7.07 (0.0–10.0)", "Mean ± SD (Range)", n=2)
    yield None, screen("Pain NRS", "77.0 ± 11", methods="NRS ranged from 0 to 100")
    yield None, screen("MMSE", "60.0 ± 10", methods="MMSE scores were rescaled to 100")
    yield None, screen("MoCA", "10.01 (1.00)", n=10)
    yield None, screen("Age (years)", "60 (47–73); [55.3–62.8]", "Median (IQR); [IC]")
    for labels, flag in [
        (["MMSE", "EPDS", "MoCA"], "G3"),
        (["MMSE"] * 3, None),
        (["MMSE", "MoCA"], None),
        (["Sick days", "Number of falls", "Number of visits"], "G3"),
    ]:
        yield (
            flag,
            scan_table(
                [
                    "1",
                    "T",
                    "Table",
                    "Mean ± SD",
                    ["", "A (n=10)"],
                    [[k, "10.01 ± 1.0"] for k in labels],
                ]
            ),
        )
    yield (
        "G2.order",
        scan_table(
            [
                "1",
                "T",
                "Table",
                "",
                ["", "Min", "Q1", "Median", "Q3", "Max"],
                [["a", "0", "1", "2", "7", "5"]],
            ]
        ),
    )
    yield (
        None,
        scan_table(
            [
                "1",
                "T",
                "Table",
                "",
                ["", "Q1", "Q2", "Q3", "Q4"],
                [["Q1", "1", "0", "0", "0"]],
            ]
        ),
    )
    yield (
        None,
        scan_table(
            [
                "1",
                "T",
                "Table",
                "Mean (SD)",
                ["", "A (n=84) N", "A (n=84) Value"],
                [["GAD-7", "73", "4.99 (3.204)"]],
            ]
        ),
    )
    yield (
        None,
        scan_table(
            [
                "1",
                "T",
                "Table",
                "Mean ± SD",
                ["", "A (n=10)"],
                [["Change from baseline", ""], ["EPDS", "-40 ± 1"]],
            ]
        ),
    )


class TestBounds(unittest.TestCase):
    def test_screen(self):
        for i, (expect, hits) in enumerate(cases()):
            with self.subTest(index=i):
                if expect:
                    self.assertIn(expect, {x["detector"] for x in hits})
                else:
                    self.assertEqual(hits, [])

    def test_rounding(self):
        self.assertEqual(interval("-1.30"), (F(-261, 200), F(-259, 200)))
        self.assertIsNone(bounded("29", "6.5", 100, 0, 30))
        self.assertEqual(bounded("29.0", "6.5", 100, 0, 30)["reason"], "variance")
        self.assertEqual(bounded("5", "7.2", 2, 0, 10)["variance_upper"], "50")
        self.assertIsNone(bounded("5", "7.1", 2, 0, 10))

    def test_integer_oracle(self):
        for n in range(1, 7):
            for b in range(1, 7):
                feasible = {
                    (sum(x), sum(i * i for i in x))
                    for x in itertools.combinations_with_replacement(range(b + 1), n)
                }
                for total in range(n * b + 1):
                    for q in range(n * b * b + 1):
                        self.assertEqual(
                            attainable(n, total, b, q, q),
                            (total, q) in feasible,
                            (n, b, total, q),
                        )

    def test_g3_all_sums(self):
        self.assertEqual(grim("10.01", "0.20", 10, 0, 30)["reason"], "GRIM")
        self.assertEqual(len(grim("10.00", "0.10", 10, 0, 30)["trials"]), 6)
        self.assertIsNone(grim("10.12", "0.35", 8, 0, 30))
        self.assertIsNone(grim("10.13", "0.35", 8, 0, 30))
        self.assertIsNone(grim("10.12", "0.33", 8, 0, 30))

    def test_scale(self):
        self.assertEqual(scale("panss-pos", "", None)[1:], SCALES["panss-pos"])
        self.assertIsNone(
            age_bounds("eligible ages 30-40 years. included ages 20-80 years")
        )
