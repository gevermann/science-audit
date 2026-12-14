"""Planted/clean pairs exercise parsing and rounding as well as numeric tests."""

import gzip
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import numpy as np

from tools.scanners import clinical_physiology_closure_scanner as s

BP = "SBP (mmHg)|DBP (mmHg)|"
VOL = "LVEDV (mL)|LVESV (mL)|"
CHOL = "TC (mg/dL)|HDL-C (mg/dL)|"
ABG = "pH|PaCO₂ (mmHg)|HCO₃⁻ (mmol/L)"
AG = "Na+ (mmol/L)|Cl- (mmol/L)|HCO3- (mmol/L)|K+ (mmol/L)|AG (mmol/L)"
PCR = "pCR defined as ypT0/is ypN0"
# Each tuple holds the expected rule, variables, common inputs and the clean and planted final cell.
PLANTS = [
    (
        "L1_orr_percent",
        "CR|PR|Objective response rate, % (95% CI)",
        "3|4",
        "35.0 (15 to 55)",
        "30.0 (15 to 55)",
    ),
    (
        "L2_ava_mean",
        "LVOT SV (mL)|AV VTI (cm)|AVA (cm²)",
        "64 ± 10|80 ± 20",
        "0.85 ± 0.3",
        "1.40 ± 0.3",
    ),
    ("L1_orr_count", "CR|PR|ORR", "3|4", "7", "8"),
    ("L1_orr_percent", "CR|PR|ORR (%)", "3|4", "35.0", "30.0"),
    ("L1_dcr_count", "CR|PR|SD|DCR", "3|4|5", "12", "11"),
    ("L1_dcr_percent", "CR|PR|SD|DCR (%)", "3|4|5", "60.0", "65.0"),
    ("L1_cbr_count", "CR|PR|SD|CBR (CR+PR+SD)", "3|4|5", "12", "11"),
    ("L1_partition_count", "CR|PR|SD|PD|NE", "3|4|5|7", "1", "2"),
    ("L1_partition_percent", "CR|PR|SD|PD", "5%|10%|35%", "51%", "54%"),
    ("L1_orr_sum", "CR|PR|ORR", "5.1%|4.8%", "10%", "12%"),
    ("L1_dcr_sum", "CR|PR|SD|DCR", "5%|10%|20%", "35%", "25%"),
    ("L1_category_percent", "CR|PR", "3 (15%)", "4 (20%)", "4 (25%)"),
    ("L1_pcr", "ypT0/is ypN0|pCR", "8", "8", "6"),
    ("L1_pcr_percent", "ypT0/is ypN0|pCR (%)", "8", "40", "50"),
    ("L1_residual", "Residual invasive disease|pCR", "12", "8", "9"),
    ("L2_map", BP + "MAP (mmHg)", "120|75", "95", "100"),
    ("L2_map", BP + "Calculated MAP (mmHg)", "120|75", "90", "93"),
    ("L2_pp", BP + "Pulse pressure (mmHg)", "120|75", "45", "48"),
    ("L2_sv", VOL + "Stroke Volume (mL)", "120|48", "72", "68"),
    ("L2_ef", VOL + "LVEF (%)", "120|48", "60", "40"),
    ("L2_ef_mean", VOL + "LVEF (%)", "120 ± 40|48 ± 15", "55 ± 20", "38 ± 20"),
    ("L2_ava", "LVOT SV (mL)|VTI_AV (cm)|AVA (cm²)", "64|80", "0.80", "1.1"),
    (
        "L2_ava_diameter",
        "LVOT diameter (cm)|LVOT VTI (cm)|AV VTI (cm)|AVA (cm²)",
        "2.00|20.0|80.0",
        "0.79",
        "1.40",
    ),
    ("L3_nonhdl", CHOL + "Non-HDL-C (mg/dL)", "197|47", "150", "146"),
    ("L3_ldl", CHOL + "LDL-C (mg/dL)", "197|47", "151", "154"),
    ("L3_ag", AG, "140.0|104.0|20.0|4.0", "20.0", "18.0"),
    (
        "L3_bilirubin",
        "Total bilirubin (µmol/L)|Direct bilirubin (µmol/L)|Indirect bilirubin (µmol/L)",
        "35|8",
        "27",
        "24",
    ),
    ("L3_wbc", "WBC (×10⁹/L)|ANC (×10⁹/L)|ALC (×10⁹/L)", "10.0|7.0", "2.5", "3.5"),
    ("L3_diff", "Neutrophils (%)|Lymphocytes (%)|Monocytes (%)", "61|35", "5", "7"),
    ("L4_abg", ABG, "7.400|40.0", "23.9", "15.0"),
]


def paired(rule, headers, common, last):
    rows = list(zip(headers.split("|"), [*common.split("|"), last], strict=True))
    stats = Counter()
    if rule.startswith("L1"):
        hits = s.responses(rows, "Arm A (n = 20)", PCR, stats)
    else:
        hits = s.physiology(
            rows,
            "",
            "Mean ± SD" if rule.endswith("_mean") else "",
            stats,
            individual=not rule.endswith("_mean"),
        )
    return stats, hits


