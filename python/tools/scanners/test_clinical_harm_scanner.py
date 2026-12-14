"""Synthetic JATS and cached-table fixtures, with no database writes."""

import unittest

from tools.scanners import clinical_harm_scanner as cs


def table(headers, rows, note=""):
    return {"key": "synthetic/t1", "headers": headers, "rows": rows, "note": note}


def check(t=None, abstract="", methods="", results="", conclusion=""):
    xml = f"""<article><front><article-meta><abstract><p>{abstract}</p></abstract>
    </article-meta></front><body>
    <sec><title>Methods</title><p>{methods}</p></sec>
    <sec><title>Results</title><p>{results}</p></sec>
    <sec><title>Conclusions</title><p>{conclusion}</p></sec>
    </body></article>"""
    return cs.scan({"xml_tables": [t] if t else []}, xml.encode())


def flags(a):
    return {h["rule"] for h in a.hits}


class Survival(unittest.TestCase):
    def test_median_and_monotonicity(self):
        t = table(
            ["Endpoint", "Treatment", "Control"],
            [
                ["Median OS, months", "9.0", "15.0"],
                ["12-month OS (%)", "60", "60"],
                ["18-month OS (%)", "70", "40"],
                ["18-month PFS (%)", "15", "16"],
            ],
        )
        a = check(t)
        self.assertEqual(flags(a), {"16.median", "16.monotonicity"})
        self.assertEqual(a.counts["16.monotonicity"], 2)
        self.assertTrue(all(h["source"]["arm"] == "Treatment" for h in a.hits))
        t["rows"][0][1] = "15"
        t["rows"][2][1] = "40"
        self.assertFalse(check(t).hits)

    def test_text_and_rounding(self):
        a = check(
            results="Median overall survival was 13.5 months, with a 12-month survival rate of 56% and a 36-month survival rate of 17%."
        )
        self.assertEqual(a.counts["16.median"], 2)
        self.assertFalse(a.hits)
        a = check(
            results="Median PFS was 10 months and the 12- and 24-month PFS rates were 62% and 38%, respectively."
        )
        self.assertEqual(flags(a), {"16.median"})
        a = check(results="The 6-month OS was 50% and the 12-month OS was 51%.")
        self.assertEqual(a.counts["16.monotonicity"], 1)
        self.assertFalse(a.hits)
        self.assertFalse(
            check(results="Median OS was 7 months in group A and 12-month OS was 70% in group B.").counts
        )

    def test_post_event_risk(self):
        t = table(
            ["Time (months)", "OS (%)", "N at risk"],
            [["6", "80.0", "100"], ["12", "60.0", "80"]],
            "Kaplan-Meier, closed cohort, post-event counts",
        )
        self.assertEqual(flags(check(t)), {"16.risk"})
        t["rows"][1][2] = "75"
        self.assertFalse(check(t).hits)
        t["rows"][1][2] = "80"
        t["note"] = "At risk immediately before each event"
        self.assertNotIn("16.risk", check(t).counts)

    def test_area(self):
        t = table(
            ["Time (months)", "Treatment OS (%)", "Control OS (%)"],
            [["6", "80.0", "70.0"], ["12", "60.0", "50.0"]],
            "Area under the same Kaplan-Meier curves. RMST difference (treatment − control) at 12 months was 4.0 months.",
        )
        self.assertEqual(flags(check(t)), {"16.rmst"})
        t["note"] = t["note"].replace("4.0", "3.6")
        a = check(t)
        self.assertIn("16.rmst", a.counts)
        self.assertFalse(a.hits)

    def test_wald(self):
        t = table(
            ["Outcome", "HR (95% CI)", "Wald p"], [["OS", "0.80 (0.64–1.00)", "0.050"]], "Two-sided Wald"
        )
        a = check(t)
        self.assertEqual(a.counts["16.wald_p"], 1)
        self.assertFalse(a.hits)
        t["rows"][0][2] = "0.70"
        self.assertEqual(flags(check(t)), {"16.wald_p"})
        t["rows"][0][1] = "0.80 (0.50–1.00)"
        self.assertEqual(flags(check(t)), {"16.wald_ci"})
        t["note"] = "Log-rank p"
        self.assertFalse(check(t).counts)
        a = check(results="OS two-sided Wald HR 0.80 (95% CI 0.64–1.00, p = 0.70).")
        self.assertEqual(flags(a), {"16.wald_p"})


