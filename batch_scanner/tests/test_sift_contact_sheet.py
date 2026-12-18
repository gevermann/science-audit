"""Unit tests for scripts/sift_contact_sheet.py (offline, synthetic images)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import sift_contact_sheet as scs


def _identity_h(tx: float = 0.0, ty: float = 0.0) -> list[list[float]]:
    return [
        [1.0, 0.0, tx],
        [0.0, 1.0, ty],
        [0.0, 0.0, 1.0],
    ]


def _base_pair(**overrides) -> dict:
    pair = {
        "a": ["5-nihms12345f2.jpg", [40, 40, 160, 140]],
        "b": ["5-nihms12345f2.jpg", [260, 40, 160, 140]],
        "inliers": 42,
        "zncc": 0.88,
        "null": 0.04,
        "matrix": _identity_h(1.5, -1.0),
        "mirror": False,
        "channels": ["lightness", "lightness"],
    }
    pair.update(overrides)
    return pair


def _make_textured_panel(seed: int = 7, w: int = 160, h: int = 140) -> np.ndarray:
    """Create a realistic microscopy-like synthetic RGB patch with smooth blobs."""
    rng = np.random.default_rng(seed)
    base = np.full((h, w, 3), 24, dtype=np.uint8)
    for _ in range(35):
        cx = int(rng.integers(10, w - 10))
        cy = int(rng.integers(10, h - 10))
        rad = int(rng.integers(5, 18))
        color = (
            int(rng.integers(40, 140)),
            int(rng.integers(90, 230)),
            int(rng.integers(40, 180)),
        )
        cv2.circle(base, (cx, cy), rad, color, -1)
    return cv2.GaussianBlur(base, (5, 5), 1.2)


# ---------------------------------------------------------------------------
# Metadata & geometry pre-filters
# ---------------------------------------------------------------------------


def test_prefilter_accepts_valid_same_figure_cross_panel():
    ok, reason, info = scs.prefilter_pair(_base_pair())
    assert ok is True
    assert reason == "ok"
    assert info["same_figure"] is True
    assert info["inliers"] == 42
    assert info["priority"] > 0


def test_prefilter_prioritizes_cross_figure_over_same_figure():
    ok_same, _, info_same = scs.prefilter_pair(_base_pair())
    ok_cross, _, info_cross = scs.prefilter_pair(
        _base_pair(b=["7-nihms12345f4.jpg", [260, 40, 160, 140]])
    )
    assert ok_same and ok_cross
    assert info_cross["same_figure"] is False
    assert info_cross["priority"] > info_same["priority"]


@pytest.mark.parametrize(
    "overrides,expected_reason",
    [
        ({"inliers": 12}, "low_inliers"),
        ({"zncc": 0.50}, "low_stored_zncc"),
        ({"zncc": 0.72, "null": 0.45}, "high_null_periodic"),
        ({"a": ["1-fig1.jpg", [10, 10, 30, 30]]}, "tiny_box"),
        ({"a": ["1-fig1.jpg", [10, 10, 400, 50]]}, "extreme_aspect_ratio"),
        (
            {
                "a": ["1-fig1.jpg", [50, 50, 160, 140]],
                "b": ["1-fig1.jpg", [70, 60, 160, 140]],
            },
            "self_overlap",
        ),
        (
            {
                "a": ["1-fig1.jpg", [50, 50, 160, 140]],
                "b": ["1-fig1.jpg", [50, 50, 160, 140]],
            },
            "self_overlap",
        ),
        (
            {
                "a": ["1-table_1.jpg", [10, 10, 150, 150]],
                "b": ["2-table_2.jpg", [10, 10, 150, 150]],
            },
            "artifact_filename",
        ),
        (
            {"matrix": [[0.01, 0.0, 0.0], [0.0, 0.01, 0.0], [0.0, 0.0, 1.0]]},
            "bad_homography",
        ),
        (
            {"matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.02, 0.0, 1.0]]},
            "bad_homography",
        ),
        (
            {"matrix": _identity_h(500.0, 500.0)},
            "low_homography_overlap",
        ),
        (
            {
                "a": ["1-fig1.jpg", [40, 40, 160, 140]],
                "b": ["1-fig1.jpg", [220, 40, 160, 140]],
                "channels": ["R", "G"],
                "mirror": False,
                "matrix": _identity_h(0.5, -0.5),
            },
            "channel_merge_grid",
        ),
    ],
)
def test_prefilter_rejects_bad_candidates(overrides, expected_reason):
    ok, reason, _ = scs.prefilter_pair(_base_pair(**overrides))
    assert ok is False
    assert reason == expected_reason


def test_prefilter_rejects_low_hit_score():
    ok, reason, _ = scs.prefilter_pair(_base_pair(), min_score=0.80, hit_score=0.55)
    assert ok is False
    assert reason == "low_hit_score"


def test_select_best_pair_uses_other_examples_fallback():
    ev = _base_pair(inliers=10)  # top-level fails min_inliers=25
    ev["other_examples"] = [
        _base_pair(
            a=["2-fig1.jpg", [20, 20, 180, 160]],
            b=["5-fig4.jpg", [30, 30, 180, 160]],
            inliers=55,
            zncc=0.94,
        )
    ]
    best, reason = scs.select_best_pair(ev, min_inliers=25, min_score=0.70, hit_score=0.95)
    assert reason == "ok"
    assert best is not None
    assert best["asset_a"] == "fig1.jpg"
    assert best["asset_b"] == "fig4.jpg"
    assert best["inliers"] == 55


# ---------------------------------------------------------------------------
# Pixel quality & aligned ZNCC
# ---------------------------------------------------------------------------


def test_check_crop_quality_rejects_flat_and_blank():
    flat = np.full((120, 120, 3), 128, dtype=np.uint8)
    ok, reason = scs.check_crop_quality(flat)
    assert ok is False and reason == "flat_crop"

    blank = np.full((120, 120, 3), 255, dtype=np.uint8)
    blank[0:4, 0:4] = 0
    ok2, reason2 = scs.check_crop_quality(blank)
    assert ok2 is False and reason2 in ("flat_crop", "blank_crop")


def test_check_crop_quality_rejects_text_or_chart_panel():
    canvas = np.full((180, 240, 3), 255, dtype=np.uint8)
    # Draw axis lines + labels simulating a sparse chart/table
    cv2.line(canvas, (30, 150), (220, 150), (0, 0, 0), 2)
    cv2.line(canvas, (30, 20), (30, 150), (0, 0, 0), 2)
    for row_y in (40, 65, 90, 115):
        cv2.putText(canvas, "Ctrl  WT  KO  p<0.01", (40, row_y), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1)
    ok, reason = scs.check_crop_quality(canvas)
    assert ok is False
    assert reason in ("text_panel", "chart_or_table_lines", "sparse_line_art")


def test_check_crop_quality_accepts_textured_microscopy():
    panel = _make_textured_panel(seed=11)
    ok, reason = scs.check_crop_quality(panel)
    assert ok is True
    assert reason == "ok"


def test_compute_aligned_zncc_distinguishes_match_vs_nonmatch():
    panel_a = _make_textured_panel(seed=21, w=180, h=150)
    # Shifted copy of panel_a by (+4, -3) px
    M_shift = np.float32([[1, 0, -4], [0, 1, 3]])
    panel_b_match = cv2.warpAffine(panel_a, M_shift, (180, 150))
    # Homography mapping B -> A shifts by (+4, -3)
    H = _identity_h(4.0, -3.0)
    zncc_match, ov_match = scs.compute_aligned_zncc(panel_a, panel_b_match, H, fallback_sift=False)
    assert zncc_match > 0.90
    assert ov_match > 0.70

    panel_b_other = _make_textured_panel(seed=99, w=180, h=150)
    zncc_other, _ = scs.compute_aligned_zncc(panel_a, panel_b_other, _identity_h(), fallback_sift=False)
    assert zncc_other < 0.35


def test_extract_crop_bounds():
    img = _make_textured_panel(seed=5, w=200, h=200)
    assert scs.extract_crop(img, (10, 10, 100, 100)) is not None
    assert scs.extract_crop(img, (10, 10, 192, 192)) is not None  # minor 2px clamp
    assert scs.extract_crop(img, (10, 10, 400, 400)) is None  # wildly out of bounds


# ---------------------------------------------------------------------------
# Contact-sheet composition & manifest schema
# ---------------------------------------------------------------------------


def test_compose_contact_sheet_and_manifest_schema(tmp_path: Path):
    crops_dir = tmp_path / "crops"
    crops_dir.mkdir()

    entries = []
    for i in range(12):
        pa = _make_textured_panel(seed=100 + i, w=160, h=130)
        pb = _make_textured_panel(seed=100 + i, w=160, h=130)
        ca = crops_dir / f"hit_{1000 + i}_a.png"
        cb = crops_dir / f"hit_{1000 + i}_b.png"
        cv2.imwrite(str(ca), pa)
        cv2.imwrite(str(cb), pb)
        entries.append(
            {
                "hit_id": 1000 + i,
                "paper_id": f"PMC{7000000 + i}",
                "doi": f"10.1038/s41586-021-{i:05d}-x",
                "journal": "Nature" if i % 2 == 0 else "Nat Commun",
                "year": 2021,
                "citations": 250 - i * 10,
                "score": 0.95,
                "fig_a": f"fig{i + 1}.jpg",
                "fig_b": f"fig{i + 2}.jpg",
                "box_a": [10, 10, 160, 130],
                "box_b": [200, 10, 160, 130],
                "same_figure": False,
                "mirror": (i % 3 == 0),
                "channels": ["lightness", "lightness"],
                "sift_inliers": 30 + i * 3,
                "stored_zncc": 0.89,
                "stored_null_zncc": 0.03,
                "aligned_zncc": 0.92,
                "overlap_frac": 0.85,
                "priority_score": 12.5,
                "crop_a_path": str(ca),
                "crop_b_path": str(cb),
            }
        )

    sheet_path = tmp_path / "sheet_001.png"
    scs.compose_contact_sheet(entries, sheet_path, cols=3, sheet_index=1)
    assert sheet_path.is_file()

    with Image.open(sheet_path) as im:
        expected_w = scs.SHEET_PAD * 2 + 3 * scs.CELL_W + 2 * scs.CELL_GAP
        expected_h = scs.SHEET_PAD * 2 + 4 * scs.CELL_H + 3 * scs.CELL_GAP
        assert im.size == (expected_w, expected_h)
        arr = np.asarray(im)
        assert arr.std() > 20.0  # non-blank rendered content

    # Verify header format
    line1, line2 = scs.format_cell_header(entries[0])
    assert "Hit #1000" in line1
    assert "PMC7000000" in line1
    assert "250c" in line1
    assert "inl=30" in line2
    assert "zncc=0.92" in line2
    assert "fig1 vs fig2" in line2

    # Verify manifest schema
    cells = [
        {
            "sheet_index": 1,
            "sheet_path": str(sheet_path),
            "cell_index": idx,
            "row": idx // 3,
            "col": idx % 3,
            **e,
        }
        for idx, e in enumerate(entries)
    ]
    manifest = scs.build_manifest(
        params={"journal": "prestigious", "min_inliers": 25, "min_score": 0.70, "limit": 12},
        stats={"db_queried": 20, "prefilter_passed": 15, "surviving_pairs": 12, "sheets_written": 1},
        sheets=[{"sheet_index": 1, "sheet_path": str(sheet_path), "num_pairs": 12, "cells": cells}],
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2))
    loaded = json.loads(manifest_path.read_text())

    assert loaded["schema_version"] == 1
    assert len(loaded["sheets"]) == 1
    assert len(loaded["cells"]) == 12
    required_cell_keys = {
        "sheet_path",
        "cell_index",
        "row",
        "col",
        "hit_id",
        "paper_id",
        "doi",
        "journal",
        "citations",
        "crop_a_path",
        "crop_b_path",
        "sift_inliers",
        "aligned_zncc",
    }
    for cell in loaded["cells"]:
        assert required_cell_keys.issubset(cell.keys())


# ---------------------------------------------------------------------------
# V2 upgrades: channel_subset_merge, methods-journal filter, high_yield mode
# ---------------------------------------------------------------------------


def _make_fluorescence_panel(
    channels: tuple[str, ...],
    *,
    seed: int = 17,
    w: int = 160,
    h: int = 140,
    grayscale: bool = False,
    tint_scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> np.ndarray:
    """Create a dark-background (median < 40) synthetic fluorescence BGR crop."""
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), dtype=np.uint8)
    chan_map = {"B": 0, "G": 1, "R": 2}
    for _ in range(22):
        cx = int(rng.integers(12, w - 12))
        cy = int(rng.integers(12, h - 12))
        rad = int(rng.integers(5, 14))
        intensity = int(rng.integers(110, 235))
        if grayscale:
            color = (intensity, intensity, intensity)
        else:
            bgr = [0, 0, 0]
            for ch in channels:
                idx = chan_map[ch]
                bgr[idx] = min(255, int(round(intensity * tint_scale[idx])))
            color = tuple(bgr)
        cv2.circle(img, (cx, cy), rad, color, -1)
    return cv2.GaussianBlur(img, (5, 5), 1.0)


def _make_brightfield_ihc_panel(seed: int = 33, w: int = 160, h: int = 140) -> np.ndarray:
    """Create a brightfield IHC-like panel (light background > 180, brown/purple tissue)."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), (225, 228, 232), dtype=np.uint8)
    for _ in range(30):
        cx = int(rng.integers(10, w - 10))
        cy = int(rng.integers(10, h - 10))
        rad = int(rng.integers(5, 15))
        color = (int(rng.integers(60, 120)), int(rng.integers(90, 150)), int(rng.integers(130, 190)))
        cv2.circle(img, (cx, cy), rad, color, -1)
    return cv2.GaussianBlur(img, (5, 5), 1.0)


