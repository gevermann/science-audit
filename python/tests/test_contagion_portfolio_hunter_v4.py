"""V4 control pairs and offline admission checks."""

from pathlib import Path

import cv2 as cv
import numpy as np
import pytest

from tests.test_blot_band_clone_v2 import film
from tests.test_contagion_portfolio_hunter import OID, article
from tests.test_facs_corpus_forensics import plot
from tests.test_intrapaper_multimodal_forensics_v2 import bright
from tests.test_within_panel_clonestamp_blot_splice_scanner import photo, strip
from tools.scanners import blot_cross_corpus_v3_scanner as blot
from tools.scanners import contagion_portfolio_hunter_v4 as hunter
from tools.scanners import facs_corpus_forensics_scanner as flow
from tools.scanners.intrapaper_multimodal_forensics_v2_scanner import Figure


def test_receipts():
    waves = hunter.prior()
    assert [len(set(w.values())) for w in waves] == [15, 20, 25]
    eligible = set(hunter.read(hunter.ROOT / "prior.json")["eligible"])
    for wave in waves:
        assert not eligible.intersection(wave)
    assert (
        len({hunter.ROOT, hunter.previous.ROOT, hunter.engine.W21, hunter.engine.W25})
        == 4
    )
    assert hunter.engine.ROOT == hunter.v.ROOT == hunter.ROOT


def test_teams():
    assert hunter.overlap(article(), article(org="Beta University"))
    assert hunter.overlap(article(oid=OID), article(given="A", oid=OID))
    assert hunter.overlap(
        article(co=["Ben", "Cara"]), article(given="Bob", co=["Ben", "Cara"])
    )
    assert not hunter.overlap(article(), article(given="Bob"))


@pytest.mark.parametrize(
    "change",
    [
        {"given": "A"},
        {"org": "Beta University"},
        {"city": "Oxford"},
        {"oid": "0000-0003-3308-4127"},
        {"org": "Beta University", "co": ["Ben", "Cara"]},
    ],
)
def test_homonym(change):
    assert not hunter.v.identify(
        article(oid=OID, co=["Ben", "Cara"]), article(**change)
    )


@pytest.mark.parametrize("oid,tier", [(OID, "orcid"), ("", "institution")])
def test_crossref(oid, tier):
    row = {
        "doi": "10.1/test",
        "links": hunter.v.identify(article(oid=OID), article(oid=oid)),
    }
    cr = {
        "DOI": row["doi"],
        "author": [{"given": "Alex", "family": "Lee", "ORCID": OID}],
    }
    assert hunter.engine.corroborate(row, cr)["tier"] == tier
    cr["author"][0]["ORCID"] = "0000-0003-3308-4127"
    assert not hunter.engine.corroborate(row, cr)


