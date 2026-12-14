"""Planted fixtures, scope exclusions, and independent checks of numeric enclosures."""

import itertools
import math
import unittest

from lxml import etree
from scipy import stats

from tools.scanners.stats_regression_closure_scanner import (
    contingency,
    extract,
    interval,
    p_interval,
    scan,
    summary_bounds,
)


def table(headers, rows, note="", methods=""):
    return {
        "tables": [{"table": "T1", "h": headers, "r": rows, "note": note}],
        "methods": [methods],
    }


def groups(values, p, note="", extra=None, methods=""):
    h = ["Variable", *[f"Arm {i} (n = 100)" for i in range(len(values))], "P-value"]
    row = ["Outcome", *values, p]
    if extra:
        h.append(extra[0])
        row.append(extra[1])
    return table(h, [row], note, methods)


def rate(effect, value, ir="20", unit="person-years", note=""):
    return table(
        ["Arm", "Cases", "Person-years", "IR per 1000 " + unit, effect],
        [
            ["Vaccine", "10", "500.0", ir, value],
            ["Placebo", "20", "1000.0", "20", "Reference"],
        ],
        note,
    )


def corr(text):
    return {"tables": [], "prose": [text]}


def fixtures():
    # Each pair must actually reach the named rule on both sides.
    for a, b, bad, good in [
        ("20 (20%)", "20 (20%)", "<0.01", "1.0"),
        ("75 (75)", "10 (10)", ">0.25", "<0.001"),
    ]:
        yield "S1_p", groups([a, b], bad), groups([a, b], good)
    for kind, ok in [("OR", "0.375"), ("RR", "2.0")]:
        yield (
            "S1_" + kind,
            *(
                groups(
                    ["20 (20)", "40 (40)"],
                    ".002",
                    extra=("Crude " + kind + " (95% CI)", x + " (0.1–5)"),
                )
                for x in ["1.65", ok]
            ),
        )
    for k in [2, 3, 5]:
        for m, bad, good in [("1.000", "<.001", "1.0"), ("21.000", "0.81", "<.001")]:
            values = ["1.000 ± 1.00"] * (k - 1) + [m + " ± 1.00"]
            yield (
                "S2_t" if k == 2 else "S2_anova",
                *(groups(values, p, "Mean ± SD") for p in [bad, good]),
            )
    for kind, key, bad, ok in [
        ("VE (%)", "VE", "50.0", "0.0"),
        ("IRR", "IRR", "0.50", "1.00"),
    ]:
        yield (
            "S3_" + key,
            rate("Unadjusted " + kind, bad),
            rate("Unadjusted " + kind, ok),
        )
    yield "S3_IR", rate("Crude IRR", "1.0", "200"), rate("Crude IRR", "1.0", "20")
    yield (
        "S3_VE",
        *(
            table(
                [
                    "Outcome",
                    "Vaccine cases",
                    "Vaccine person-months",
                    "Placebo cases",
                    "Placebo person-months",
                    "Crude VE (%)",
                ],
                [["Disease", "0", "1200", "20", "1100", x]],
            )
            for x in ["20.0", "100.0"]
        ),
    )
    for r, bad, ok in [("-.900", ".60", "<.001"), ("0.001", "<.001", ".99")]:
        yield (
            "S4_p",
            *(
                corr(f"Pearson r = {r}, n = 90, p {p}.")
                for p in [
                    ("= " + bad if bad[0] != "<" else bad),
                    ("= " + ok if ok[0] != "<" else ok),
                ]
            ),
        )
    yield (
        "S4_p",
        *(
            table(["Outcome", "Pearson r", "n", "P"], [["A", ".90", "100", p]])
            for p in [".6", "<.001"]
        ),
    )
    yield (
        "S4_R2",
        *(corr(f"In simple linear regression r=-.50, R²={v}.") for v in [".80", ".25"]),
    )
    yield (
        "S4_R2",
        *(
            table(["Outcome", "r", "R²"], [["A", ".60", v]], "Simple linear regression")
            for v in [".10", ".36"]
        ),
    )


