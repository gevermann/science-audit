"""End-to-end JATS fixtures, plus exact boundary tests."""

import unittest
from collections import Counter
from html import escape

from tools.scanners.composite_change_gate_closure_scanner import (
    closure,
    extract,
    parse,
    screen,
)


def scan(text):
    root = parse(("<article><body>" + text + "</body></article>").encode())
    return screen(extract(root), Counter())[0]


def table(header, rows, caption="Complete cases, unadjusted mean (SD)", foot=""):
    def tr(v, tag):
        return "<tr>" + "".join(f"<{tag}>{escape(str(x))}</{tag}>" for x in v) + "</tr>"

    return scan(
        f"<table-wrap id='T1'><label>Table 1</label><caption>{caption}</caption><table><thead>{tr(header, 'th')}</thead><tbody>{''.join(tr(r, 'td') for r in rows)}</tbody></table><table-wrap-foot>{foot}</table-wrap-foot></table-wrap>"
    )


def paired(change, caption="Complete cases, mean (SD)", header=None, foot=""):
    return table(
        header or ["Outcome", "Pre", "Post", "Change"],
        [["Pain", "20.0 (4.0)", "15.0 (2.0)", change]],
        caption,
        foot,
    )


RULE = "The key secondary endpoint was tested only if the primary endpoint was statistically significant."
UP = "The primary endpoint failed (p = 0.080)."
DOWN = "The key secondary endpoint demonstrated a statistically significant benefit."


def gate(rule=RULE, up=UP, down=DOWN, alpha="Two-sided alpha = 0.05."):
    return scan(
        f"<sec><title>Statistical analysis</title><p>{rule} {alpha}</p></sec><sec><title>Results</title><p>{up} {down}</p></sec>"
    )


CASES = {
    "PANSS": ("Positive", "Negative", "General psychopathology"),
    "WOMAC raw 0-96": ("Pain", "Stiffness", "Physical Function"),
    "MDS-UPDRS sum of parts I-IV": ("Part I", "Part II", "Part III", "Part IV"),
    "CDR-SB": (
        "Memory",
        "Orientation",
        "Judgment and problem solving",
        "Community affairs",
        "Home and hobbies",
        "Personal care",
    ),
    "HADS": ("Anxiety", "Depression"),
    "DASS-21 sum of domains": ("Depression", "Anxiety", "Stress"),
    "GCS": ("Eye", "Verbal", "Motor"),
    "SOFA": ("Respiratory", "Coagulation", "Liver", "Cardiovascular", "CNS", "Renal"),
    "Mayo sum of domains": (
        "Stool frequency",
        "Rectal bleeding",
        "Endoscopy",
        "Physician global assessment",
    ),
    "BPI sum of severity items": (
        "Worst pain",
        "Least pain",
        "Average pain",
        "Pain now",
    ),
    "BPI interference sum of items": (
        "General activity",
        "Mood",
        "Walking ability",
        "Normal work",
        "Relations with others",
        "Sleep",
        "Enjoyment of life",
    ),
    "NIHSS sum of items": (
        "1a",
        "1b",
        "1c",
        "2",
        "3",
        "4",
        "5a",
        "5b",
        "6a",
        "6b",
        "7",
        "8",
        "9",
        "10",
        "11",
    ),
    "ADAS-Cog sum of items": (
        "Word recall",
        "Commands",
        "Constructional praxis",
        "Word recognition",
        "Naming objects and fingers",
        "Ideational praxis",
        "Orientation",
        "Remembering test instructions",
        "Spoken language ability",
        "Word finding difficulty",
        "Comprehension",
    ),
}


