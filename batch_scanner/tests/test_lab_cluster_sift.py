"""Cross-paper image triage controls. All inputs are local and synthetic."""

import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2 as cv
import numpy as np
import pytest

from batch_scanner import image_embeddings as emb
from scripts import run_lab_cluster_sift as lab


def fluorescence(seed):
    rng = np.random.default_rng(seed)
    plane = rng.integers(0, 12, (400, 400), dtype="B")
    for _ in range(550):
        p = rng.integers(0, 400, 2)
        radius = int(rng.integers(3, 11))
        cv.circle(plane, p, radius, int(rng.integers(45, 170)), -1)
        cv.circle(plane, p + 1, radius // 2, int(rng.integers(150, 225)), -1)
    plane = cv.GaussianBlur(plane, (5, 5), 1.1)
    return cv.merge((plane // 5, plane, plane // 8))


def label(im, text="DAPI"):
    im = im.copy()
    cv.putText(im, text, (22, 48), cv.FONT_HERSHEY_SIMPLEX, 1.6, (255,) * 3, 3)
    cv.line(
        im,
        (im.shape[1] - 100, im.shape[0] - 25),
        (im.shape[1] - 20, im.shape[0] - 25),
        (255,) * 3,
        4,
    )
    return im


def paper(pid, year=2018, citations=1):
    return {"pmcid": pid, "title": "Study " + pid, "year": year, "citations": citations}


def cluster(seed, *others):
    return {
        "author_id": "A1",
        "author_name": "Example",
        "seed_papers": [seed],
        "papers": [paper(seed), *others],
    }


def figure(tmp_path, name, image):
    path = tmp_path / name
    assert cv.imwrite(str(path), image)
    fig = lab.load_figure(
        path, emb.digest(path), emb.FeatureCache(tmp_path / "features")
    )
    assert fig is not None
    return fig


def match(tmp_path, first, second):
    c = cluster("PMC1", paper("PMC2"))
    figures = {
        "PMC1": [figure(tmp_path, "a.png", first)],
        "PMC2": [figure(tmp_path, "b.png", second)],
    }
    return lab.match_pair(c, *c["papers"], figures)


def test_identical_overlays_unrelated_specimens(tmp_path):
    a, b = (label(fluorescence(seed)) for seed in [11, 12])
    xy, bins, keep = emb.masked_sift_features(a)
    assert keep.dtype == np.uint8 and keep[375, 340] == 0
    assert keep[200, 200] == 255
    assert len(xy) == len(bins) > 100
    x, y = np.rint(xy).astype(int).T
    assert (keep[y, x] == 255).all()
    assert match(tmp_path, a, b) is None


def test_rotated_crop_with_changed_overlays(tmp_path):
    a = fluorescence(42)
    transform = cv.getRotationMatrix2D((200, 200), 27, 1.1)
    b = cv.warpAffine(a, transform, (400, 400))[65:345, 60:340]
    hit = match(tmp_path, label(a), label(b, "FITC"))
    assert hit["inliers"] > 100
    assert hit["zncc"] > 0.94 and hit["raw_zncc"] > 0.97
    assert hit["overlap_px"] > 10000
    assert hit["scale"] == pytest.approx(1 / 1.1, abs=0.01)
    assert hit["rotation_deg"] == pytest.approx(27, abs=0.5)
    assert hit["paper_a"] < hit["paper_b"]
    assert len(hit["fingerprint"]) == 64
    json.dumps(hit)


def test_sift_limit_and_blank_mask():
    gray = fluorescence(43)[:, :, 1]
    xy, bins = emb.sift_features(gray, 50)
    assert len(xy) > 0
    np.testing.assert_array_equal(bins, emb.sift_features(gray, limit=50)[1])
    xy, bins = emb.sift_features(gray, 50, mask=np.zeros_like(gray))
    assert xy.shape == (0, 2) and bins.shape == (0, 128)


def test_paper_pairs_unique_and_strictly_ordered(monkeypatch):
    c = cluster("PMC2", paper("PMC2"), paper("PMC1"))
    seen = set()
    pairs = list(lab.paper_pairs(c, seen))
    assert [(p["pmcid"], q["pmcid"]) for p, q in pairs] == [("PMC1", "PMC2")]
    assert not list(lab.paper_pairs(c, seen))
    only = cluster("PMC2", paper("PMC2"))
    assert not list(lab.paper_pairs(only, set()))
    verify = Mock()
    monkeypatch.setattr(lab, "verify", verify)
    with pytest.raises(ValueError):
        lab.match_pair(only, *only["papers"], {})
    verify.assert_not_called()


def test_identical_review_figure_skipped_and_best_only(monkeypatch):
    c = cluster("PMC1", paper("PMC2"))
    p, q = c["papers"]
    q["kind"] = "review-article"
    a = SimpleNamespace(sha="abc", path=Path("a.jpg"))
    b = SimpleNamespace(sha="def", path=Path("b.jpg"))
    verify = Mock(
        side_effect=[
            {"zncc": score, "inliers": 100, "overlap_px": 9999}
            for score in [0.93, 0.98]
        ]
    )
    monkeypatch.setattr(lab, "verify", verify)
    figures = {"PMC1": [a], "PMC2": [a]}
    assert lab.match_pair(c, p, q, figures) is None
    verify.assert_not_called()
    q["kind"] = "research-article"
    figures["PMC2"].append(b)
    hit = lab.match_pair(c, p, q, figures)
    assert hit["fig_b"] == "b.jpg" and hit["zncc"] == 0.98


def test_image_seed_priority_and_sibling_order():
    def group(seed, *siblings):
        return {
            "author_id": seed,
            "display_name": "Example",
            "seed_papers": [paper(seed)],
            "sibling_papers": list(siblings),
        }

    clusters = [
        group("PMC1", paper("PMC2", citations=500), paper("PMC3")),
        group(
            "PMC4",
            paper("PMC5"),
            paper("PMC6", citations=9),
            paper("PMID7", citations=1000),
            paper("PMC4", citations=50),
        ),
        group("PMC8", paper("PMC8"), paper("PMCbad")),
    ]
    info = {
        "PMC1": {"image": False, "critical": True},
        "PMC4": {"image": True, "critical": False},
        "PMC8": {"image": True, "critical": True},
    }
    ranked = lab.rank_clusters(clusters, info, maximum=2)
    assert [c["author_id"] for c in ranked] == ["PMC4", "PMC1"]
    assert [p["pmcid"] for p in ranked[0]["papers"]] == ["PMC4", "PMC6"]
    assert ranked[0]["rank"] == (True, 0, 3, 9)


def test_insert_locked_and_deduplicated():
    rows = {}
    calls = []

    def execute(sql, args=None):
        calls.append(sql)
        if args is None:
            assert "pg_advisory_xact_lock(99001)" in sql
            return
        assert "pg_advisory_xact_lock(99001)" in calls[0]
        assert "MAX(id)" in sql and "'new'" in sql and "WHERE NOT EXISTS" in sql
        assert "paper_id=%s AND scanner_name=%s" in sql
        assert "evidence_json->>'fingerprint'=%s" in sql
        pid, scanner, score, summary, evidence, *key = args
        assert key == [pid, scanner, evidence.obj["fingerprint"]]
        if tuple(key) in rows:
            return SimpleNamespace(rowcount=0)
        rows[tuple(key)] = score, summary, evidence.obj
        return SimpleNamespace(rowcount=1)

    db = Mock(execute=execute)
    hit = {
        "paper_a": "PMC1",
        "paper_b": "PMC2",
        "year_a": 2020,
        "year_b": 2017,
        "fig_a": "a",
        "fig_b": "b",
        "seed_papers": ["PMC1"],
        "zncc": 0.9986,
        "inliers": 100,
        "fingerprint": "abc",
    }
    other = dict(hit, seed_papers=[], fingerprint="xyz", zncc=0.9168)
    assert lab.insert_hits(db, [hit, hit, other]) == 2
    scanner = "batch_v10/lab_cross_paper_sift"
    score, summary, data = rows["PMC2", scanner, "abc"]
    assert score == 0.99 and data["other_paper_id"] == "PMC1"
    assert (
        summary
        == "Cross-paper lab image match with PMC1 (a vs b, ZNCC=0.999, 100 inliers)"
    )
    assert rows["PMC1", scanner, "xyz"][0] == 0.917


def test_cache_and_fetch_bounds(tmp_path, monkeypatch):
    # XML stems may contain dots. Keep original names and skip oversized inputs.
    identifiers = [f"fig.1-{n}" for n in range(30)]
    doc = (
        '<article article-type="research-article" xmlns:xlink="http://www.w3.org/1999/xlink">'
        + "".join(f'<fig><graphic xlink:href="{name}"/></fig>' for name in identifiers)
        + "</article>"
    )
    downloads = []

    def list_files(pkg, pid):
        (pkg.root / "article.xml").write_text(doc)
        return {f"{name}.jpg": f"{pid}.1/{name}.jpg" for name in identifiers}

    def download(pkg, url, name):
        downloads.append(name)
        assert cv.imwrite(str(pkg.root / name), fluorescence(12))

    original = lab.Image.open

    def open_image(path):
        if path.name == "fig.1-0.jpg":
            oversized = Mock(width=6000, height=5000)
            return nullcontext(oversized)
        return original(path)

    monkeypatch.setattr(lab, "s3_files", list_files)
    monkeypatch.setattr(lab.Package, "download", download)
    monkeypatch.setattr(lab.Image, "open", open_image)
    meta = lab.fetch_paper("PMC1", tmp_path)
    assert len(downloads) == 24 and len(meta["figures"]) == 23
    assert "fig.1-0.jpg" not in meta["figures"]
    path = tmp_path / "PMC1" / "fig.1-1.jpg"
    sha = meta["figures"][path.name]
    assert sha == emb.digest(path)
    assert lab.fetch_paper("PMC1", tmp_path)["cached"]
    assert len(downloads) == 24
    cache = emb.FeatureCache(tmp_path / "cache")
    a = lab.load_figure(path, sha, cache)
    monkeypatch.setattr(lab, "masked_sift_features", Mock(side_effect=AssertionError))
    b = lab.load_figure(path, sha, cache)
    np.testing.assert_array_equal(a.desc, b.desc)
    np.testing.assert_array_equal(a.keep, b.keep)


def test_warped_keep_mask_and_gradient_rejection(tmp_path, monkeypatch):
    a = fluorescence(40)
    fa = figure(tmp_path, "a.png", a)
    fb = figure(tmp_path, "b.png", a)
    assert lab.verify(fa, fb) is not None
    # Keep the correspondences to force verification to evaluate the masks.
    fa.keep[:, :25] = 0
    fb.keep[:, 25:] = 0
    assert lab.verify(fa, fb) is None
    gradient = np.tile(np.linspace(0, 255, 400, dtype="B"), (400, 1))
    monkeypatch.setattr(lab, "working_image", lambda path: cv.merge((gradient,) * 3))
    fa.keep[:] = fb.keep[:] = 255
    assert lab.verify(fa, fb) is None


@pytest.mark.parametrize("insert", [False, True])
def test_cli_dry_run_and_opt_in(tmp_path, monkeypatch, insert):
    clusters = tmp_path / "clusters.jsonl"
    out = tmp_path / "hits.jsonl"
    c = {
        "author_id": "A1",
        "display_name": "Example",
        "seed_papers": [paper("PMC1")],
        "sibling_papers": [paper("PMC2")],
    }
    clusters.write_text((json.dumps(c) + "\n") * 2)
    argv = [
        "lab",
        "--clusters",
        str(clusters),
        "--out",
        str(out),
        "--workers",
        "1",
        "--cache-dir",
        str(tmp_path),
    ]
    if insert:
        argv.append("--insert-hits")
    monkeypatch.setattr(lab.sys, "argv", argv)
    db = Mock()
    db.execute.return_value = [{"paper_id": "PMC1", "image": True, "critical": True}]
    monkeypatch.setattr(lab, "connect", lambda: nullcontext(db))
    write = Mock(return_value=1)
    monkeypatch.setattr(lab, "insert_hits", write)
    image = fluorescence(41)

    def fetch(pid, cache_dir):
        folder = cache_dir / pid
        folder.mkdir()
        assert cv.imwrite(str(folder / "fig.png"), image)
        return {"source": "ftp", "figures": {"fig.png": emb.digest(folder / "fig.png")}}

    monkeypatch.setattr(lab, "fetch_paper", fetch)
    lab.main()
    db.execute.assert_called_once()
    sql = db.execute.call_args.args[0]
    assert (
        "effective_verdict='confirmed'" in sql
        and "unexplained_image_duplication" in sql
    )
    hit = json.loads(out.read_text())
    assert hit["paper_a"] == "PMC1" and hit["paper_b"] == "PMC2"
    if insert:
        write.assert_called_once()
        assert write.call_args.args[1][0]["fingerprint"] == hit["fingerprint"]
    else:
        write.assert_not_called()


def test_fetch_falls_back_to_archive_and_preserves_name(tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "s3_files", Mock(side_effect=ValueError))

    def archive(pkg, paper):
        (pkg.root / "article-1-paper.nxml").write_text(
            '<article xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<fig><graphic xlink:href="fig1"/></fig></article>'
        )
        assert cv.imwrite(str(pkg.root / "article-2-fig1.jpg"), fluorescence(1))

    monkeypatch.setattr(lab.Package, "ftp", archive)
    meta = lab.fetch_paper("PMC1", tmp_path)
    assert meta["source"] == "ftp"
    assert meta["figures"] == {"fig1.jpg": emb.digest(tmp_path / "PMC1/fig1.jpg")}
