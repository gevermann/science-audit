"""End-to-end seed recovery, decoy calibration and benign workbook controls."""

import json
import math
from itertools import zip_longest
from unittest.mock import MagicMock

import numpy as np
import pytest
from batch_scanner import worker
from batch_scanner.detectors import source_data_forensics as sdf
from batch_scanner.detectors import source_data_forensics_v8 as v8
from openpyxl import Workbook


def _book(path, **sheets):
    wb = Workbook()
    for i, (name, columns) in enumerate(sheets.items()):
        ws = wb.active if not i else wb.create_sheet()
        ws.title = name
        ws.append(list(columns))
        for row in zip_longest(*columns.values()):
            ws.append(row)
    wb.save(path)
    return path


def _hits(path, rule):
    return [h for h in sdf.scan(path) if h["rule"] == rule]


def _score(hit):
    assert hit["B_raw"] >= 75
    assert hit["B_net"] == pytest.approx(hit["B_raw"] - math.log2(hit["T_local"] * 50_000_000))


def test_affine_headers_sign_and_transforms(tmp_path):
    z = np.random.default_rng(42).standard_normal(45)
    path = _book(
        tmp_path / "masked.xlsx",
        Data={
            "Fold change": 20 + 5 * z,
            "Ratio": 100 - 3 * z,
            "Normalized": np.exp(2 + z),
            "Score": (10 + z) ** 2,
            "Mean": np.sqrt(10 + z),
            "Dose": 1 / (10 + z),
            "Total": 1 / (1 + np.exp(-z)),
            "Index": z,
        },
    )
    hits = sdf.scan(path)
    affine = {h["column"][2]: h for h in hits if h["rule"] == "seeded_stream_affine"}
    assert {label: h["transform"] for label, h in affine.items()} == {
        "Fold change": "identity",
        "Ratio": "identity",
        "Normalized": "log",
        "Score": "sqrt",
        "Mean": "square",
        "Dose": "reciprocal",
        "Total": "logit",
    }
    assert {h["seed"] for h in affine.values()} == {42}
    assert affine["Ratio"]["scale"] == pytest.approx(-3, abs=1e-12)
    assert any(h["rule"] == "seeded_stream" and h["column"][2] == "Index" for h in hits)


@pytest.mark.parametrize(
    "method,seed",
    [
        ("numpy RandomState normal", 42),
        ("numpy Generator normal", 123),
        ("numpy/MATLAB uniform", 5489),
        ("R normal", 811),
        ("R uniform", 971),
        ("MATLAB normal", 0),
    ],
)
@pytest.mark.parametrize("shuffled", [True, False])
def test_multiset_rounding_and_permutation_penalty(tmp_path, method, seed, shuffled):
    z = sdf._prng_stream(method, seed, 40)
    x = np.round(30 - 5 * z, 3)
    x = np.random.default_rng(90001).permutation(x) if shuffled else np.sort(x)
    path = _book(tmp_path / "table.xlsx", Sheet={"Normalized": x})
    (hit,) = _hits(path, "order_invariant_prng")
    assert (hit["method"], hit["seed"]) == (method, seed)
    assert hit["scale"] == pytest.approx(-5, abs=0.002)
    _score(hit)
    assert hit["B_raw"] == pytest.approx(v8._bits(x, 0.001, hit["matched"]) - math.log2(math.factorial(40)))
    assert np.allclose(x, hit["predicted"], atol=0.00055, rtol=0)


def _short(layout, seed=42):
    rng = np.random.default_rng(seed)
    if layout == "row_major":
        z = rng.normal(size=(6, 6)).T
    elif layout == "sequential":
        z = rng.normal(size=(6, 6))
    else:
        z = [
            np.random.default_rng(seed + (i if layout == "incremented_seed" else 0)).normal(size=6)
            for i in range(6)
        ]
    return {f"Group {i}": np.round(10 + i + (-1) ** i * (2 + i) * u, 2) for i, u in enumerate(z)}


@pytest.mark.parametrize("layout", ["sequential", "row_major", "reseeded", "incremented_seed"])
def test_short_groups_and_edit_localization(tmp_path, layout):
    data = _short(layout)
    data["Group 3"][2] += 10
    path = _book(tmp_path / "table.xlsx", Observations=data)
    (hit,) = _hits(path, "chained_short_group_prng")
    assert (hit["layout"], hit["seed"]) == (layout, 42)
    assert hit["stride"] == (6 if layout == "row_major" else 1)
    assert len(hit["groups"]) == 6
    assert hit["groups"][3]["outlier_rows"] == [4]
    assert sum(g["matched"] for g in hit["groups"]) == 35
    assert hit["B_raw"] == pytest.approx(sum(g["bits"] for g in hit["groups"]))
    _score(hit)


