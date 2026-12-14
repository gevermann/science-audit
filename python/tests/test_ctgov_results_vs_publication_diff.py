"""Planted examples, not an estimate of accuracy on unseen papers."""

import time
import unittest

from tools.scanners import ctgov_results_vs_publication_diff_scanner as w

N = "NCT01234567"
BASE = (
    "Trial registration: ClinicalTrials.gov "
    + N
    + ". This randomized clinical trial found a 22% response rate. "
)
P = "The primary outcome was mortality at 30 days (p = 0.01)."
D = "No deaths occurred in all randomized participants (n=200) through 30 days."
S = "Zero serious adverse events occurred in all randomized participants (n=200) through 30 days."
R = "The trial was prospectively registered at ClinicalTrials.gov (" + N + ")."
T = "A total of 150 patients were randomized."
E = "The primary outcome was mortality at 30 days (risk ratio 1.6, 95% CI 1.4 to 1.8)."


def fixture(claim="", title="Randomized controlled trial", p="0.20", **opts):
    a = {
        "kind": opts.get("kind", "research-article"),
        "title": title,
        "abstract": opts.get("intro", BASE) + claim,
        "results": opts.get(
            "results", "The primary outcome was assessed in 200 participants."
        ),
        "methods": opts.get("methods", ""),
        "excluded": opts.get("discussion", ""),
    }
    status = {
        "overallStatus": opts.get("status", "COMPLETED"),
        "studyFirstSubmitDate": opts.get("submit", "2020-07-01"),
        "startDateStruct": {
            "type": opts.get("actual", "ACTUAL"),
            "date": opts.get("start", "2020-01-01"),
        },
        "primaryCompletionDateStruct": {
            "type": "ACTUAL",
            "date": opts.get("end", "2020-10-31"),
        },
    }
    design = {
        "designInfo": {"allocation": opts.get("allocation", "RANDOMIZED")},
        "enrollmentInfo": {"count": opts.get("enrollment", 200), "type": "ACTUAL"},
    }
    protocol = {
        "identificationModule": {"nctId": N},
        "statusModule": status,
        "designModule": design,
    }
    flow = {
        "groups": [{"id": "1", "title": "Drug"}, {"id": "2", "title": "Placebo"}],
        "periods": [
            {
                "milestones": [
                    {
                        "type": "STARTED",
                        "achievements": [
                            {"groupId": "1", "numSubjects": "100"},
                            {"groupId": "2", "numSubjects": "100"},
                        ],
                    }
                ]
            }
        ]
        * opts.get("periods", 1),
    }
    ae = {
        "timeFrame": opts.get("window", "30 days"),
        "eventGroups": [
            {
                "id": str(i),
                "title": name,
                "deathsNumAffected": opts.get("deaths", 5) if i else 0,
                "seriousNumAffected": opts.get("saes", 7) if i else 0,
                "deathsNumAtRisk": opts.get("risk", 100),
                "seriousNumAtRisk": 100,
            }
            for i, name in enumerate(["Placebo", "Drug"])
        ],
    }
    analysis = {
        "paramType": "Risk Ratio",
        "paramValue": "1.1",
        "ciLowerLimit": "1.0",
        "ciUpperLimit": "1.2",
        "ciPctValue": "95",
        "pValue": p,
    }
    measures = [
        {
            "type": "PRIMARY",
            "title": "Mortality",
            "timeFrame": "30 days",
            "analyses": [analysis] * opts.get("analyses", 1),
        },
        {"type": "SECONDARY", "title": "Pain score", "timeFrame": "30 days"},
    ]
    study = {"protocolSection": protocol}
    if not opts.get("no_results"):
        study["resultsSection"] = {
            "participantFlowModule": flow,
            "outcomeMeasuresModule": {"outcomeMeasures": measures},
            "adverseEventsModule": ae,
        }
    return a, study


