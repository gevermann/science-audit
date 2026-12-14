"""Planted arithmetic conflicts and deliberate abstentions, without network or DB writes."""

import json
import math
import sqlite3
import time
import unittest
from collections import Counter
from fractions import Fraction

from lxml import etree
from scipy.stats import chi2_contingency

from tools.scanners.regression_categorical_table_closure_scanner import (
    OUT,
    bounds,
    prior,
    scan_table,
    source_grid,
)
from tools.scanners.regression_categorical_table_closure_scanner import (
    tests as envelope,
)
from tools.scanners.tabhash_impossibility_scanner import grid


def fixture(head, body, caption="", foot=""):
    return {
        "h": head.split("|"),
        "rows": [r.split("|") for r in body.split(";")],
        "caption": caption,
        "foot": foot,
    }


A = "Item|Arm A (N=100)|Arm B (N=100)|p"
C = "Variable|HR (95% CI)|P value"
Z = "Variable|β|SE|z|p"
W = "Variable|β|SE|Wald χ²|p"
B = "Variable|β|OR"
T = "Factor|Total n=200|A n=100|B n=100"
EQ = "Diabetes|10 (10%)|11 (11%)|.001"
DIFF = "Mortality|8 (8.0)|61 (61.0)|0.82"
FLIP = "Exposure|1.10 (0.76–1.48)|.005"
CASES = [
    ("R1a", B, "X|.693|4.00", "Logistic regression"),
    ("R1a", "Factor|B|Exp(B)", "X|-0.693|2.00", ""),
    ("R1a", "Factor|Coefficient|RR", "X|0.200|1.99", "Poisson regression"),
    ("R1a", "Term|β|HR", "Age|.50|1.21", "Cox model"),
    ("R1b.wald", W, "X|.600|.200|3.00|0.003", ""),
    ("R1b.z", Z, "X|-.400|.200|-3.00|.045", ""),
    ("R1b.p", Z, "X|.05|.21|.24|<.001", ""),
    ("R1b.p", W, "X|.90|.20|20.25|.38", ""),
    (
        "R1b.p",
        "X|β (SE)|p",
        "Intercept|-1.0 (0.9)|0.0001",
        "Linear regression, two-sided t-test",
    ),
    ("R1b.p", "X|B|SE|df|t|p", "Term|.80|.20|45|4.0|.30", "Linear regression"),
    ("R1c.p", C, FLIP, ""),
    ("R1c.p", C, "Age|.45 (.30-.72)|.79", ""),
    ("R1c.p", C, "Age|1.85 (1.40-2.4)|.16", ""),
    ("R1c.range", C, "Age|1.04 (1.21-2.1)|.02", ""),
    ("R1c.range", C, "Age|2.24 (1.21-2.1)|.02", ""),
    ("R1c.range", "X|OR|95% CI|P", "Age|1.55|1.95 to .84|.03", ""),
    ("R1c.asym", C, "Age|1.02 (1.00-1.29)|.03", "Wald confidence intervals"),
    (
        "R1c.p",
        "X|Univariate HR (95% CI)|Univariate p|Multivariate HR (95% CI)|Multivariate p",
        "X|1.2 (.8-1.6)|.19|1.32 (.8-1.7)|.001",
        "",
    ),
    ("R2a", T, "Male|70 (35)|25 (25)|35 (35)", "Baseline characteristics"),
    ("R2a", T, "Female|100|40|30", "Baseline"),
    ("R2b.count", A, "Female|110|2|.20", ""),
    ("R2b.percent", A, "Diabetes|45 (15.0%)|7 (7.0%)|.05", ""),
    ("R2b.percent", A, "Death|5 (64.3)|20 (20)|.05", ""),
    ("R2b.percent", A, "Male|10 (7.99%)|9 (9%)|.4", ""),
    ("R2c", A, "Male|65|41|;Female|42|59|", ""),
    ("R2c", A, "Yes|65|41|;No|36|59|", ""),
    ("R2c", A, "Alive|65|41|;Dead|38|59|", ""),
    ("R3", A, EQ, "Baseline"),
    ("R3", A, DIFF, "In-hospital outcomes"),
    ("R3", A, "Sepsis|50|50|<0.001", "Patients, counts"),
    ("R3", A, "Stroke|0 (0)|18 (18)|.513", ""),
]
CONTROLS = [
    ("Covariate|β|OR (95% CI)|P", "Age|0970|2.63 (1.53-4.56)|0001", ""),
    ("X|β|Chr", "Marker|.86|2", ""),
    (B, "X|.69|2.00", ""),
    (B, "X|.7|2.1", ""),
    (B, "X|.5|3.9", "Standardized beta"),
    (B, "X|.1|2.7", "Odds ratios per 10 units"),
    ("X|β|Chr", "SNP|0.20|7", ""),
    (Z, "X|.60|.20|3.0|.003", ""),
    (W, "X|-.60|.20|9.0|.003", ""),
    (W, "X|.1|0.0|3.1|.001", ""),
    ("X|B|SE|t|df|p", "X|.8|.2|4|1|.156", "Linear regression N=3"),
    ("X|B|SE|p", "X|.8|.2|.156", "Linear model"),
    (C, "X|1.10 (1.11–1.35)|.04", ""),
    (C, "X|1.5 (.95-2.00)|.004", ""),
    (C, "X|1.5 (.91-2.00)|.01", ""),
    (C, "X|.09 (.01-.12)|.04", "Wald CI"),
    (C, "X|1.5 (.30-1.51)|.7", "Profile likelihood Wald test"),
    (C, FLIP, "Firth logistic regression"),
    (C, FLIP, "Exact CI for rare events"),
    (C, FLIP, "p for trend"),
    (C, FLIP, "interaction test"),
    ("X|Univariate p|Multivariate HR (95% CI)", "Age|.001|1.2 (.8–1.6)", ""),
    (T, "Male|100 (50)|45 (45)|55 (55)", ""),
    (A, "Male|15 (30%)|35 (70%)|.21", ""),
    (A, "Female|20 (40%)|30 (60%)|.23", "Row percentages"),
    (A, "Male|10 (50%)|9 (45%)|.4", "Missing data"),
    (A, "Male|10 (50%)|9 (45%)|.4", ""),
    (A, "Male|10 (8.0%)|9 (9%)|.4", ""),
    (A, "Female|46|41|;Male|54|59|", ""),
    (A, "Female (%)|52|59|.001", ""),
    (A, "Diabetes, %|5|89|.32", ""),
    (A, "Deaths|321|156|.32", "per 100 person-years"),
    (A, "Male|30 (30)|41 (41)|.1;Female|70 (70)|59 (59)|", ""),
    (
        A,
        "Smoking|10 (10)|11 (11)|.001;Former|40 (40)|66 (66)|;Never|50 (50)|23 (23)|",
        "",
    ),
    (A, "Smoking stage II|10 (10)|11 (11)|.001", ""),
    (A, "Death|2 (2)|2 (2)|.010", ""),
    (A, "Death|1 (1)|8 (8)|.23", ""),
    (A, "Death|0 (0)|0 (0)|.001", ""),
    (A, "Death|2 (2)|3 (3)|<.05", ""),
    (A, "Death|2 (2)|2 (2)|.91", ""),
    (A, "Death|80 (80)|20 (20)|.0001", ""),
    ("X|A n=100|B n=100|C n=100|P", "Diabetes|10 (10)|11 (11)|65 (65)|.001", ""),
    (A, EQ, "Multivariable regression"),
    (A, EQ, "Adjusted p values"),
    (A, EQ, "log-rank test"),
    (A, DIFF, "McNemar test"),
    (A, DIFF, "Propensity-matched sample"),
    (A, DIFF, "Omnibus p value"),
    (A, DIFF, "Cluster randomisation"),
    (A, EQ, "Stratified analysis"),
    (A, EQ, "P for interaction"),
]


