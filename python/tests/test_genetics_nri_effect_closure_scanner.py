"""Wave 24 fixtures exercise the full XML path, including negative controls."""

from html import escape

import pytest

from tools.scanners import genetics_nri_effect_closure_scanner as scan


def table(header, rows, caption="", foot="", extra=""):
    def row(values, tag):
        return (
            "<tr>"
            + "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values)
            + "</tr>"
        )

    return (
        f"<table-wrap><caption>{escape(caption)}</caption><table><thead>{extra}{row(header, 'th')}</thead>"
        + "<tbody>"
        + "".join(row(r, "td") for r in rows)
        + f"</tbody></table><table-wrap-foot>{escape(foot)}</table-wrap-foot></table-wrap>"
    )


def checks(body):
    return scan.analyze(
        scan.article(scan.parse(f"<article><body>{body}</body></article>".encode()))
    )


def genotypes(last=("A", 120, 150, ""), effect="Crude OR (95% CI)", foot=""):
    return table(
        ["Genotype", "Cases (N = 110)", "Controls (N = 120)", effect],
        [["AA", 40, 60, ""], ["AG", 40, 30, ""], ["GG", 20, 10, ""], last],
        foot=foot,
    )


def equilibrium(g, p, label="Control cohort"):
    return table(
        ["Group", "AA", "Aa", "aa", "P_HWE"],
        [[label, *g, p]],
        "Hardy-Weinberg equilibrium",
    )


def nri(reports, caption="Old model versus new model reclassification", n=100, foot=""):
    return table(
        ["Old model", "Low", "High", "Total"],
        [
            [f"Events (n={n})", "", "", ""],
            ["Low", 30, 25, 55],
            ["High", 5, 40, 45],
            ["Non-events", "", "", ""],
            ["Low", 40, 10, 50],
            ["High", 20, 30, 50],
            *[[k, v, "", ""] for k, v in reports],
        ],
        caption,
        foot,
    )


OR = "3.50 (1.95–6.29)"
RR = "2.00 (1.42–2.81)"


def swap(
    label="RR", value=OR, caption="Crude comparisons", a="60/100", b="30/100", repeat=1
):
    return table(
        ["Outcome", "Treatment", "Control", label + " (95% CI)"],
        [[i, a, b, value] for i in range(repeat)],
        caption,
    )


def incidence(
    rate="20.0",
    ratio="2.00",
    caption="Crude rates",
    py="Person-years",
    den1="1,000",
    den2="2,000",
):
    return table(
        ["Group", "Events", py, "IR per 1,000 person-years", "Crude IRR"],
        [["Reference", 10, den1, "10.0", "1 (ref)"], ["Other", 40, den2, rate, ratio]],
        caption,
    )


def compact_matrix(printed):
    return (
        table(
            ["AllModel 1", "", "Low", "High", "Total"],
            [
                ["CasesModel 1", "", "Model 2", "Model 2", "Total"],
                ["Low", "N", 30, 25, 55],
                ["High", "N", 5, 40, 45],
                ["Total", "", 35, 65, 100],
                ["ControlsModel 1", "", "Model 2", "Model 2", "Total"],
                ["Low", "N", 40, 10, 50],
                ["High", "N", 20, 30, 50],
                ["Total", "", 60, 40, 100],
            ],
            "Table 1 Risk reclassification, model 2",
        )
        + f"<p>Table 1 shows the NRI using these two risk categories is {printed}%.</p>"
    )


