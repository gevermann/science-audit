"""End-to-end JATS cases. Each fixture asserts the entire review set."""

from fractions import Fraction as F
from itertools import product
from xml.sax.saxutils import escape

import pytest

from tools.scanners import calibration_nomogram_subgroup_closure_scanner as s


def table(caption, h, rows):
    def row(values):
        return "<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in values) + "</tr>"

    return f"<table-wrap><caption>{caption}</caption><table><thead>{row(h)}</thead><tbody>{''.join(map(row, rows))}</tbody></table></table-wrap>"


def expect(xml, text, flags, required=()):
    src = f"<article><body><p>{escape(text)}</p>{xml}</body></article>"
    checks = s.analyze(s.article(s.parse(src.encode())))
    assert set(required) <= {x["rule"] for x in checks}
    assert {x["rule"] for x in checks if x["review"]} == set(flags)


def bins():
    return table(
        "Calibration deciles",
        [
            "Risk interval",
            "n",
            "Observed events",
            "Expected events",
            "Mean predicted risk (%)",
        ],
        [
            ["0.000-0.200", 100, 10, "10.000", "10.000"],
            ["0.200-0.800", 100, 45, "50.000", "50.000"],
            ["0.800-1.000", 100, 90, "90.000", "90.000"],
            ["Overall", 300, 145, 150, "50.0"],
        ],
    )


@pytest.mark.parametrize("p", ["0.317", "0.607", "0.801"])
def test_hl_internal_external_and_intermediate(p):
    expect(
        bins(),
        f"Hosmer-Lemeshow χ² = 1.000, p = {p}. Brier score was 0.143.",
        [],
        ["C1.hl", "C1.p", "C1.brier"],
    )


@pytest.mark.parametrize(
    ("text", "flags"),
    [
        ("Brier score was 0.900.", ["C1.brier"]),
        ("Brier score was 0.001.", ["C1.brier"]),
        ("Hosmer-Lemeshow χ² = 2.00, p = 0.317.", ["C1.hl"]),
        ("Hosmer-Lemeshow χ² = 1.00, p = 0.97.", ["C1.p"]),
        ("Scaled Brier score was 0.90.", []),
        ("Cross-validation Brier score was 0.01.", []),
        ("Integrated Brier score was 0.01.", []),
        ("IPCW Brier score was 0.89.", []),
        ("Brier score was 0.90 and Brier score was 0.11.", []),
    ],
)
def test_calibration(text, flags):
    expect(bins(), text, flags)


@pytest.mark.parametrize(
    ("text", "flags"),
    [
        (
            "Hosmer and Lemeshow test, with a χ² = 2.775, and a p value <0.05",
            ["C1.stat_p"],
        ),
        ("Hosmer-Lemeshow χ²(8) = 3.00, p = 0.21", ["C1.stat_p"]),
        ("Hosmer–Lemeshow χ² = 3.84, p < 0.05", []),
        ("Brier score was 0.45.", []),
        ("Brier score was 1.10.", ["C1.range"]),
    ],
)
def test_prose(text, flags):
    expect("", text, flags)


def test_brier_extrema():
    grid = [F(i, 4) for i in range(5)]
    for o in range(4):
        for k in range(13):
            x = F(k, 4)
            lo, hi = s.brier_bin(3, o, F(0), F(1), (x, x))
            losses = [
                sum((v - int(i < o)) ** 2 for i, v in enumerate(vals))
                for vals in product(grid, repeat=3)
                if sum(vals) == x
            ]
            assert lo <= min(losses) <= max(losses) == hi
    assert s.brier_bin(4, 2, F(1, 4), F(3, 4), (2, 2)) == (F(1, 4), F(9, 4))
    assert not s.disjoint((F(1, 8), F(1, 8)), s.rounded("0.12"))


def test_table_report():
    expect(
        bins() + table("Performance", ["Model", "Brier score"], [["A", "0.97"]]),
        "",
        ["C1.brier"],
    )


def regression(beta="0.85", ratio="2.34", caption="Multivariable logistic regression"):
    return table(
        caption,
        ["Variable", "β", "OR (95% CI)"],
        [["Age", beta, ratio + " (1.20-3.00)"], ["Stage", "1.42", "4.14 (2.00-6.00)"]],
    )


