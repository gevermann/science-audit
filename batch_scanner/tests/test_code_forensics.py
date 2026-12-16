import hashlib
import json
import zipfile
from unittest.mock import Mock

import pytest
import requests

from batch_scanner.detectors.code_forensics import (
    check_repository,
    scan_archive,
    scan_files,
)
from scripts import harvest_dataverse_econ as harvest


def kinds(report):
    return [lead["kind"] for lead in report["leads"]]


def test_stata_options_and_evidence():
    code = """reg y x, robust
reg y x, ro
reg y x, r
reg y x, vce(robust)
reghdfe y x, ///
 absorb(county year) cl(county)
reghdfe y x, absorb(county year) vce(cluster county)
xtreg y x, fe ro
duplicates drop id year, force
drop if id == 42
duplicates drop id year
"""
    report = scan_files({"analysis.do": code})
    assert kinds(report) == ["forced_duplicate_drop", "sample_selection"]
    specs = report["specifications"]
    assert [s["se"] for s in specs] == ["robust"] * 4 + ["cluster"] * 2 + ["robust"]
    assert specs[4]["fixed_effects"] == "county year"
    assert specs[4]["cluster"] == "county"
    assert specs[4]["end_line"] == 6
    assert specs[-1]["fixed_effects"] == "fe"
    lead = report["leads"][0]
    assert lead["line"] == 9 and "force" in lead["context"]
    assert lead["sha256"] == hashlib.sha256(code.encode()).hexdigest()


def test_drift_and_graph(tmp_path):
    archive = tmp_path / "code.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("master.do", 'do "table1.do"\ndo "table2.do"')
        z.writestr(
            "table1.do",
            'use "panel.dta", clear\nrdrobust y x, h(5) cl(id)\nesttab using "Table1.csv"',
        )
        z.writestr("table2.do", 'rdrobust y x, h(10)\nesttab using "Table2.csv"')
    report = scan_archive(archive)
    master, one, two = report["manifest"]
    assert master["master"] and master["scripts"] == ["table1.do", "table2.do"]
    assert one["inputs"] == ["panel.dta"] and two["targets"] == ["Table2.csv"]
    (lead,) = report["leads"]
    assert lead["changes"] == ["bandwidth", "standard_errors"]
    assert lead["previous"]["target"] == "Table1.csv"
    assert lead["current"]["target"] == "Table2.csv"


@pytest.mark.parametrize(
    "name,script",
    [
        (
            "analysis.R",
            'set.seed(123)\nx <- rnorm(20)\nresults <- data.frame(x)\nwrite.csv(results,"table1.csv")',
        ),
        (
            "analysis.py",
            'np.random.seed(1)\nx = np.random.normal(size=20)\nresults = pd.DataFrame(x)\nresults.to_excel("figure.xlsx")',
        ),
        (
            "analysis.do",
            'set seed 45\ngen y = runiform()\nexport delimited using "Table2.csv", replace',
        ),
        ("analysis.m", "rng(1)\nx = rand(5)\nwritetable(x,'table1.csv')"),
    ],
)
def test_seed_flow(name, script):
    result = scan_files({name: script})
    assert kinds(result) == ["seeded_export"]
    assert result["leads"][0]["seed"]["line"] == 1
    assert not kinds(scan_files({"bootstrap_" + name: script}))


def test_unrelated_and_documented():
    script = 'set.seed(3)\nx <- runif(4)\nwrite.csv(x,"Table3.csv")'
    for code in [
        "# Monte Carlo simulation\n" + script,
        script.replace("csv(x", "csv(observed"),
        script.replace("write.csv", "x <- observed\nwrite.csv"),
    ]:
        assert not kinds(scan_files({"a.R": code}))


def test_rmd_and_manual_override():
    report = scan_files(
        {
            "a.Rmd": """lm(prose ~ ignored)
```{r}
# placebo robustness: lm(y ~ x)
fit <- fixest::feols(y ~ x + age | state,
  cluster = ~county)
results[1,2] <- 0.04
```""",
            "b.do": "putexcel B3 = 0.03",
        }
    )
    (spec,) = report["specifications"]
    assert spec["method"] == "feols" and spec["cluster"] == "county"
    assert spec["fixed_effects"] == "state"
    assert kinds(report) == ["manual_override", "commented_check", "manual_override"]


def test_notebook():
    data = json.dumps(
        {
            "cells": [
                {"cell_type": "markdown", "source": "results[0]=1"},
                {
                    "cell_type": "code",
                    "source": [
                        "fit = sm.OLS(y, X).fit(cov_type='HC1')\n",
                        "results.loc[0,'p'] = .01",
                    ],
                },
            ]
        }
    )
    report = scan_files({"a.ipynb": data})
    assert report["specifications"][0]["se"] == "robust"
    assert kinds(report) == ["manual_override"]


def response(payload, status=200):
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(payload).encode()
    return r


def test_repository():
    session = Mock()
    session.get.side_effect = [
        response({}),
        response({"sha": "a" * 40}),
        response({}, 404),
        response({}, 403),
        requests.Timeout(),
    ]
    assert check_repository("org/code", session=session)["commit_sha"] == "a" * 40
    assert [
        check_repository("org/code", session=session)["status"] for _ in range(3)
    ] == ["missing_or_private", "unknown", "unknown"]


