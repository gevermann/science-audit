"""Synthetic cases and independent checks for Wave 18. Run with unittest."""

import time
import unittest
from collections import Counter
from itertools import product
from math import sqrt

from scipy.stats import ttest_ind_from_stats

from tools.scanners import statcheck_continuous_pooled_closure_scanner as s


def table(header, row, note="Mean ± SD"):
    return list(
        s.screen_table(
            {
                "head": 1,
                "rows": [header, row],
                "ctx": note,
                "xpath": "/article/table",
                "id": "T",
            },
            Counter(),
        )
    )


def p2(m="30.00", p=".84", note="Mean ± SD", n="20", label="Age"):
    return table(
        ["Variable", f"A (n = {n})", "B (n = 40)", "P-value"],
        [label, "10.00 ± 1.00", m + " ± 1.00", p],
        note,
    )


def p3(mean="10.00", sd="1.99", n="60", note="Mean ± SD"):
    return table(
        ["Variable", "A (n=20)", "B (n=40)", f"Total (N={n})"],
        ["Age", "10.00 ± 2.00", "10.00 ± 2.00", f"{mean} ± {sd}"],
        note,
    )


def cases():
    for label, small, large in [
        ("t(42)", "−0.33", "-6.30"),
        ("F(2, 36)", "0.27", "15.42"),
        ("χ²(5)", "1.28", "42.93"),
        ("r(52)", ".04", "-.92"),
        ("z", "-.50", "4.50"),
    ]:
        for op, y, x in [
            ("<", ".05", small),
            ("≤", ".01", small),
            ("=", ".001", small),
            (">", ".20", large),
            ("≥", ".10", large),
            ("=", ".40", large),
        ]:
            test = f"{label} = {x}, p {op} {y}"
            yield test, "P1", list(s.statcheck(test))
        yield (
            label + " header",
            "P1",
            table(["Item", label, "p"], ["test", small, ".001"]),
        )
        yield (
            label + " cell",
            "P1",
            table(["Item", "Result"], ["test", f"{label}={large}, p>.2"]),
        )
        yield label + " agrees", None, list(s.statcheck(f"{label}={small}, p>.1"))
    for note in (
        "one-sided",
        "one tailed",
        "Bonferroni",
        "Holm",
        "Benjamini-Hochberg",
        "FDR",
        "Tukey",
        "Dunnett",
        "permutation",
        "bootstrap",
        "Greenhouse–Geisser",
        "Huynh–Feldt",
        "post hoc",
        "Kolmogorov-Smirnov",
        "adjusted",
    ):
        yield note, None, list(s.statcheck("z=4.57, p=.45", note))
        yield "caption " + note, None, table(["z", "p"], ["4.57", ".45"], note)
    for item in (
        "t(30)=1.72,p=.048",
        "z=1.3,p<.05",
        "z=2.6,p>.2",
        "z=0.5,p=.05",
        "z=.2,p≤.05",
        "z=4.1,p=.10",
        "z=4.1,p=.2e-4",
        "r(6)=1.1,p=.40",
        "F(2)=3,p=.8",
        "t(0)=4,p=.8",
    ):
        yield item, None, list(s.statcheck(item))
    yield "sd sem high", "P2", p2()
    yield "sd sem low", "P2", p2("10.01", "≤.01")
    yield "SEM printed as SD", None, p2("11.50")
    yield "rounding p", None, p2(p=".15")
    yield (
        "spaced n",
        None,
        table(
            ["Age", "A (n = 29 609)", "B (n = 334 392)", "P"],
            ["Age", "68.3 ± 12.5", "70.1 ± 13.4", "<.001"],
        ),
    )
    for note in [
        "ANCOVA",
        "paired",
        "Mann–Whitney",
        "nonparametric",
        "Wilcoxon",
        "log-transformed",
        "adjusted",
        "post hoc",
        "median (IQR)",
        "missing data",
        "SEM",
        "standard error",
        "Greenhouse-Geisser",
    ]:
        yield "P2 " + note, None, p2(note="Mean ± SD. " + note)
    yield "mean", "P3a", p3("12.00")
    yield "sd low", "P3b", p3(sd="0.65")
    yield "sd high", "P3b", p3(sd="3.33")
    yield (
        "three groups",
        "P3b",
        list(
            s.pooled(
                [10, 10, 10],
                [("1.0", "0.10"), ("5.0", "0.10"), ("9.0", "0.10")],
                ("5.0", "0.20"),
            )
        ),
    )
    yield "overlap", None, p3("10.01")
    yield "small sd gap", None, p3(sd="2.10")
    yield "missing arm", None, p3("20.00", n="61")
    yield (
        "population denominator",
        None,
        list(s.pooled([2, 2], [("0.00", "1.00")] * 2, ("0.00", "1.00"))),
    )
    for note in (
        "Mean ± SEM",
        "median ± SD",
        "mean ± SD, imputed",
        "Mean ± SD, missing values",
        "IQR",
        "Mean ± SD, available cases",
    ):
        yield "P3 " + note, None, p3("20.00", note=note)


def benchmark():
    start = time.perf_counter()
    expected = Counter()
    found = Counter()
    negatives = fp = 0
    for _, rule, result in cases():
        if rule:
            expected[rule] += 1
            found[rule] += int([a["rule"] for a in result] == [rule])
        else:
            negatives += 1
            fp += bool(result)
    return {
        "positive": expected,
        "recovered": found,
        "negatives": negatives,
        "false_positives": fp,
        "seconds": time.perf_counter() - start,
    }


class TestClosure(unittest.TestCase):
    def test_cases(self):
        for label, rule, result in cases():
            with self.subTest(label=label):
                self.assertEqual([a["rule"] for a in result], [rule] if rule else [])

    def test_welch_enclosure(self):
        for n, m in [(3, 79), (13, 15), (54, 3)]:
            bounds = s.two_sample([n, m], [("0.4", "1.1"), ("2.7", "0.7")])
            for u, v, a, b in product(
                [0.35, 0.45], [2.65, 2.75], [1.05, 1.1, 1.15], [0.65, 0.7, 0.75]
            ):
                for name, rec in bounds.items():
                    sem = name.endswith("SEM")
                    p = ttest_ind_from_stats(
                        u,
                        a * sqrt(n) if sem else a,
                        n,
                        v,
                        b * sqrt(m) if sem else b,
                        m,
                        equal_var=name.startswith("Student"),
                    ).pvalue
                    self.assertLessEqual(rec["p"][0] - 1e-13, p)
                    self.assertGreaterEqual(rec["p"][1] + 1e-13, p)

    def test_guard_annotated_xml(self):
        doc = s.extract(
            s.parse(
                b"""<article><body><p><italic>t</italic>(20)=.11, p&lt;.01<table-wrap><caption><p>ANCOVA</p></caption><table><thead><tr><th>Label</th><th>A (N=90)</th><th>B (N=90)</th><th>P</th></tr></thead><tbody><tr><td>Mean &#177; SD</td><td>10.0 &#177; 1.0</td><td>30.0 &#177; 1.0</td><td>0.40</td></tr></tbody></table><table-wrap-foot><p>Bonferroni</p><p>F(1,30)=15.9, p=.30</p></table-wrap-foot></table-wrap></p></body></article>"""
            )
        )
        self.assertEqual(
            [
                hit["test"]
                for _, para, ctx in doc["paras"]
                for hit in s.statcheck(para, ctx)
            ],
            ["t"],
        )
        self.assertFalse(list(s.screen_table(doc["tables"][0], Counter())))


if __name__ == "__main__":
    unittest.main()