@pytest.mark.parametrize(
    ("text", "flags"),
    [
        ("Score = 0.85*Age + 1.42*Stage.", []),
        ("Score = 8.5*Age + 14.2*Stage.", []),
        ("Score = -0.85*Age + 1.42*Stage.", ["C2.sign"]),
        ("Risk score = 1.42 × Age + 0.85 × Stage.", ["C2.scale"]),
        ("Standardized score = -0.85*Age + 1.42*Stage.", []),
        ("Risk score = 8.50*Age + 1.42*Stage, age per 10 years.", []),
        ("Risk score = 8.50*Age + 1.42*Stage + 2*Sex.", []),
    ],
)
def test_equation(text, flags):
    expect(regression(), text, flags)


def test_exp_beta():
    expect(regression(ratio="0.48"), "Nomogram", ["C2.exp"])
    expect(
        regression(ratio="0.48", caption="Standardized multivariate regression"),
        "Nomogram",
        [],
    )
    expect(regression(), "Nomogram", [], ["C2.exp"])


@pytest.mark.parametrize(
    ("names", "points", "flags"),
    [
        (["male", "diabetes (yes/no)"], [3, 1], ["C2.points"]),
        (["male", "diabetes (yes/no)"], [1, 1], []),
        (["male", "age"], [3, 1], []),
    ],
)
def test_binary_points(names, points, flags):
    expect(
        table(
            "Multivariable Cox regression",
            ["Predictor", "HR", "Points"],
            [[names[0], "1.50", points[0]], [names[1], "2.40", points[1]]],
        ),
        "",
        flags,
    )


def test_separate_table():
    m = table(
        "Multivariate Cox regression",
        ["Factor", "HR"],
        [["Male", "1.50"], ["Diabetes (yes/no)", "3.00"]],
    )
    pts = table(
        "Risk score", ["Factor", "Points"], [["Diabetes (yes/no)", 1], ["Male", 4]]
    )
    expect(m + pts, "", ["C2.points"])


@pytest.mark.parametrize(
    ("effect", "count", "caption", "flags"),
    [
        ("3.48", "73/100", "Unadjusted subgroup analysis", []),
        ("0.88", "73/100", "Crude subgroup analysis", ["C3.effect"]),
        ("0.88", "73/100", "Adjusted subgroup analysis", []),
        ("0.88", "72/100", "Adjusted subgroup analysis", ["C3.counts"]),
        ("0.88", "72/100", "Subgroup analysis with missing data", []),
    ],
)
def test_simpson(effect, count, caption, flags):
    # In each stratum the exposed group has lower risk. Its marginal risk is higher.
    expect(
        table(
            caption,
            ["Sex", "Exposed", "Control", "RR"],
            [
                ["Overall", count, "21/100", effect],
                ["Male", "72/90", "9/10", "0.89"],
                ["Female", "1/10", "12/90", "0.75"],
            ],
        ),
        "",
        flags,
    )


@pytest.mark.parametrize(
    ("total", "flags"),
    [("2.00 ± 1.41", []), ("3.00 ± 1.41", ["C3.mean"]), ("2.00 ± 4.20", ["C3.sd"])],
)
def test_moments(total, flags):
    expect(
        table(
            "Subgroup analysis",
            ["Age group", "n", "Outcome mean ± SD"],
            [
                ["Overall", 20, total],
                ["<65", 10, "1.00 ± 1.00"],
                ["≥65", 10, "3.00 ± 1.00"],
            ],
        ),
        "",
        flags,
        ["C3.mean", "C3.sd"],
    )


@pytest.mark.parametrize(
    ("second", "p", "context", "flags"),
    [
        ("2.00 (1.60-2.50)", "0.89", "", ["C3.interaction"]),
        ("2.00 (1.60-2.50)", "<0.001", "", []),
        ("0.50 (0.40-0.625)", "0.002", "", ["C3.interaction"]),
        ("0.50 (0.40-0.625)", "0.070", "", []),
        ("2.00 (1.60-2.50)", "0.89", "Adjusted model", []),
        (
            "2.00 (1.60-2.50)",
            "0.89",
            "The model tested the interaction term with shared covariates.",
            [],
        ),
        ("2.00 (1.00-2.50)", "0.89", "", []),
    ],
)
def test_interaction(second, p, context, flags):
    expect(
        table(
            "Subgroup analysis " + context,
            ["Sex", "N", "HR (95% CI)", "P for interaction"],
            [["Men", 100, "0.50 (0.40-0.625)", p], ["Women", 120, second, ""]],
        ),
        context,
        flags,
    )