class Composite(unittest.TestCase):
    def test_complete_scales(self):
        for name, labels in CASES.items():
            with self.subTest(scale=name):
                rows = [[x, "1.0"] for x in labels]
                n = len(rows)

                def check(total, parts, name=name):
                    return table(
                        ["Domain", "Arm A"],
                        [["Total", f"{total}.0"], *parts],
                        name + " complete cases, mean change",
                    )

                self.assertEqual([h["kind"] for h in check(n + 1, rows)], ["C1"])
                self.assertEqual(check(n, rows), [])
                self.assertEqual(check(n + 1, rows[:-1]), [])

    def test_normalization(self):
        for text in [
            "WOMAC normalized 0–100",
            "WOMAC average of domains",
            "WOMAC",
            "WOMAC raw converted to 0-100",
        ]:
            self.assertFalse(
                table(
                    ["Domain", "Arm A"],
                    [["Total", 3], ["Pain", 3], ["Stiffness", 3], ["Function", 3]],
                    text + " complete cases, mean",
                )
            )

    def test_transpose(self):
        self.assertEqual(
            table(
                [
                    "Arm",
                    "PANSS total",
                    "PANSS positive",
                    "PANSS negative",
                    "PANSS general",
                ],
                [["A", 72, 15, 14, 40]],
                "Complete cases mean change (SD)",
            )[0]["coordinates"],
            [(2, 2), (2, 3), (2, 4), (2, 5)],
        )

    def test_inexact(self):
        self.assertIsNone(closure("C1", ["4.2", "1.0", "1.0", "2.0"]))
        self.assertEqual(closure("C1", ["4.3", "1.0", "1.0", "2.0"])["excess"], "0.10")

    def test_bad_context(self):
        for text in [
            "median (IQR)",
            "mean (SD) ANCOVA",
            "mean (SE)",
            "mean LS-means",
            "weighted mean",
            "mean imputed",
            "mean (SD) ITT vs completers",
            "mean (SD)",
        ]:
            self.assertFalse(
                table(
                    ["HADS", "A"],
                    [["HADS Total", 10], ["HADS Anxiety", 8], ["HADS Depression", 5]],
                    text + (" complete cases" if text != "mean (SD)" else ""),
                )
            )


class Paired(unittest.TestCase):
    def test_mean_and_sd(self):
        for token, expected in [
            ("-3.0 (4.0)", "C2a"),
            ("-5.0 (6.2)", "C2b"),
            ("5.0 (1.8)", "C2b"),
        ]:
            with self.subTest(token=token):
                (item,) = paired(token)
                self.assertEqual(item["kind"], expected)
                self.assertEqual(item["rounding"], "0.15")
                if expected == "C2b":
                    self.assertEqual(item["bounds"], ["2.0", "6.0"])

    def test_contrast(self):
        h = ["Outcome", "Arm A change", "Arm B change", "Between-arm difference"]
        self.assertEqual(table(h, [["Pain", 2, 3, 4]])[0]["kind"], "C2a")
        for d in (1, -1):
            self.assertFalse(table(h, [["Pain", 2, 3, d]]))

    def test_ties(self):
        for token in ["-5.0 (6.1)", "5.0 (1.9)", "-5.1 (2.0)", "-5.0 (6.0)"]:
            self.assertFalse(paired(token))
        for k, v in [("C2a", "5.06"), ("C2b", "6.06")]:
            self.assertIsNone(
                closure(k, [v, "4.00", "9.0"] if k == "C2a" else [v, "4.00", "2.0"])
            )

    def test_denominators(self):
        self.assertFalse(
            paired(
                "0.0 (7.0)", header=["Trait", "Pre n=41", "Post n=40", "Change n=40"]
            )
        )
        self.assertFalse(
            table(
                ["Trait", "N", "Pre", "Number", "Post", "Change"],
                [["A", 22, 30, 18, 15, 20]],
            )
        )

    def test_exclusions(self):
        for text in [
            "mean (SEM)",
            "mean (SE)",
            "standard error",
            "ANCOVA",
            "median",
            "IQR",
            "adjusted",
            "LS mean",
            "ITT",
            "% change",
            "LOCF",
            "estimated marginal means",
            "least-squares mean",
        ]:
            self.assertFalse(paired("0.0 (9.0)", foot=text))
        self.assertFalse(paired("0.0 (9.0)", caption="Mean SD n=43"))
        self.assertFalse(
            paired(
                "0.0 (9.0)", header=["Trait", "Arm A pre", "Arm B post", "Arm A change"]
            )
        )
        self.assertFalse(
            paired("0.0 (9.0)", header=["Trait", "Pre", "Week 4", "Change to Week 8"])
        )

    def test_vertical(self):
        self.assertEqual(
            [
                h["kind"]
                for h in table(
                    ["Time", "Drug"],
                    [["Baseline", "12±5"], ["Follow-up", "11±2"], ["Δ", "-5±10"]],
                )
            ],
            ["C2a", "C2b"],
        )


