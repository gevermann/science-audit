"""End-to-end JATS fixtures. Each case asserts the complete candidate set."""

import unittest
from xml.sax.saxutils import escape

from lxml import etree

from tools.scanners.trial_design_closure_scanner import scan


def article(methods="", abstract="", table=""):
    return etree.fromstring(
        f"<article><front><abstract><p>{escape(abstract)}</p></abstract></front><body><sec><title>Methods</title><p>{escape(methods)}</p></sec>{table}</body></article>"
    )


def tab(note, h, *rows):
    def row(cells, tag):
        return (
            "<tr>"
            + "".join(f"<{tag}>{escape(cell)}</{tag}>" for cell in cells)
            + "</tr>"
        )

    return article(
        table=f'<table-wrap id="T"><caption>{escape(note)}</caption><table><thead>{row(h, "th")}</thead><tbody>{"".join(row(r, "td") for r in rows)}</tbody></table></table-wrap>'
    )


def ni(margin, effect, extra="", claim="Noninferiority was met."):
    return article(
        f"Randomized trial. Noninferiority margin of {margin}. {extra}",
        f"Primary outcome: {effect}. {claim}",
    )


def paired(
    value,
    header="SE of paired difference",
    caption="Paired t-test, n=100. Mean ± SD",
    b="9.0 ± 3.0",
):
    return tab(caption, ["Outcome", "A", "B", header], ["pain", "12.0 ± 8.0", b, value])


def meta(n="60", total="120", extra="", event="6", group="A"):
    return tab(
        "Pairwise meta-analysis. Original control n=60. " + extra,
        ["Study", "Treatment", "Control events/N", "Subgroup"],
        ["Jones 2015", "10 mg", "6/" + n, "A"],
        ["Jones 2015", "20 mg", event + "/" + n, group],
        ["Total", "", "12/" + total, "A"],
    )


def mace(
    total="12",
    mi="10",
    stroke="8",
    caption="Primary composite of MI, stroke or CV death.",
    death="3",
):
    return tab(
        caption,
        ["Outcome", "Drug (n=100)"],
        ["MACE", total],
        ["Myocardial infarction", mi],
        ["Stroke", stroke],
        ["CV death", death],
    )


def risks(x, y, z, extra="Mutually exclusive", last="death"):
    return tab(
        extra + " first-event cumulative incidence at 2 years",
        ["Outcome", "Drug (n=100)"],
        ["relapse", x],
        ["graft failure", y],
        [last, z],
    )


