"""Deterministic shadow checks and independently shuffled controls."""

import math
from itertools import zip_longest
from unittest.mock import patch

import numpy as np
import pytest
from openpyxl import Workbook

from batch_scanner import worker
from batch_scanner.detectors import source_data_forensics_v9 as v
from scripts.rank_offset_queue import ranked, tier


def scan(*columns, names=(), sheet="Panel", transpose=False):
    paper = v.Paper()
    paper.begin("book")
    m = np.array(columns)
    if transpose:
        m = m.T
    data = {(j, 0): dict(enumerate(col, 1)) for j, col in enumerate(m, 1)}
    labels = {(j, 0): label for j, label in enumerate(names, 1)}
    ids = dict(enumerate(names, 1)) if transpose else {}
    with patch.object(v.v8.Paper, "sheet"):
        paper.sheet(
            "book",
            sheet,
            data,
            {} if transpose else labels,
            {},
            ids=ids,
            master=False,
            seeded=set(),
            xlsx=True,
        )
    return {h["rule"]: h for h in paper.results()}


def segment(x, index=1, sheet="P", start=1, ids=()):
    return v.Segment(sheet, "column", index, start, "", x, v.v8._precision(x), ids)


@pytest.mark.parametrize("transpose", [False, True])
def test_residue(transpose):
    x = np.random.default_rng(1).random(16)
    y = x + np.arange(len(x)) % 4
    assert scan(x, y, transpose=transpose)["fractional_carryover"]["matched"] == 16
    assert not scan(x[:7], y[:7], transpose=transpose)
    assert not scan(x, x + 1, transpose=transpose)


def test_modes_and_corroboration():
    x = np.random.default_rng(2).random(40).round(4)
    y = x + np.resize([0.11, 0.32, 0.52], 40)
    assert scan(x, y)["offset_modes"]["float64_replay"] == 40
    assert not scan(x, x + np.resize([0.091, 0.0911], 40))
    assert not scan(x, x + np.resize([0.1, 0.2, 0.3, 0.4], 40))


def test_clipped_all_rows():
    x = np.random.default_rng(3).uniform(0, 10, 50)
    y = np.maximum(0, x - 3)
    assert scan(y, x)["zero_clipped_offset"]["positive"] == sum(y > 0)
    y[np.argmin(x)] = 0.01
    assert not scan(x, y)


@pytest.mark.parametrize("key", ["ids", "vector", "none"])
def test_pool(key):
    rng = np.random.default_rng(4)
    segments = []
    for start, size in ((1, 5), (25, 19)):
        x = rng.random(size)
        sibling = rng.random(size)
        ids = tuple(f"s{j + start}" for j in range(size)) if key == "ids" else ()
        for name, delta in (("A", 0), ("B", 0.3)):
            segments.append(segment(x + delta, sheet=name, start=start, ids=ids))
            if key == "vector":
                segments.append(segment(sibling, 2, name, start))
    p = v.Paper()
    v.pooled(segments, p.emit)
    assert bool(p.results()) == (key != "none")
    if key != "none":
        assert p.results()[0]["n"] == 24


def test_windows():
    x = np.random.default_rng(5).random(54)
    a, b, c = [x[k : k + 50] - x[k] for k in (0, 2, 4)]
    assert scan(a, b, c)["rezeroed_windows"]["lags"] == [2, 4]
    assert not scan(a, b, c, sheet="rolling windows")
    assert not scan(a * 1e-11, b[::-1] * 1e-11, c * 1e-11)
    assert not scan(a * 1e-11, c * 1e-11, b * 1e-12)
    c[-3] += 0.1
    assert not scan(a, b, c)


@pytest.mark.parametrize("width", [3, 4, 5])
@pytest.mark.parametrize("transpose", [False, True])
def test_means(width, transpose):
    rng = np.random.default_rng(6)
    x = rng.random((width - 1, 10))
    y = x.mean(0)
    names = [f"Rep {i + 1}" for i in range(width)]
    assert (
        scan(*x, y, names=names, transpose=transpose)["replicate_equals_mean"]["width"]
        == width
    )
    assert not scan(*x, y, names=[*names[:-1], "pooled mean"], transpose=transpose)
    x[:, 6] = y[6]
    assert not scan(*x, y, names=names, transpose=transpose)


