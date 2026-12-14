"""Synthetic controls. No database access, reference download or live discovery."""

import cv2 as cv
import numpy as np
import pytest

from tests.test_blot_band_clone_v2 import film
from tests.test_contagion_portfolio_hunter import OID, article
from tests.test_facs_corpus_forensics import plot
from tests.test_intrapaper_multimodal_forensics_v2 import bright
from tools.scanners import blot_cross_corpus_v3_scanner as blot
from tools.scanners import contagion_portfolio_hunter_v2 as v
from tools.scanners import facs_corpus_forensics_scanner as flow
from tools.scanners.intrapaper_multimodal_forensics_v2_scanner import Figure


@pytest.mark.parametrize(
    "changes,basis",
    [
        ({"given": "A", "oid": OID, "org": "Beta University"}, "orcid"),
        ({"org": "The Alpha University"}, "institution"),
        ({"given": "A"}, None),
        ({"given": "Alice", "co": ("Ben", "Cara")}, None),
        ({"org": "Beta University", "co": ("Ben", "Cara")}, None),
        ({"city": "Oxford"}, None),
        ({"oid": "0000-0003-3308-4127"}, None),
        ({"city": "Oxford", "co": ("Ben", "Cara")}, "coauthors"),
    ],
)
def test_identity(changes, basis):
    links = v.identify(article(oid=OID, co=("Ben", "Cara")), article(**changes))
    assert [l["basis"] for l in links] == ([basis] if basis else [])


@pytest.mark.parametrize("k", range(4))
def test_microscopy(k):
    cv.setNumThreads(1)
    a = bright(k + 3)
    b = np.rot90(a[:, ::-1], k)[20:220, 25:210]
    b = cv.resize(b[:, :, ::-1], None, fx=1.1, fy=1.1)
    for other, expected in [(b, True), (bright(100 + k), False)]:
        hits = v.w.visual_pairs({"A": [Figure("a", a)], "B": [Figure("b", other)]})
        assert bool(hits) == expected


@pytest.mark.parametrize("k", range(3, 7))
def test_blot(k):
    a = film(k)
    b = cv.convertScaleAbs(
        cv.resize(a[:, ::-1], None, fx=1.12, fy=1.0), alpha=0.86, beta=15
    )
    for other, expected in [(b, True), (film(100 + k), False)]:
        strips = blot.film.extract(a, "A", "a") + blot.film.extract(other, "B", "b")
        assert len(strips) == 2
        assert bool(v.blots(strips)) == expected


@pytest.mark.parametrize("k", range(4))
def test_flow(k, tmp_path):
    def panel(pid, image):
        path = tmp_path / (pid + ".png")
        assert cv.imwrite(str(path), image)
        (a,) = flow.image_job({"path": str(path), "cue": True, "pmc": pid})
        return a

    a = panel("a", plot(k))
    b = panel("b", plot(k, True, shift=(3, -4), jpeg=True))
    c = panel("c", plot(k + 50, True))
    hits = v.flows([a, b, c], tmp_path)
    assert [(x["source"], x["target"]) for x in hits if x["distinctive"]] == [
        (a["path"], b["path"])
    ]


@pytest.mark.parametrize(
    "label", ["Schematic of the protocol", "Study workflow diagram", "shared control"]
)
def test_legitimate_illustrations(label):
    a = bright(10)
    assert v.w.visual_pairs(
        {"A": [Figure("a", a, label)], "B": [Figure("b", a, label)]}
    )
    assert not v.experimental_context(label, label)
    assert v.experimental_context("moderate staining", "weak staining")


def record(pid, cite=False, table=False):
    citation = "<ref><pub-id>10.1234/a</pub-id></ref>" if cite else ""
    rows = "".join(
        f"<tr><td>Outcome {i}</td><td>{i + 1}.23 ± {i + 2}.72</td></tr>"
        for i in range(8)
    )
    data = (
        f"<table-wrap><caption>Baseline cohort</caption><table><tbody>{rows}</tbody></table></table-wrap>"
        if table
        else ""
    )
    raw = f'<article><front><article-meta><article-id pub-id-type="doi">10.1234/{pid}</article-id><title-group><article-title>Report {pid}</article-title></title-group></article-meta></front><body><p>Shared protocol and methods text, temperature 20.1, duration 17.2</p>{data}</body><back>{citation}</back></article>'
    return v.article_features(v.parse(raw.encode()), pid)


def test_protocol_only():
    assert not v.independent_table_matches({p: record(p) for p in "ab"})


def test_cited_follow_up():
    records = {p: record(p, table=True) for p in "ab"}
    assert v.independent_table_matches(records)
    records["b"] = record("b", cite=True, table=True)
    assert v.table_pairs(records)["contexts"]["a-b"] == "citation"
    assert not v.independent_table_matches(records)


@pytest.mark.parametrize("ext,sep", [("csv", ","), ("tsv", "\t")])
def test_source_identity(tmp_path, ext, sep):
    from tools.scanners import signal_clone_scanner as sc

    paths = []
    for i in range(3):
        path = tmp_path / str(i) / ("data." + ext)
        path.parent.mkdir()
        values = np.random.default_rng(i // 2).normal(size=50)
        path.write_text(
            "row"
            + sep
            + "reading\n"
            + "".join(f"{j}{sep}{v}\n" for j, v in enumerate(values))
        )
        paths.append(path)
    entries = [(m, y) for p in paths for m, y in v.series(p) if m.header == "reading"]
    meta, ys = zip(*entries)
    index = sc.index_book(ys)
    index.sort(order="hash", kind="stable")
    matches = list(sc.block_matches(index, ys, meta))
    assert [(i, j, h["n"]) for i, j, h in matches] == [(0, 1, 50)]
    assert meta[0].ref() == "data." + ext + "!B2:B51"