def cases():
    yield (
        "T1.bound",
        article(
            "Noninferiority margin of 1.25.",
            "Noninferiority was established.",
            '<table-wrap id="B"><table><thead><tr><th>Measure</th><th>HR (95% CI)</th></tr></thead><tbody><tr><td>Primary endpoint</td><td>1.10 (0.86–1.38)</td></tr></tbody></table></table-wrap>',
        ),
    )
    yield (
        "T3.control",
        tab(
            "Forest plot, hospitalization",
            ["Study", "Original control N", "Control events/N"],
            ["Lee 2010 (X)", "50", "7/50"],
            ["Lee 2010 (Y)", "50", "7/50"],
            ["Total", "", "14/100"],
        ),
    )
    yield (
        None,
        tab(
            "Forest plot, hospitalization",
            ["Study", "Original control N", "Control events/N"],
            ["Lee 2010 (X)", "100", "7/50"],
            ["Lee 2010 (Y)", "100", "7/50"],
            ["Total", "", "14/100"],
        ),
    )
    yield None, risks("50%", "45%", "20%", "Not mutually exclusive")
    yield (
        None,
        tab(
            "Paired t-test. Mean SD n=92",
            ["Measure", "Before", "After", "Paired t"],
            ["Categories N (%)", "McNemar", "", ""],
            ["mild", "17 (18.5)", "80 (87.0)", "55.7"],
        ),
    )
    yield None, meta(extra="Distinct controls.")
    yield None, ni("1.25", "HR 1.15 (97.5% CI 0.91–1.36)")

    yield "T1.bound", ni("1.25", "HR 1.10 (95% CI 0.85–1.34)")
    yield "T1.bound", ni("0.80", "RR 0.92 (95% CI 0.71 to 1.11)")
    yield (
        "T1.bound",
        ni("5.0%", "risk difference -1.0% (95% CI -6.1% to 3.0%)", "Higher is better."),
    )
    yield (
        "T1.bound",
        ni("5.0%", "risk difference 1.0% (95% CI -1.0%, 6.2%)", "Higher is worse."),
    )
    yield "T1.bound", ni("-2.0", "mean difference -1.0 (95% CI -3.0 to 1.0)")
    yield "T1.bound", ni("1.25", "OR 1.15 (one-sided 97.5% CI upper bound 1.40)")
    yield "T1.bound", ni("0.75", "RR 0.9 (one-sided 97.5% CI 0.62 to ∞)")
    yield (
        "T1.margin",
        ni(
            "1.25",
            "HR 1.05 (95% CI 0.95 to 1.15)",
            "",
            "Noninferiority was established with a noninferiority margin of 1.45.",
        ),
    )
    yield (
        "T1.p",
        ni(
            "1.25",
            "HR 1.05 (95% CI 0.95 to 1.15), p for noninferiority = 0.21",
            "Wald test.",
        ),
    )
    yield (
        "T1.duality",
        ni(
            "1.25",
            "HR 1.05 (95% CI 0.95 to 1.15), one-sided 97.5% upper bound 1.32",
            "Wald CI.",
        ),
    )
    yield "T1.point", ni("1.25", "HR 0.75 (95% CI 0.95 to 1.15)", "Wald CI.")
    yield (
        "T1.preservation",
        ni(
            "1.50",
            "HR 1.15 (95% CI 0.96 to 1.36)",
            "Log-ratio historical active versus placebo upper bound of 0.64 preserving 50%.",
        ),
    )
    yield "T2.se", paired("0.20")
    yield "T2.se", paired("1.20")
    yield "T2.ci", paired("3.0 (2.60 to 3.40)", "Paired difference (95% CI)")
    yield "T2.t", paired("10.0", "Paired t")
    yield "T2.t", paired("1.0", "Paired t")
    yield "T3.control", meta()
    yield (
        "T3.control",
        tab(
            "Forest plot, shared control group (n=50)",
            ["Study", "Arm", "Control events", "Control total"],
            ["Lee 2010", "Drug A", "5", "50"],
            ["Lee 2010", "Drug B", "5", "50"],
            ["Pooled", "", "10", "100"],
        ),
    )
    yield "T4.component", mace("9")
    yield "T4.union", mace("25")
    yield (
        "T4.component",
        mace("9.0%", "10.0%", "3%", "Composite of MI, stroke or CV death.", "1%"),
    )
    yield "T4.first", risks("40%", "35%", "30%")
    yield (
        "T4.first",
        risks(
            "24%",
            "16%",
            "71%",
            "Exhaustive mutually exclusive Aalen-Johansen",
            "relapse-free survival",
        ),
    )
    for x in [
        ni("1.25", "HR 1.10 (95% CI 0.85–1.24)"),
        ni("1.25", "HR 1.10 (95% CI 0.85–1.26)"),
        ni(
            "1.25",
            "HR 1.10 (95% CI 0.85–1.44)",
            claim="Noninferiority was not established.",
        ),
        ni("0.80", "RR 0.95 (95% CI 0.81 to 1.11)"),
        ni("5%", "risk difference 1% (95% CI -2% to 8%)"),
        ni("1.25", "HR 1.05 (95% CI 0.95 to 1.15), p=0.62", "Wald test."),
        ni(
            "1.25",
            "HR 1.05 (95% CI 0.95 to 1.15), p for noninferiority <0.001",
            "Wald test.",
        ),
        ni(
            "1.25",
            "HR 1.05 (95% CI 0.95 to 1.15), one-sided 97.5% upper bound 1.15",
            "Wald CI.",
        ),
        ni("5%", "HR 1.15 (95% CI 0.9–6.0)"),
        ni("1.25", "HR 1.10 (95% CI 0.85–1.34) in ITT and per protocol"),
        paired("0.50"),
        paired("1.10"),
        paired("0.75"),
        paired("0.49"),
        paired("3.0 (1.60 to 4.40)", "Paired difference (95% CI)"),
        paired("4.0", "Paired t"),
        paired("0.20", caption="Paired mixed model, n=100. Mean ± SD"),
        paired("0.20", caption="Paired independent-samples test, n=100, mean SD"),
        paired("0.20", caption="Paired, n=100 and n=91, mean SD"),
        paired("0.20", caption="Paired n=100. Mean ± SE"),
        meta("30", "60"),
        meta(total="60"),
        meta(extra="Split the control arm."),
        meta(extra="Covariance adjusted."),
        meta(event="5"),
        meta(group="B"),
        mace(),
        mace("10"),
        mace("21"),
        mace("5", "10/90"),
        mace("25", caption="Composite of MI, stroke, CV death or hospitalization."),
        risks("33.4%", "33.4%", "33.3%"),
        risks("40%", "40%", "40%", "Overlapping"),
        risks("40%", "35%", "30%", "Kaplan-Meier mutually exclusive"),
        risks(
            "24%",
            "16%",
            "60%",
            "Exhaustive mutually exclusive Aalen-Johansen",
            "relapse-free survival",
        ),
    ]:
        yield None, x


class TrialTests(unittest.TestCase):
    def test_cases(self):
        for i, (rule, root) in enumerate(cases()):
            with self.subTest(index=i, rule=rule):
                a = scan(root)
                self.assertEqual([h["rule"] for h in a.hits], [rule] if rule else [], a)

    def test_boundary_actually_checked(self):
        for rule, case in [
            ("T2.se", paired("0.50")),
            ("T3.control", meta("30", "60")),
            ("T4.union", mace()),
            ("T1.bound", ni("1.25", "HR 1.10 (95% CI 0.85–1.24)")),
        ]:
            self.assertEqual(scan(case).checks[rule], 1)
