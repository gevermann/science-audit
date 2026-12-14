"""Offline control pairs for Wave 25 v3."""

import cv2 as cv
import numpy as np
import pytest

from tests.test_blot_band_clone_v2 import film
from tests.test_calibration_nomogram_subgroup_closure_scanner import bins, table
from tests.test_contagion_portfolio_hunter import OID, article
from tests.test_facs_corpus_forensics import plot
from tests.test_intrapaper_multimodal_forensics_v2 import bright
from tools.scanners import blot_cross_corpus_v3_scanner as blot
from tools.scanners import contagion_portfolio_hunter_v3 as hunter
from tools.scanners import facs_corpus_forensics_scanner as flow
from tools.scanners.intrapaper_multimodal_forensics_v2_scanner import Figure

v = hunter.v


def test_exclude_both_waves():
    a, b = hunter.prior()
    assert len(set(a.values())) == 15
    assert len(set(b.values())) == 20
    assert set(a).isdisjoint(b)
    assert not (set(a) | set(b)).intersection(hunter.eligible())
    assert hunter.previous.ROOT != v.ROOT
    assert hunter.overlap(article(), article(org="Other University"))
    assert hunter.overlap(article(oid=OID), article(oid=OID, given="A"))
    assert hunter.overlap(
        article(co=["Joan", "Andrew"]), article(given="Brad", co=["Joan", "Andrew"])
    )
    assert not hunter.overlap(article(), article(given="Brad"))


@pytest.mark.parametrize(
    "change",
    [
        {"given": "A"},
        {"org": "Elsewhere University"},
        {"oid": "0000-0003-3308-4127"},
        {"city": "London"},
        {"org": "Elsewhere University", "co": ["Ben", "Cara"]},
    ],
)
def test_homonyms(change):
    assert not v.identify(article(oid=OID, co=["Ben", "Cara"]), article(**change))


@pytest.mark.parametrize("oid,basis", [(OID, "orcid"), ("", "institution")])
def test_corroboration(oid, basis):
    links = v.identify(article(oid=oid), article(oid=OID))
    cr = {
        "DOI": "10.1/test",
        "author": [{"family": "Lee", "given": "Alex", "ORCID": OID}],
    }
    row = {"doi": cr["DOI"], "links": links}
    assert hunter.corroborate(row, cr)["tier"] == basis
    cr["author"][0]["ORCID"] = "0000-0003-3308-4127"
    assert not hunter.corroborate(row, cr)


@pytest.mark.parametrize("bad", [False, True])
def test_clinical_dispatch(tmp_path, bad):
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
    path = tmp_path / "PMC01.xml"
    path.write_text(
        f"<article><front><article-meta/></front><body><p>{text}</p>{bins()}{reg}{ml}</body></article>"
    )
    (tmp_path / "measurements.tsv").write_text("time\treading\n1\t2\n")
    result = hunter.clinical(path)
    assert result["files"] == ["measurements.tsv"]
    assert not result["supplement"]["hits"] and not result["supplement"]["errors"]
    assert [x["rule"] for x in result["calibration"] if x["review"]] == (
        ["C1.brier"] if bad else []
    )
    assert [x["rule"] for x in result["regression"]] == (["R1a"] if bad else [])
    assert [x["check"] for x in result["diagnostic"]] == (["M1.F1"] if bad else [])


@pytest.mark.parametrize("k", range(4))
def test_visual(k):
    cv.setNumThreads(1)
    a = bright(k + 3)
    b = cv.resize(np.rot90(a[:, ::-1], k)[20:220, 25:210, ::-1], None, fx=1.1, fy=1.1)
    for other, expected in [(b, True), (bright(100 + k), False)]:
        assert (
            bool(v.w.visual_pairs({"A": [Figure("a", a)], "B": [Figure("b", other)]}))
            == expected
        )


@pytest.mark.parametrize("k", range(3, 6))
def test_blot(k):
    a = film(k)
    b = cv.resize(a[::-1, ::-1], None, fx=1.12, fy=1)
    for other, expected in [(b, True), (film(100 + k), False)]:
        strips = blot.film.extract(a, "A", "a") + blot.film.extract(other, "B", "b")
        assert bool(v.blots(strips)) == expected


@pytest.mark.parametrize("k", range(3))
def test_flow(tmp_path, k):
    def panel(pid, im):
        path = tmp_path / (pid + ".png")
        assert cv.imwrite(str(path), im)
        (item,) = flow.image_job({"path": str(path), "cue": True, "pmc": pid})
        return item

    a = panel("A", plot(k))
    b = panel("B", plot(k, True, shift=(3, -4), jpeg=True))
    c = panel("C", plot(k + 50, True))
    assert [
        (x["source"], x["target"])
        for x in v.flows([a, b, c], tmp_path)
        if x["distinctive"]
    ] == [(a["path"], b["path"])]


def test_archived_vectors(tmp_path, monkeypatch):
    import zipfile

    from tools.scanners import signal_clone_scanner as sc

    s = "PMC1"
    monkeypatch.setattr(hunter, "ROOT", tmp_path)
    monkeypatch.setattr(v, "ROOT", tmp_path)
    monkeypatch.setattr(
        hunter, "selected", lambda: {s: {"accepted": {"PMC2": {}, "PMC3": {}}}}
    )
    for j, p in enumerate([s, "PMC2", "PMC3"]):
        folder = tmp_path / "papers" / s / p
        folder.mkdir(parents=True)
        (folder / f"{p}.xml").write_text("<article/>")
        with zipfile.ZipFile(folder / "measurements.zip", "w") as z:
            y = np.random.default_rng(j // 2).normal(size=42)
            z.writestr(
                "sub/table.csv",
                "row,reading\n" + "".join(f"{i},{z}\n" for i, z in enumerate(y)),
            )
    pairs = [
        (m, y)
        for f in hunter.extra_files(s)
        for m, y in v.series(f)
        if m.header == "reading"
    ]
    meta, ys = zip(*pairs)
    idx = sc.index_book(ys)
    idx.sort(order="hash", kind="stable")
    assert [
        (meta[i].paper, meta[j].paper, h["n"])
        for i, j, h in sc.block_matches(idx, ys, meta)
    ] == [("PMC1", "PMC2", 42)]