def test_join_ranking_and_no_reference_leakage():
    title = "Replication data for Effects of taxation on wages"
    rels = {
        "relatedIdentifiers": [
            {"relationType": kind, "relatedIdentifier": "10.1234/" + key}
            for kind, key in [
                ("References", "cited"),
                ("IsSupplementTo", "other"),
                ("IsDocumentedBy", "wrong"),
                ("IsDocumentedBy", "right"),
            ]
        ]
    }
    candidates = harvest.publication_dois(
        {"publications": [{"url": "https://doi.org/10.1234/ABC"}]}, rels
    )
    assert set(candidates) == {
        "10.1234/abc",
        "10.1234/other",
        "10.1234/wrong",
        "10.1234/right",
    }
    works = {
        k: {
            "title": "Different article"
            if k.endswith("wrong")
            else "Effects of taxation on wages",
            "publication_year": 2022,
            "primary_location": {"source": {"id": "QJE"}},
            "cited_by_count": 100 if k.endswith("abc") else 1,
        }
        for k in candidates
    }
    rows = [
        {
            "id": k,
            "title": title,
            "files": [
                {"path": "main.do"},
                {"path": "panel.dta", "restricted": k.endswith("right")},
            ],
            "candidates": {k: v},
        }
        for k, v in candidates.items()
    ]
    queues = harvest.rank(rows, works)
    top, low, wrong = queues["public_reproducible"]
    assert top["papers"][0]["percentile"] == 83.333
    assert low["papers"][0]["percentile"] == 33.333
    assert not wrong["papers"]
    assert queues["restricted_code_only"][0]["papers"][0]["doi"] == "10.1234/right"


def test_openalex_batches(monkeypatch):
    monkeypatch.setenv("OPENALEX_API_KEY", "test")
    session = Mock()
    session.get.return_value = response(
        {"results": [{"doi": "https://doi.org/10.1234/A", "type": "article"}]}
    )
    assert "10.1234/a" in harvest.openalex(session, [f"10.1234/{n}" for n in range(51)])
    assert session.get.call_count == 2
    assert session.get.call_args.kwargs["params"]["api_key"] == "test"


def test_guestbook_download(tmp_path):
    session = Mock()
    session.get.side_effect = [response({}, 400), response("script")]
    files = [
        {"path": p, "url": "https://example.org/file"}
        for p in ["README.pdf", "code/run.R", "data.csv", "../evil.do"]
    ]
    harvest.download(session, {"id": "test", "files": files}, tmp_path)
    assert files[0]["error"] == "HTTP 400"
    assert files[1]["sha256"] == hashlib.sha256(b'"script"').hexdigest()
    assert "md5" in files[1] and "local_path" not in files[2]
    assert files[3]["error"] == "unsafe_path"


def test_heading_is_not_disabled_code_and_use_resets_generated_columns():
    report = scan_files(
        {
            "a.do": """* Robustness checks
areg y x, absorb(id) ro
set seed 3
gen y = rnormal()
use "observations.dta", clear
export delimited using "Table1.csv"
"""
        }
    )
    assert not kinds(report)


def test_seed_provenance_tracks_exported_variable():
    report = scan_files(
        {
            "a.R": """set.seed(7)
x <- rnorm(50)
noise <- runif(15)
write.csv(x, "Table1.csv")
"""
        }
    )
    assert report["leads"][0]["draw"]["line"] == 2


def test_dataverse_nested_publication_and_code_only_queue():
    session = Mock()
    session.get.side_effect = [
        response(
            {
                "data": {
                    "items": [
                        {"global_id": "doi:10.7910/DVN/HZKNIR", "name": "Replication"}
                    ],
                    "total_count": 1,
                }
            }
        ),
        response(
            {
                "data": {
                    "latestVersion": {
                        "metadataBlocks": {
                            "citation": {
                                "fields": [
                                    {
                                        "typeName": "publication",
                                        "value": [
                                            {
                                                "publicationURL": {
                                                    "value": "https://doi.org/10.1093/qje/qjac017"
                                                }
                                            }
                                        ],
                                    }
                                ]
                            }
                        },
                        "files": [
                            {
                                "label": "main.do",
                                "directoryLabel": "scripts",
                                "dataFile": {"id": 1},
                            },
                            {"label": "figB13.xlsx", "dataFile": {"id": 2}},
                        ],
                    }
                }
            }
        ),
        response({"data": {"attributes": {}}}),
    ]
    rows = list(harvest.dataverse(session, "qje", 1))
    assert rows[0]["candidates"] == {"10.1093/qje/qjac017": "publication"}
    assert (
        harvest.rank(rows, {})["restricted_code_only"][0]["files"][0]["path"]
        == "scripts/main.do"
    )


def test_osf_nested_files():
    session = Mock()
    session.get.side_effect = [
        response(
            {
                "data": [{"id": "node", "attributes": {"title": "Replication"}}],
                "links": {},
            }
        ),
        response(
            {
                "data": [
                    {
                        "attributes": {"kind": "folder"},
                        "relationships": {
                            "files": {
                                "links": {
                                    "related": {
                                        "href": "https://api.osf.io/files/child/"
                                    }
                                }
                            }
                        },
                    }
                ],
                "links": {},
            }
        ),
        response(
            {
                "data": [
                    {
                        "attributes": {
                            "kind": "file",
                            "materialized_path": "/scripts/main.R",
                        },
                        "links": {"download": "https://osf.io/download/"},
                    }
                ],
                "links": {},
            }
        ),
        response({"data": [], "links": {}}),
    ]
    (row,) = harvest.osf(session, 1)
    assert row["files"][0]["path"] == "scripts/main.R"
