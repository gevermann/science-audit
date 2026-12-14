"""Paired synthetic controls. Run with unittest, no network or database writes."""

import unittest
from collections import Counter
from fractions import Fraction as F
from itertools import product

import pymupdf

from tools.scanners import survival_km_ledger_closure_scanner as k


def exact(x):
    return (F(x), F(x))


def controls():
    """Return (class, scenario, expected flag, observed flags) on fixed inputs."""
    a = {6: exact("0.8"), 12: exact("0.6")}
    b = {6: exact("0.7"), 12: exact("0.5")}

    def dom(**kwargs):
        return k.dominance(
            {"points": a, "median": exact(18)},
            {"points": b, "median": exact(12)},
            **dict(
                {"same_population": True, "nested": True, "complete": True}, **kwargs
            ),
        )

    def hr(adjusted=False, l="0.89", u="0.91"):
        return k.km4(
            9,
            10,
            k.printed("0.90"),
            k.printed(l),
            k.printed(u),
            unadjusted_wald=not adjusted,
        )

    def ledger(n, m, s, **kw):
        return k.km2([n, m], [exact(1), exact(s)], closed=True, **kw)

    def prose(text):
        return k.prose(text, set(), Counter())

    yield "KM1", "increase", True, k.km1({6: k.pct("49.0"), 12: k.pct("50.0")})
    yield "KM1", "median early", True, k.km1(a, k.printed("11.5"))
    yield "KM1", "median late", True, k.km1({12: k.pct("40")}, k.printed("14"))
    yield (
        "KM1",
        "median CI",
        True,
        k.km1({}, k.printed(12), (k.printed(15), k.printed(19))),
    )
    yield "KM1", "dominance", True, dom()
    yield "KM1", "event N", True, k.event_check([(10, 11, None)])
    yield "KM1", "total", True, k.event_check([(10, 4, None), (20, 8, None)], 13)
    yield "KM1", "complete", True, k.event_check([(100, 40, k.pct("80"))])
    yield (
        "KM1",
        "mixed units",
        True,
        prose("Median OS was 8 months and 1-year OS was 81%."),
    )
    yield (
        "KM1",
        "paired milestones",
        True,
        prose("The 1 and 2-year DFS rates were 30% and 40%, respectively."),
    )
    yield "KM1", "printed tie", False, k.km1({1: k.pct("50"), 2: k.pct("51")})
    yield "KM1", "median overlap", False, k.km1({12: k.pct("50.0")}, k.printed(12))
    yield (
        "KM1",
        "CI overlap",
        False,
        k.km1({}, k.printed("12.0"), (k.printed("12.1"), k.printed("14.0"))),
    )
    yield "KM1", "distinct populations", False, dom(same_population=False)
    yield "KM1", "censoring", False, dom(complete=False)
    yield "KM1", "non-nested", False, dom(nested=False)
    yield (
        "KM1",
        "consistent counts",
        False,
        k.event_check([(3, 1, k.pct("66.7")), (5, 2, None)], 3),
    )
    yield (
        "KM1",
        "ITT vs evaluable",
        False,
        prose("In ITT 1-year OS was 30% and in evaluable patients 2-year OS was 70%."),
    )
    yield (
        "KM1",
        "different endpoints",
        False,
        prose("1-year RFS was 20% and 2-year CSS was 80%."),
    )
    yield "KM2", "entries", True, k.km2([100, 91, 94], closed=True)
    yield "KM2", "drop", True, ledger(100, 94, "0.90")
    yield "KM2", "no losses", True, ledger(10, 10, "0.99")
    yield "KM2", "integer gap", True, ledger(10, 8, "0.84")
    yield "KM2", "event budget", True, ledger(100, 80, "0.8", events=15)
    yield "KM2", "open cohort", False, k.km2([10, 11], closed=False)
    yield "KM2", "censor only", False, ledger(100, 10, 1, events=0)
    yield "KM2", "all events", False, ledger(10, 7, "0.7", events=3)
    yield (
        "KM2",
        "ties and tick convention",
        False,
        k.km2([10, 10], [exact(1), (F("0.8"), 1)], closed=True),
    )
    yield "KM2", "empty tail", False, ledger(10, 0, 0)
    yield "KM2", "censor then event", False, ledger(10, 8, F(8, 9))
    yield "KM3", "above area", True, k.km3(a, 12, k.printed("11.1"))
    yield "KM3", "below area", True, k.km3(a, 12, k.printed("8.3"))
    yield "KM3", "positive gain", True, k.km3(a, 12, k.printed("4.0"), b)
    yield "KM3", "negative gain", True, k.km3(b, 12, k.printed("-4.0"), a)
    yield "KM3", "unknown tail", False, k.km3(a, 18, exact(12))
    yield "KM3", "upper equality", False, k.km3(a, 12, k.printed("10.8"))
    yield "KM3", "lower equality", False, k.km3(a, 12, k.printed("8.4"))
    yield "KM3", "delta rounded", False, k.km3(a, 12, k.printed("3.6"), b)
    yield (
        "KM3",
        "invalid grid abstain",
        False,
        k.km3({2: k.pct(10), 5: k.pct(90)}, 6, exact(8)),
    )
    yield "KM4", "too precise", True, hr()
    yield "KM4", "adjusted", False, hr(True)
    yield "KM4", "wide", False, hr(l="0.33", u="2.45")
    yield "KM4", "within margin", False, hr(l="0.49", u="1.65")
    yield "KM4", "rounded CI", False, hr(l="0.5", u="1.6")
    for model, expect in [
        ("Unadjusted", True),
        ("Adjusted", False),
        ("Robust unadjusted", False),
    ]:
        yield (
            "KM4",
            model + " prose",
            expect,
            prose(
                model
                + " Cox Wald analysis yielded 9 versus 10 deaths, HR 0.90 (95% CI 0.89-0.91)."
            ),
        )


