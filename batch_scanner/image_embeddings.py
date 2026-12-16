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
    rgb = cv.cvtColor(cv.imread(str(path)), cv.COLOR_BGR2RGB)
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
    return {"embedding": (vec / norm).astype("f2")}
