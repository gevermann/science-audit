"""Wave 29 acquisition boundaries, native PDF geometry and replay."""

import sqlite3
from collections import Counter

import cv2 as cv
import numpy as np
import pymupdf
import pytest

from tests import test_pdf_vector_roc_km_scatter_closure as plots
from tools.scanners import contagion_portfolio_hunter_v6 as hunt
from tools.scanners import pdf_vector_roc_km_scatter_closure_scanner as vector


def test_historical_exclusion_and_replay():
    if not (hunt.ROOT / "seeds.json").exists():
        pytest.skip("Requires the frozen local sweep")
    waves, old = hunt.history()
    assert list(map(len, waves)) == [15, 20, 25, 30, 35]
    assert len(old) == 125
    seeds = hunt.choose()
    assert set(seeds) == set(hunt.ranked_seeds())
    rows = hunt.engine.select(seeds)
    assert rows == hunt.h.engine.selected()
    assert len(rows) == 35
    forbidden = set().union(*(hunt.keys(a) for a in old.values()))
    pool = hunt.read(hunt.ROOT / "pool.json")
    excluded = set(hunt.engine.seen()["ids"])
    for s, lab in rows.items():
        ids = hunt.keys(pool["seeds"][s]["article"])
        assert s not in old and ids and not ids & forbidden
        forbidden.update(ids)
        assert 1 <= len(lab["accepted"]) <= 12
        assert not excluded.intersection(lab["accepted"])
        excluded.update(lab["accepted"])


def test_latest_review_only():
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
        create table findings(id integer,paper_id text);
        create table reviews(id integer,finding_id integer,verdict text,final_severity text);
        insert into findings values(1,'a'),(2,'b'),(3,'c');
        insert into reviews values(1,1,'confirmed','high'),(2,1,'rejected','high'),
          (3,2,'confirmed','critical'),(4,3,'confirmed','medium');
        """)
        assert hunt.confirmed(db) == {"b": [2]}


def test_article_ids_ignore_reference_list(tmp_path, monkeypatch):
    monkeypatch.setattr(hunt, "ROOT", tmp_path)
    monkeypatch.setattr(hunt, "search", lambda *_: ["111"])
    xml = b"""<PubmedArticleSet><PubmedArticle><PubmedData>
    <ArticleIdList><ArticleId IdType="pmc">PMC111</ArticleId><ArticleId IdType="doi">10/a</ArticleId></ArticleIdList>
    <ReferenceList><Reference><ArticleIdList><ArticleId IdType="pmc">PMC222</ArticleId></ArticleIdList></Reference></ReferenceList>
    </PubmedData></PubmedArticle></PubmedArticleSet>"""
    monkeypatch.setattr(hunt, "pubmed", lambda *a, **kw: xml)
    assert list(hunt.records("seed", {})) == ["PMC111"]


@pytest.mark.parametrize(
    ("kind", "draw"),
    [
        (
            "km_duplicate",
            lambda d: (plots.km(d), plots.km(d, label="Cohort beta", percent=True)),
        ),
        ("cloud", lambda d: plots.scatter(d, lambda x: 1 - x, "triangle")),
        ("roc_auc", lambda d: plots.roc(d, "AUC = 0.94")),
        (None, lambda d: plots.scatter(d, lambda x: x, "circle", seed=71)),
    ],
)
def test_vector_pdf_replay(tmp_path, monkeypatch, kind, draw):
    monkeypatch.setattr(hunt, "ROOT", tmp_path)
    xml = tmp_path / "paper.xml"
    xml.write_text("<article><body/></article>")
    monkeypatch.setattr(hunt.v, "xml", lambda *_: xml)
    with pymupdf.open() as doc:
        draw(doc)
        doc.save(xml.with_suffix(".pdf"))
    result = vector.scan(xml.with_suffix(".pdf"), xml)
    assert {r["type"] for r in result["hits"]} == ({kind} if kind else set())
    dst = tmp_path / "numeric" / "p.json"
    hunt.save(dst, {"curves": result})
    assert hunt.vector_recheck(("s", "p"))
    result["pages"] += 1
    hunt.save(dst, {"curves": result})
    assert not hunt.vector_recheck(("s", "p"))


def test_triage_keeps_modalities_separate():
    row = {
        "effects": [1],
        "regression": [],
        "diagnostic": [],
        "bounds": [],
        "metrics": [],
        "scatter": [1],
        "curves": {"hits": [1, 2]},
        "calibration": [{"review": True}, {}],
        "supplement": {"hits": [1]},
    }
    assert hunt.triage(row) == Counter(
        effects=1, scatter=1, curves=2, calibration=1, supplement=1
    )


def test_index_reuses_fractional_scale():
    im = np.random.default_rng(8).integers(0, 256, (2782, 709, 3), dtype=np.uint8)
    scale = 2400 / 2782
    expected = cv.resize(im, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    assert np.array_equal(hunt.index_scale(im), expected)
    assert not np.array_equal(
        hunt.index_scale(im), cv.resize(im, (612, 2400), interpolation=cv.INTER_AREA)
    )
