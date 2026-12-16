"""Offline controls for clinical trial registration, table arithmetic and registry comparisons."""

import json

import pytest
from lxml import etree

from batch_scanner.detectors import xml_forensics_v4 as v4
from batch_scanner.detectors import xml_forensics_v7 as v7
from scripts import clinical_trial_registry_audit as audit


@pytest.mark.parametrize(
    "statement,expected",
    [
        (
            "After a median follow-up of 3 years. (Funded by Novo Nordisk; ClinicalTrials.gov number, <ext-link>NCT01179048</ext-link>.)",
            "NCT01179048",
        ),
        (
            "This trial is registered with ClinicalTrials.gov, number NCT03036124.",
            "NCT03036124",
        ),
        (
            "<title>Trial Registration</title><p>ClinicalTrials.gov Identifier: NCT01131676</p>",
            "NCT01131676",
        ),
        ("Trial registration ISRCTN 12345678.", "ISRCTN12345678"),
        ("Trial registration: EudraCT number 2019-123456-78.", "2019-123456-78"),
        (
            "Registration: URL: https://clinicaltrials.gov; Unique identifier: NCT12345678",
            "NCT12345678",
        ),
        ("Clinical trial information: ClinicalTrials.gov NCT12345678", "NCT12345678"),
        (
            "An earlier trial (ClinicalTrials.gov NCT11111111) was small. Trial registration: NCT22222222.",
            "NCT22222222",
        ),
        (
            "A previous trial (ClinicalTrials.gov number, NCT11111111) reported this.",
            None,
        ),
        ("This was a secondary analysis of trial registration NCT11111111.", None),
        ("Trial registration: NCT12345678 and NCT87654321", None),
    ],
)
def test_registration(statement, expected):
    root = etree.XML(f"<article><abstract>{statement}</abstract></article>")
    assert v4._own_trial(root) == expected


def test_secondary_title():
    root = etree.XML(
        "<article><front><article-title>Post-hoc analysis of trial</article-title><abstract>Trial registration: NCT12345678</abstract></front></article>"
    )
    assert v4._own_trial(root) is None


def table(tmp_path, caption, rows):
    def tr(row):
        return "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"

    path = tmp_path / "trial.xml"
    path.write_text(
        f"<article><body><table-wrap><caption><p>{caption}</p></caption><table><thead>{tr(['Characteristic', 'Treatment (N=100)', 'Placebo (N=150)', 'Total (N=250)'])}</thead><tbody>{''.join(map(tr, rows))}</tbody></table></table-wrap></body></article>"
    )
    return {h["rule"]: h["evidence"]["rows"] for h in v7.scan_xml(path)}


def test_row_denominators(tmp_path):
    rows = [
        ["Women, n/N (%)", "33/99 (33.3)", "50/148 (34)", "83/247 (33.6)"],
        ["History, n/N (%)", "10/80 (12.5)", "20/110 (18.2)", "30/190 (15.8)"],
    ]
    assert not table(tmp_path, "Table 1 Baseline characteristics", rows)
    rows[1][1] = "10/80 (22.5)"
    rows[0][3] = "85/247 (34.4)"
    hits = table(tmp_path, "Primary outcomes", rows)
    assert hits["fraction_pct_mismatch"][0]["exact_pct"] == 12.5
    assert hits["arm_sum_mismatch"][0]["gap"] == 2


def test_consort(tmp_path):
    rows = [
        ["Randomized", "100", "150", "250"],
        ["Completed", "93", "141", "235"],
        ["Age", "52", "53", "53"],
    ]
    assert table(tmp_path, "CONSORT participant flow", rows)["arm_sum_mismatch"][0][
        "arms"
    ] == [93, 141]
    rows[1][3] = "234"
    assert not table(tmp_path, "CONSORT participant flow", rows)


def study(effect="Hazard Ratio (HR)", values=("0.868", "0.778", "0.968"), level="95"):
    def milestone(key, counts):
        return {
            "type": key,
            "achievements": [
                {"groupId": str(i), "numSubjects": str(n)} for i, n in enumerate(counts)
            ],
        }

    analysis = {
        "paramType": effect,
        "paramValue": values[0],
        "ciLowerLimit": values[1],
        "ciUpperLimit": values[2],
        "ciPctValue": level,
    }
    return {
        "protocolSection": {
            "designModule": {"enrollmentInfo": {"count": 12345}},
            "identificationModule": {"nctId": "NCT01179048"},
        },
        "resultsSection": {
            "participantFlowModule": {
                "periods": [
                    {
                        "milestones": [
                            milestone("STARTED", [4668, 4672]),
                            milestone("COMPLETED", [4529, 4513]),
                        ]
                    }
                ]
            },
            "outcomeMeasuresModule": {
                "outcomeMeasures": [
                    {"type": "PRIMARY", "analyses": [analysis, analysis]}
                ]
            },
        },
    }


def test_participant_flow():
    s = study()
    text = "9,340 patients underwent randomization. 9042 patients completed the study."
    checks = audit.reconcile(s, text)
    assert [c["posted"] for c in checks] == [9340, 9042]
    assert all(c["match"] for c in checks)
    assert not audit.reconcile(s, "We randomly assigned 9400 patients.")[0]["match"]
    assert not audit.reconcile(
        s, "7020 patients were treated. We evaluated 17,160 patients."
    )
    s["resultsSection"]["participantFlowModule"]["periods"] *= 2
    assert not audit.reconcile(s, text)