def benchmark():
    start = time.perf_counter()
    recovered = Counter()
    fp = []
    for rule, *args in CASES:
        if rule in {h["rule"] for h in scan_table(fixture(*args))}:
            recovered[rule] += 1
    for args in CONTROLS:
        if scan_table(fixture(*args)):
            fp.append(args)
    return {
        "positive": len(CASES),
        "recovered": sum(recovered.values()),
        "by_rule": recovered,
        "controls": len(CONTROLS),
        "false_positives": fp,
        "seconds": time.perf_counter() - start,
    }


class ClosureTests(unittest.TestCase):
    def test_cases(self):
        for rule, *args in CASES:
            with self.subTest(args=args):
                self.assertIn(rule, {h["rule"] for h in scan_table(fixture(*args))})

    def test_controls(self):
        for args in CONTROLS:
            with self.subTest(args=args):
                self.assertFalse(scan_table(fixture(*args)))

    def test_rounding(self):
        self.assertEqual(bounds("0.010"), (Fraction(19, 2000), Fraction(21, 2000)))

    def test_2x2(self):
        obs = envelope(3, 22, 12, 20)
        self.assertEqual(len(obs), 5)
        for name, yates, lam in [
            ("pearson", False, None),
            ("yates", True, None),
            ("likelihood_ratio", False, "log-likelihood"),
        ]:
            self.assertAlmostEqual(
                obs[name],
                chi2_contingency(
                    [[3, 19], [12, 8]], correction=yates, lambda_=lam
                ).pvalue,
            )
        weights = [math.comb(22, i) * math.comb(20, 15 - i) for i in range(16)]
        f = sum(w for w in weights if w <= weights[3]) / sum(weights)
        self.assertAlmostEqual(obs["fisher"], f)
        self.assertAlmostEqual(obs["mid_p"], f - 0.5 * weights[3] / sum(weights))

    def test_grid(self):
        xml = etree.fromstring(
            b'<table><thead><tr><th rowspan="2">Factor</th><th colspan="2">Univariate</th><th colspan="2">Multivariate</th></tr><tr><th>OR (95% CI)</th><th>p</th><th>HR (95% CI)</th><th>p</th></tr></thead><tbody><tr><td>Diabetes</td><td>1.04 (.70-1.21)</td><td>.45</td><td>1.04 (.70-1.21)</td><td>.005</td></tr></tbody></table>'
        )
        h, r = grid(xml)
        (hit,) = scan_table({"h": h, "rows": r, "n": 2})
        self.assertEqual((hit["row"], hit["proof"]["columns"]["p"]), (3, 5))

    def test_shared_omnibus(self):
        table = etree.fromstring(
            b'<table><thead><tr><th>Stage</th><th>HR (95% CI)</th><th>p</th></tr></thead><tbody><tr><td>IA</td><td>Ref</td><td rowspan="2">&lt;.001</td></tr><tr><td>IB</td><td>1.05 (.80-1.25)</td></tr></tbody></table>'
        )
        h, r = source_grid(table)
        self.assertFalse(scan_table({"h": h, "rows": r}))

    def test_cat_vs_time(self):
        t = fixture(
            "Characteristic|All N=154|A N=54|B N=100|P",
            "Lactate|3.8|4.5|2.4|.03;Vasopressors (n, %)|134 (87.0)|26 (48.1)|81 (81.0)|.21",
        )
        self.assertEqual(
            {
                x["rule"]
                for x in scan_table(
                    t,
                    "chi-squared tests for categorical variables. log-rank tests for survival.",
                )
            },
            {"R2a", "R3"},
        )
        self.assertEqual(
            {x["rule"] for x in scan_table(t, "log-rank tests only")}, {"R2a"}
        )

    def test_prior(self):
        with sqlite3.connect(":memory:") as c:
            c.executescript(
                "create table papers(id,pmcid,doi);create table findings(paper_id);create table scanner_hits(paper_id,doi);insert into papers values('p','PMC1','10.1/A');insert into findings values('p');insert into scanner_hits values('PMC2','10.1/B');"
            )
            self.assertTrue({"pmc1", "pmc2", "10.1/a", "10.1/b"} <= prior(c))


if __name__ == "__main__":
    (OUT / "synthetic.json").write_text(json.dumps(benchmark(), indent=2))
    unittest.main()