def test_channel_subset_merge_rejects_green_only_vs_green_dapi_merge():
    green_only = _make_fluorescence_panel(("G",), seed=42)
    green_dapi = _make_fluorescence_panel(("G", "B"), seed=42)

    rejected, reason = scs.detect_channel_subset_merge(
        green_only,
        green_dapi,
        same_figure=True,
        rotation=0.5,
        det=1.0,
    )
    assert rejected is True
    assert reason == "channel_subset_merge"


def test_channel_subset_merge_rejects_grayscale_vs_rgb_merge():
    gray_chan = _make_fluorescence_panel((), seed=42, grayscale=True)
    rgb_merge = _make_fluorescence_panel(("R", "G", "B"), seed=42, tint_scale=(0.5, 1.0, 0.8))

    rejected, reason = scs.detect_channel_subset_merge(
        gray_chan,
        rgb_merge,
        same_figure=True,
        rotation=1.0,
        det=1.0,
    )
    assert rejected is True
    assert reason == "channel_subset_merge"


def test_channel_subset_merge_allows_brightfield_ihc():
    ihc_a = _make_brightfield_ihc_panel(seed=51)
    ihc_b = _make_brightfield_ihc_panel(seed=51)

    rejected, reason = scs.detect_channel_subset_merge(
        ihc_a,
        ihc_b,
        same_figure=True,
        rotation=0.0,
        det=1.0,
        box_a=(20, 40, 160, 140),
        box_b=(220, 40, 160, 140),
        fig_height=1000,
    )
    assert rejected is False
    assert reason == "ok"