def exclusions():
    for text in [
        "adjusted for sex",
        "Log-rank test",
        "trend test",
        "three-arm omnibus",
        "paired t test",
        "repeated measures",
        "Cox regression",
        "McNemar",
        "stratified",
        "ANCOVA",
        "Mann–Whitney",
        "Wilcoxon",
        "Kruskal-Wallis",
    ]:
        yield groups(["30 (30%)"] * 2, ".001", text)
        yield groups(["30.00 ± 1.00"] * 2, ".001", "Mean ± SD. " + text)
    for text in [
        "Median (IQR)",
        "Mean ± SEM",
        "Mean ± SE",
        "median [range]",
        "Mean ± SD; median and IQR",
    ]:
        yield groups(["4.00 (1.00)"] * 2, "<.001", text)
    yield groups(
        ["4.00 (1.00)"] * 2,
        "<.001",
        "Mean (SD)",
        methods="Continuous data used Mann–Whitney tests",
    )
    yield groups(["10 (10)", "10 (10)", "80 (80)"], "<.001")
    yield groups(["10 (10)", "10 (13)"], "<.001")
    yield groups(["10 (10)", "10 (10)"], "1.0", extra=("Adjusted OR", "3"))
    yield groups(["1.0 ± 1.0", "2.0 ± 1.0"], ".48", "Mean ± SD")  # SEM plausible
    yield groups(["1 ± 1", "1 ± 1"], "<.001", "Mean ± SD")  # coarse rounding
    yield groups(["40 (40)", "48 (48)"], "<.001")  # one-sided Pearson < .15
    yield groups(
        ["20 (20)", "20 (20)"],
        ".001",
        methods="Categorical variables used logistic regression.",
    )
    yield rate("Adjusted VE (%)", "50.0")
    yield rate("Crude VE (95% CI)", "0.5 (0.1 to 0.7)")
    yield rate("Unadjusted VE (%)", "50.0") | {
        "methods": ["Vaccine efficacy was adjusted for age."]
    }
    yield rate("Crude IRR", "1.0", "200", "person-months")
    yield rate("Crude VE (%)", "50.0", note="Adjusted for age")
    yield rate("VE (%)", "50.0")
    for prefix in ["Spearman", "Partial Pearson", "Kendall", "Adjusted Pearson"]:
        yield corr(prefix + " r=.9, n=100, p=.80")
    yield corr("Pearson r=.80, n=100. A different test gave p=.99.")
    yield corr("Pearson r=.80, r=.01, n=100, p=.99")
    yield corr("Multiple linear regression r=.80, R²=.01")
    yield corr("Simple linear regression r=.5, R²=.30")
    yield corr("Pearson r=.01, n=100, p<.06")
    yield corr("Pearson r=.01, n=100, p=.005")
    yield table(
        ["Outcome", "Arm 1 (n=3173)", "Arm 2 (n=20 649)", "P"],
        [["BMI", "31±8", "30±7", "<.001"]],
        "Mean ± SD",
    )
    yield table(
        ["Outcome", "Arm 1 (n=100)", "Arm 2 (n=100)", "Arm 3", "P"],
        [["A", "20 (20)", "20 (20)", "90 (90)", "<.001"]],
    )
    yield table(
        ["Outcome", "Arm 1 (n=100)", "Arm 2 (n=100)", "Adjusted P"],
        [["A", "20 (20)", "20 (20)", "<.001"]],
    )


class TestClosure(unittest.TestCase):
    def test_pairs(self):
        for rule, bad, good in fixtures():
            with self.subTest(rule=rule, bad=bad):
                self.assertEqual([h["rule"] for h in scan(bad)[1]], [rule])
                checks, hits = scan(good)
                self.assertGreater(checks[rule], 0)
                self.assertEqual(hits, [])

    def test_controls(self):
        for record in exclusions():
            with self.subTest(record=record):
                self.assertEqual(scan(record)[1], [])

    def test_xml(self):
        source = """<article><body><table-wrap><table><thead><tr><th>Label</th><th>A (n=100)</th><th>B (n=100)</th><th>p</th></tr></thead><tbody>
  <tr><td>A</td><td>20 (20%)</td><td>20 (20%)</td><td rowspan="2">&lt;.001</td></tr>
  <tr><td>B</td><td>10 (10%)</td><td>10 (10%)</td></tr>
  <tr><td>C</td><td>20 (20%)</td><td>20 (20%)</td><td>&lt;.001</td></tr></tbody></table><table-wrap-foot><fn><p>FOOT</p></fn></table-wrap-foot></table-wrap></body></article>"""
        for note, n in [("Adjusted for sex", 0), ("Fisher exact test", 1)]:
            checks, hits = scan(extract(etree.fromstring(source.replace("FOOT", note))))
            self.assertEqual(checks["S1_p"], n)
            self.assertEqual(len(hits), n)

    def test_contingency(self):
        for a, b, n, m in [(5, 17, 52, 45), (0, 3, 20, 90), (10, 10, 100, 100)]:
            table = [[a, n - a], [b, m - b]]
            vals = contingency(a, b, n, m)
            for correction, key in [(True, "yates"), (False, "pearson")]:
                self.assertAlmostEqual(
                    vals[key],
                    stats.chi2_contingency(table, correction=correction).pvalue,
                )
            self.assertAlmostEqual(vals["fisher"], stats.fisher_exact(table).pvalue)

    def test_rounding(self):
        self.assertEqual(p_interval("≥.25"), (0.25, 1))
        self.assertEqual(p_interval("<.01"), (0, 0.01))
        self.assertEqual(interval("2.00"), (1.995, 2.005))
        self.assertIsNone(p_interval(".0001 adjusted"))

    def test_enclosure(self):
        for k in (2, 3):
            g = [(9, (-1, 2), (1, 2)), (50, (1, 4), (2, 3)), (22, (2, 4), (0.5, 1.5))][
                :k
            ]
            bounds = summary_bounds(g)
            for ends in itertools.product((0, 1), repeat=k * 2):
                for label in ("SD", "SEM"):
                    samples = []
                    for i, (n, m, s) in enumerate(g):
                        sd = s[ends[k + i]] * (math.sqrt(n) if label == "SEM" else 1)
                        samples.append(
                            [
                                m[ends[i]]
                                + (j - (n - 1) / 2) * sd / math.sqrt(n * (n + 1) / 12)
                                for j in range(n)
                            ]
                        )
                    tests = (
                        {"anova": stats.f_oneway(*samples)}
                        if k == 3
                        else {
                            "student": stats.ttest_ind(*samples),
                            "welch": stats.ttest_ind(*samples, equal_var=False),
                        }
                    )
                    for name, res in tests.items():
                        lo, hi = bounds[label + "_" + name]
                        self.assertLessEqual(lo - 1e-10, res.pvalue)
                        self.assertGreaterEqual(hi + 1e-10, res.pvalue)
