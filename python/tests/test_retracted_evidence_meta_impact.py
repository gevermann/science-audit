"""Synthetic controls for direction, exclusion and official identity."""

import math
import unittest

from lxml import etree as ET

from tools.scanners import retracted_evidence_meta_impact_scanner as s


def document(body):
    return ET.fromstring(
        f'<article><body>{body}</body><back><ref-list><ref id="a"/><ref id="b"/><ref id="c"/></ref-list></back></article>'
    )


X = '<xref ref-type="bibr" rid="b">2</xref>'


def table(metric, rows, headers="Intervention|Comparator"):
    body = (
        "<thead><tr><th>Study</th>"
        + "".join(f"<th>{v}</th>" for v in headers.split("|"))
        + "</tr></thead>"
    )
    for i, row in enumerate(rows):
        body += (
            "<tr><td>"
            + ("Total" if row.startswith("total:") else X if i == 0 else str(i + 2))
            + "</td>"
            + "".join(f"<td>{v}</td>" for v in row.removeprefix("total:").split("|"))
            + "</tr>"
        )
    return ET.fromstring(
        f"<table-wrap><caption>Included studies {metric} 95% CI</caption><table>{body}</table></table-wrap>"
    )


class Controls(unittest.TestCase):
    def test_positive(self):
        for content, guide, label in [
            (
                f"<table-wrap><caption>Study characteristics</caption><tr><td>{X}</td></tr></table-wrap>",
                False,
                "quantitative_pooled_inclusion",
            ),
            (
                f"<fig><caption>Forest plot of trials {X}</caption></fig>",
                False,
                "quantitative_pooled_inclusion",
            ),
            (
                f"<p>We included four trials {X}.</p>",
                False,
                "quantitative_pooled_inclusion",
            ),
            (
                '<p>We pooled three studies <xref rid="a" ref-type="bibr">1</xref>–<xref rid="c" ref-type="bibr">3</xref>.</p>',
                False,
                "quantitative_pooled_inclusion",
            ),
            (
                f"<sec><title>Recommendation 2</title><p>Evidence {X}</p></sec>",
                True,
                "recommendation_cited",
            ),
            (
                f"<sec><title>Evidence grade</title><p>Evidence {X}</p></sec>",
                True,
                "recommendation_cited",
            ),
        ]:
            with self.subTest(content=content):
                self.assertEqual(s.evidence(document(content), "b", guide)[0], label)

    def test_negatives(self):
        for body in [
            f"<p>Previous studies {X}.</p>",
            f"<p>We excluded trials {X}</p>",
            f"<p>The study was withdrawn {X}</p>",
            f"<p>We included three trials {X}</p><p>Study {X} was retracted.</p>",
            f"<table-wrap><caption>Excluded studies</caption><tr><td>{X}</td></tr></table-wrap>",
            f"<p>These trials were not pooled {X}</p>",
            f"<p>Expression of concern {X}</p>",
            f"<p>We did not include the trial {X}.</p>",
        ]:
            with self.subTest(body=body):
                self.assertNotIn(s.evidence(document(body), "b", True)[0], s.ACTIVE)

    def test_identity(self):
        m = {"pmids": ["1"], "ids": ["1"], "sources": [], "title": "Trial"}
        n = {
            "2": {
                "pubtype": ["Retraction Notice"],
                "references": [{"reftype": "Retraction of", "pmid": 1}],
                "epubdate": "2024 Jan 1",
            }
        }
        original = {
            "title": "Trial",
            "pubtype": ["Retracted Publication", "Randomized Controlled Trial"],
            "references": [{"reftype": "Retraction in", "pmid": 2}],
        }
        self.assertTrue(s.verified(m, {"1": original}, n, {})["trial"])
        for bad in [
            ["Retraction Notice"],
            ["Retraction of Publication"],
            ["Expression of Concern"],
            ["Review"],
        ]:
            self.assertIsNone(s.verified(m, {"1": dict(original, pubtype=bad)}, n, {}))
        self.assertIsNone(s.verified(m, {"1": original}, {}, {}))
        self.assertIsNone(s.verified(dict(m, pmids=["1", "2"]), {"1": original}, n, {}))

    def test_notice_and_self_link(self):
        index = ({"1": {"1"}, "10.1234/x": {"1"}}, {"1": []}, {"2", "10.1234/x"})
        ref = ET.fromstring('<ref><pub-id pub-id-type="pmid">2</pub-id></ref>')
        self.assertIsNone(s.match(ref, index))
        ref = ET.fromstring(
            '<ref><pub-id pub-id-type="pmid">1</pub-id><pub-id pub-id-type="doi">10.1234/x</pub-id></ref>'
        )
        self.assertEqual(s.match(ref, index)["pmids"], ["1"])

    def test_chronology(self):
        self.assertEqual(s.chronology("2020-12-18", "2020-12-01"), "predates")
        self.assertEqual(s.chronology("2020-01-02", "2020-02-02"), "postdates")
        self.assertEqual(s.chronology("2020", "2020-12-01"), "uncertain")
        self.assertEqual(s.chronology(None, "2020-12-01"), "unknown")