def test_channel_subset_merge_allows_cross_figure_fluorescence():
    green_only = _make_fluorescence_panel(("G",), seed=42)
    green_dapi = _make_fluorescence_panel(("G", "B"), seed=42)

    rejected, reason = scs.detect_channel_subset_merge(
        green_only,
        green_dapi,
        same_figure=False,
        rotation=0.0,
        det=1.0,
    )
    assert rejected is False
    assert reason == "ok"


def test_channel_subset_merge_allows_rotated_or_mirrored_fluorescence():
    green_only = _make_fluorescence_panel(("G",), seed=42)
    green_dapi = _make_fluorescence_panel(("G", "B"), seed=42)

    rej_rot, reason_rot = scs.detect_channel_subset_merge(
        green_only,
        green_dapi,
        same_figure=True,
        rotation=12.0,
        det=1.0,
    )
    assert rej_rot is False and reason_rot == "ok"

    rej_mir, reason_mir = scs.detect_channel_subset_merge(
        green_only,
        green_dapi,
        same_figure=True,
        rotation=0.0,
        det=-1.0,
    )
    assert rej_mir is False and reason_mir == "ok"


def test_channel_subset_merge_same_row_fluorescence_tint_flag():
    panel_a = _make_fluorescence_panel(("G", "B"), seed=77, tint_scale=(0.3, 1.0, 0.0))
    panel_b = _make_fluorescence_panel(("G", "B"), seed=77, tint_scale=(1.0, 0.4, 0.0))

    rej, reason = scs.detect_channel_subset_merge(
        panel_a,
        panel_b,
        same_figure=True,
        rotation=0.5,
        det=1.0,
        box_a=(40, 100, 160, 140),
        box_b=(240, 108, 160, 140),
        fig_height=1000,
        allow_same_row_fluorescence=False,
    )
    assert rej is True
    assert reason == "same_row_fluorescence"

    rej_allowed, reason_allowed = scs.detect_channel_subset_merge(
        panel_a,
        panel_b,
        same_figure=True,
        rotation=0.5,
        det=1.0,
        box_a=(40, 100, 160, 140),
        box_b=(240, 108, 160, 140),
        fig_height=1000,
        allow_same_row_fluorescence=True,
    )
    assert rej_allowed is False and reason_allowed == "ok"

    # Exact same-row copy-paste with identical channel ratios should NOT be rejected
    rej_copy, reason_copy = scs.detect_channel_subset_merge(
        panel_a,
        panel_a.copy(),
        same_figure=True,
        rotation=0.0,
        det=1.0,
        box_a=(40, 100, 160, 140),
        box_b=(240, 102, 160, 140),
        fig_height=1000,
        allow_same_row_fluorescence=False,
    )
    assert rej_copy is False and reason_copy == "ok"