def test_paper_scope_initial_offset_discarded_draws_and_variable_lengths(tmp_path):
    z = np.random.RandomState(7).standard_normal(100)
    paths = [
        _book(tmp_path / "a.xlsx", First={"Score": np.round(5 + z[3:8], 2)}),
        _book(
            tmp_path / "b.xlsx",
            Next={"Ratio": np.round(10 + 2 * z[13:20], 2)},
            Last={"Response": np.round(20 + 3 * z[20:26], 2)},
        ),
    ]
    assert not _hits(paths[0], "chained_short_group_prng")
    (hit,) = [h for h in sdf.scan_paper(paths) if h["rule"] == "chained_short_group_prng"]
    assert [g["offset"] for g in hit["groups"]] == [3, 13, 20]
    assert [g["asset"] for g in hit["groups"]] == ["a.xlsx", "b.xlsx", "b.xlsx"]
    _score(hit)


def test_short_low_evidence_and_single_group_do_not_fire(tmp_path):
    data = _short("sequential")
    path = _book(tmp_path / "weak.xlsx", Data={k: x[:5] for k, x in list(data.items())[:1]})
    assert not _hits(path, "chained_short_group_prng")
    z = np.random.default_rng(42).normal(size=(2, 5)).round(2)
    path = _book(path, Data={"A": z[0], "B": z[1]})
    assert not _hits(path, "chained_short_group_prng")


def test_volatile_formulas_without_caches_and_randomization_helpers(tmp_path):
    formulas = [
        "=NORM.INV(RAND(),12,2)",
        "=RAND()",
        "=RANDBETWEEN(1,8)",
        "=_xlfn.RANDARRAY(2,3)",
        "=NORMINV(RAND(),1,2)",
        "=LOGNORM.INV(RAND(),1,2)",
    ]
    path = _book(
        tmp_path / "draws.xlsx",
        Measurements={
            **{f"Measure {i}": [expr] for i, expr in enumerate(formulas)},
            "Random order": ["=RAND()"],
            "Key": ["=RAND()"],
            "Rank": ["=RANK(H2,H2:H20)"],
            "Comment": ['="RAND()"'],
            "Allocation": ["=RAND()"],
        },
        Simulation={"Raw": ["=RAND()"]},
    )
    hits = _hits(path, "volatile_rand_formula")
    assert {h["formula"] for h in hits} == set(formulas)
    assert len(hits) == len(formulas)
    assert all(h["rows"] == [2] for h in hits)


@pytest.mark.parametrize("a,w", [(0, 1), (5, 10), (-10, 20), (0, 100)])
def test_unknown_r_lattice(tmp_path, a, w):
    u = sdf.r_draws(1654987912, 48)[0]
    path = _book(tmp_path / "measurements.xlsx", Tissue={"Intensity": a + w * u})
    (hit,) = _hits(path, "unseeded_lattice_2m32")
    x = a + w * u
    assert hit["matched"] == np.count_nonzero(x != x.astype("f").astype(float))
    assert (hit["lower"], hit["upper"]) == (a, a + w)
    _score(hit)


def test_float32_counts_adc_and_standardization_controls(tmp_path):
    rng = np.random.default_rng(1392839123)
    x = rng.normal(50, 8, 60)
    path = _book(
        tmp_path / "assay.xlsx",
        Assay={
            "Instrument": rng.random(60).astype("f").astype(float),
            "ADC": rng.integers(0, 2**26, 60) * 2.0**-26,
            "Counts": rng.poisson(12, 60),
            "Biological": x,
            "z-score": (x - x.mean()) / x.std(),
            "Time": np.arange(60) * 0.01,
            "Wavelength": np.linspace(1, 100, 60),
            "2theta": np.linspace(10, 20, 60),
            "Short decimal": rng.random(60).round(6),
        },
    )
    assert not [
        h for h in sdf.scan(path) if h["rule"] in v8.V8_RULES | {"seeded_stream_affine", "seeded_stream"}
    ]