class Quantitative(unittest.TestCase):
    def test_planted_flips(self):
        for metric in ("OR", "RR", "MD", "SMD"):
            rows = (
                [f"{a}/100|20/100" for a in [11, 14, 15, 15]]
                if metric in s.RATIOS
                else [f"{m} ± 1, n=50|0 ± 1, n=50" for m in (0.3, 0.2, 0.2, 0.2)]
            )
            with self.subTest(metric=metric):
                result = s.analyze_table(table(metric, rows), {"b"})
                for v in result["models"].values():
                    self.assertTrue(v["significance_flip"])
                    self.assertLess(v["full"]["p"], 0.05)
                    self.assertGreater(v["after"]["p"], 0.05)
                    self.assertEqual(v["after"]["k"], 3)

    def test_nonreversing(self):
        for metric in ("RR", "OR"):
            result = s.analyze_table(table(metric, ["40/100|20/100"] * 4), {"b"})
            for model in result["models"].values():
                self.assertFalse(
                    any(
                        model[k]
                        for k in ["significance_flip", "direction_flip", "material"]
                    )
                )

    def test_intervals(self):
        for metric in s.METRICS:
            r = s.analyze_table(
                table(
                    metric,
                    ["1.20 (1.00–1.44)", "1.20 [1.00, 1.44]", "total:1.20"],
                    "Effect",
                ),
                {"b"},
            )
            self.assertTrue(r["models"]["DL"]["agrees"])
        self.assertAlmostEqual(s.interval("x", "HR", 2, 1, 4).estimate, math.log(2))

    def test_mismatch(self):
        r = s.analyze_table(table("RR", ["40/100|20/100"] * 3 + ["total:1.00"]), {"b"})
        self.assertFalse(r["models"]["fixed"]["agrees"])

    def test_direction_and_reestimate(self):
        rows = [s.Study("a", 5, 1), s.Study("b", -1, 1), s.Study("c", -1, 1)]
        result = s.sensitivity(rows, "MD", {"a"})["DL"]
        self.assertAlmostEqual(result["full"]["tau2"], 11)
        self.assertEqual(result["after"]["tau2"], 0)
        self.assertTrue(result["direction_flip"] and result["material"])

    def test_boundary(self):
        r = s.sensitivity([s.Study("a", 0.85, 1), s.Study("b", 1.15, 1)], "MD", {"a"})
        self.assertTrue(r["fixed"]["material"])

    def test_invalid(self):
        for counts in [(3, 2, 1, 4), (0, 10, 0, 10), (2, 2, 2, 2), (-1, 2, 1, 3)]:
            with self.assertRaises(ValueError):
                s.binary("x", "OR", *counts)
        with self.assertRaises(ValueError):
            s.interval("x", "HR", 1, -2, 3)
        with self.assertRaises(ValueError):
            s.continuous("x", "SMD", 1, 0, 20, 2, 0, 20)
        self.assertAlmostEqual(
            s.binary("x", "OR", 0, 10, 2, 10).estimate, math.log(0.5 * 8.5 / 10.5 / 2.5)
        )

    def test_partial_and_duplicate(self):
        self.assertIsNone(
            s.analyze_table(table("RR", ["1/5|2/5", "1/5|?", "3/5|2/5"]), {"b"})
        )
        with self.assertRaises(ValueError):
            s.sensitivity([s.Study("a", 0, 1)] * 2, "MD", {"a"})
        r = s.analyze_table(table("RR", ["1/5|2/5"]), {"b"})
        self.assertIsNone(r["models"]["DL"]["after"])

    def test_all_arms(self):
        self.assertAlmostEqual(s.continuous("x", "MD", 2, 3, 9, 1, 2, 4).variance, 2)
        self.assertAlmostEqual(s.binary("x", "RR", 3, 10, 5, 10).variance, 1 / 3)
        self.assertAlmostEqual(
            s.binary("x", "OR", 3, 10, 5, 10).estimate, math.log(3 / 7)
        )


class Regression(unittest.TestCase):
    def test_unanalysed_active_controls(self):
        tree = document(
            f"<p>We included three trials {X}. These data were not further analysed.</p><table-wrap><caption>Active-controlled trials</caption><tr><td>{X}</td></tr></table-wrap>"
        )
        self.assertNotIn(s.evidence(tree, "b")[0], s.ACTIVE)

    def test_inclusion_criteria(self):
        tree = document(
            f"<p>Five clinical trials {X} were incorporated based on the inclusion and exclusion criteria.</p>"
        )
        self.assertEqual(s.evidence(tree, "b")[0], "quantitative_pooled_inclusion")

    def test_reciprocal_uses_randomized_totals(self):
        for counts, printed in [
            ((2, 10, 0, 6), 16.32),
            ((1, 13, 0, 14), 16.26),
            ((2, 4, 0, 3), 15.40),
        ]:
            r = s.binary("study", "OR", *counts, correction="reciprocal")
            self.assertAlmostEqual(math.exp(r.estimate), printed, places=2)

    def test_exclusion_in_discussion(self):
        tree = document(
            f"<sec><title>Discussion</title><p>Other reviews included three trials {X}.</p></sec>"
        )
        self.assertEqual(s.evidence(tree, "b")[0], "mention_only")