class Gates(unittest.TestCase):
    def test_failed(self):
        self.assertEqual(gate()[0]["lower"], "0.0795")
        self.assertEqual(
            gate(up="The primary endpoint had HR 0.98 (95% CI 0.90 to 1.10).")[0][
                "null"
            ],
            "1",
        )

    def test_chain(self):
        for name in ["fixed-sequence", "hierarchical", "gatekeeping"]:
            r = gate(
                f"A {name} testing procedure was applied in the following order: PFS, OS, QoL.",
                "OS was similar (p=0.087).",
                "QoL showed a confirmatory benefit.",
            )
            self.assertEqual(r[0]["upstream"], 1)

    def test_suppression(self):
        for term in [
            "nominal",
            "exploratory",
            "descriptive",
            "not confirmatory",
            "not adjusted",
            "not formally tested",
        ]:
            self.assertFalse(gate(down=DOWN + " These analyses were " + term + "."))
        for up in [
            "p=0.8",
            "The primary endpoint was met (p=0.01).",
            "The primary endpoint had p=0.05.",
            "The primary endpoint had HR 0.98 (95% CI 0.9 to 1.0).",
        ]:
            self.assertFalse(gate(up=up))
        self.assertFalse(gate(alpha=""))
        self.assertFalse(gate(rule=RULE + " Alpha recycling was allowed."))
        self.assertFalse(gate(rule="We used hierarchical testing."))
        self.assertFalse(
            gate(down="The secondary endpoint was not statistically significant.")
        )
        self.assertFalse(
            gate(down="The secondary endpoint was nominally statistically significant.")
        )
        self.assertFalse(
            gate(up="The primary endpoint had p = 0.025.", alpha="Alpha = 0.025.")
        )


class Extraction(unittest.TestCase):
    def test_sd_only(self):
        labels = ["Trait", "Baseline SD", "Post SD", "Change SD"]
        self.assertEqual(
            [
                x["kind"]
                for x in table(
                    labels, [["Pain", "2.0", "5.0", "8.0"]], "Complete cases"
                )
            ],
            ["C2b"],
        )
        self.assertFalse(
            table(labels, [["Pain", "2.0", "5.0", "4.0"]], "Complete cases")
        )
        self.assertFalse(
            table(
                [*labels[:3], "Change SE"],
                [["Pain", "2.0", "5.0", "8.0"]],
                "Complete cases",
            )
        )

    def test_adjacent_group_and_ci(self):
        h = [
            "Outcome",
            "Group",
            "Before intervention mean ± SD",
            "After intervention mean ± SD",
            "Mean difference (95% CI)",
        ]
        rows = [
            ["Anxiety", "Drug", "2.00 ± 0.7", "1.00 ± 0.8", "1.00 (0.5, 1.50)"],
            ["Depression", "Drug", "3.00 ± 0.8", "2.00 ± 0.7", "0.80 (0.4, 1.2)"],
            ["HADS", "Drug", "5.00 ± 0.8", "3.20 ± 0.9", "1.80 (1.2, 2.4)"],
        ]
        flags = table(h, rows, "Complete cases")
        self.assertEqual({x["kind"] for x in flags}, {"C1", "C2a"})
        self.assertTrue(all(x["excess"] == "0.185" for x in flags))
        rows[1][1] = "Control"
        self.assertNotIn("C1", [x["kind"] for x in table(h, rows, "Complete cases")])

    def test_ambiguous_headers(self):
        self.assertFalse(
            table(
                ["Time", "Mean rank"],
                [["Pre", 12], ["Post", 10], ["Difference", 30]],
                "Complete cases",
            )
        )
        self.assertFalse(
            table(
                ["Trait", "Baseline", "Month 1", "Month 2", "Change"],
                [["Pain", 8, 12, 15, 25]],
            )
        )
        self.assertFalse(
            table(
                ["Domain", "p-value"],
                [
                    ["PANSS total", 0.12],
                    ["PANSS positive", 0.4],
                    ["PANSS negative", 0.2],
                    ["PANSS general", 0.7],
                ],
            )
        )
        self.assertFalse(
            gate(
                rule="The key secondary endpoint was tested only if the primary endpoint was not statistically significant."
            )
        )

    def test_multihead(self):
        xml = """<table-wrap><caption>Mean (SD) for complete cases</caption><table><thead>
  <tr><th rowspan="2">Outcome</th><th colspan="3">Arm A</th><th colspan="3">Arm B</th></tr>
  <tr><th>Pre</th><th>Post</th><th>Change</th><th>Pre</th><th>Post</th><th>Change</th></tr>
  </thead><tbody><tr><td>Pain</td><td>6±1</td><td>4±2</td><td>2±2</td><td>7±1</td><td>6±1</td><td>1±4</td></tr></tbody></table></table-wrap>"""
        (hit,) = scan(xml)
        self.assertEqual(hit["coordinates"], [(3, 7), (3, 5), (3, 6)])
        self.assertFalse(scan(xml.replace(' rowspan="2"', "")))
