"""Unit tests for batch_v6 broad source-data forensics and publisher enrichment."""

import os
import random
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
from openpyxl import Workbook

from batch_scanner.detectors import source_data_forensics as sdf
from batch_scanner.fetch import Package
from batch_scanner import worker


def _write_xlsx(path: Path, sheets_data: dict[str, list[list]]):
    wb = Workbook()
    first = True
    for name, rows in sheets_data.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        ws.title = name
        first = False
        for r in rows:
            ws.append(r)
    wb.save(path)


def test_seeded_stream_affine_catches_scaled_rounded_and_appended_prng(tmp_path):
    """Catches normal(mu, sd) rounded to integers appended partway down a real measurement column."""
    # 50 real-ish unseeded non-monotonic measurements followed by 80 rounded RS(42) draws
    rng_real = np.random.default_rng(777777)
    real_part = np.round(145.0 + 14.0 * rng_real.standard_normal(50), 3)
    fake_part = np.round(132.4 + 13.3 * np.random.RandomState(42).standard_normal(80))
    col_vals = list(real_part) + list(fake_part)

    # Second column: default_rng(123).normal(loc=55.5, scale=8.2) rounded to 3dp from row 0
    fake_rng = np.round(55.5 + 8.2 * np.random.default_rng(123).standard_normal(40), 3)

    # Third column: Python random.gauss(seed=7) shifted & scaled
    py_rng = random.Random(7)
    fake_py = [round(12.0 + 3.5 * py_rng.gauss(0.0, 1.0), 4) for _ in range(30)]

    # Fourth column: completely unseeded real data (should NOT trigger)
    clean_vals = list(np.round(80.0 + 9.0 * np.random.default_rng(987654321).standard_normal(100), 3))

    rows = [["Particle_A", "Particle_B", "Particle_C", "Clean_Control"]]
    max_len = max(len(col_vals), len(fake_rng), len(fake_py), len(clean_vals))
    for i in range(max_len):
        rows.append([
            float(col_vals[i]) if i < len(col_vals) else None,
            float(fake_rng[i]) if i < len(fake_rng) else None,
            float(fake_py[i]) if i < len(fake_py) else None,
            float(clean_vals[i]) if i < len(clean_vals) else None,
        ])
    xlsx = tmp_path / "prng_affine.xlsx"
    _write_xlsx(xlsx, {"Measurements": rows})

    hits = [h for h in sdf.scan(xlsx) if h["rule"] == "seeded_stream_affine"]
    by_col = {h["column"][2]: h for h in hits}
    assert "Particle A" in by_col
    assert by_col["Particle A"]["seed"] == 42
    assert by_col["Particle A"]["method"] == "numpy RandomState normal"
    assert by_col["Particle A"]["offset"] == 50
    assert by_col["Particle A"]["n"] >= 75

    assert "Particle B" in by_col
    assert by_col["Particle B"]["seed"] == 123
    assert by_col["Particle B"]["method"] == "numpy Generator normal"

    assert "Particle C" in by_col
    assert by_col["Particle C"]["seed"] == 7
    assert by_col["Particle C"]["method"] == "Python random.gauss"

    assert "Clean Control" not in by_col


def test_seeded_stream_affine_catches_r_and_matlab_and_jittered(tmp_path):
    """Catches R rnorm, MATLAB randn, and jittered long PRNG runs."""
    r_vals = np.round(25.0 + 4.0 * sdf.r_draws(17, 30)[1], 3)
    m_vals = np.round(500.0 + 45.0 * sdf.matlab_normal(9, 30), 2)
    # Long jittered RS(42) series (150 points + Gaussian jitter, r ~ 0.94)
    z42 = np.random.RandomState(42).standard_normal(150)
    jitter = np.random.default_rng(555555).normal(0, 2.5, 150)
    j_vals = np.round(97.0 + 7.2 * z42 + jitter)

    rows = [["R_Group", "MATLAB_Group", "Jittered_Group"]]
    for i in range(150):
        rows.append([
            float(r_vals[i]) if i < len(r_vals) else None,
            float(m_vals[i]) if i < len(m_vals) else None,
            float(j_vals[i]),
        ])
    xlsx = tmp_path / "prng_rm.xlsx"
    _write_xlsx(xlsx, {"Data": rows})

    hits = {h["column"][2]: h for h in sdf.scan(xlsx) if h["rule"] == "seeded_stream_affine"}
    assert hits["R Group"]["method"] == "R normal" and hits["R Group"]["seed"] == 17
    assert hits["MATLAB Group"]["method"] == "MATLAB normal" and hits["MATLAB Group"]["seed"] == 9
    assert hits["Jittered Group"]["seed"] == 42 and hits["Jittered Group"]["match_mode"] == "jittered_stream"