def test_multigroup():
    expect(
        table(
            "Subgroup analysis",
            ["Age", "N", "MD", "95% CI", "Interaction P"],
            [
                ["<45", 100, "0.00", "-0.10 to 0.10", "0.96"],
                ["45-65", 50, "1.00", "0.90 to 1.10", ""],
                [">65", 40, "2.00", "1.90 to 2.10", ""],
            ],
        ),
        "",
        ["C3.interaction"],
    )


def test_incomplete():
    expect(
        table(
            "Subgroup analysis",
            ["Age", "n"],
            [["Total", 500], ["<45", 200], [">65", 150]],
        ),
        "",
        [],
    )


def test_df_in_table():
    expect(
        table(
            "Hosmer-Lemeshow test",
            ["Model", "Chi-square", "df", "p"],
            [["A", "2.00", "2", ".368"], ["B", "7259", "8", "0.509"]],
        ),
        "",
        ["C1.stat_p"],
    )


def test_repeated_experimental_groups():
    expect(
        table(
            "Experimental groups",
            ["Sex", "Graft", "N"],
            [
                ["Male", "F", 20],
                ["Male", "M", 10],
                ["Female", "F", 20],
                ["Female", "M", 10],
                ["Total", "", 60],
            ],
        ),
        "",
        [],
    )


def test_reference_row():
    expect(
        table(
            "Multivariate Cox regression",
            ["Predictor", "Category", "β", "HR", "Points"],
            [["Age", "<65", "1.21", 1, 0], ["Age", "≥65", "1.21", "3.35", 3]],
        ),
        "",
        [],
        ["C2.exp"],
    )


@pytest.mark.parametrize(
    ("measure", "value", "flags"),
    [
        ("OR", "2.25", []),
        ("RD", "0.10", []),
        ("RD", "0.55", ["C3.effect"]),
        ("OR", "6.1", ["C3.effect"]),
    ],
)
def test_crude_contrasts(measure, value, flags):
    expect(
        table(
            "Subgroup crude contrast",
            ["Sex", "Drug", "Placebo", measure],
            [
                ["Overall", "20/100", "10/100", value],
                ["Men", "10/60", "4/50", ""],
                ["Women", "10/40", "6/50", ""],
            ],
        ),
        "",
        flags,
        ["C3.counts", "C3.effect"],
    )


def test_rounded_auroc_bound():
    t = table(
        "Calibration",
        ["Decile", "n", "Observed events", "Expected events"],
        [["A", 10, 5, "5.00"], ["B", 10, 5, "5.00"]],
    )
    expect(t, "AUC was 0.500. Brier score was 0.001.", ["C1.brier"])
    expect(t, "AUC was 1.00. Brier score was 0.001.", [], ["C1.brier"])


def test_ambiguous_cohorts():
    expect(bins() + bins(), "Brier score was 0.99.", [], ["C1.range"])


def test_unknown_df_and_rounded_chi():
    expect("", "Hosmer-Lemeshow χ² = 4.10, p = 0.90.", [], ["C1.stat_p"])


def test_nonoverlap_but_not_tenfold():
    assert not s.reversal((0.045, 0.049), (0.12, 0.25))
    assert not s.reversal((0.001, 0.051), (0.7, 0.9))
    assert not s.reversal((0.5, 0.9), (0.049, 0.05))


def test_binary_log_ratio_sign():
    t = table(
        "Multivariable Cox regression",
        ["Variable", "HR (95% CI)"],
        [["Age", "0.60 (0.51-0.76)"], ["Stage", "1.50 (1.1-1.9)"]],
    )
    expect(t, "Score = 0.51 * Age + 0.41 * Stage.", ["C2.sign"], ["C2.scale"])


def test_n_and_counts():
    t = table(
        "Subgroup counts", ["Sex", "N"], [["All", 100], ["Men", 40], ["Women", 51]]
    )
    expect(t, "", ["C3.n"])
