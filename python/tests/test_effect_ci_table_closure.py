"""End-to-end JATS fixtures. Exercise published typography and abstentions."""

import unittest
from xml.sax.saxutils import escape

from lxml import etree

from tools.scanners.effect_ci_table_closure_scanner import scan


def article(body):
    return scan(etree.fromstring(f"<article><body>{body}</body></article>".encode()))


def table(headers, cells, note=""):
    def line(s, tag):
        return (
            "<tr>"
            + "".join(f"<{tag}>{escape(x)}</{tag}>" for x in s.split("|"))
            + "</tr>"
        )

    return article(
        f"<table-wrap><label>Table 1</label><table><thead>{line(headers, 'th')}</thead><tbody>{line(cells, 'td')}</tbody></table><table-wrap-foot>{escape(note)}</table-wrap-foot></table-wrap>"
    )


class Closure(unittest.TestCase):
    def expect(self, a, *rules):
        self.assertCountEqual([item["rule"] for item in a.hits], rules)

    def test_prose(self):
        for text, rule in [
            ("HR=1.45 (95% CI 1.52–2.10)", "E1.containment"),
            (
                "risk ratio was 0.97, 95% confidence interval 0.80 to 0.92",
                "E1.containment",
            ),
            ("OR 1.40 [95% CI, 1.80–1.20]", "E1.containment"),
            ("Two-sided Wald HR 1.20 (95% CI 1.10-1.31), P = .32", "E1.null"),
            ("Two-sided unadjusted RR 1.00 (95% CI 0.80–1.25), p < .01", "E1.null"),
            ("Wald odds ratio 1.01 (95% CI 1.00–4.00)", "E1.log"),
        ]:
            with self.subTest(text=text):
                self.expect(article(f"<p>{escape(text)}</p>"), rule)

    def test_prose_guards(self):
        for text in [
            "HR 1.45 (99% CI 1.52–2.10)",
            "HR 1.5 (95% CI 1.52–2.10)",
            "Two-sided Wald HR 1.20 (95% CI 1.10–1.31). Another endpoint P = .32",
            "RR 1.20 (95% CI 1.10–1.31), p = .32",
            "Two-sided Wald HR 1.20 (95% CI 1.10–1.31), P = 0.10",
            "Two-sided Wald HR 1.20 (95% CI 1.10–1.31), P = 3e-5",
            "Two-sided Wald HR 1.20 (95% CI 1.10–1.31), p for interaction = .32",
            "Mean difference 1.45, 95% CI 1.52–2.10",
            "Profile-likelihood odds ratio 1.01 (95% CI 1.00–4.00)",
        ]:
            with self.subTest(text=text):
                self.expect(article(f"<p>{escape(text)}</p>"))

    def test_table(self):
        self.expect(
            table(
                "Endpoint|HR|95% CI|p",
                "Death|0.80|0.72–0.89|.500",
                "Two-sided Wald tests",
            ),
            "E1.null",
        )
        self.expect(
            table("Endpoint|OR (95% CI)|P", "Stroke|1.3 (1.52–2.10)|.005"),
            "E1.containment",
        )
        self.expect(
            table("Endpoint|RR|95% CI Lower|95% CI Upper", "Stroke|1.30|1.40|1.99"),
            "E1.containment",
        )

    def test_table_guards(self):
        for note in [
            "Bonferroni adjusted p-values",
            "one-sided p",
            "profile likelihood CI",
            "exact tests",
            "p values were adjusted",
        ]:
            self.expect(
                table(
                    "Endpoint|Wald HR (95% CI)|p",
                    "Death|0.80 (0.72–0.89)|.500",
                    "Two-sided " + note,
                )
            )
        self.expect(table("Endpoint|RR (99% CI)|P", "Death|1.30 (1.52–2.10)|.005"))
        self.expect(
            table(
                "Endpoint|HR (95% CI)|OR (95% CI)|p",
                "Death|1.20 (1.10–1.31)|1.0 (0.80–1.25)|.500",
                "Two-sided Wald",
            )
        )
        self.expect(
            table("Endpoint|Mean difference (95% CI)|p", "Death|1.30 (1.52–2.10)|.005")
        )

    def test_mean(self):
        h = "Baseline|All (N=100)|Stage I (n=20)|Stage II (n=30)|Stage III (n=50)"
        for v in ["22.0", "34.0"]:
            a = table(h, f"Age, mean (SD)|{v} (3)|10.0 (4)|20.0 (6)|30.0 (2)")
            self.expect(a, "E2.mean")
            self.assertEqual(a.hits[0]["proof"]["outside_hull"], v == "34.0")
        good = table(h, "Age|23.1 ± 4|10.0 ± 4|20.0 ± 6|30.0 ± 2")
        self.expect(good)
        self.assertEqual(good.checks["E2.mean"], 1)
        self.expect(table(h, "Age, median|35 (3)|10 (4)|20 (6)|30 (2)", "mean (SD)"))
        self.expect(table(h, "Age, mean|35|10|20|30", "Missing observations excluded"))

    def test_counts(self):
        h = "Outcome|Control n=60|Treatment n=40|Total n=100"
        cells = "Death, n (%)|12 (20)|4 (10)|18 (18)"
        self.expect(table(h, cells), "E2.count")
        self.expect(
            table(h, cells.replace("18 (18)", "16 (16)"), "Age given as mean (SD)")
        )
        self.expect(table(h, cells.replace("4 (10)", "—")))
        self.expect(table(h.replace("40", "39"), cells))
        self.expect(table(h.replace("n=40", ""), cells))
        self.expect(table(h, cells, "Groups overlap"))
        self.expect(
            table(h, "Sex|12 (20)|4 (10)|16 (16)", "Mean (SD) or number (percentage)")
        )

    def test_rates(self):
        h = "Outcome|Control|Treatment|ARR|RRR|NNT"
        good = table(h, "Stroke|20.0%|8.0%|12.0%|60%|9")
        self.expect(good)
        self.assertEqual(sum(good.checks.values()), 3)
        self.expect(
            table(h, "Stroke|20.0%|8.0%|11.0%|50%|14"), "E3.ARR", "E3.RRR", "E3.NNT"
        )
        self.expect(table(h, "Stroke|8.0%|20.0%|12.0%|150%|9"))
        self.expect(table(h, "Stroke|20.0%|8.0%|11.0%|50%|14", "Kaplan-Meier risks"))
        self.expect(table(h, "AKI|99/138 (71.7)|76/138 (55.1)|16.6%|23.2%|6"))

    def test_gmfr(self):
        h = "Antigen|Pre GMT (n=32)|Post GMT (n=32)|GMFR"
        self.expect(table(h, "A|40.0|160.0|6.00", "Paired sera"), "E3.GMFR")
        self.expect(table(h, "A|40.0|160.0|4.00", "Paired sera"))
        self.expect(table(h.replace("32", "31", 1), "A|40.0|160.0|6.00", "Paired sera"))
        self.expect(table(h, "A|40.0|160.0|6.00", "Unpaired sera"))
        self.expect(table(h, "A|40.0|160.0|6.00", "Paired sera, adjusted means"))

    def test_oxygen(self):
        h = "Patient ID|PaO₂ (mmHg)|FiO₂|P/F ratio|Mean airway pressure (cmH₂O)|OI"
        self.expect(
            table(h, "A|60.0|60%|140|15.0|25.0", "Simultaneous"), "E3.PF", "E3.OI"
        )
        good = table(h, "A|60.0|0.60|100|15.0|15.0", "Simultaneous")
        self.expect(good)
        self.assertEqual(sum(good.checks.values()), 2)
        self.expect(table(h, "A|60.0|0.60|100|15.0|25.0"))
        self.expect(
            table(
                h.replace("airway", "arterial"),
                "A|60.0|0.60|100|15.0|25.0",
                "Simultaneous",
            )
        )
        self.expect(
            table(h.replace("mmHg", "kPa"), "A|60.0|0.60|120|15.0|25.0", "Simultaneous")
        )
        h = h.replace("Patient ID", "Cohort")
        self.expect(table(h, "All|60.0|0.60|160|15.0|25.0", "Means (mean ± SD)"))
        self.expect(table(h, "All|60.0|0.60|400|15.0|25.0", "Mean ± SD"), "E3.PF")

    def test_median_header_and_local_denominator(self):
        h = "Item|Overall n=100|A n=40|B n=60"
        self.expect(table(h + " Median ± IQR", "Time|10 ± 2|5 ± 1|4 ± 1"))
        self.expect(table(h, "Outcome n=80, n (%)|25 (31)|5 (20)|10 (18)"))

    def test_transposed_and_multiple_contrasts(self):
        self.expect(
            article("""<table-wrap><table><thead><tr><th>Measure</th><th>Stroke</th></tr></thead>
        <tbody><tr><td>Control</td><td>20.0%</td></tr>
        <tr><td>Treatment</td><td>10.0%</td></tr>
        <tr><td>NNT</td><td>18</td></tr></tbody></table></table-wrap>"""),
            "E3.NNT",
        )
        self.expect(
            table(
                "Event|Control|Treatment A|Treatment B|NNT",
                "Death|20.0%|10.0%|15.0%|50",
            )
        )
        self.expect(
            table(
                "Endpoint|HR (95% CI)|p",
                "Death|0.80 (0.72–0.89)|.500",
                "Two-sided Wald with 99% confidence intervals for multiplicity",
            )
        )

    def test_percent_fio2_and_skew(self):
        h = "Patient|PaO₂ (mmHg)|FiO₂ (%)|PaO₂/FiO₂"
        good = table(h, "A|60.0|60|100")
        self.expect(good)
        self.assertEqual(good.checks["E3.PF"], 1)
        self.expect(table(h, "A|60.0|60|500", "Daily maximum"))
        self.expect(
            table(
                "X|OR (95% CI)|p",
                "A|1.01 (1.00–4.00)|.23",
                "Wald test, profile likelihood interval",
            )
        )
