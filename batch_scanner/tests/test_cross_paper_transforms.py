from types import SimpleNamespace

import cv2 as cv
import numpy as np
import pytest

from batch_scanner import image_embeddings as emb
from scripts import cross_paper_image_index_pg as idx


def cells(seed=17):
    rng = np.random.default_rng(seed)
    img = np.zeros((400, 400), "f")
    for _ in range(450):
        p = rng.integers(0, 400, 2)
        radius = int(rng.integers(4, 17))
        cv.line(img, p, p + rng.integers(-60, 60, 2), rng.uniform(30, 100), 1)
        cv.circle(img, p, radius, rng.uniform(35, 155), -1)
        cv.circle(img, p + 1, radius // 3, rng.uniform(160, 245), -1)
    gray = np.clip(
        cv.GaussianBlur(img, (0, 0), 1.1) + rng.normal(9, 4, img.shape), 0, 255
    ).astype("B")
    return cv.merge([gray * 0, gray, gray * 0])


def warp(a, angle=0, scale=1, shear=0):
    mat = cv.getRotationMatrix2D((200, 200), angle, scale)
    mat[:, :2] = mat[:, :2] @ np.array([[1, np.tan(np.radians(shear))], [0, 1]])
    mat[:, 2] = 200 - mat[:, :2] @ np.array([200, 200])
    return cv.warpAffine(a, mat, (400, 400))


def recolor(a):
    gray = np.clip(320 * (a[:, :, 1] / 255.0) ** 1.8 + 23, 0, 255).astype("B")
    return cv.merge([gray, gray * 0, gray])


def composite(a):
    b = cells(22)
    b[30:190, 170:330] = a[90:250, 100:260]
    return b


@pytest.mark.parametrize(
    "transform,mirror",
    [
        (lambda a: warp(a, shear=18), False),
        (lambda a: warp(a, 37), False),
        (lambda a: cv.rotate(a, cv.ROTATE_90_CLOCKWISE), False),
        (lambda a: warp(a, scale=1.6), False),
        (lambda a: warp(a, scale=0.65), False),
        (composite, False),
        (lambda a: warp(a[:, ::-1], 25), True),
        (recolor, False),
        (lambda a: 255 - a[:, :, 1], False),
        (lambda a: recolor(warp(a[:, ::-1], 30, 1.3, 15)[55:345, 55:345]), True),
        (
            lambda a: cv.warpPerspective(
                a,
                np.float32([[1, 0.05, 3], [0.02, 1, 5], [0.00035, 0.0001, 1]]),
                (400, 400),
            ),
            False,
        ),
    ],
    ids=[
        "shear",
        "rotate",
        "quarter",
        "zoom",
        "shrink",
        "composite",
        "mirror",
        "color",
        "inverse",
        "combined",
        "perspective",
    ],
)
def test_reuse(transform, mirror):
    a = cells()
    hit = idx.verify_pair_invariant(a, transform(a))
    assert hit and hit["mirror"] is mirror
    assert hit["dog_zncc"] - hit["null_zncc"] >= 0.25
    assert hit["inliers"] >= 20 and hit["overlap_px"] >= 1400
    assert np.shape(hit["matrix"]) == (3, 3)


def test_controls():
    for seed in range(4):
        assert idx.verify_pair_invariant(cells(), cells(seed)) is None
    x, y = np.indices((400, 400))
    for a in (
        np.uint8((x + y) / 4),
        np.uint8(((x % 20 < 2) | (y % 20 < 2)) * 255),
        np.zeros_like(x, "B"),
    ):
        assert idx.verify_pair_invariant(a, np.rot90(a)) is None


@pytest.mark.parametrize("value", [0, 255])
def test_panels(value):
    a = cells()
    b = a.copy()
    b[190:210] = value
    b[:, 190:210] = value
    assert [p.shape[:2] for p in emb.segment_panels(b)] == [(190, 190)] * 4
    assert len(emb.segment_panels(a)) == 5


def test_views():
    def run(_, feed):
        return [
            cv.resize(
                feed["pixels"][0, 0], (24, 16), interpolation=cv.INTER_AREA
            ).reshape(1, -1)
        ]

    session = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="pixels", shape=[1, 3, 224, 224])],
        run=run,
    )

    def vector(a):
        return emb.embed_panel_invariant(session, a).astype("f")

    a = cells()
    query = vector(a)
    assert query @ vector(np.rot90(a[:, ::-1])[:, :, [1, 0, 2]]) > max(
        0.99, query @ vector(cells(4))
    )


def test_directory_modes(tmp_path, monkeypatch):
    import json
    import subprocess
    import sys

    monkeypatch.setenv("SWEEP_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("SWEEP_CACHE", str(tmp_path / "cache"))
    monkeypatch.delenv("SWEEP_DINO_ONNX", raising=False)
    base = tmp_path / "images"
    for name, image in [("a", cells()), ("b", np.rot90(cells()[:, ::-1]))]:
        (base / name).mkdir(parents=True)
        assert cv.imwrite(str(base / name / "fig.png"), image)

    def invoke(*args):
        return subprocess.check_output(
            [sys.executable, idx.__file__, "--workers", "1", *args], text=True
        )

    invoke("--index-dir", base)
    for output in (invoke("--global-search"), invoke("--verify-cluster", base)):
        hit = json.loads(output)
        assert (hit["pmcid_a"], hit["pmcid_b"], hit["mirror"]) == ("a", "b", True)


def test_geometry_limits():
    hull = np.float32([[0, 0], [0, 100], [100, 100], [100, 0]])
    for sx, sy in [(3, 3), (0.35, 0.35), (1.4, 1)]:
        assert idx._geometry(np.diag([sx, sy, 1]), hull)
    for sx, sy in [(0, 1), (0.1, 1), (2.9, 0.4), (-1, 1)]:
        assert idx._geometry(np.diag([sx, sy, 1]), hull) is None


def test_panel_top_k(tmp_path):
    # Only the second panel matches. The other pair forms its own nearest neighbors.
    basis = np.eye(6, 384, dtype="f2")
    files = []
    for i, panels in enumerate([[0, 4], [1, 4], [2, 5], [3, 5]]):
        path = tmp_path / str(i) / "fig.npz"
        emb.save_archive(
            path,
            {
                "embedding": basis[panels],
                "model": "test",
                "sparse": np.empty((0, 128), "B"),
                "hashes": np.empty((0, 8), "B"),
            },
        )
        files.append(path)
    assert idx.retrieve(files, top_k=1) == [(0, 1), (2, 3)]