class Closure(unittest.TestCase):
    def test_controls(self):
        for detector, name, expected, flags in controls():
            with self.subTest(detector=detector, name=name):
                self.assertEqual(bool(flags), expected, flags)

    def test_all_departure_histories(self):
        # Test arbitrary censor ordering and simultaneous event equivalents.
        for n in range(1, 10):
            for events in product((False, True), repeat=n):
                s = F(1)
                for j, event in enumerate(events):
                    if event:
                        s *= F(n - j - 1, n - j)
                    self.assertFalse(
                        k.km2(
                            [n, n - j - 1],
                            [exact(1), exact(s)],
                            events=sum(events[: j + 1]),
                            closed=True,
                        )
                    )

    def test_step_integrals(self):
        for v, w in product(range(11), repeat=2):
            if w > v:
                continue
            a, b = F(v, 10), F(w, 10)
            lo, hi = k.bounds({6: exact(a), 12: exact(b)}, 12)
            self.assertEqual((lo, hi), (6 * a + 6 * b, 6 + 6 * a))
            for i, j in product(range(7), repeat=2):
                area = i + (6 - i) * a + j * a + (6 - j) * b
                self.assertTrue(lo <= area <= hi)
        self.assertEqual(
            k.bounds({3: (F(".1"), F(".7")), 5: (F(".6"), F(".9"))}, 6), (3, F("5.1"))
        )

    def test_tables(self):
        grid = [
            ["Outcome", "Drug", "Placebo", "Difference"],
            ["OS at 6 months (%)", "80.0", "70.0", ""],
            ["OS at 12 months (%)", "60.0", "50.0", ""],
            ["OS RMST at 12 months (months)", "9.0", "8.0", "4.0"],
        ]
        self.assertIn("delta_rmst", str(k.table(grid, "", set(), Counter())))
        self.assertFalse(k.table(grid, "adjusted analysis", set(), Counter()))
        hr = [
            ["Outcome", "Drug", "Placebo", "HR (95% CI)"],
            ["Deaths", "9", "10", "0.90 (0.89-0.91)"],
        ]
        self.assertTrue(k.table(hr, "Unadjusted Cox Wald", set(), Counter()))
        self.assertFalse(k.table(hr, "Adjusted Cox Wald", set(), Counter()))
        grid = [
            ["Measure", "A (N=30)", "B (N=20)", "Total (N=50)"],
            ["Deaths at 12 months", "3", "2", "7"],
            ["OS at 12 months (%)", "70", "90", "90"],
        ]
        flags = str(k.table(grid, "No censoring", set(), Counter()))
        self.assertIn("events_total", flags)
        self.assertIn("complete", flags)
        grid = [
            ["Endpoint", "All"],
            ["OS at 1 year (%)", "70"],
            ["PFS at 12 months (%)", "80"],
            ["Median OS (months)", "24"],
            ["Median PFS (months)", "30"],
        ]
        f = str(k.table(grid, "No censoring", {"PFS"}, Counter()))
        self.assertIn("median_dominance", f)
        self.assertIn("'dominance'", f)
        self.assertFalse(k.table(grid, "", {"PFS"}, Counter()))

    def test_pdf(self):
        with pymupdf.open() as doc:
            p = doc.new_page()
            for x, y, t in [
                (88, 100, "100"),
                (88, 150, "50"),
                (88, 200, "0"),
                (100, 210, "0"),
                (150, 210, "5"),
                (200, 210, "10"),
                (68, 230, "At risk"),
                (100, 230, "50"),
                (150, 230, "50"),
                (200, 230, "20"),
                (64, 240, "Censored"),
                (100, 240, "1"),
                (150, 240, "4"),
                (200, 240, "9"),
            ]:
                p.insert_text((x - len(t) * 2, y + 3), t, fontsize=8)
            p.draw_polyline(
                [(100, 100), (120, 100), (120, 130), (180, 130), (180, 150), (200, 150)]
            )
            pages = k.extract_pdf(doc.tobytes())
        res = k.pdf_scan(pages)
        self.assertEqual(res["metrics"]["KM2_rows"], 1)
        self.assertIn("risk_ratio", str(res["flags"]))
        self.assertFalse(k.pdf_scan(pages, True)["flags"])


if __name__ == "__main__":
    unittest.main()
