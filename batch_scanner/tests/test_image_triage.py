import sys
from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest

from batch_scanner import image_embeddings as embeddings
from batch_scanner.review import leads
from scripts import cross_paper_image_index_pg as index
from scripts import triage_sift_queue as triage


def hit(dx=0, **kwargs):
    return {
        "rule": "sift_overlap",
        "a": ["1-a.png", [0, 0, 100, 80]],
        "b": ["2-b.png", [0, 0, 100, 80]],
        "matrix": [[1, 0, dx], [0, 1, 0], [0, 0, 1]],
        "mirror": False,
        "inliers": 25,
        "zncc": 0.92,
        "null": 0.12,
        **kwargs,
    }


def test_priority():
    assert triage.priority(hit(10)) is None
    assert triage.priority(hit(30, b=["3-a.png", [0, 0, 100, 80]], mirror=True)) is None
    assert triage.priority(hit(mirror=True))["overlap_px"] == 8000
    assert triage.priority(hit(matrix=[[0, -1, 0], [1, 0, 0], [0, 0, 1]]))[
        "rotation_only"
    ]
    rank = triage.priority(hit(-11))
    assert rank["overlap_px"] == 89 * 80
    for weaker in (
        hit(45),
        hit(11, inliers=18),
        hit(11, zncc=0.75),
        hit(11, channels=["G", "lightness"]),
    ):
        assert triage.priority(weaker)["priority"] < rank["priority"]


def test_composite(tmp_path):
    left = np.random.default_rng(2).integers(0, 255, (80, 100, 3), dtype="B")
    right = np.roll(left, -12, axis=1)
    image = triage.render([left, right], hit(12), {"a": "sample A", "b": "sample B"})
    path = tmp_path / "pair.png"
    image.save(path)
    pixels = cv.imread(str(path))
    assert np.array_equal(pixels[240:320, 200:300], left)
    assert np.array_equal(pixels[240:320, 700:800], right)
    assert not pixels[240:320, 1212:1300].any()
    assert pixels[240:320, 1200:1212].min() == 255
    assert pixels[530:].min() == 0


def test_review():
    hits = [hit(inliers=200)] + [hit(14, inliers=i) for i in range(20, 26)]
    (primary,) = leads(hits, {"a": "microscopy", "b": "microscopy"})
    assert primary["match_count"] == 7
    assert primary["inliers"] == 25
    assert [h["inliers"] for h in primary["other_examples"]] == [24, 23, 22, 21]
    assert "match_count" not in hits[-1]
    (first,) = leads([{"rule": "example", "score": i} for i in (1, 3, 2)], {})
    assert first["score"] == 3


def test_incremental_index(tmp_path, monkeypatch):
    monkeypatch.setenv("SWEEP_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("SWEEP_REINDEX", raising=False)
    monkeypatch.delenv("SWEEP_DINO_ONNX", raising=False)
    calls = []
    original = index.extract_features

    def extract(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(index, "extract_features", extract)
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    pixels = np.random.default_rng(3).integers(0, 255, (220, 220), dtype="B")
    cv.imwrite(str(a), pixels)
    b.write_bytes(a.read_bytes())
    index.features(a)
    index.features(b)
    assert calls == [a]
    with np.load(tmp_path / "b.png.npz") as data:
        assert data["hashes"].shape[1] == 8
        assert data["sparse"].shape[1] == 128
        assert "embedding" not in data
    cv.imwrite(str(b), 255 - pixels)
    index.features(b)
    assert calls == [a, b]
    monkeypatch.setenv("SWEEP_DINO_ONNX", str(tmp_path / "missing"))
    with pytest.warns(UserWarning, match="DINOv2 unavailable"):
        index.features(b)
    assert calls == [a, b]


def test_embedding(tmp_path):
    path = tmp_path / "a.png"
    cv.imwrite(str(path), np.zeros((100, 100, 3), "B"))

    def infer(_, feed):
        assert feed["pixels"].shape == (1, 3, 224, 224)
        return [np.ones((1, 197, 384), "f")]

    session = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="pixels", shape=[1, 3, 224, 224])],
        run=infer,
    )
    vector = embeddings.embedding(session, path)["embedding"]
    assert vector.dtype == np.float16
    assert np.linalg.norm(vector) == pytest.approx(1, abs=0.001)


@pytest.mark.parametrize("flags", [["--vlm-triage"], ["--dry-run", "--vlm-triage"]])
def test_keyless(monkeypatch, tmp_path, flags):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["triage", "--output", str(tmp_path), *flags])
    monkeypatch.setattr(triage, "queue", lambda: [{"id": 1, "rotation_only": False}])
    monkeypatch.setattr(
        triage, "evidence", lambda row: triage.Image.new("RGB", (10, 10))
    )
    monkeypatch.setattr(triage, "classify", lambda *_, **__: pytest.fail("unexpected call"))
    assert triage.main() == 0
    assert (tmp_path / "1.png").exists() == ("--dry-run" not in flags)


def test_openrouter_classify(monkeypatch, tmp_path):
    img = tmp_path / "sample.png"
    triage.Image.new("RGB", (8, 8)).save(img)
    seen = {}

    def fake_post(url, *, headers, timeout, json):
        seen["url"] = url
        seen["headers"] = headers
        seen["model"] = json["model"]
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "choices": [
                    {"message": {"content": '{"classification":"suspicious_duplication"}'}}
                ]
            },
        )

    monkeypatch.setattr(triage.requests, "post", fake_post)
    out = triage.classify(img, "sk-or-test", provider="openrouter")
    assert out == "suspicious_duplication"
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer sk-or-test"
    assert seen["model"] == triage.DEFAULT_OPENROUTER_MODEL


def test_model_cache_and_retrieval(tmp_path, monkeypatch):
    monkeypatch.setenv("SWEEP_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("SWEEP_REINDEX", raising=False)
    calls = []

    def embed(session, path):
        calls.append(path)
        return {"embedding": np.eye(1, 384, dtype="f2")[0]}

    monkeypatch.setattr(index, "embedding", embed)
    monkeypatch.setattr(
        index,
        "extract_features",
        lambda path: {
            "sparse": np.ones((1, 128), "B"),
            "hashes": np.empty((0, 8), "B"),
        },
    )
    files = []
    for paper, version in [("a", "v1"), ("b", "v1"), ("c", "v2")]:
        monkeypatch.setattr(index, "dino_model", lambda weights, v=version: (v, None))
        folder = tmp_path / paper
        folder.mkdir()
        path = folder / "image.png"
        path.write_bytes(b"same")
        index.features(path)
        files.append(folder / "image.png.npz")
    assert len(calls) == 2
    # Isolate DINO by removing identical local descriptors.
    for i, path in enumerate(files):
        with np.load(path) as z:
            values = dict(z)
        values["sparse"] = np.random.default_rng(i).integers(
            0, 255, (1, 128), dtype="B"
        )
        embeddings.save_archive(path, values)
    assert index.retrieve(files) == [(0, 1)]