@pytest.mark.parametrize(
    "shift,kind",
    [
        (0, "exact"),
        (2000, "decimal_tail"),
        (-500, "decimal_tail"),
        (4, "decimal_tail"),
        (2.98763, "first_difference"),
    ],
)
def test_lagged_splice(tmp_path, shift, kind):
    rng = np.random.default_rng(47474747)
    a, b = rng.normal(size=(2, 70)).round(5)
    b[28:53] = a[3:28] + shift
    path = _book(tmp_path / "splice.xlsx", First={"Trace": a}, Second={"Signal": b})
    (hit,) = _hits(path, "offset_clone_splice")
    assert hit["kind"] == kind and hit["delta"] == pytest.approx(shift)
    assert (hit["rows_a"], hit["rows_b"]) == ([5, 29], [30, 54])
    assert hit["n"] == 25 and hit["B_raw"] >= 60


def test_self_splice_and_shared_control_filters(tmp_path):
    rng = np.random.default_rng(45777111)
    x = rng.uniform(1, 5, 90)
    x[40:60] = x[:20]
    y = rng.normal(size=90)
    ids = [f"Patient {i}" for i in range(90)]
    path = _book(
        tmp_path / "source.xlsx",
        A={"ID": ids, "Trace": x, "Reference": y, "wavenumber": y + 5},
        B={"ID": ids, "Reference": y, "m/z": y + 7},
    )
    (hit,) = _hits(path, "offset_clone_splice")
    assert hit["a"] == hit["b"] and hit["n"] == 20


def test_disclosed_simulation_sheet_and_caption(tmp_path):
    data = {"Score": np.random.default_rng(42).normal(size=30), "Value": ["=RAND()"]}
    path = _book(tmp_path / "example.xlsx", **{"Simulated measurements": data})
    assert not sdf.scan(path)
    wb = Workbook()
    wb.active.append(["Monte Carlo simulation of assay values"])
    wb.active.append(["Response"])
    for x in data["Score"]:
        wb.active.append([x])
    wb.save(path)
    assert not sdf.scan(path)


def test_worker_modes_paper_boundary_and_v8_lease(tmp_path, monkeypatch):
    data = list(_short("sequential").items())
    _book(tmp_path / "a.xlsx", A=dict(data[:1]))
    _book(tmp_path / "b.xlsx", B=dict(data[1:]), C={"Readout": ["=RAND()"]})
    monkeypatch.setattr(worker, "rust", lambda *args, **kwargs: [])
    for mode in ("normal", "v8_rescan", "v7_rescan"):
        monkeypatch.setenv("BATCH_SCAN_MODE", mode)
        hits = worker.scan(tmp_path)
        json.dumps(hits, allow_nan=False)
        expected = {"batch_v8/chained_short_group_prng", "batch_v8/volatile_rand_formula"}
        assert {worker.scanner_name(h) for h in hits} == (set() if mode == "v7_rescan" else expected)
        if mode == "v8_rescan":
            assert worker.rescan_mode() and worker.fast_mode() and worker.v8_rescan_mode()
            assert len(next(h for h in hits if h["rule"] == "chained_short_group_prng")["groups"]) == 6
            db = MagicMock()
            db.execute.return_value.rowcount = 1
            worker.claim(db, "job", 1, "all")
            assert "v8_claimed" in db.execute.call_args.args[0]
            worker.finish(db, {"pmcid": "PMC1", "lease": "test", "rescan_kind": "v8"}, [], None)
            assert "v8_done" in db.execute.call_args.args[0]


