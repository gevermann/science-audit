"""Synthetic same-row violations and abstention controls."""

import unittest
from collections import Counter
from fractions import Fraction

from tools.scanners.ml_diagnostic_closure_scanner import interval, scan_table, scan_xml

F1 = "Precision|Recall|F1-score"
SC = "Sensitivity|Specificity|"
DCA = "Threshold probability|Prevalence|Sensitivity|Specificity|"
CI = "AUC (95% CI)"
CASES = [
    (
        "Threshold probability (%)|Net benefits Treat all|Net benefits Treat none|Net benefits Model A",
        "10|0.04|0|0.26",
        "M4.treat_all",
    ),
    (F1, "0.90|0.80|0.89", "M1.F1"),
    ("PPV (%)|Sensitivity (%)|Dice (%)", "90|80|79", "M1.F1"),
    ("Precision|Recall|F-measure", ".31|.94|.90", "M1.F1"),
    (SC + "LR+", "80%|90%|6.00", "M2.LR+"),
    (SC + "LR−", "80%|90%|0.28", "M2.LR-"),
    ("LR+|LR−|DOR", "8.00|0.22|42.0", "M2.DOR"),
    (SC + "Diagnostic odds ratio", "80%|90%|44", "M2.DOR.sc"),
    (SC + "Youden’s J", "0.85|0.92|0.70", "M2.J"),
    (SC + "Balanced accuracy", "0.85|0.92|0.80", "M2.BA"),
    (SC + "ROC AUC", "0.90|0.90|0.75", "M3.ROC"),
    (SC + "AUROC", "0.50|0.50|0.81", "M3.ROC"),
    (CI, "0.940 (0.70–0.89)", "M3.CI"),
    ("AUC|95% CI", "0.79|0.81–0.94", "M3.CI"),
    (CI, "0.95 [0.80, 1.04]", "M3.domain"),
    (CI, "0.95 [0.98, 0.83]", "M3.order"),
    ("Threshold probability|Prevalence|NB", "20%|0.20|0.29", "M4.ceiling"),
    (DCA + "Net benefit", ".20|.20|.80|.90|.10", "M4.rates"),
    (DCA + "sNB", ".20|.20|.80|.90|.50", "M4.rates"),
    ("pt|TP|FP|N|NB", ".20|12|60|200|0.025", "M4.counts"),
]
CLEAN = [
    (
        "Threshold probability (%)|Net benefits Treat all|Net benefits Treat none|Net benefits Model A",
        "10|0.04|0|0.13",
        "",
    ),
    (CI, "0.821 (78.0-86.1)", ""),
    ("Estimate|Lower 95% CI|Upper 95% CI|AUC", "-3.0|-4.0|-2.0|.80", ""),
    ("Odds ratio|95% CI|AUC", "0.3|0.2-0.4|.92", ""),
    ("Variable|" + SC + "AUC", "p value|.01|.01|.80", ""),
    (F1, "0.90|0.80|0.85", ""),
    (F1, ".90|.90|.91", ""),
    (F1, "90%|80%|75%", "Macro-averaged performance"),
    (F1, "90%|80%|75%", "Weighted-averaged F1"),
    (F1, "90%|80%|75%", "Multi-class results"),
    (F1, "90%|80%|75%", "Five-fold cross-validation"),
    ("Model|" + F1, "Weighted average|.91|.80|.33", ""),
    ("Model|" + F1, "Macro avg|.91|.80|.33", ""),
    ("Precision train|Recall train|F1 test", ".95|.90|.51", ""),
    (SC + "AUC (validation cohort)", ".95|.95|.60", ""),
    (SC + "AUC|AUC", ".95|.95|.60|.98", ""),
    (
        SC + "LR+|LR-|DOR|Youden's index|Balanced accuracy",
        "80%|90%|8.0|.22|36|.70|.85",
        "",
    ),
    (SC + "LR+", ".90|1.00|1000", ""),
    (SC + "LR−", ".80|0.00|900", ""),
    (SC + "Youden's J", ".35|.50|−.15", ""),
    (SC + "AUROC", ".90|.90|.81", ""),
    (SC + "AUROC", ".90|.90|.99", ""),
    (SC + "AUC", ".90|.90|.65", "Precision-recall curve"),
    (CI, "0.95 (0.90–1.00)", "DeLong"),
    (CI, "0.91 (0.70–0.90)", ""),
    (CI, "85.2% (72.1%–92.2%)", ""),
    ("AUC|95% CI", "0.85|0.79-0.95", ""),
    (DCA + "NB", ".20|.20|.80|.90|.14", ""),
    (DCA + "sNB", ".20|.20|.80|.90|.70", ""),
    (DCA + "Net benefit", ".20|.20|.80|.90|.70", "Standardized net benefit"),
    ("p_t|TP|FP|N|NB per 100", "20%|12|60|200|-1.5", ""),
    ("pt|TP|FP|N|Prevalence|sNB", ".20|16|8|100|.20|.70", ""),
    ("pt|TP|FP|N|sNB", ".20|16|8|100|.70", ""),
    ("pt|TP|FP|N|NB", "1.00|16|8|100|.70", ""),
]