def test_partial_linear_pairs_catches_unequal_scale_shift_affine_and_ignores_benign(tmp_path):
    """Catches unequal-length scaled/shifted/affine columns while ignoring unit conversions and monotonic axes."""
    rng = np.random.default_rng(31415926)
    base = np.round(rng.uniform(200.0, 900.0, 100), 5)
    scaled_short = np.round(base[:84] * 2.39, 7)
    shifted_short = np.round(base[:70] + 17.45, 5)
    affine_same = np.round(base * 1.43 + 22.7, 6)

    # Benign sheet (separate base so it doesn't cross-pair with Mutant A/B/C)
    base_b = np.round(rng.uniform(50.0, 400.0, 100), 5)
    unit_ms = np.round(base_b[:80] * 1000.0, 5)   # pure x1000 unit factor
    kelvin = np.round(base_b[:80] + 273.15, 5)    # Kelvin shift
    norm_col = np.round(base_b[:80] * 2.39, 5)    # explicitly labeled "Normalized"
    mono_x = np.linspace(1.0, 100.0, 100)
    mono_y = mono_x[:80] * 2.39

    rows = [["Control_GFP", "Mutant_A", "Mutant_B", "Mutant_C"]]
    benign_rows = [["Base_Signal", "Unit_Copy", "Kelvin_Copy", "Normalized_GFP", "Mono_A", "Mono_B"]]
    for i in range(100):
        rows.append([
            float(base[i]),
            float(scaled_short[i]) if i < len(scaled_short) else None,
            float(shifted_short[i]) if i < len(shifted_short) else None,
            float(affine_same[i]),
        ])
        benign_rows.append([
            float(base_b[i]),
            float(unit_ms[i]) if i < len(unit_ms) else None,
            float(kelvin[i]) if i < len(kelvin) else None,
            float(norm_col[i]) if i < len(norm_col) else None,
            float(mono_x[i]),
            float(mono_y[i]) if i < len(mono_y) else None,
        ])
    xlsx = tmp_path / "partial_linear.xlsx"
    _write_xlsx(xlsx, {"GFP": rows, "Benign": benign_rows})

    hits = sdf.scan(xlsx)
    pairs = {(h["rule"], h["a"][2], h["b"][2]) for h in hits if h["rule"].startswith("partial_column_")}
    assert ("partial_column_scale", "Control GFP", "Mutant A") in pairs
    assert ("partial_column_shift", "Control GFP", "Mutant B") in pairs
    assert ("partial_column_affine", "Control GFP", "Mutant C") in pairs

    benign_hits = [h for h in hits if h["rule"].startswith("partial_column_") and h["a"][0] == "Benign"]
    assert benign_hits == []


def test_fetch_discovers_springer_elife_and_xml_books_and_enforces_host_allowlist(tmp_path):
    """Publisher discovery finds Springer/eLife/XML spreadsheet URLs and ignores untrusted hosts."""
    (tmp_path / "article.xml").write_text(
        '<article>'
        '<ext-link xlink:href="https://zenodo.org/records/12345/files/source_data.xlsx"/>'
        '<ext-link xlink:href="https://evil.example.com/payload.xlsx"/>'
        '</article>',
        encoding="utf-8",
    )
    pkg = Package(tmp_path)
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.content = b"<html>ok</html>"
    fake_resp.text = (
        '<a href="https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-026-10464-0/'
        'MediaObjects/41586_2026_10464_MOESM6_ESM.xlsx">Source Data</a>'
        '<a href="https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-026-10464-0/'
        'MediaObjects/41586_2026_10464_MOESM1_ESM.pdf">SI</a>'
    )
    pkg.session.get = MagicMock(return_value=fake_resp)

    urls = pkg._discover_publisher_book_urls({"doi": "10.1038/s41586-026-10464-0"})
    assert "https://zenodo.org/records/12345/files/source_data.xlsx" in urls
    assert any("41586_2026_10464_MOESM6_ESM.xlsx" in u for u in urls)
    assert not any("evil.example.com" in u for u in urls)
    assert not any(u.endswith(".pdf") for u in urls)


def test_worker_routes_v6_rules_and_rescan_mode(monkeypatch):
    assert worker.scanner_name({"rule": "seeded_stream_affine", "module": "source_data_v6"}) == "batch_v6/seeded_stream_affine"
    assert worker.scanner_name({"rule": "partial_column_scale", "module": "source_data_v6"}) == "batch_v6/partial_column_scale"
    monkeypatch.setenv("BATCH_SCAN_MODE", "v6_rescan")
    assert worker.rescan_mode() is True
    assert worker.v6_rescan_mode() is True
    assert worker.v5_rescan_mode() is False