def test_decoy_seed_calibration(tmp_path, monkeypatch):
    """Use identical generators, lookup and verification with unrelated seeds."""
    rng = np.random.default_rng(20161216)
    seeds = tuple(map(int, rng.choice(10**9, 40, replace=False) + 10**9))
    caches = [
        sdf.seeds,
        sdf.prefix_bank,
        sdf.affine_prng_bank,
        sdf._prefix_ranks,
        v8._anchor_index,
        v8._sorted_bank,
    ]
    for f in caches:
        f.cache_clear()
    monkeypatch.setattr(sdf, "PRNG_SEEDS", seeds)
    monkeypatch.setattr(sdf, "EXACT_SEEDS", seeds)
    try:
        assert {seed for _, seed in sdf.prefix_bank()[0]} == set(seeds)
        assert len(sdf.prefix_bank()[0]) == len(seeds) * len(sdf.PRNG_METHODS)
        # Positive sentinels ensure all searches actually use the decoy bank.
        sentinel = _book(
            tmp_path / "check.xlsx",
            Short=_short("row_major", seeds[0]),
            Long={
                "Raw": np.random.default_rng(seeds[1]).normal(size=30),
                "Ratio": 5 - np.random.default_rng(seeds[2]).normal(size=40),
                "Fold change": np.sort(np.random.default_rng(seeds[3]).normal(size=40)),
            },
        )
        rules = {"seeded_stream", "seeded_stream_affine", "order_invariant_prng", "chained_short_group_prng"}
        assert rules <= {h["rule"] for h in sdf.scan(sentinel)}
        for i in range(10):
            long, short = {}, {}
            for j in range(10):
                x = rng.lognormal(3, 0.2, 50) + rng.normal(0, 0.3, 50)
                long[f"Marker {j}"] = (np.sort(x) if j % 2 else x).round(2 + j % 4)
                short[f"Group {j}"] = rng.normal(12 + j, 2, 6).round(2)
            path = _book(tmp_path / f"null{i}.xlsx", Tissue=long, Plate=short)
            assert not [h for h in sdf.scan(path) if h["rule"] in rules | v8.V8_RULES]
    finally:
        for f in caches:
            f.cache_clear()


@pytest.mark.parametrize("layout", ["row_major", "sequential", "reseeded", "incremented_seed"])
def test_edited_first_group_recovers_from_second(tmp_path, layout):
    data = _short(layout)
    data["Group 0"][0] -= 7
    path = _book(tmp_path / "edited.xlsx", Sample=data)
    (hit,) = _hits(path, "chained_short_group_prng")
    assert hit["seed"] == 42 and hit["layout"] == layout
    assert len(hit["groups"]) == 6
    assert hit["groups"][0]["outlier_rows"] == [2]


def test_caption_disclosure_is_scoped_to_attachment(tmp_path, monkeypatch):
    monkeypatch.setenv("BATCH_SCAN_MODE", "v8_rescan")
    for name in ["0-model.xlsx", "1-measurement.xlsx"]:
        _book(tmp_path / name, Values={"Amplitude": ["=RAND()"]})
    (tmp_path / "paper.nxml").write_text(
        '<article xmlns:xlink="http://www.w3.org/1999/xlink">'
        "<supplementary-material><caption>Simulated data</caption>"
        '<media xlink:href="model.xlsx"/></supplementary-material></article>'
    )
    (hit,) = worker.scan(tmp_path)
    assert hit["asset"] == "1-measurement.xlsx" and "other_examples" not in hit


def test_bounded_table_sizes_and_wide_sheet(tmp_path):
    bank = sdf.prefix_bank()[1]
    tables = [
        bank,
        sdf.affine_prng_bank()[1],
        v8._sorted_bank(sdf.PREFIX_LENGTH),
        sdf._prefix_ranks(),
        *v8._anchor_index(),
    ]
    assert sum(t.nbytes for t in tables) < 64_000_000
    assert bank.dtype == np.float32 and sdf.prefix_bank()[1] is bank
    path = _book(
        tmp_path / "wide.xlsx",
        Study={**{f"Empty {j}": [] for j in range(255)}, "Visible": ["=RAND()"], "Beyond cap": ["=RAND()"]},
    )
    (hit,) = _hits(path, "volatile_rand_formula")
    assert hit["column"][2] == "Visible"


def test_shifted_axes_counts_and_regular_grids_are_not_splices(tmp_path):
    rng = np.random.default_rng(1865231587)
    y = rng.normal(2, 0.3, 40)
    samples = {
        "wavenumber": y,
        "wavelength": y + 4,
        "Time": y - 5,
        "2theta": y + 2,
        "m/z": y - 20,
        "Readout": np.arange(40) * 0.0001234,
        "Counts": rng.poisson(30, 40),
        "Low entropy": np.tile([1.12345, 2.12345, 8.12345, 0.12345], 10),
    }
    path = _book(tmp_path / "instrument.xlsx", A=samples, B={k: [None, None, *v] for k, v in samples.items()})
    assert not _hits(path, "offset_clone_splice")


def test_unknown_seed_uniform_and_float32_mixed_precision(tmp_path):
    rng = np.random.default_rng(1726157364)
    x = rng.random(50).astype("f").astype(float)
    x[:4] = sdf.r_draws(1872614735, 4)[0]
    path = _book(tmp_path / "mixed.xlsx", Readout={"Signal": x})
    assert not _hits(path, "unseeded_lattice_2m32")