POS = [
    ("G1a", genotypes(("A", "0.500", "0.75", ""))),
    (
        "G3a",
        table(
            ["Treatment", "Control", "Crude RR", "95% CI"],
            [["60/100", "30/100", "3.50", "1.95–6.29"]],
        ),
    ),
    ("G2", compact_matrix(85)),
    ("G1a", genotypes(("A", "119 (60.0%)", 150, ""))),
    ("G1a", genotypes(("G", 80, "50 (24.6%)", ""))),
    (
        "G1a",
        table(
            ["Cohort", "AA", "Aa", "aa", "A", "a"],
            [["All", 25, 50, 25, 99, 101]],
            "Genotypes and allele counts",
        ),
    ),
    ("G1a", genotypes(("G", "59.0%", "25%", ""))),
    ("G1b", equilibrium((48, 4, 48), ">0.05")),
    ("G1b", equilibrium((25, 50, 25), "<0.001")),
    (
        "G1b",
        table(
            ["Genotype", "Cases", "Controls"],
            [["CC", 10, 40], ["CT", 20, 1], ["TT", 12, 50], ["HWE p", 0.5, 0.7]],
        ),
    ),
    *[
        ("G1c", genotypes((model, "", "", "5.2 (3.8–9.5)")))
        for model in ("Dominant", "Recessive", "Allelic")
    ],
    ("G1c", genotypes(("Dominant", "", "", "2.25 (0.50-8.20)"))),
    *[
        ("G2", nri([(k, v)]))
        for k, v in [
            ("NRI_event", "0.09"),
            ("NRI_non-event", "-10%"),
            ("NRI_total", "0.07"),
            ("Total NRI", "18.5%"),
        ]
    ],
    ("G2", nri([], foot="NRI = 17.5%")),
    ("G3a", swap()),
    ("G3a", swap("Odds ratio", RR)),
    ("G3a", swap("Risk ratio", caption="Study estimates", repeat=2)),
    (
        "G3a",
        table(
            [
                "Treatment events",
                "Treatment total",
                "Control events",
                "Control total",
                "Unadjusted OR (95% CI)",
            ],
            [[60, 100, 30, 100, RR]],
        ),
    ),
    ("G3b", table(["ARR (%)", "NNT"], [[10, 30]])),
    ("G3b", table(["Control risk", "Treatment risk", "NNH"], [["12%", "33%", 14]])),
    ("G3b", table(["Intervention", "Control", "NNT"], [["60/100", "30/100", 7]])),
    ("G3b", table(["Baseline risk", "RRR", "NNT"], [["50%", "20%", 40]])),
    (
        "G3b",
        table(
            ["Measure", "Value"],
            [["Absolute risk reduction", "5.0%"], ["Number needed to treat", 10]],
        ),
    ),
    (
        "G3b",
        "<p>The absolute risk reduction was 5% and the number needed to treat was 42.</p>",
    ),
    ("G3b", "<p>NNT = 2.92 and ARR = 0.36.</p>"),
    ("G3b", "<p>Risk was 5% versus 20% (NNT = 12).</p>"),
    ("G3c.IR", incidence(rate="23.0")),
    ("G3c.IRR", incidence(ratio="0.50")),
    ("G3c.IR", incidence(rate="8.0", py="1000 person-years", den1="1.00", den2="2.00")),
]