@pytest.mark.parametrize(
    "journal,expected",
    [
        ("Nature Methods", True),
        ("Nat Methods", True),
        ("Nature Protocols", True),
        ("Nat Protoc.", True),
        ("Nature Biomedical Engineering", True),
        ("Nat Biomed Eng", True),
        ("BMC Bioinformatics", True),
        ("Bioinformatics", True),
        ("Nature", False),
        ("Nat Commun", False),
        ("Cell", False),
        ("Cancer Research", False),
    ],
)
def test_is_methods_journal_filtering(journal: str, expected: bool):
    assert scs.is_methods_journal(journal) is expected


def test_query_candidates_methods_exclusion_sql():
    captured: list[tuple[str, tuple]] = []

    class _FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params):
            captured.append((sql, params))

        def fetchall(self):
            return []

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

    scs.query_candidates(_FakeConn(), journal="prestigious", include_methods=False)
    sql_excl, params_excl = captured[-1]
    assert "NOT IN" in sql_excl
    assert "nature methods" in params_excl
    assert "nat methods" in params_excl
    assert "bioinformatics" in params_excl

    scs.query_candidates(_FakeConn(), journal="prestigious", include_methods=True)
    sql_incl, params_incl = captured[-1]
    assert "NOT IN" not in sql_incl
    assert "nature methods" not in params_incl


def test_high_yield_mode_prioritizes_transformed_and_cli_defaults():
    args = scs.parse_args([])
    assert args.mode == "high_yield"
    assert args.include_methods is False
    assert args.allow_same_row_fluorescence is False

    # Same-figure untransformed vs rotated (>5 deg)
    ok_base, _, info_base = scs.prefilter_pair(_base_pair(), mode="high_yield")
    theta = np.deg2rad(15.0)
    rot_h = [
        [float(np.cos(theta)), float(-np.sin(theta)), 10.0],
        [float(np.sin(theta)), float(np.cos(theta)), 10.0],
        [0.0, 0.0, 1.0],
    ]
    ok_rot, _, info_rot = scs.prefilter_pair(_base_pair(matrix=rot_h), mode="high_yield")
    assert ok_base and ok_rot
    assert info_rot["is_transformed"] is True
    assert info_rot["priority"] > info_base["priority"]
