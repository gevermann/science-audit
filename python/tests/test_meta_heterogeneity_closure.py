"""Run with .venv/bin/python -m unittest discover -s tests -p test_meta_heterogeneity_closure.py"""

import math
import unittest
from xml.sax.saxutils import escape

import numpy as np
from lxml import etree as ET
from scipy.optimize import minimize_scalar

from tools.scanners import meta_heterogeneity_closure_scanner as m


def article(content):
    return ET.fromstring(
        f"<article><body><sec><title>Results</title>{content}</sec></body></article>"
    )


def paragraph(s):
    return article(f"<p>{escape(s)}</p>")


def table(headers, rows, caption="2 studies"):
    def tr(cells, tag):
        return "<tr>" + "".join(f"<{tag}>{escape(c)}</{tag}>" for c in cells) + "</tr>"

    return article(
        '<table-wrap id="T1"><caption>'
        + caption
        + "</caption><table><thead>"
        + tr(headers, "th")
        + "</thead><tbody>"
        + "".join(tr(row, "td") for row in rows)
        + "</tbody></table></table-wrap>"
    )


def md(point, weights=("50.0", "50.0"), caption="2 studies"):
    return table(
        ["Study", "MD (95% CI)", "Weight (%)"],
        [
            ["A", "0.000 (-1.960, 1.960)", weights[0]],
            ["B", "2.000 (0.040, 3.960)", weights[1]],
            ["Overall", point, "100"],
        ],
        caption,
    )


def binary(point, measure="OR", a="5/50"):
    return table(
        ["Trial", "Experimental events/total", "Control events/total", measure],
        [["A", a, "10/50", ""], ["B", "10/30", "5/30", ""], ["Pooled", "", "", point]],
    )


POSITIVE = [
    (paragraph("Q = 14.2, df = 6, P = 0.03, I² = 78%"), ["H1"]),
    (paragraph("k = 7 studies, Q = 4.1, I2 = 10%"), ["H1"]),
    (paragraph("Cochran’s Q(6) = 14.2, P = 0.06"), ["H2"]),
    (paragraph("Q = 50.00; 2 degrees of freedom; P = 0.001"), ["H2"]),
    (
        table(
            ["Outcome", "k", "Effect P", "Q", "df", "P", "I² (%)"],
            [["Mortality", "7", ".44", "10.08", "6", ".004", "69"]],
        ),
        ["H1", "H2"],
    ),
    (
        article(
            "<p>Heterogeneity χ<sup>2</sup> = 7.46, df = 1, P = .006, I<sup>2</sup> = 1.25%</p>"
        ),
        ["H1"],
    ),
    (
        table(
            ["Study", "RR", "Weight (%)"],
            [["A", "0.51", "40"], ["B", "0.82", "60"], ["Total", "1.2", "100"]],
        ),
        ["H3-hull"],
    ),
    (md("1.00", ("30.1", "59.9")), ["H3-weight"]),
    (md("1.9"), ["H3-refit"]),
    (md("1.000 (0.91, 1.09)", caption="2 studies, Wald"), ["H3-refit"]),
    (binary("1.70"), ["H3-refit"]),
    (binary("1.70", "RR"), ["H3-refit"]),
]

