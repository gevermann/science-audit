"""Wave 32 regression, synthetic and offline receipt checks."""

import json
import sqlite3

import cv2 as cv
import numpy as np
import pytest

from tests import test_facs_scatter_constellation_forensics as flow
from tools.scanners import contagion_portfolio_hunter_v8 as hunt


def test_processed_only(tmp_path):
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
        create table papers(pmcid text);
        create table scanner_hits(paper_id text,evidence_json text);
        create table mission_queue(pmcid text);
        insert into papers values ('PMC1'),(null),('2');
        insert into scanner_hits values ('PMC3','PMC101'),('doi:PMC102','PMC103');
        insert into mission_queue values('PMC104');
        """)
        for name in (
            "papers/PMC4",
            "sweeps/w/PMC5",
            "sweeps/w/papers/PMC6/PMC7",
            "sweeps/w/xml",
            "sweeps/current/PMC105",
        ):
            (tmp_path / name).mkdir(parents=True)
        sweep = tmp_path / "sweeps/w"
        (sweep / "xml/PMC8.2.xml").write_text("<article/>")
        (sweep / "PMC9.pdf").write_bytes(b"%PDF")
        for file in [
            "esearch.json",
            "candidates.csv",
            "PMC106.json",
            "excluded.json",
            "PMC107.log",
            "raw-search.xml",
            "xml/PMC108.json",
        ]:
            (sweep / file).write_text(json.dumps(["PMC109", "PMC110"]))
        assert hunt.already_seen_pmcids(db, tmp_path, tmp_path / "sweeps/current") == {
            f"PMC{i}" for i in range(1, 10)
        }


def test_prior_disjointness():
    pool = hunt.prepare()
    old = hunt.read(hunt.prior.ROOT / "pool.json")
    forbidden = set().union(
        *(hunt.keys({"authors": a}) for a in old["prior"].values()),
        *(hunt.keys(old["seeds"][s]["article"]) for s in pool["active_v7"]),
    )
    assert len(old["prior"]) == 160 and len(pool["active_v7"]) == 7
    assert set(pool["rescued"]) == set(
        hunt.read(hunt.prior.ROOT / "receipt.json")["seeds"]
    ) - set(pool["active_v7"])
    assert len(pool["rescued"]) == 28 and len(pool["seeds"]) == 40
    for s, r in pool["seeds"].items():
        ids = hunt.keys(r["article"])
        assert ids and ids.isdisjoint(forbidden)
        forbidden.update(ids)
        assert len(hunt.read(hunt.ROOT / "selected" / f"{s}.json")["accepted"]) <= 12


def test_trend_is_not_row_p():
    rows = [["exposure", "1.4 (0.84-2.2)", "0.003"]]
    assert not hunt.table_closure(["", "HR (95% CI)", "P for trend"], rows)
    assert (
        hunt.table_closure(["", "HR (95% CI)", "P value"], rows)[0]["issue"] == "CI/P"
    )


def test_subset_cannot_have_more_positives():
    h = ["", "n", "Marker High", "Marker Low"]
    rows = [
        ["Grade", "", "", ""],
        ["A", "7", "4", "3"],
        ["Stage", "", "", ""],
        ["I", "10", "3", "7"],
    ]
    assert hunt.table_closure(h, rows)[0]["issue"] == "partition"
    rows[-1] = ["I", "10", "4", "6"]
    assert not hunt.table_closure(h, rows)


def test_synthetic_cross_paper_replay(tmp_path):
    rows = []
    for p, im in enumerate([flow.draw(1), flow.draw(1, color=(213, 10, 0))]):
        f = tmp_path / f"{p}.png"
        assert cv.imwrite(str(f), im)
        rows.append({"paper": str(p), "path": str(f)})
    result = hunt.suite.constellation(rows)
    assert result == hunt.suite.constellation(rows)
    assert any(h["scope"] == "cross" and h["raster"]["passed"] for h in result["hits"])


def test_shifted_source_series():
    rng = np.random.default_rng(15)
    data = rng.normal(size=(30, 2))
    assert not hunt.engine.book_series(data, ["a", "b"])
    data[5:25, 1] = np.round(data[:20, 0], 2)
    assert any(
        t["precision"] == 2 and t["a"][1] != t["b"][1]
        for t in hunt.engine.book_series(data, ["a", "b"])
    )


def test_eight_pillars(monkeypatch):
    calls = []

    def stub(obj, key):
        monkeypatch.setattr(obj, key, lambda *a: calls.append(key))

    for obj, names in (
        (hunt, ["visual", "closure", "paired", "recheck"]),
        (hunt.engine, ["within_all", "notices", "references"]),
        (hunt.suite, ["versions"]),
        (hunt.base, ["numeric", "books", "vectors"]),
    ):
        for name in names:
            stub(obj, name)
    monkeypatch.setattr(hunt.v, "batch", lambda fn, *args: calls.append(fn.__name__))
    monkeypatch.setattr(hunt.suite, "denominator_check", list)
    monkeypatch.setattr(hunt, "save", lambda *args: None)
    hunt.screen()
    assert calls == [
        "visual",
        "within_all",
        "specialized",
        "clouds",
        "numeric",
        "references",
        "books",
        "vectors",
        "closure",
        "notices",
        "versions",
        "paired",
        "recheck",
    ]


@pytest.mark.parametrize("pid", sorted(hunt.TABLES | hunt.VISUAL))
def test_dual_format(pid):
    evidence = hunt.read(hunt.ROOT / "verification" / pid / "evidence.json")
    assert hunt.verify(pid) == evidence
    if pid in hunt.VISUAL:
        assert min(x["residual"] for x in evidence["measurements"].values()) > 0.90
    else:
        assert evidence["pdf_text"] and evidence["xml_table"]["issues"]


def test_replay():
    assert hunt.replay() == hunt.replay()
    m = hunt.metrics()
    assert len(m["pillars"]) == 8
    assert m["pairs"] == m["siblings"] + m["sibling_pairs"]
    assert not any(
        "error" in r for r in hunt.read(hunt.ROOT / "paired/measurements.json")
    )
