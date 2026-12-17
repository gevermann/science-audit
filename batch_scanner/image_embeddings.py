"""Versioned, content-addressed numpy features and optional CPU DINOv2."""

import hashlib
import os
import tempfile
import warnings
from functools import lru_cache
from pathlib import Path

import cv2 as cv
import numpy as np


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class FeatureCache:
    def __init__(self, root):
        self.bucket = None
        if str(root).startswith("gs://"):
            from google.cloud import storage

            bucket, _, self.prefix = str(root)[5:].rstrip("/").partition("/")
            self.bucket = storage.Client().bucket(bucket)
        else:
            self.root = Path(root).expanduser()

    def obtain(self, key, extract, refresh=False):
        """Publish complete archives only. Return the stored arrays."""
        name = f"{key[:2]}/{key}.npz"
        if self.bucket is not None:
            import io

            from google.api_core.exceptions import NotFound

            blob = self.bucket.blob("/".join(filter(None, [self.prefix, name])))
            if not refresh:
                try:
                    with np.load(io.BytesIO(blob.download_as_bytes())) as z:
                        return dict(z)
                except NotFound:
                    pass
            values = extract()
            if values is not None:
                buffer = io.BytesIO()
                np.savez(buffer, **values)
                blob.upload_from_string(buffer.getvalue())
            return values
        path = self.root / name
        if refresh or not path.exists():
            values = extract()
            if values is None:
                return None
            save_archive(path, values)
            return values
        with np.load(path) as z:
            return dict(z)


def save_archive(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            np.savez(tmp, **values)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


@lru_cache
def dino_model(weights):
    if not weights:
        return None
    try:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        session = ort.InferenceSession(
            weights, options, providers=["CPUExecutionProvider"]
        )
        return digest(Path(weights)), session
    except Exception as exc:  # noqa: BLE001 - isolate optional model or individual paper failures
        warnings.warn(
            f"DINOv2 unavailable, continuing with RootSIFT/DCT: {exc}", stacklevel=2
        )
        return None


def embedding(session, path):
    """ImageNet-normalized NCHW input, CLS token or pooled small-model output."""
    return {"embedding": embed_panel_invariant(session, cv.imread(str(path)))}


def panel_embeddings(session, path):
    panels = segment_panels(cv.imread(str(path)))
    return {"embedding": np.stack([embed_panel_invariant(session, p) for p in panels])}


def _encode(session, gray):
    rgb = cv.cvtColor(gray, cv.COLOR_GRAY2RGB)
    spec = session.get_inputs()[0]
    side = spec.shape[-1] if isinstance(spec.shape[-1], int) else 224
    pixels = cv.resize(rgb, (side, side), interpolation=cv.INTER_AREA) / 255.0
    data = (pixels - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    output = session.run(None, {spec.name: data.transpose(2, 0, 1)[None].astype("f")})[
        0
    ]
    vec = output[0, 0] if output.ndim == 3 else output[0]
    norm = np.linalg.norm(vec)
    if vec.shape != (384,) or not np.isfinite(norm) or norm == 0:
        raise ValueError("Expected a finite 384-dimensional DINOv2-small vector")
    return vec / norm


def normalize_luminance_clahe(bgr):
    """Use HSV value as grayscale so channel permutations preserve intensity."""
    gray = bgr if bgr.ndim == 2 else bgr.max(axis=2)
    low, high = np.percentile(gray, (0.5, 99.5))
    if high > low:
        gray = np.clip(
            (gray.astype("f") - float(low)) * float(255 / (high - low)), 0, 255
        ).astype("B")
    return cv.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)


def segment_panels(bgr):
    """Recursively split contiguous gutters, including staggered panel layouts."""

    def split(image):
        gray = image if image.ndim == 2 else image.max(axis=2)
        for axis in (0, 1):
            lines = np.moveaxis(gray, axis, 0)
            blank = (lines.max(1) <= 5) | (lines.min(1) >= 250)
            runs = np.flatnonzero(np.diff(np.r_[False, blank, False])).reshape(-1, 2)
            spans = []
            start = 0
            for left, right in runs:
                if right - left >= 3:
                    spans.append((start, left))
                    start = right
            spans.append((start, len(lines)))
            parts = [
                image[a:b] if axis == 0 else image[:, a:b]
                for a, b in spans
                if b - a >= 32
            ]
            if len(parts) > 1:
                return [panel for part in parts for panel in split(part)]
        return [image]

    panels = split(bgr)
    h, w = bgr.shape[:2]
    if len(panels) == 1 and min(h, w) >= 64:
        dh, dw = h * 2 // 3, w * 2 // 3
        panels.extend(
            bgr[y : y + dh, x : x + dw] for y in (0, h - dh) for x in (0, w - dw)
        )
    return panels


def embed_panel_invariant(session, bgr):
    """Pool the eight square symmetries. RootSIFT retrieval runs independently."""
    gray = normalize_luminance_clahe(bgr)
    vectors = [
        _encode(session, np.rot90(view, k))
        for view in (gray, gray[:, ::-1])
        for k in range(4)
    ]
    pooled = np.mean(vectors, axis=0)
    norm = np.linalg.norm(pooled)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("Invalid pooled DINOv2 embedding")
    return (pooled / norm).astype("f2")


def sift_features(gray, limit=12000, mask=None):
    """OpenCV SIFT searches a scale pyramid. Keep compact bins until matching."""
    points, bins = cv.SIFT_create(
        nfeatures=limit, contrastThreshold=0.02
    ).detectAndCompute(gray, mask)
    xy = np.float32([p.pt for p in points]).reshape(-1, 2)
    return xy, bins.astype("B") if bins is not None else np.empty((0, 128), "B")


def root(d):
    return np.sqrt(d.astype("f") / np.maximum(d.sum(1, keepdims=True, dtype="f"), 1))


def masked_sift_features(bgr, limit=12000):
    """Return keypoints, compact SIFT bins for root(), and the uint8 keep mask."""
    from batch_scanner.detectors.visual_sift_forensics import overlay_mask

    keep = overlay_mask(bgr)
    xy, bins = sift_features(normalize_luminance_clahe(bgr), limit, mask=keep)
    return xy, bins, keep