class ClinicalTest(unittest.TestCase):
    def test_pairs(self):
        for rule, fields, common, clean, plant in PLANTS:
            with self.subTest(rule=rule, fields=fields):
                counts, control = paired(rule, fields, common, clean)
                self.assertGreater(counts[rule], 0)
                self.assertFalse(control)
                self.assertEqual(
                    [h["rule"] for h in paired(rule, fields, common, plant)[1]], [rule]
                )

    def test_summary_type(self):
        rows = list(zip((BP + "PP (mmHg)").split("|"), ["140 ± 8", "90 ± 4", "33 ± 7"]))
        self.assertTrue(s.physiology(rows, "", "Mean ± SD", Counter()))
        for context in [
            "Median (IQR)",
            "geometric mean",
            "Mean ± SD, missing at follow-up",
            "Adjusted means",
            "median ± median absolute deviation",
        ]:
            self.assertFalse(s.physiology(rows, "", context, Counter()))
        self.assertFalse(
            s.physiology(
                [(k, "45 (33–55)") for k, v in rows], "", "Mean ± SD", Counter()
            )
        )
        self.assertFalse(
            s.physiology([(k, v.split()[0]) for k, v in rows], "", "", Counter())
        )

    def test_cohort_abstentions(self):
        for headers, cells in [
            (ABG, ["7.4", "40", "15"]),
            ("SV (mL)|AV VTI (cm)|AVA (cm²)", ["80", "80", "2"]),
            (VOL + "LVEF (%)", ["120", "48", "40"]),
        ]:
            self.assertFalse(
                s.physiology(zip(headers.split("|"), cells), "", "Mean", Counter())
            )
        self.assertFalse(
            s.physiology(
                zip((VOL + "LVEF (%)").split("|"), ["120 ± 80", "48 ± 30", "40 ± 35"]),
                "",
                "Mean ± SD",
                Counter(),
            )
        )

    def test_conventions(self):
        for names, values in [
            (AG, "140|104|20|4|16"),
            (AG.replace("K+ (mmol/L)|", ""), "140|104|20|20"),
            (AG.replace("AG", "Albumin-corrected AG"), "140|104|20|4|24"),
            (CHOL + "LDL (mmol/L)", "4|2|5"),
            (ABG.replace("mmHg", "kPa"), "7.4|5.3|24"),
            (ABG.replace("HCO₃⁻", "Standard bicarbonate"), "7.4|40|14"),
            (VOL.replace("ESV (mL)", "ESV (mL/m²)") + "LVEF (%)", "120|48|40"),
        ]:
            self.assertFalse(
                s.physiology(
                    zip(names.split("|"), values.split("|")),
                    "",
                    "",
                    Counter(),
                    individual=True,
                )
            )

    def test_oncology_abstentions(self):
        for fields in [
            [("CR", "1"), ("PR", "3"), ("SD", "8"), ("CBR", "6")],
            [("CR", "1"), ("PR", "3"), ("SD ≥ 6 months", "8"), ("DCR", "14")],
            [("pCR", "2"), ("ypT0/is ypN0", "1")],
            [("CR", "1"), ("CR", "2"), ("PR", "3"), ("ORR", "6")],
        ]:
            self.assertFalse(s.responses(fields, "n=20", "", Counter()))

    def test_patient_orientation(self):
        table = {
            "h": ["Subject ID", *ABG.split("|")],
            "r": [["a", "7.40", "40", "24"], ["b", "7.40", "40", "11"]],
            "note": "",
        }
        self.assertEqual([h["body_row"] for h in s.table_scan(table, Counter())], [2])

    def test_workbook(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(s, "BASE", Path(tmp)):
            p = Path(tmp) / "numeric"
            p.mkdir()
            labels = {
                "ABG": [
                    [1, j, h] for j, h in enumerate(["Patient ID", *ABG.split("|")], 1)
                ]
            }
            (p / "p-sha.json.gz").write_bytes(
                gzip.compress(json.dumps(labels).encode())
            )
            np.savez(
                p / "p-sha.npz",
                **{"0rows": [2, 2, 2], "0cols": [2, 3, 4], "0values": [7.4, 40, 11]},
            )
            hits = list(s.workbook_scan({"pid": "p", "sha": "sha"}, Counter()))
            self.assertEqual([(h["row"], h["rule"]) for h in hits], [(2, "L4_abg")])


class ReviewRegressionTest(unittest.TestCase):
    def test_additional_response_classes(self):
        for key in [
            "VGPR",
            "Unconfirmed complete response",
            "Non-CR/non-PD",
            "Noncomplete response and nonprogressive disease",
        ]:
            rows = [("CR", "1"), ("PR", "2"), ("SD", "4"), (key, "3"), ("DCR", "10")]
            self.assertFalse(s.responses(rows, "n=20", "", Counter()))

    def test_analysis_n_and_yes_no(self):
        rows = [
            ("Number of patients analyzed", "10"),
            ("CR", "1 (10%)"),
            ("PR", "2 (20%)"),
            ("ORR, n (%)", ""),
            ("No", "7 (70%)"),
            ("Yes", "3 (30%)"),
        ]
        self.assertFalse(s.responses(rows, "n=12", "", Counter()))
        rows[-1] = ("Yes", "3 (40%)")
        self.assertIn(
            "L1_orr_percent",
            [h["rule"] for h in s.responses(rows, "n=12", "", Counter())],
        )

    def test_p_column_and_doppler(self):
        rows = [
            ["SV (mL)", "66.5±13.8", "0.15"],
            ["EDV (mL)", "128.2±19.0", "0.03"],
            ["ESV (mL)", "60.0±10.0", "0.91"],
        ]
        table = {"h": ["", "Arm", "P"], "r": rows, "note": "Mean ± SD"}
        self.assertEqual(len(list(s.table_scan(table, Counter()))), 1)
        self.assertFalse(
            list(
                s.table_scan(
                    table,
                    Counter(),
                    "Stroke volume was estimated by multiplying the LVOT area by VTI.",
                )
            )
        )