@pytest.mark.parametrize(
    "values,printed,level",
    [
        (
            ("0.868", "0.778", "0.968"),
            "hazard ratio, 0.87; 95% confidence interval [CI], 0.78 to 0.97",
            "95",
        ),
        (("0.74", "0.65", "0.85"), "HR 0.74 (95% CI 0.65–0.85)", "95"),
        (
            ("0.86", "0.74", "0.99"),
            "hazard ratio in the empagliflozin group, 0.86; 95.02% confidence interval, 0.74 to 0.99",
            "95.02",
        ),
    ],
)
def test_trial_controls(values, printed, level):
    checks = audit.reconcile(
        study(values=values, level=level),
        "The primary outcome occurred less often (" + printed + ").",
    )
    assert [c["metric"] for c in checks] == ["HR", "ci_lower", "ci_upper"]
    assert all(c["match"] for c in checks)


@pytest.mark.parametrize("label", ["HR", "RR", "OR"])
def test_injected_effect(label):
    text = f"Primary endpoint: {label} 0.93, 95% CI 0.78–1.12."
    checks = audit.reconcile(study(label), text)
    assert [c["metric"] for c in checks if not c["match"]] == [label, "ci_upper"]
    assert not audit.reconcile(study(label), text.replace("Primary", "Secondary"))
    assert not audit.rounded_equal("0.87", "0.88")


def test_events():
    s = study()
    outcome = s["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"][0]
    outcome.update(
        unitOfMeasure="Participants",
        denoms=[{"counts": [{"groupId": "A", "value": "2373"}]}],
        classes=[
            {"categories": [{"measurements": [{"groupId": "A", "value": "386"}]}]}
        ],
    )
    text = "The primary outcome occurred in 386 of 2373 patients."
    assert audit.reconcile(s, text)[0]["match"]
    assert not audit.reconcile(s, text.replace("386", "396"))[0]["match"]
    outcome["unitOfMeasure"] = "percentage of subjects"
    outcome["classes"][0]["categories"][0]["measurements"][0]["value"] = "16.3"
    assert audit.reconcile(s, text)[0]["match"]


def test_cli(monkeypatch, capsys):
    s = study()
    s["protocolSection"]["referencesModule"] = {
        "references": [{"type": "DERIVED", "pmid": "123"}]
    }

    def get(url, **params):
        assert url == audit.API and params["filter.ids"] == "NCT01179048"
        assert (
            params["filter.overallStatus"] == "COMPLETED"
            and "HasResults" in params["query.term"]
        )
        return type("Response", (), {"json": lambda self: {"studies": [s]}})()

    def fetch(db, ids):
        if db == "pmc":
            return etree.XML(
                "<article><body><p>9340 patients were randomized.</p></body></article>"
            )
        return etree.XML("""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>
        <ISOAbbreviation>N Engl J Med</ISOAbbreviation><ArticleTitle>Trial</ArticleTitle>
        <AbstractText>We randomly assigned patients. The primary safety outcome occurred less often.</AbstractText>
        </MedlineCitation><ArticleId IdType="pmc">PMC123</ArticleId></PubmedArticle></PubmedArticleSet>""")

    monkeypatch.setattr(audit, "get", get)
    monkeypatch.setattr(audit, "fetch", fetch)
    monkeypatch.setattr(
        "sys.argv", ["audit", "--nct", "NCT01179048", "--journal", "NEJM", "--dry-run"]
    )
    assert audit.main() == 0
    paper = json.loads(capsys.readouterr().out)["studies"][0]["publications"][0]
    assert paper["checks"][0]["source"] == "pmc"
    assert not audit.primary_publication(
        "Subgroup analysis", "Randomized trial primary outcome", "NCT01179048"
    )


def test_header_denominator_lower_bound(tmp_path):
    rows = [["Women, n (%)", "33 (33)", "50 (33.3)", "83 (33.2)"]]
    assert not table(tmp_path, "Baseline", rows)
    rows[0][1] = "33 (37)"  # missing cases may shrink the denominator
    assert not table(tmp_path, "Baseline", rows)
    rows[0][1] = "33 (23)"
    assert table(tmp_path, "Baseline", rows)["fraction_pct_mismatch"][0]["gap"] == 9.5


def test_fda_protocol_match(monkeypatch):
    import pymupdf

    s = study()
    s["protocolSection"]["identificationModule"]["orgStudyIdInfo"] = {
        "id": "EX2211-3748"
    }
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 50), "Protocol EX2211 3748")
        data = pdf.tobytes()

    def get(url, **params):
        if url.endswith(".pdf"):
            return type("Pdf", (), {"content": data})()
        assert params["search"] == 'application_number:"NDA022341"'
        doc = {"type": "Review", "url": "https://www.accessdata.fda.gov/review.pdf"}
        return type(
            "Response",
            (),
            {
                "json": lambda self: {
                    "results": [{"submissions": [{"application_docs": [doc]}]}]
                }
            },
        )()

    monkeypatch.setattr(audit, "get", get)
    assert audit.fda_link(s, "NDA022341")["reviews"][0]["match_page"] == 1


def test_abstract_background_citation():
    root = etree.XML("""<article><abstract>
    <sec><title>Background</title><p>ClinicalTrials.gov number, NCT12345678.</p></sec>
    <sec><title>Trial Registration</title><p>NCT01179048</p></sec></abstract></article>""")
    assert v4._own_trial(root) == "NCT01179048"


def test_row_percentages(tmp_path):
    rows = [["Women, n (%)", "90 (45)", "110 (55)", "200 (100)"]]
    assert not table(tmp_path, "Baseline", rows)