CLEAN = [
    paragraph("Q = 14.2, df = 6, P = 0.03, I² = 58%"),
    paragraph("7 studies, Q = 14.2, P < .05, I2 = 58%"),
    paragraph("Q(6) = 5.0; I2 = 0%"),
    paragraph("Q(6) = 0.00, P = 1.00, I2 = 0%"),
    paragraph("Q(7) = 7.0, I2 = 1%"),
    paragraph("Chi² = 7.46, df = 1, P < .01; I² = 87%"),
    paragraph("Q = 3.84, df = 1, p = .05, I² = 74%"),
    paragraph("Q(5) = 100.00, P < .0001, I² = 95%"),
    paragraph("Q = 1.11, df = 3, P > .05"),
    paragraph("Q = 15.1, df = 10, I² = 34%. Q(2) = 1.1, I² = 0%"),
    paragraph("Test for subgroup differences: Q = 30, df = 3, I² = 7%"),
    paragraph("Q-between = 30, df = 3. Q-within = 8, I² = 44%."),
    paragraph("Q = 40, df = 4 for mortality; I² = 12% for survival"),
    paragraph("Q = 40, k = 4, df = 4, I² = 12%"),
    paragraph("Q = 40, df = 4, REML-based I² = 12%"),
    paragraph("Tukey’s q(126) = 4.66, p < .007"),
    paragraph("p = 0.002, q = 5.84, df = 6"),
    paragraph("Overall effect P = .90, Q(4) = 30.1"),
    table(["Outcome", "k", "Q (between)", "P", "I²"], [["A", "4", "25.5", ".55", "0"]]),
    table(
        ["Outcome", "k", "Cochran Q", "P", "I²"],
        [["A", "4", "<.001", ".15", "90"], ["B", "3", ".022", ".001", "65"]],
    ),
    table(
        ["Outcome", "k", "P", "Q", "P", "I²"], [["A", "7", ".88", "14.2", ".03", "58%"]]
    ),
    table(
        ["Study", "MD", "Weight (%)"],
        [
            ["A", "0.5", "33.3"],
            ["B", "1.3", "33.3"],
            ["C", "0.9", "33.3"],
            ["Pooled", "0.92", "100"],
        ],
        "3 trials",
    ),
    table(
        ["Study", "MD", "Weight (%)"],
        [
            ["A", "0.5", "33"],
            ["B", "1.3", ""],
            ["C", "0.9", "33"],
            ["Pooled", "0.92", "100"],
        ],
        "3 trials",
    ),
    table(["Study", "MD"], [["A", "0.5"], ["B", "1.3"], ["Pooled", "1.4"]]),
    md("1.000 (-12.000, 14.000)", caption="2 studies, HKSJ"),
    md("1.000"),
    md("3.000", caption="3 studies"),
    md("3.000", caption="2 studies in subgroup"),
    md("3.000", caption="selected 2 studies"),
    md("3.000", caption="forest plot"),
    binary("1.000"),
    binary("1.000", "RR"),
    binary("2.000", a="0/50"),
]