class Scores(unittest.TestCase):
    def setUp(self):
        self.t = table(
            ["Domain", "Drug (n = 100)"],
            [
                ["PANSS total", "-6.0 (4.0)"],
                ["Positive", "-2.0 (1.0)"],
                ["Negative", "-3.0 (2.0)"],
                ["General psychopathology", "-1.0 (2.0)"],
            ],
            "Mean change (SD), complete cases.",
        )

    def test_sum_rounding_and_roster(self):
        self.t["rows"][0][1] = "-6.2 (4.0)"
        a = check(self.t)
        self.assertIn("17.sum", a.counts)
        self.assertFalse(a.hits)
        self.t["rows"][0][1] = "-6.3 (4.0)"
        self.assertEqual(flags(check(self.t)), {"17.sum"})
        self.t["note"] = "Mean change (SD), n=100"
        self.assertNotIn("17.sum", check(self.t).counts)

    def test_sd_both_bounds(self):
        self.t["rows"][0][1] = "-6.0 (8.0)"
        self.assertEqual(flags(check(self.t)), {"17.sd_triangle"})
        self.t["rows"][1][1] = "-2.0 (16.0)"
        self.assertEqual(flags(check(self.t)), {"17.sd_triangle"})
        self.t["note"] = "Mean change (SE), complete cases."
        self.assertFalse(check(self.t).hits)

    def test_scale(self):
        t = table(["Measure", "Placebo (n = 70)"], [["MoCA total score, mean (SD)", "31.0 (1.2)"]])
        self.assertEqual(flags(check(t)), {"17.range"})
        t["rows"][0][1] = "29.9 (10.0)"
        self.assertEqual(flags(check(t)), {"17.variance"})
        t["rows"][0][1] = "25.7 (2.0)"
        self.assertFalse(check(t).hits)
        t["note"] = "Adjusted least squares means"
        self.assertFalse(check(t).counts)

    def test_scores_across_columns(self):
        t = table(
            [
                "Arm",
                "CDR-SB total",
                "Memory",
                "Orientation",
                "Judgment and problem solving",
                "Community affairs",
                "Home and hobbies",
                "Personal care",
            ],
            [["Treatment", "3.0", "1.0", "0.0", "0.0", "0.0", "0.0", "1.0"]],
            "Complete cases, mean change.",
        )
        self.assertEqual(flags(check(t)), {"17.sum"})
        t["rows"][0][1] = "2.0"
        self.assertFalse(check(t).hits)

    def test_signed_partition(self):
        t = table(
            ["Measure", "Treatment"],
            [["ADAS-Cog total", "-3.0"], ["Language", "-2.0"], ["Memory", "-1.0"]],
            "ADAS-Cog total = 2 × language − memory. Complete-case mean change.",
        )
        a = check(t)
        self.assertIn("17.sum", a.counts)
        self.assertFalse(a.hits)
        t["rows"][0][1] = "-5.0"
        self.assertEqual(flags(check(t)), {"17.sum"})
        self.t["rows"][0][0] = "PANSS Composite"
        self.assertNotIn("17.sum", check(self.t).counts)

    def test_paper_defined_partition(self):
        t = table(
            ["Measure", "Treatment"],
            [["ADAS-Cog total", "-1.0"], ["Language", "-2.0"], ["Memory", "-1.0"]],
            "ADAS-Cog total = language + memory. Complete-case mean change.",
        )
        self.assertEqual(flags(check(t)), {"17.sum"})
        t["rows"].pop()
        self.assertNotIn("17.sum", check(t).counts)


class Gate(unittest.TestCase):
    def setUp(self):
        self.plan = "This randomized trial used hierarchical testing with alpha = 0.05. The secondary endpoint was tested only if the primary endpoint was statistically significant."
        self.claim = (
            "There was a statistically significant confirmatory improvement in the secondary endpoint."
        )
        self.result = "The primary endpoint was unchanged (p = 0.12)."

    def test_gate(self):
        self.assertEqual(
            flags(check(abstract=self.claim, methods=self.plan, results=self.result)), {"15.gate"}
        )
        self.assertEqual(
            flags(check(abstract=self.plan, conclusion=self.claim, results=self.result)), {"15.gate"}
        )
        for p in ["0.004", "0.05", "0.050"]:
            a = check(abstract=self.claim, methods=self.plan, results=self.result.replace("0.12", p))
            self.assertIn("15.gate", a.counts)
            self.assertFalse(a.hits)

    def test_disclosure_and_alternate_path(self):
        for text in [
            "The primary endpoint was not met.",
            "All secondary comparisons are exploratory.",
            self.result,
        ]:
            self.assertFalse(
                check(abstract=text, conclusion=self.claim, methods=self.plan, results=self.result).hits
            )
        for text in ["Alpha recycling was permitted.", "The plan was amended."]:
            self.assertFalse(
                check(abstract=self.claim, methods=self.plan + " " + text, results=self.result).hits
            )
        self.assertFalse(
            check(
                abstract=self.claim.replace("confirmatory", "nominal"), methods=self.plan, results=self.result
            ).hits
        )


if __name__ == "__main__":
    unittest.main()