POS = [
    ("CT1-p", P, {}),
    ("CT1-p", P.replace("0.01", "0.10"), {"p": "<0.05"}),
    ("CT1-p", P.replace("= 0.01", "< .05"), {"p": ">=0.1"}),
    ("CT1-estimate", E, {}),
    ("CT1-role", "The primary endpoint was pain score at 30 days.", {}),
    ("CT1-role", "The primary endpoint was depression at 30 days.", {}),
    ("CT2-deaths", D, {}),
    ("CT2-serious", S, {}),
    ("CT2-deaths", D.replace("No", "1"), {}),
    ("CT3-total", T, {}),
    ("CT3-total", T.replace("150", "180"), {}),
    (
        "CT3-arm",
        "A total of 200 patients were randomized to Drug (n=70) or Placebo (n=130).",
        {},
    ),
    ("CT4", R, {"no_results": True}),
    (
        "CT4",
        R.replace("prospectively registered", "registered prior to patient enrollment"),
        {},
    ),
    ("CT4", R, {"submit": "2020-02-02", "end": "2020-02-01"}),
]
NEG = [
    (P, {"p": "0.09"}),
    (P, {"p": "0.05"}),
    (P, {"p": "<0.2"}),
    (P, {"analyses": 2}),
    (P.replace("30 days", "1 year"), {}),
    (P.replace("0.01", "0.05"), {}),
    (P + " The primary endpoint was amended.", {}),
    (P.replace("p =", "adjusted p ="), {}),
    (E.replace("1.6", "1.1").replace("1.4", "1.0"), {}),
    (
        "The primary outcome was pain score at 30 days. We changed the primary endpoint.",
        {},
    ),
    (D, {"window": "1 year"}),
    (D, {"window": "up to 30 days"}),
    (D, {"risk": 98}),
    (D, {"deaths": 2}),
    (D.replace("all randomized", "all treated"), {}),
    (D.replace("deaths", "treatment-related deaths"), {}),
    (D.replace("No", "4"), {}),
    (S, {"saes": 4}),
    (S.replace("serious", "drug-related serious"), {}),
    ("No deaths occurred.", {}),
    (T, {"periods": 2}),
    (T, {"status": "TERMINATED"}),
    (T, {"enrollment": 150}),
    (T.replace("150", "181"), {}),
    ("A total of 300 patients were screened, 200 were randomized.", {}),
    ("Overall, 100 patients were randomized to active therapy and 100 to placebo.", {}),
    (R, {"submit": "2019-12-31"}),
    (R, {"submit": "2020-06-29"}),
    (R, {"actual": "ESTIMATED"}),
    (R, {"start": "2020-01"}),
    (R.replace("was", "was not"), {}),
    (R + " Registered retrospectively.", {}),
    (R + " ACTRN123456789.", {}),
    (P, {"allocation": "NON_RANDOMIZED"}),
    (P, {"intro": "Randomized trial, 22% responded. ", "discussion": BASE}),
    (P, {"intro": "An earlier trial (" + N + ") showed improvement. 22% responded. "}),
    (P, {"kind": "review"}),
    (P, {"intro": BASE + " NCT99999999. "}),
    (P, {"intro": BASE + " This was an interim analysis. "}),
]
NEG.extend(
    (P + " " + D + " " + T + " " + R, {"title": x})
    for x in [
        "Trial protocol",
        "Post-hoc analysis",
        "A meta-analysis of randomized trials",
        "Systematic review",
        "Subgroup analysis",
        "Secondary analysis",
        "Sub-study",
        "Interim analysis",
        "Single-site analysis",
        "Site subset",
        "Extended follow-up study",
        "Pooled analysis",
        "Ancillary study",
        "Exploratory analysis",
    ]
)


NEG.extend(
    [
        (
            P,
            {
                "intro": "Background The NCT01234567 intervention was tested. Methods We randomized patients. Results 22% responded. "
            },
        ),
        (
            P,
            {
                "intro": "We randomized 200 patients, 22% responded. ",
                "methods": "Data from another trial (ClinicalTrials.gov NCT01234567) informed power.",
            },
        ),
        (
            T,
            {
                "enrollment": 120,
                "methods": "In this cohort of a larger study we evaluated treatment.",
            },
        ),
        ("Overall, 70 patients were randomized to Drug and 130 to Placebo.", {}),
        (D.replace("occurred", "occurred in relation to vaccination"), {}),
        (R + " The trial was also registered with ANZCTR.", {}),
        (P.replace("0.01", "0.01 and interaction p = 0.001"), {}),
        (P.replace("0.01", "0.01 and P = 0.3"), {}),
    ]
)


def cases():
    for code, claim, options in POS:
        yield [code], claim, options
    for claim, options in NEG:
        yield [], claim, options


def benchmark():
    start = time.perf_counter()
    tp = fp = 0
    for expected, claim, options in cases():
        actual = [x["code"] for x in w.compare(*fixture(claim, **options))]
        tp += bool(expected and actual == expected)
        fp += bool(not expected and actual)
    return {
        "positives": len(POS),
        "negatives": len(NEG),
        "exact_positive": tp,
        "false_positive": fp,
        "seconds": time.perf_counter() - start,
    }


class TestDiff(unittest.TestCase):
    def test_cases(self):
        for expected, claim, options in cases():
            with self.subTest(claim=claim, options=options):
                self.assertEqual(
                    expected, [x["code"] for x in w.compare(*fixture(claim, **options))]
                )

    def test_unlabelled_contrast_is_review_only(self):
        a, study = fixture(
            "Superiority was not demonstrated (p=0.17) for the primary outcome.",
            p="<0.05",
        )
        primary = study["resultsSection"]["outcomeMeasuresModule"]["outcomeMeasures"][0]
        primary["classes"] = [
            {
                "categories": [
                    {
                        "measurements": [
                            {
                                "groupId": "1",
                                "value": "1.4",
                                "lowerLimit": "1.1",
                                "upperLimit": "1.7",
                            },
                            {
                                "groupId": "2",
                                "value": "1.5",
                                "lowerLimit": "1.2",
                                "upperLimit": "1.8",
                            },
                        ]
                    }
                ]
            }
        ]
        a["tables"] = "1.4 (1.1 to 1.7) 1.5 (1.2 to 1.8)"
        self.assertEqual(
            [x["code"] for x in w.compare(a, study)], ["CT1-contrast-review"]
        )
        a["tables"] = a["tables"].replace("1.2", "1.3")
        self.assertEqual(w.compare(a, study), [])

    def test_xml(self):
        raw = f'<article article-type="research-article"><front><article-meta><article-id pub-id-type="pmc">123</article-id><abstract>{BASE}{P}</abstract></article-meta></front><body><sec><title>Discussion</title><p>NCT99999999</p></sec></body></article>'.encode()
        article = w.extract(raw)
        self.assertEqual(article["pmc"], "PMC123")
        self.assertEqual(w.eligible(article), {N})

    def test_missing_aggregate(self):
        a, s = fixture(D)
        ae = s["resultsSection"]["adverseEventsModule"]
        ae["seriousEvents"] = [{"stats": [{"numAffected": 90}]}]
        ae.pop("eventGroups")
        self.assertEqual(w.compare(a, s), [])


if __name__ == "__main__":
    unittest.main()