def test_tile_dilution_and_axis():
    x = np.tile([1.0, 3.0, 2.0, 6.0], 6)
    y = np.tile([0.1, 0.2], 12)
    assert (
        scan(x, y, names=["Signal", "SEM"])["short_period_tile"]["error_periods"][0][1][
            0
        ]
        == 2
    )
    assert not scan(np.tile([8.0, 4.0, 2.0, 1.0], 8))
    assert not scan(x, names=["Time"])
    assert not scan(x, names=["schedule"])


def test_grid_keyboard():
    rng = np.random.default_rng(7)
    x = (rng.integers(100, 500, 40) * 100 + np.arange(40) * 3) / 1000
    assert "arithmetic_grid" in scan(x)
    assert not scan(np.sort(x))
    assert not scan(x, names=["axis"])
    steps = np.concatenate([np.arange(6) * 0.003 + t for t in (0.1, 0.5, 0.2, 0.7)])
    y = rng.random(24)
    y[:3] = [0.112345, 0.223456, 0.334567]
    assert "keyboard_step_runs" in scan(steps, y)
    assert not scan(steps, y[::-1].round(3))


def test_permutations():
    rng = np.random.default_rng(8)
    x = rng.random(40)
    for _ in range(25):
        columns = [
            rng.permutation(c)
            for c in (
                x,
                x + np.arange(40) % 3,
                np.maximum(0, x - 0.3),
                np.tile([1.0, 3.0, 2.0, 6.0], 10),
            )
        ]
        assert not scan(*columns, names=["Rep 1", "Rep 2", "Rep 3", "Rep 4"])


def test_prng_replay_floor_and_peaks():
    z = np.random.default_rng(9).normal(size=80)
    y = np.maximum(-0.8, (z + 0.1).round(2))
    fit = v.replay(y, z, 0.01, -0.8)
    assert fit and fit["scale"] == pytest.approx(1, abs=0.01)
    y[np.argmax(y)] = -0.8
    assert not v.replay(y, z, 0.01, -0.8)
    assert [p["offset"] for p in v.peaks(segment(np.r_[z[:40], z[:40]]), z)] == [0, 40]


def test_extensions():
    z = np.random.RandomState(42).normal(size=72)
    y = z[60:].copy()
    y[[1, 5]] += 1
    p = v.Paper()
    legacy = [
        {
            "rule": "seeded_stream_affine",
            "method": "numpy RandomState normal",
            "seed": 42,
        }
    ]
    v.enrich([segment(z[:30]), segment(z[30:60], 2), segment(y, 3)], legacy, [], p.emit)
    hits = {h["match_mode"]: h for h in p.results()}
    assert hits["continuation"]["draw_offset"] == 30
    assert hits["two_deletions"]["outlier_rows"] == [2, 6]
    assert hits["two_deletions"]["T_local"] == 72 * math.comb(12, 2)
    assert (
        worker.scanner_name(hits["two_deletions"])
        == "batch_v8/chained_short_group_prng"
    )
    assert worker.scanner_name(hits["peak"]) == "batch_v6/seeded_stream_affine"
    p = v.Paper()
    v.enrich([segment(y)], legacy, [], p.emit)
    assert not p.results()


def test_ols_join_and_holdout():
    rng = np.random.default_rng(10)
    x, z = rng.normal(size=(2, 60))
    ids = tuple(map(str, range(60)))
    p = segment(x[::-1], ids=ids[::-1])
    target = segment(3 * x + 0.2 * z + 1, sheet="B", ids=ids)
    assert v.ols(target, [p], z)["held_out"] == 20
    target.x[-1] += 0.05
    assert not v.ols(target, [p], z)
    assert not v.ols(target, [p] * 6, z)