NEG = [
    genotypes(),
    genotypes(("G", "80 (40.0%)", "50 (25%)", "")),
    genotypes(("A", "60.00%", "75.00%", "")),
    equilibrium((20, 60, 20), "0.07"),
    equilibrium((6, 4, 6), "0.046"),
    equilibrium((20, 60, 20), "0.0001"),
    equilibrium((100, 0, 0), "<0.0001"),
    equilibrium((40, 1, 40), ">0.05", "Cases"),
    equilibrium((48, 4, 48), "<0.001"),
    table(
        ["", "AA", "AG", "GG", "AA", "AG", "GG", ""],
        [["Study", 1, 3, 80, 25, 50, 25, 0.98]],
        extra='<tr><th>Study</th><th colspan="3">Cases</th><th colspan="3">Controls</th><th>HWE</th></tr>',
    ),
    genotypes(("Dominant", "", "", "2.25 (1.28–3.96)")),
    genotypes(("Recessive", "", "", "2.25 (0.99–5.09)")),
    genotypes(("Allelic", "", "", "2.00 (1.30–3.07)")),
    genotypes(("Allelic", "", "", "9.1 (2-12)"), "Adjusted OR (95% CI)"),
    genotypes(("Allelic", "", "", "9.1 (2-12)"), foot="Logistic regression"),
    genotypes(("Dominant", "", "", "4.5 (3-12)"), "OR (95% CI)"),
    nri([("Event NRI", "20%"), ("NRI_nonevent", ".100"), ("NRI", "30.0%")]),
    nri([("NRI", "0.3")]),
    nri([("NRI", "0.8")], n=120),
    *[
        nri([("NRI", "0.7")], foot=method)
        for method in (
            "continuous NRI",
            "Kaplan–Meier",
            "censored NRI",
            "category-free NRI",
            "IPCW",
            "survival analysis",
        )
    ],
    swap(value=RR),
    swap("OR", OR),
    swap(caption="Adjusted for age", repeat=2),
    swap(a="2/1000", b="1/1000"),
    swap(a="0/100"),
    swap(caption="Pooled estimates"),
    swap(caption=""),
    swap(value="3.50 (1.00–7.00)"),
    *[table(["ARR", "NNT"], [["12.0%", x]]) for x in (8, 9, 8.33)],
    table(["NNT", "Absolute risk reduction (%)"], [[11, 10]]),
    "<p>ARR = 5.0% and NNT = 20.</p>",
    "<p>aRR = 0.47 and NNT = 75.</p>",
    "<p>Adjusted ARR = 0.20, NNT = 50.</p>",
    "<p>There were two endpoints. ARR = 10%. NNT = 30.</p>",
    incidence(),
    incidence(py="1000 person-years", den1="1.0", den2="2.0"),
    incidence(rate="90", ratio="9", caption="Age-standardized rates"),
    incidence(rate="90", ratio="9", caption="Adjusted IRR"),
    incidence(rate="90", ratio="9", caption="Poisson regression"),
    table(["Events", "Patient years", "IR per 100 patient-years"], [[3, "30", "9.9"]]),
    compact_matrix(30),
    genotypes(("A", "0.600", "0.750", "")),
    table(
        ["Genotype", "Patients", "Controls"],
        [["GG", 144, 157], ["GA", 74, 152], ["AA", 25, 24], ["G", "74.50%", "70.00%"]],
    ),
    table(["aRR", "NNT"], [[0.5, 25]]),
    genotypes(("Dominant", "", "", "3.0 (1.1–6.6)"))
    + "<p>We used logistic regression.</p>",
    genotypes(("Dominant", "", "", "2.25 (1.28–3.96)"), effect="Adjusted OR (95% CI)"),
]


@pytest.mark.parametrize(
    "rule,body", POS, ids=[f"{r}-{i}" for i, (r, _) in enumerate(POS)]
)
def test_detect(rule, body):
    assert {item["rule"] for item in checks(body) if item["review"]} == {rule}


@pytest.mark.parametrize("body", NEG, ids=range(len(NEG)))
def test_guard(body):
    assert not [x for x in checks(body) if x["review"]]


def test_components():
    results = checks(
        nri([("Event NRI", "20%"), ("NRI_nonevent", ".100"), ("NRI", "30.0%")])
    )
    assert [v["computed"] for v in results] == pytest.approx([0.2, 0.1, 0.3])
    assert results[0]["groups"]["nonevent"]["up"] == 10
    assert results[0]["groups"]["nonevent"]["down"] == 20


def test_exact_reference():
    p = scan.hwe((6, 4, 6))
    assert p["exact"] == pytest.approx(0.05417712263080157)
    assert p["pearson"] < 0.05 < p["yates"]
    assert scan.hwe((1, 10, 18))["exact"] == pytest.approx(
        scan.hwe((18, 10, 1))["exact"]
    )


def test_counts_and_reference():
    assert checks(genotypes())[0]["denominator"] == 200
    assert [x["rule"] for x in checks(incidence())] == ["G3c.IR", "G3c.IR", "G3c.IRR"]
    assert checks(genotypes(("Dominant", "", "", "2.25 (1.28–3.96)")))[0]["fisher"][
        0
    ] == pytest.approx(2.2406, abs=0.001)
    assert checks(compact_matrix(30))[0]["computed"] == pytest.approx(0.3)
    assert checks(swap(caption="Study rows", repeat=2))[0]["neighbors"] == [3]


def test_no_mixed_groups():
    t = table(
        ["", "AA", "AG", "GG", "AA", "AG", "GG", ""],
        [["Study", 1, 3, 80, 25, 50, 25, 0.98]],
        extra='<tr><th>Study</th><th colspan="3">Cases</th><th colspan="3">Controls</th><th>HWE</th></tr>',
    )
    assert [x["genotypes"] for x in checks(t)] == [[25, 50, 25]]