@pytest.mark.parametrize("kind", ["cell", "colony", "lane", "stamp"])
def test_clone_integration(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(hunter, "ROOT", tmp_path)
    cv.setNumThreads(1)
    a = strip()
    if kind == "lane":
        a[:, 120:160] = a[:, :40][:, ::-1]
    elif kind == "stamp":
        a[:16, 145:161] = a[:16, 2:18]
    else:
        a = photo(kind, "180")
    b = strip() if kind in ("lane", "stamp") else bright(701 + (kind == "cell"))
    for im, expected in [(a, True), (b, False)]:
        f = tmp_path / "papers/S/P/figure.png"
        f.parent.mkdir(exist_ok=True, parents=True)
        assert cv.imwrite(str(f), im)
        hits = hunter.clone_scan(f)["hits"]
        assert bool(hits) == expected
        for hit in hits:
            assert hunter.digest(Path(hit["overlay"])) == hit["sha"]
            assert hit["kind"] == {"lane": "W2a", "stamp": "W2b"}.get(kind, "W1")


@pytest.mark.parametrize("k", range(4))
def test_visual(k):
    cv.setNumThreads(1)
    a = bright(k + 3)
    for b, expected in [
        (np.rot90(a[:, ::-1], k)[20:220, 25:210], True),
        (bright(k + 101), False),
    ]:
        assert (
            bool(
                hunter.v.w.visual_pairs({"A": [Figure("a", a)], "B": [Figure("b", b)]})
            )
            == expected
        )


@pytest.mark.parametrize("k", range(3, 6))
def test_blot(k):
    a = film(k)
    for b, expected in [
        (cv.resize(a[::-1, ::-1], None, fx=1.12, fy=1), True),
        (film(k + 100), False),
    ]:
        strips = blot.film.extract(a, "A", "a") + blot.film.extract(b, "B", "b")
        assert bool(hunter.v.blots(strips)) == expected


@pytest.mark.parametrize("k", range(3))
def test_cloud(k, tmp_path):
    panels = []
    for pid, im in [
        ("A", plot(k)),
        ("B", plot(k, True, shift=(3, -4), jpeg=True)),
        ("C", plot(k + 50, True)),
    ]:
        path = tmp_path / (pid + ".png")
        assert cv.imwrite(str(path), im)
        (panel,) = flow.image_job({"path": str(path), "cue": True, "pmc": pid})
        panels.append(panel)
    assert [
        (r["source"], r["target"])
        for r in hunter.v.flows(panels, tmp_path)
        if r["distinctive"]
    ] == [(panels[0]["path"], panels[1]["path"])]


@pytest.mark.parametrize("bad", [False, True])
def test_clinical_dispatch(tmp_path, bad):
    from tests.test_calibration_nomogram_subgroup_closure_scanner import bins, table

    reg = table(
        "Logistic regression",
        ["Variable", "β", "OR"],
        [["X", ".693", "4.00" if bad else "2.00"]],
    )
    ml = table(
        "Classification",
        ["Precision", "Recall", "F1-score"],
        [["0.90", "0.80", "0.89" if bad else "0.85"]],
    )
    text = "Brier score was " + ("0.900" if bad else "0.143") + "."
    file = tmp_path / "PMC1.xml"
    file.write_text(
        f"<article><front><article-meta/></front><body><p>{text}</p>{bins()}{reg}{ml}</body></article>"
    )
    (tmp_path / "measurements.tsv").write_text("row\treading\n1\t2\n")
    result = hunter.engine.clinical(file)
    assert not result["supplement"]["errors"] and not result["supplement"]["hits"]
    assert [x["rule"] for x in result["calibration"] if x["review"]] == (
        ["C1.brier"] if bad else []
    )
    assert [x["rule"] for x in result["regression"]] == (["R1a"] if bad else [])
    assert [x["check"] for x in result["diagnostic"]] == (["M1.F1"] if bad else [])


def test_affiliation_alias():
    def institution(org, city="Binzhou", department="Breast Surgery", oid=OID):
        a = article(org=org, city=city, oid=oid)
        a["authors"][0]["aff"][0]["raw"] = f"Department of {department}, {org}, {city}"
        return a

    a = institution("Affiliated Hospital of Binzhou Medical University")
    b = "Binzhou Medical University Hospital"
    assert hunter.identify("PMC7519869", a, institution(b, oid=""))
    for change in [
        {"department": "Other"},
        {"city": "London"},
        {"oid": "0000-0003-3308-4127"},
    ]:
        assert not hunter.identify(
            "PMC7519869", a, institution(b, **({"oid": ""} | change))
        )


def test_cohort_exclusion():
    prior = hunter.prior()
    rows = hunter.engine.selected()
    assert set(rows) == set(hunter.SEEDS) and len(rows) == 30
    articles = {s: hunter.seed(s) for s in rows}
    for wave in prior:
        for p in set(wave.values()):
            old = hunter.seed(p)
            assert not any(hunter.overlap(a, old) for a in articles.values())
    assert all(r["confirmed"] and r["accepted"] for r in rows.values())
    ids = [p for r in rows.values() for p in r["accepted"]]
    assert len(ids) == len(set(ids)) >= 260
    assert not set(ids).intersection(hunter.read(hunter.ROOT / "seen.json")["seen"])