def test_worker_xml_and_formulas(tmp_path, monkeypatch):
    monkeypatch.setenv("BATCH_SCAN_MODE", "v9_rescan")
    assert worker.rescan_mode() and worker.fast_mode()
    xml = tmp_path / "article.xml"
    xml.write_text("<p>" + " ".join(f"seed={j}" for j in range(20)) + "</p>")
    assert v.seed_hints([xml]) == list(range(16))
    xml.write_text("<p>Random seed was set to 56789</p>")
    wb = Workbook()
    s = wb.active
    s.append(["Rep 1", "Rep 2", "Rep 3", "signal"])
    a, b = np.random.default_rng(11).random((2, 30))
    for i, (x, y, z) in enumerate(
        zip_longest(a, b, np.random.default_rng(56789).normal(size=30)), 2
    ):
        s.append([x, y, f"=AVERAGE(A{i}:B{i})", z])
    path = tmp_path / "measurements.xlsx"
    wb.save(path)
    hits = {worker.scanner_name(h): h for h in worker.scan(tmp_path)}
    assert "batch_v9/replicate_equals_mean" in hits
    lead = hits["batch_v6/seeded_stream_affine"]
    assert any(
        h["seed"] == 56789 and h["seed_disclosed"]
        for h in [lead, *lead.get("other_examples", [])]
    )
    assert not v.scan_paper([path], disclosed={path.name}, only=True, xml=[xml])


def test_reserved():
    hits = [{"rule": str(i)} for i in range(300)] + [{"rule": r} for r in v.V9_RULES]
    result = worker.reserved_leads(hits, {})
    assert len(result) == 256
    assert v.V9_RULES <= {h["rule"] for h in result}


def test_ranking():
    hit = {
        "kind": "decimal_tail",
        "a": ["A", "B", "cells"],
        "b": ["C", "D", "size"],
        "delta": 1,
        "q": 1e-5,
        "n": 30,
        "block_count": 2,
        "rows_a": [1, 30],
        "rows_b": [2, 31],
    }
    assert tier(hit) == 11
    assert tier(dict(hit, n=1001, block_count=13)) == 8
    for edit in (
        {"kind": "exact"},
        {"delta": 1e5},
        {"delta": 0.00001},
        {"b": ["C", "D", "delta Ct"]},
    ):
        assert tier({**hit, **edit}) == 0
    rows = [
        {
            "id": 1,
            "paper_id": "P",
            "evidence_json": dict(hit, kind="exact", other_examples=[hit]),
        }
    ]
    assert next(iter(ranked(rows, 8)))[:3] == (11, 1, "P")


def test_multiple_seed_peaks_and_exception():
    method = "Python random.uniform"
    a = v.sdf._prng_stream(method, 42, 60)
    b = v.sdf._prng_stream(method, 99, 60)
    b[0] -= 0.03
    p = v.Paper()
    v.enrich(
        [segment(np.r_[a, b])],
        [
            {
                "rule": "seeded_stream_affine",
                "method": method,
                "seed": 42,
                "column": ["P", "A", ""],
            }
        ],
        [],
        p.emit,
    )
    hits = {h["seed"]: h for h in p.results()}
    assert hits[42]["n"] == hits[99]["n"] == 60
    assert hits[99]["offset"] == 60
    assert hits[99]["outlier_rows"] == [61]


def test_sheet_bounds_and_cap():
    rng = np.random.default_rng(12)
    p = v.Paper()
    values = rng.random((65, 100))
    data = {(j, 0): dict(enumerate(x, 1)) for j, x in enumerate(values, 1)}
    data[1, 0].update(dict(enumerate(values[0], 4001)))
    with patch.object(v.v8.Paper, "sheet"):
        p.sheet(
            "book", "P", data, {}, {}, ids={}, master=False, seeded=set(), xlsx=True
        )
    assert p.remaining == 820
    assert len(p.segments) == 64 and all(len(s.x) == 100 for s in p.segments)
    assert p.drops["segments"]
    for rule in v.V9_RULES:
        for _ in range(300):
            p.emit(rule, None)
    assert len(p.results()) <= 256
    assert {h["rule"] for h in p.results()} == v.V9_RULES