class Closure(unittest.TestCase):
    def test_plants(self):
        for headers, row, code in CASES:
            with self.subTest(row=row, code=code):
                hits = scan_table(headers.split("|"), [row.split("|")])
                self.assertIn(code, [x["check"] for x in hits])

    def test_controls(self):
        for h, r, n in CLEAN:
            with self.subTest(headers=h, row=r, note=n):
                self.assertEqual(scan_table(h.split("|"), [r.split("|")], n), [])

    def test_binary_tables(self):
        # Generate rounded single-threshold ROCs, for which AUC equals BA.
        headers = [
            "PPV",
            "Recall",
            "F1",
            "Specificity",
            "LR+",
            "LR-",
            "DOR",
            "Youden index",
            "Balanced accuracy",
            "AUROC",
            "Prevalence",
            "pt",
            "TP",
            "FP",
            "N",
            "NB",
            "sNB",
        ]
        for tp in range(1, 10):
            for fp in range(1, 10):
                tn, fn = 10 - fp, 10 - tp
                ba = (tp + tn) / 20
                nb = (tp - fp / 4) / 20
                metrics = [
                    tp / (tp + fp),
                    tp / 10,
                    2 * tp / (2 * tp + fp + fn),
                    tn / 10,
                    tp / fp,
                    fn / tn,
                    tp * tn / (fp * fn),
                    (tp - fp) / 10,
                    ba,
                    ba,
                    0.5,
                    0.2,
                ]
                row = [f"{x:.3f}" for x in metrics] + [
                    str(tp),
                    str(fp),
                    "20",
                    f"{nb:.3f}",
                    f"{2 * nb:.3f}",
                ]
                counts = Counter()
                self.assertEqual(scan_table(headers, [row], counts=counts), [], row)
                self.assertEqual(len(counts), 11)

    def test_closed(self):
        self.assertEqual(
            interval("90.0%", 100), (Fraction(1799, 2000), Fraction(1801, 2000))
        )

    def test_xml(self):
        raw = b"""<article><table-wrap id="t1"><label>Table 1</label><table>
  <thead><tr><th>Class</th><th>Precision</th><th>Recall</th><th>F<sub>1</sub></th></tr></thead>
  <tbody><tr><td>Positive</td><td>0.9</td><td>0.8</td><td>0.50</td></tr>
  <tr><td>Average</td><td>0.9</td><td>0.8</td><td>0.50</td></tr></tbody>
  </table></table-wrap></article>"""
        counts = Counter()
        (hit,) = scan_xml(raw, counts)
        self.assertEqual(
            (hit["table_id"], hit["row_number"], counts["M1.F1"]), ("t1", 1, 1)
        )

    def test_nested_cohorts(self):
        raw = b"""<article><table-wrap><table><thead><tr><th colspan="2">Training</th><th>Test</th></tr>
  <tr><th>Sensitivity</th><th>Specificity</th><th>AUC</th></tr></thead>
  <tbody><tr><td>.95</td><td>.95</td><td>.72</td></tr></tbody></table></table-wrap></article>"""
        self.assertEqual(scan_xml(raw), [])


if __name__ == "__main__":
    unittest.main()
