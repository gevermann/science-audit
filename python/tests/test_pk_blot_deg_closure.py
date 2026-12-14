"""Synthetic invariants and regressions. Run via unittest with the project virtualenv."""

import math
import unittest
from collections import Counter

from tools.scanners import pk_blot_deg_closure_scanner as k

e = k.exact


def table(headers, rows, note="", book=False):
    return k.screen(
        dict(enumerate(headers)),
        [(i, dict(enumerate(r))) for i, r in enumerate(rows, 1)],
        note,
        Counter(),
        book=book,
    )


def laws(hits):
    return [h["law"] for h in hits]


class PK(unittest.TestCase):
    def test_auc(self):
        h = ["AUC0-t (ng·h/mL)", "AUC0-∞ (μg·h/L)"]
        self.assertEqual(
            laws(table(h, [("10223.68 ± 1712.53", "10222.21 ± 1712.57")])), ["K1.AUC"]
        )
        self.assertFalse(
            table(
                h,
                [("9.99", "9.98"), ("9.99", "10.00"), ("10 (3) n = 19", "6 (3) n = 8")],
            )
        )
        self.assertFalse(table(["AUC0-t (ng·h/mL)", "AUC0-∞ (mg·h/L)"], [(1000, 1)]))
        self.assertFalse(table(["AUC0-tau", "AUCinf"], [(9, 1)]))
        self.assertFalse(
            table(["Statistic", *h], [("SD", 9, 1), ("n", 9, 6), ("Mean", 10, 9)])
        )
        self.assertEqual(k.pk_label("AUC0-tn (μg h/L)"), ("last", (0.001, False)))
        self.assertEqual(k.pk_label("AUC0-t (ng h/mL)"), ("last", (0.001, False)))

    def test_profile(self):
        times = list(map(e, [0, 1, 3]))
        cs = list(map(e, [0, 4, 1]))
        for auc in (7, 2 + 6 / math.log(4)):
            self.assertFalse(
                k.profile(times, cs, {"last": e(auc), "cmax": e(4), "tmax": e(1)})
            )
        for bad in (5, 8):
            self.assertEqual(
                laws(k.profile(times, cs, {"last": e(bad)})), ["K1.profile.last"]
            )
        self.assertEqual(
            laws(k.profile(times, cs, {"cmax": e(3), "tmax": e(2)})),
            ["K1.profile.cmax", "K1.profile.tmax"],
        )
        self.assertFalse(k.profile(times, [e(0), e(4), e(0)], {"last": e(6)}))
        self.assertFalse(k.profile(times, [e(0), None, e(0)], {"last": e(12)}))
        self.assertFalse(k.profile([e(0), e(1), e(1)], cs, {"last": e(12)}))

    def test_curve_ingestion(self):
        h = [
            "Time (h)",
            "Concentration (ng/ml)",
            "AUC0-t (ng h/mL)",
            "Cmax (ng/mL)",
            "Tmax (h)",
        ]
        r = [(0, 0, 12, 4, 1), (1, 4), (3, 0)]
        self.assertEqual(laws(table(h, r, "Individual subject 3")), ["K1.profile.last"])
        self.assertFalse(table(h, r, "Mean subject profile"))
        self.assertFalse(table(h, r, "Individual subject 3 BLQ"))

    def test_clearance(self):
        h = ["Dose (mg/kg)", "AUC0-inf (ng·h/mL)", "CL (L/h/kg)"]
        self.assertFalse(table(h, [(2, 1000, 2)], "Subject 1 IV"))
        self.assertFalse(table(h, [(2, 1000, 7)], "Subject 1 oral"))
        self.assertFalse(table(h, [(2, 1000, 7)], "Mean subject IV"))
        self.assertFalse(table(h, [(2, 1000, 5)], "Subject 1 IV"))
        self.assertEqual(
            laws(table(h, [(2, 1000, 7)], "Subject 1 IV")), ["K1.clearance"]
        )
        h[-1] = "CL/F (mL/min/kg)"
        self.assertFalse(table(h, [(2, 1000, 100 / 3)], "Subject 1 oral"))
        self.assertEqual(
            laws(table(h, [(2, 1000, 1)], "Subject 1 oral")), ["K1.clearance"]
        )
        for label in ["CL/F (L/h)", "CL/F (mystery)", "CL/F (mL/kg)"]:
            self.assertFalse(
                table(h[:-1] + [label], [(2, 1000, 100)], "Subject 1 oral")
            )

    def test_elimination(self):
        h = [
            "AUC0-t (mg h/L)",
            "AUCinf (mg h/L)",
            "Clast (mg/L)",
            "ke (h⁻¹)",
            "t1/2 (min)",
        ]
        self.assertFalse(table(h, [(6, 10, 2, 0.5, 120 * math.log(2))], "Patient 1"))
        self.assertEqual(
            laws(table(h, [(6, 12, 2, 0.5, 50)], "Patient 1")), ["K1.half", "K1.tail"]
        )
        self.assertFalse(table(h, [(6, 12, 2, 0, 50)], "Patient 1"))

    def test_transposed(self):
        t = {
            "name": "T1",
            "h": ["parameter", "Subject 7", "SD", "Model parameters", "Model mean"],
            "r": [["AUC0-t", 8, 7, "A", 6], ["AUCinf", 5, 1, "B", 2]],
            "note": "",
        }
        self.assertEqual(
            [
                h["row"]
                for h in k.xml_scan(
                    [{"tables": [t], "pid": "pid", "sha": "sha"}], Counter()
                )
            ],
            [2],
        )


