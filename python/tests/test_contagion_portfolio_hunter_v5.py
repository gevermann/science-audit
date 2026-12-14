"""Synthetic checks for Wave 28. No API calls or writes to audit.db."""

import sqlite3

import numpy as np
import pytest

from tools.scanners import contagion_portfolio_hunter_v5 as hunt


def article(given, family="Lee", orcid="", *, last=True, corresponding=False):
    return {
        "authors": [
            {
                "name": family + "|" + given,
                "given": given,
                "family": family,
                "orcid": orcid,
                "last": last,
                "corresponding": corresponding,
            }
        ]
    }


def test_latest_review_is_per_finding():
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
        create table findings(id integer,paper_id text);
        create table reviews(id integer,finding_id integer,verdict text,final_severity text);
        insert into findings values(1,'A'),(2,'B'),(3,'B'),(4,'C');
        insert into reviews values(1,1,'confirmed','high'),(2,1,'rejected','high'),
        (3,2,'confirmed','critical'),(4,3,'confirmed','high'),(5,4,'confirmed','low');
        """)
        assert hunt.confirmed(db) == {"B": [2, 3]}


def test_author_keys_include_correspondents_and_orcid():
    first = article("Márí-a", orcid="01")
    assert hunt.conflicts(first, article("MARIA", last=False, corresponding=True))
    assert hunt.conflicts(first, article("Mary", "Jones", "01"))
    assert not hunt.conflicts(first, article("Maria", last=False))
    assert not hunt.conflicts(first, article("Marie"))


def test_disjoint_selection_and_frozen_exclusions(monkeypatch, tmp_path):
    monkeypatch.setattr(hunt, "ROOT", tmp_path)
    seed = tmp_path / "seed.xml"
    seed.write_text("test")
    monkeypatch.setattr(hunt, "seed_xml", lambda s: seed)
    pool = {
        "prior": {"old": article("Maria")["authors"]},
        "seeds": {
            s: {"article": article(a), "findings": [1]}
            for s, a in zip("ABC", ["Li", "Li", "Maria"], strict=True)
        },
    }
    hunt.save(tmp_path / "pool.json", pool)
    hunt.save(tmp_path / "excluded.json", {"ids": ["seen"], "dois": ["old"]})
    rows = {
        "seen": {"doi": "1"},
        "also_seen": {"doi": "old"},
        "keep": {"doi": "2"},
        "repeat": {"doi": "2"},
    }
    monkeypatch.setattr(hunt, "roster", lambda: {"A": rows})
    assert list(hunt.select(["A"])["A"]["accepted"]) == ["keep"]
    for invalid in [["A", "B"], ["C"], ["A", "A"]]:
        with pytest.raises(AssertionError):
            hunt.select(invalid)


def test_query_uses_cached_training_and_reflection():
    data = np.random.default_rng(10).integers(0, 90, (800, 128), dtype=np.uint8)
    keys, sig = hunt.ix.fields.v2.binary_index(data, 16)
    picked = np.array([7, 131, 201, 602])
    queries = np.vstack([data[picked], hunt.ix.fields.v1.reflected(data[picked])])
    k, z = hunt.project(data, queries)
    np.testing.assert_array_equal(k[:, :4], keys[:, picked])
    np.testing.assert_array_equal(z[:4], sig[picked])
    post = np.sort(
        (keys[0].astype(np.uint64) << 32) | np.arange(len(data), dtype=np.uint64)
    )
    saved = data.copy()
    matches = hunt.probe(k[0], z, queries, post, sig, data)
    expected = [
        (i << 32) | (int(j) << 1) | int(i >= 4)
        for i, j in enumerate(np.tile(picked, 2))
    ]
    assert sorted(matches.tolist()) == expected
    np.testing.assert_array_equal(data, saved)
    np.testing.assert_array_equal(
        matches, hunt.probe(k[0], z, queries, post, sig, data)
    )
    assert not len(hunt.probe(k[0], z, queries, np.repeat(post, 13), sig, data))
    assert not len(hunt.probe(k[0], z, np.full_like(queries, 255), post, sig, data))


def test_shifted_rounded_series_and_axis_rejection():
    x = np.random.default_rng(41).normal(size=16)
    data = np.full((19, 2), np.nan)
    data[:16, 0] = x
    data[3:, 1] = x.round(2)
    assert hunt.book_series(data, ["a", "b"]) == [
        {"kind": "block", "precision": 2, "a": ["a", 0], "b": ["b", 3]}
    ]
    data[10, 1] = np.nan
    assert not hunt.book_series(data, ["a", "b"])
    axis = np.arange(32, dtype=float)
    assert not hunt.book_series(np.column_stack([axis, axis]), ["a", "b"])


def test_metric_must_be_unique_and_disagree():
    figures = [("A", "R² = 0.84 Q² = 0.35 HR=1.25 AUC of 0.80")]
    tables = [("T", "R2 = 0.85 Q2 = 0.52 HR=1.25 AUC of 0.78 AUC of 0.91")]
    assert [r["metric"] for r in hunt.metrics_disagreement(figures, tables)] == ["Q2"]


@pytest.mark.parametrize(
    ("rule", "proof", "cells", "valid"),
    [
        ("E1.containment", {"display": ["0.108", "0.602", "1.176"]}, [], True),
        ("E1.containment", {"display": ["0.6", "0.602", "1.176"]}, [], False),
        ("R1a", {}, [""] * 5 + ["4.87", "1.34"], True),
        ("R1a", {}, [""] * 5 + ["0.00", "1.00"], False),
        ("R2a", {}, ["AKI", "10", "3", "8"], True),
        ("R2a", {}, ["AKI", "11", "3", "8"], False),
        ("E2.mean", {"sizes": [200, 100, 100]}, ["BMI", "22.5", "27.1", "18.9"], True),
        ("E2.mean", {"sizes": [200, 100, 100]}, ["BMI", "23.1", "27.1", "18.9"], False),
        (
            "R2b.percent",
            {"display": ["37.05", "37.15"], "count": 251, "N": 372},
            [],
            True,
        ),
        (
            "R2b.percent",
            {"display": ["67.45", "67.55"], "count": 251, "N": 372},
            [],
            False,
        ),
    ],
)
def test_rounding_intervals(rule, proof, cells, valid):
    row = {"rule": rule, "proof": proof, "cells": cells, "source": {"cells": cells}}
    if valid:
        assert hunt.arithmetic(row)
    else:
        with pytest.raises(AssertionError):
            hunt.arithmetic(row)


def test_high_pass_affine_brightness_and_independent_control():
    a, b = np.random.default_rng(13).normal(size=(2, 60, 80))
    assert hunt.hp(a, 0.65 * a + 10) > 0.999
    assert abs(hunt.hp(a, b)) < 0.1


def test_replay_detects_changed_source(monkeypatch, tmp_path):
    monkeypatch.setattr(hunt, "ROOT", tmp_path)
    (tmp_path / "papers").mkdir()
    source = tmp_path / "papers" / "paper.pdf"
    source.write_bytes(b"pdf")
    baseline = hunt.manifest()
    (tmp_path / "unrelated").mkdir()
    (tmp_path / "unrelated" / "pool.json").write_text("{}")
    (tmp_path / "output.log").write_text("irrelevant")
    assert baseline == hunt.manifest()
    source.write_bytes(b"other")
    assert baseline != hunt.manifest()