class ClosureTests(unittest.TestCase):
    def test_plants(self):
        for n, (tree, expected) in enumerate(POSITIVE):
            with self.subTest(n=n):
                self.assertEqual(
                    [f for r in m.scan(tree) for f in r["flags"]], expected
                )

    def test_clean(self):
        for n, tree in enumerate(CLEAN):
            with self.subTest(n=n):
                self.assertEqual([r for r in m.scan(tree) if r["flags"]], [])

    def test_actual_checks(self):
        for n in [0, 1, 2, 3, 4, 5, 6, 7, 8, 20, 21, 22, 23, 24, 25, 30, 31]:
            with self.subTest(n=n):
                self.assertEqual(len(list(m.scan(CLEAN[n]))), 1)
        self.assertEqual(next(m.scan(CLEAN[1]))["df"], 6)
        self.assertEqual(next(m.scan(CLEAN[1]))["df_source"], "k-1")
        self.assertEqual(len(list(m.scan(CLEAN[9]))), 2)

    def test_tail_exact_df_two(self):
        r = m.heterogeneity("4.737", df="2", p=".094", i="52.766")
        self.assertAlmostEqual(r["tail"][0], math.exp(-4.7375 / 2))
        self.assertAlmostEqual(r["tail"][1], math.exp(-4.7365 / 2))
        self.assertEqual(r["flags"], ["H1"])

    def test_quantization(self):
        r = m.heterogeneity("2.08", df=2, i="3.6", p=".354")
        self.assertEqual(r["flags"], [])
        self.assertLess(r["higgins"][0], 3.65)
        self.assertGreater(r["higgins"][1], 3.55)

    def test_mh_not_iv(self):
        for tree in CLEAN[30:32]:
            fits = next(m.scan(tree))["fits"]
            self.assertAlmostEqual(fits["MH"]["point"], 0)
            self.assertGreater(abs(fits["FE"]["point"]), 0.001)

    def test_model_variation(self):
        y = np.array([0.0, 1.0, 4.0])
        v = np.array([0.01, 0.04, 1.0])
        fits = m.iv_fits(y, v)

        def likelihood(t):
            contrast = np.array([[1.0, -1.0, 0.0], [0.0, 1.0, -1.0]])
            cov = contrast @ np.diag(v + t) @ contrast.T
            dif = contrast @ y
            return np.linalg.slogdet(cov)[1] + dif @ np.linalg.solve(cov, dif)

        ref = minimize_scalar(likelihood, bounds=(0, 30), method="bounded")
        self.assertAlmostEqual(fits["REML"]["tau2"], ref.x, places=5)
        self.assertAlmostEqual(fits["DL"]["tau2"], 0.77580952381)
        self.assertAlmostEqual(fits["FE"]["point"], 29 / 126)
        rows = [
            ["A", "0.000 (-0.196, 0.196)"],
            ["B", "1.000 (0.608, 1.392)"],
            ["C", "4.000 (2.040, 5.960)"],
        ]
        for fit in fits.values():
            t = table(
                ["Study", "MD (95% CI)"],
                [*rows, ["Total", f"{fit['point']:.3f}"]],
                "3 studies",
            )
            self.assertFalse(next(m.scan(t))["flags"])

    def test_envelope(self):
        rng = np.random.default_rng(307)
        for _ in range(20):
            y = rng.normal(size=8)
            v = np.exp(rng.normal(size=8))
            lo, hi = m.envelope(y - 0.005, y + 0.005, v * 0.95, v * 1.05)
            for tau in [0, 1e-5, 0.1, 5, 1e6]:
                val = np.average(
                    y + rng.uniform(-0.005, 0.005, 8),
                    weights=1 / (v * rng.uniform(0.95, 1.05, 8) + tau),
                )
                self.assertLessEqual(lo, val)
                self.assertGreaterEqual(hi, val)

    def test_no_duplicate_tuples(self):
        tree = table(
            ["Outcome", "Studies (N)", "Q statistic (df)", "I² (%)"],
            [["A", "7", "Q(6) = 10.08, p = 0.004", "69"]],
        )
        self.assertEqual([r["flags"] for r in m.scan(tree)], [["H1", "H2"]])

    def test_binary_iv_log_scale(self):
        t = table(
            ["Study", "OR (95% CI)"],
            [["A", "0.50 (0.25, 1.00)"], ["B", "2.00 (1.00, 4.00)"], ["Total", "1.00"]],
            "IV, 2 studies",
        )
        r = next(m.scan(t))
        self.assertFalse(r["flags"])
        self.assertAlmostEqual(r["fits"]["FE"]["point"], 0)

    def test_hksj(self):
        r = next(m.scan(CLEAN[24]))
        self.assertIn("REML", r["fits"])
        self.assertFalse(r["significance_disjoint"])

    def test_linked_summary(self):
        tree = table(
            ["References", "MD", "Weight (%)"],
            [["A", "1.00", "48"], ["B", "2.00", "52"]],
            caption="Outcomes",
        )
        p = ET.SubElement(tree.find("body/sec"), "p")
        p.text = "2 studies in "
        link = ET.SubElement(p, "xref", {"rid": "T1", "ref-type": "table"})
        link.tail = " had a pooled MD = 1.52, with no exclusions."
        r = next(m.scan(tree))
        self.assertEqual(r["summary_source"], "linked text")
        self.assertEqual(r["sum_bounds"], [99, 101])
        self.assertFalse(r["flags"])
        p.text = "3 studies in "
        self.assertEqual(list(m.scan(tree)), [])

    def test_separate_outcomes(self):
        rows = [
            ["Outcome one", ""],
            ["A", "1.00 (0.50, 2.00)"],
            ["B", "2.00 (1.00, 4.00)"],
            ["Pooled", "1.41 (0.86, 2.30)"],
            ["Outcome two", ""],
            ["C", "1.20 (0.60, 2.40)"],
            ["D", "2.00 (1.00, 4.00)"],
            ["Pooled", "2.50 (1.10, 3.20)"],
        ]
        tree = table(["Author", "OR (95% CI)"], rows, caption="Clinical outcomes")
        for s in (
            "Two studies showed a pooled OR of 1.41 (95% CI: 0.86-2.30).",
            "Three studies had a pooled OR of 2.50 (95% CI: 1.10-3.20).",
        ):
            ET.SubElement(tree.find("body/sec"), "p").text = s
        pools = list(m.scan(tree))
        self.assertEqual(len(pools), 1)
        self.assertEqual(pools[0]["outcome"], "Outcome one")
        self.assertFalse(pools[0]["flags"])

    def test_tiered(self):
        t = article(
            '<table><thead><tr><th rowspan="2">k</th><th colspan="3">Heterogeneity</th></tr><tr><th>Q</th><th>P</th><th>I²</th></tr></thead><tbody><tr><td>7</td><td>14.2</td><td>0.03</td><td>58</td></tr></tbody></table>'
        )
        self.assertEqual(next(m.scan(t))["flags"], [])


if __name__ == "__main__":
    unittest.main()