class Blots(unittest.TestCase):
    def test_ratio(self):
        for b in [
            "GAPDH",
            "β-actin",
            "ACTB",
            "Tubulin",
            "Vinculin",
            "Histone H3",
            "Lamin B",
        ]:
            h = ["AKT", b, "AKT/" + b]
            self.assertFalse(table(h, [(6, 3, 2)], "Blot", True))
            self.assertFalse(table(h, [(6, 0, 4)], "Blot", True))
            self.assertEqual(laws(table(h, [(6, 3, 4)], "Blot", True)), ["K2.ratio"])

    def test_scaling(self):
        h = ["Group", "Target", "GAPDH", "Relative expression"]
        r = [("Ctrl", 4, 2, 2 / 1.5), ("Ctrl", 2, 2, 1 / 1.5), ("Drug", 8, 2, 4 / 1.5)]
        self.assertFalse(table(h, r, "Immunoblot", True))
        r[-1] = ("Drug", 8, 2, 4)
        self.assertEqual(laws(table(h, r, "Immunoblot", True)), ["K2.ratio"])
        self.assertFalse(table(h, r, "qPCR", True))
        self.assertFalse(table(h, r, "Saturated", True))

    def test_contrast(self):
        a = [(e(4), e(2)), (e(2), e(2))]
        b = [(e(8), e(2)), (e(6), e(3))]
        self.assertFalse(k.contrast(a, b, e(2)))
        self.assertEqual(laws(k.contrast(a, b, e(3))), ["K2.contrast"])

    def test_group_summary(self):
        headers = ["Group", "Target", "GAPDH", "Mean of ratios fold change"]
        r = [("control", 4, 2), ("control", 2, 2), ("drug", 8, 2), ("drug", 6, 3, 2)]
        self.assertFalse(table(headers, r, "Western blot", True))
        r[-1] = ("drug", 6, 3, 3)
        self.assertEqual(laws(table(headers, r, "Western blot", True)), ["K2.contrast"])

    def test_reuse(self):
        v = k.fingerprint([1.22346, 1.25379, 2.49982, 4.04513, 1.12983, 2.62345])
        self.assertTrue(v)
        self.assertIsNone(k.fingerprint(range(1, 10)))
        self.assertIsNone(k.fingerprint([1.12456] * 8))
        a = (v, {"pid": "a", "table": "Fig 1"})
        self.assertFalse(list(k.reuse([a, a])))
        self.assertEqual(
            laws(k.reuse([a, (v, {"pid": "a", "table": "Fig 2"})])), ["K2.reuse"]
        )


class DEG(unittest.TestCase):
    def test_padj_and_methods(self):
        for method in ("bh", "by", "holm", "bonferroni"):
            self.assertEqual(laws(k.fdr([(3, e(0.1), e(0.02))], method)), ["K3.padj"])
        for method in ("Storey q-values", "weighted BH", "IHW", "permutation FDR", ""):
            self.assertFalse(
                table(["p-value", "q-value"], [(0.5, 0.01), (0.4, 0.2)], method)
            )
        self.assertFalse(table(["p-value", "BH-FDR"], [(0.7020523, 0.702052)]))

    def test_family(self):
        h = [
            "Gene",
            "p-value",
            "adjusted p-value (Benjamini-Hochberg correction)",
            "Subpopulation",
        ]
        r = [("A", 0.001, 0.04, "B"), ("B", 0.004, 0.02, "T")]
        self.assertFalse(table(h, r))
        r[1] = ("B", 0.004, 0.02, "B")
        for ordered in (r, r[::-1]):
            self.assertEqual(laws(table(h, ordered)), ["K3.order"])
        self.assertFalse(
            table(h, [("A", "0.01", "0.1", "B"), ("B", "0.012", "0.03", "B")])
        )
        self.assertFalse(table(h, [*r, ("C", 0.02, 2.1, "B")]))

    def test_bh(self):
        p = [0.001, 0.02, 0.021, 0.8]
        q = [0.004, 0.028, 0.028, 0.8]
        self.assertEqual(k.bh(p), q)
        rows = [(i, e(x), e(y)) for i, (x, y) in enumerate(zip(p, q))]
        self.assertFalse(k.fdr(rows, "bh", complete=True))
        rows[1] = (1, e(0.02), e(0.026))
        self.assertEqual(laws(k.fdr(rows[::-1], "bh", complete=True)), ["K3.BH"])
        self.assertFalse(k.fdr(rows, "bh"))
        rows[1] = (1, e(0.02), e(0.01))
        self.assertEqual(laws(k.fdr(rows, "bh", complete=True)), ["K3.padj"])

    def test_fold(self):
        h = ["treated mean", "control mean", "log2FC"]
        for v in (2, math.log10(4), math.log2(5 / 2)):
            self.assertFalse(table(h, [(4, 1, v)]))
        for v in (-1, 4):
            self.assertEqual(laws(table(h, [(4, 1, v)])), ["K3.fold"])
        self.assertFalse(table(h, [(4, 1, -1)], "moderated model-based estimates"))
        self.assertFalse(table(h, [(4, 0, -1)]))
        self.assertEqual(laws(k.fold(e(4), e(1), e(8), log=False)), ["K3.fold"])


if __name__ == "__main__":
    unittest.main()