def test_chain_excludes_out_of_range_centers_and_grids(tmp_path):
    # Seed 44's six normal draws are all positive. The fitted center is below
    # every observed value, so that group cannot contribute to the bits bar.
    path = _book(tmp_path / "controls.xlsx", Data=_short("incremented_seed"))
    (hit,) = _hits(path, "chained_short_group_prng")
    assert hit["groups"][2]["bits"] == 0
    assert hit["groups"][2]["seed"] == 44
    assert v8._grid(np.geomspace(0.01, 100, 10))
    assert v8._grid(np.arange(6, dtype=float))


def test_v81_dedup_identical_workbooks(tmp_path):
    """Byte-identical NIHMS vs publisher workbooks must not produce cross-book clone hits."""
    a = tmp_path / "0-nihms-supp.xlsx"
    b = tmp_path / "pub0-springer-supp.xlsx"
    rng = np.random.default_rng(77)
    vals = (rng.normal(50.0, 12.0, size=25)).round(4).tolist()
    _book(a, Sheet1={"Measurement": vals})
    b.write_bytes(a.read_bytes())
    hits = [h for h in sdf.scan_paper([a, b]) if h["rule"] == "offset_clone_splice"]
    assert hits == []


def test_v81_lattice_rejects_float32_percentages(tmp_path):
    """Float32 fractions multiplied by 100 (e.g. coverage %) must not fire unseeded_lattice_2m32."""
    rng = np.random.default_rng(99)
    fracs = rng.uniform(0.01, 0.99, size=40).astype(np.float32).astype(float)
    pcts = fracs * 100.0
    col = v8.Column("book.xlsx", ["Sheet1", "A", "Coverage (95%)"], list(range(2, 42)), pcts, v8._precision(pcts))
    assert v8._lattice(col) is None


def test_v81_volatile_rand_ignores_xvalue_jitter(tmp_path):
    """Horizontal scatter-plot jitter formulas under Xvalue/jitter headers are suppressed."""
    path = tmp_path / "jitter.xlsx"
    _book(
        path,
        Figure1={
            "Xvalue": ["=0.68+RAND()/10"] * 19,
            "Signal": [float(i) * 1.37 for i in range(1, 20)],
        },
    )
    hits = [h for h in sdf.scan_paper([path]) if h["rule"] == "volatile_rand_formula"]
    assert hits == []


def test_v82_chained_prng_rejects_repeated_schedules_and_shifted_copies(tmp_path):
    """Repeated monotonic schedules or constant-shifted copies must not chain under reseeded layout."""
    # Exact monotonic sampling schedule that previously matched seed 290 across 6 copies (#53950).
    sched = [0.0, 1.0, 3.0, 5.0, 7.0, 9.0]
    p1 = _book(tmp_path / "schedule.xlsx", Data={f"Day {i}": sched for i in range(6)})
    assert not _hits(p1, "chained_short_group_prng")

    # Constant-shifted copies of a single PRNG draw must not chain under reseeded layout (#54645).
    base = np.round(10.0 + 3.0 * np.random.default_rng(42).normal(size=6), 3)
    p2 = _book(tmp_path / "shifted.xlsx", Data={f"Host {i}": (base + 2.5 * i).tolist() for i in range(6)})
    assert not _hits(p2, "chained_short_group_prng")


def test_v82_lattice_rejects_excel_rounded_float32_pct_and_midpoints(tmp_path):
    """15-digit Excel-serialized float32 percentages and float32 midpoints must not fire unseeded_lattice_2m32."""
    rng = np.random.default_rng(2026)
    fracs = rng.uniform(0.05, 0.95, size=50).astype(np.float32).astype(float)
    pcts = np.array([float(f"{v * 100.0:.15g}") for v in fracs], dtype=float)
    col_pct = v8.Column("cov.xlsx", ["Supp", "D", "%Cov"], list(range(2, 52)), pcts, v8._precision(pcts))
    assert v8._lattice(col_pct) is None

    # Adjacent float32 midpoints (e.g. bootstrap/median of even-sized float32 sample, #53475/#54689).
    f1 = rng.uniform(0.5, 0.99, size=50).astype(np.float32)
    f2 = np.nextafter(f1, np.float32(1.0))
    mids = 0.5 * (f1.astype(float) + f2.astype(float))
    col_mid = v8.Column("boot.xlsx", ["Supp", "B", "CI_low"], list(range(2, 52)), mids, v8._precision(mids))
    assert v8._lattice(col_mid) is None

