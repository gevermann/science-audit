"""Screen PMC figures for cross-paper reuse.

Local mode: --index-dir DIR registers DIR/paper/figure images in SWEEP_DIR.
Use --global-search for registered roots or --verify-cluster DIR for all pairs.
Flat files use their stem as the paper ID. Index archives sit beside the images.
Search prints JSONL in resized image coordinates and never connects to PostgreSQL.

SWEEP_CACHE defaults to ~/.cache/science-audit/figures (or gs://bucket/prefix
with google-cloud-storage). Set SWEEP_DINO_ONNX to a local DINOv2-small model
and install onnxruntime for additional global retrieval candidates.
Requires numpy>=2, opencv-python-headless, psycopg[binary], requests and defusedxml.
Use a dedicated SWEEP_DIR and run fetch, index, candidates, verify, review in order.
The review output gives zero-based row IDs from verified.jsonl. Inspect the boxes
in the resized grayscale images and compare captions, authors and attribution.
For write --write-db, put only vetted rows in approved.json in SWEEP_DIR, for example
{"3": {"pair": ["PMC123", "PMC456"], "rationale": "Describe the conflicting labels here"}}.
For a large sweep use fetch --stream in an empty SWEEP_DIR, skip index, then
run candidates, verify, review and write --write-db. The citation cap applies only to
flagged papers, after excluding anchors. Run clean to remove sweep files.
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import warnings
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from urllib.parse import quote

import cv2 as cv
import numpy as np
import psycopg
from defusedxml import ElementTree as ET


def database():
    db = connect()
    db.row_factory = psycopg.rows.tuple_row
    return db


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from batch_scanner.fetch import FIGURES, S3, Package
from batch_scanner.image_embeddings import (
    FeatureCache,
    digest,
    dino_model,
    normalize_luminance_clahe,
    root,
    save_archive,
    sift_features,
)
from batch_scanner.image_embeddings import panel_embeddings as embedding
from scripts.audit_db import connect

cv.setNumThreads(1)
D = Path(os.environ.get("SWEEP_DIR", "/tmp/cross_paper_idx/run"))
SEEDS = """
WITH anchors AS (
    SELECT DISTINCT paper_id FROM findings
    WHERE effective_verdict='confirmed'
      AND category_canonical='unexplained_image_duplication'
), catalog AS (
    SELECT pmcid,title,journal,citations FROM grade_s_candidates
    UNION ALL
    SELECT pmcid,title,journal_raw,citations FROM papers
    WHERE NOT EXISTS (SELECT FROM grade_s_candidates g WHERE g.pmcid=papers.pmcid)
), extra AS (
    SELECT pmcid,citations FROM catalog
    WHERE citations>=%(minimum)s AND journal=ANY(%(journals)s) AND pmcid NOT IN (SELECT paper_id FROM anchors)
      AND pmcid IN (
        SELECT paper_id FROM scanner_hits WHERE scanner_name IN
        ('batch_v3/sift_overlap','batch_v3/sub_band_clone','batch_v3/facs_constellation','batch_v3/vertical_splice')
      )
    ORDER BY citations DESC,pmcid LIMIT %(maximum)s
)
SELECT pmcid,title,journal,citations,pmcid IN (SELECT paper_id FROM anchors) AS anchor
FROM catalog WHERE pmcid IN (SELECT paper_id FROM anchors UNION SELECT pmcid FROM extra)
ORDER BY anchor DESC,citations DESC NULLS LAST,pmcid
"""


def fetch(pid, base=D, *, research_only=False):
    dest = base / pid
    if (dest / "meta.json").exists() and not os.getenv("SWEEP_REFRESH"):
        return
    dest.mkdir(exist_ok=True)
    errors = []
    for source in ["data", "corpus_local", "s3", "ftp", "europe"]:
        try:
            with tempfile.TemporaryDirectory(dir=D) as temp:
                folder = Path(temp)
                pkg = Package(folder)
                with pkg.session:
                    if source in ("data", "corpus_local"):
                        folder = ROOT / source / "papers" / pid
                        if not folder.exists():
                            continue
                    elif source == "s3":
                        r = pkg.session.get(
                            S3, params={"list-type": 2, "prefix": pid + "."}, timeout=15
                        )
                        r.raise_for_status()
                        keys = [
                            i.text
                            for i in ET.fromstring(r.content).findall(
                                "{*}Contents/{*}Key"
                            )
                        ]
                        version = max(int(k.split("/")[0].split(".")[1]) for k in keys)
                        keys = [k for k in keys if k.startswith(f"{pid}.{version}/")]
                        xml = next(k for k in keys if k.endswith((".xml", ".nxml")))
                        pkg.download(S3 + quote(xml), "article.xml")
                    else:
                        getattr(pkg, source)({"pmcid": pid})
                    paths = list(folder.rglob("*"))
                    doc = ET.parse(
                        max(
                            (p for p in paths if p.suffix in (".xml", ".nxml")),
                            key=lambda p: p.stat().st_size,
                        )
                    )
                    front = doc.find(".//article-meta")

                    def content(el):
                        return " ".join("".join(el.itertext()).split())

                    meta = {
                        "source": source,
                        "author_names": [
                            content(x)
                            for x in front.findall(
                                './/contrib[@contrib-type="author"]/name'
                            )
                        ],
                        "urls": {},
                        "authors": [
                            content(x)
                            for x in front.findall(
                                './/contrib[@contrib-type="author"]/name/surname'
                            )
                        ],
                        "aff": [content(x) for x in front.findall(".//aff")],
                        "kind": doc.getroot().get("article-type"),
                        "figs": {},
                    }
                    if research_only and meta["kind"] != "research-article":
                        (dest / "meta.json").write_text(json.dumps(meta))
                        return
                    files = keys if source == "s3" else paths
                    # Give each figure a slot before filling the remaining
                    # budget with extra images from multi-file figures.
                    graphics = [
                        (i, fig, g)
                        for fig in doc.findall(".//fig")
                        for i, g in enumerate(fig.findall(".//graphic"))
                    ]
                    for _, fig, g in sorted(graphics, key=lambda item: item[0]):
                        if len(meta["figs"]) >= 15:
                            break
                        name = Path(
                            g.get("{http://www.w3.org/1999/xlink}href", "")
                        ).stem
                        match = next(
                            (
                                k
                                for k in files
                                if Path(k).suffix.lower() in FIGURES
                                and (
                                    Path(k).stem == name
                                    or Path(k).stem.endswith("-" + name)
                                )
                            ),
                            None,
                        )
                        if not match:
                            continue
                        out = dest / Path(match).name
                        if out.exists():
                            meta["figs"][out.name] = content(fig)
                            continue
                        if source == "s3":
                            meta["urls"][out.name] = S3 + quote(match)
                            pkg.download(meta["urls"][out.name], out.name)
                        shutil.copyfile(
                            folder / out.name if source == "s3" else match, out
                        )
                        meta["figs"][out.name] = content(fig)
                    if meta["figs"]:
                        (dest / "meta.json").write_text(json.dumps(meta))
                        return
        except Exception as e:  # noqa: BLE001 - isolate provider failures
            errors.append((source, type(e).__name__, str(e)[:90]))
    print(pid, errors, flush=True)


def download(args):
    D.mkdir(exist_ok=True, parents=True)
    if args.stream and any(D.iterdir()):
        raise ValueError("Streaming requires an empty SWEEP_DIR")
    with database() as db:
        papers = {
            pid: fields
            for pid, *fields in db.execute(
                SEEDS,
                {
                    "journals": args.journals,
                    "minimum": args.min_citations,
                    "maximum": args.max_flagged,
                },
            )
        }
    (D / "papers.json").write_text(json.dumps(papers))
    print(len(papers), flush=True)
    if args.stream:
        with ThreadPoolExecutor(args.workers) as pool:
            for i, _ in enumerate(pool.map(fetch_index, papers), 1):
                if i % 25 == 0:
                    print("processed", i, flush=True)
    else:
        with ThreadPoolExecutor(args.workers) as pool:
            list(pool.map(fetch, papers))


def fetch_index(pid):
    folder = D / pid
    try:
        fetch(pid, research_only=True)
        meta = folder / "meta.json"
        if meta.exists():
            data = json.loads(meta.read_text())
            if data["kind"] == "research-article":
                for name in data["figs"]:
                    path = folder / name
                    features(path)
                    path.unlink(missing_ok=True)
    finally:
        for path in folder.iterdir():
            if path.suffix.lower() in FIGURES:
                path.unlink()


def gray(path):
    a = cv.imread(str(path))
    if a is None or min(a.shape[:2]) < 48:
        return
    if max(a.shape) > 1400:
        scale = 1400 / max(a.shape)
        a = cv.resize(a, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    return normalize_luminance_clahe(a)


def tiles(a):
    for n in (1, 2, 3, 5):
        h, w = np.array(a.shape) // n
        for y in np.linspace(0, len(a) - h, 2 * n - 1, dtype=int):
            for x in np.linspace(0, a.shape[1] - w, 2 * n - 1, dtype=int):
                b = cv.resize(
                    a[y : y + h, x : x + w], (32, 32), interpolation=cv.INTER_AREA
                )
                if b.std() < 10 or ((b > 8) & (b < 247)).mean() < 0.22:
                    continue
                for im in (b, b[:, ::-1]):
                    d = cv.dct(im.astype("f"))[:8, :8]
                    yield np.packbits(d > np.median(d))


@lru_cache
def cache(root):
    return FeatureCache(root)


def features(path):
    out = path.with_name(path.name + ".npz")
    if not path.exists():
        return  # streaming sweeps discard source images
    sha = digest(path)
    store = cache(os.getenv("SWEEP_CACHE", "~/.cache/science-audit/figures"))
    refresh = os.getenv("SWEEP_REINDEX") == "1"
    model = dino_model(os.getenv("SWEEP_DINO_ONNX"))
    key = f"{sha}-sift-v2"
    if out.exists() and not refresh:
        with np.load(out) as existing:
            same_model = not model or str(existing.get("model")) == model[0]
            if same_model and str(existing.get("cache_key")) == key:
                return
    values = store.obtain(key, lambda: extract_features(path), refresh)
    if values is None:
        out.unlink(missing_ok=True)
        return
    values["cache_key"] = key
    if model:
        version, session = model
        try:
            values.update(
                store.obtain(
                    f"{sha}-dino-v2-{version}",
                    lambda: embedding(session, path),
                    refresh,
                )
            )
            values["model"] = version
        except Exception as exc:  # noqa: BLE001 - isolate optional model or individual paper failures
            warnings.warn(f"Skipping embedding for {path.name}: {exc}", stacklevel=2)
    save_archive(out, values)


def extract_features(path):
    a = gray(path)
    if a is None:
        return
    xy, d = sift_features(a)
    return {
        "xy": xy,
        "d": d,
        "sparse": d[:500],
        "hashes": np.array(list(tiles(a)), dtype="B").reshape(-1, 8),
    }


def paths():
    for pid in sorted(json.loads((D / "papers.json").read_text())):
        m = D / pid / "meta.json"
        if m.exists():
            for name in json.loads(m.read_text())["figs"]:
                yield D / pid / name


def index(workers=8):
    with ProcessPoolExecutor(workers) as pool:
        list(pool.map(features, paths()))


def reflect(d):
    return (
        np.roll(d.reshape(-1, 4, 4, 8)[:, ::-1, :, ::-1], 1, axis=-1)
        .reshape(-1, 128)
        .copy()
    )


def retrieve(files, top_k=5, papers=None):
    # Random hyperplane cosine hashes for local features, DCT hashes for tiles.
    rng = np.random.default_rng(1729)
    projection = rng.standard_normal((128, 128), dtype="f")
    sample = []
    vectors = {}
    for i, p in enumerate(files):
        with np.load(p) as z:
            sample.append(root(z["sparse"][:40]))
            if "embedding" in z:
                vectors.setdefault(str(z["model"]), []).append((i, z["embedding"]))
    sample = np.concatenate(sample)
    center = sample.mean(0) if len(sample) else 0
    bits, tilesets = [], []
    for p in files:
        with np.load(p) as z:
            d = root(z["sparse"])
            bits.append(
                np.packbits(
                    (np.vstack([d, reflect(d)]) - center) @ projection > 0, axis=1
                )
            )
            tilesets.append(z["hashes"])
    n = len(files)
    papers = np.array(papers if papers is not None else [p.parent.name for p in files])
    pairs = set()
    # Keep model versions separate. Global similarity only proposes pairs,
    # which still have to pass the same local geometric verification.
    for group in vectors.values():
        owner = np.repeat(
            [i for i, _ in group], [len(np.atleast_2d(v)) for _, v in group]
        )
        matrix = np.vstack([v for _, v in group]).astype("f")
        for i, vectors_i in group:
            scores = np.full(n, -np.inf)
            np.maximum.at(
                scores, owner, (matrix @ np.atleast_2d(vectors_i).astype("f").T).max(1)
            )
            scores[papers == papers[i]] = -np.inf
            for j in np.argsort(-scores)[:top_k]:
                if np.isfinite(scores[j]):
                    pairs.add(tuple(sorted((i, int(j)))))
    for arrays, threshold, minvotes in [(tilesets, 6, 2), (bits, 21, 6)]:
        owner = np.repeat(np.arange(n), list(map(len, arrays)))
        codes = np.concatenate(arrays)
        votes = [Counter() for _ in range(n)]
        # Probe several bit subsets. Ignore crowded buckets dominated by glyphs.
        for _ in range(6):
            cols = rng.choice(codes.shape[1] * 8, 19, replace=False)
            key = np.zeros(len(codes), "u4")
            for col in cols:
                key = (key << 1) | ((codes[:, int(col) // 8] >> int(col % 8)) & 1)
            idx = np.argsort(key, kind="stable")
            k = key[idx]
            counts = np.bincount(k)
            for shift in range(1, 5):
                i = np.flatnonzero(
                    (k[shift:] == k[:-shift]) & (counts[k[shift:]] <= 32)
                )
                if len(i) == 0:
                    break
                a, b = idx[i], idx[i + shift]
                good = np.bitwise_count(codes[a] ^ codes[b]).sum(1) <= threshold
                x, y = owner[a[good]], owner[b[good]]
                for left, right in zip(x.tolist(), y.tolist()):
                    if papers[left] != papers[right]:
                        votes[left][right] += 1
                        votes[right][left] += 1
        for i, row in enumerate(votes):
            for j, count in row.most_common(top_k):
                if count >= minvotes:
                    pairs.add(tuple(sorted((i, j))))
        print("candidate figures", len(pairs), flush=True, file=sys.stderr)
    return sorted(pairs)


def candidates():
    files = [
        p.with_name(p.name + ".npz")
        for p in paths()
        if p.with_name(p.name + ".npz").exists()
    ]
    print(len(files), len({p.parent for p in files}), flush=True)
    if not files:
        raise ValueError("No indexed figures")
    with database() as db:
        excluded = known(db)
    pairs = [
        (i, j)
        for i, j in retrieve(files)
        if (files[i].parent.name, files[j].parent.name) not in excluded
    ]
    print("verification pairs", len(pairs), flush=True)
    (D / "pairs.json").write_text(
        json.dumps(
            [
                [str(files[i].with_suffix("")), str(files[j].with_suffix(""))]
                for i, j in pairs
            ]
        )
    )


def verification_image(path):
    path = Path(path)
    if path.is_file():
        return gray(path)
    meta = json.loads((path.parent / "meta.json").read_text())
    pid = path.parent.name
    if meta["source"] in ("data", "corpus_local"):
        folder = ROOT / meta["source"] / "papers" / pid
        return gray(next(folder.rglob(path.name)))
    with tempfile.TemporaryDirectory(dir=D) as temp:
        folder = Path(temp)
        if path.name in meta.get("urls", {}):
            pkg = Package(folder)
            with pkg.session:
                pkg.download(meta["urls"][path.name], path.name)
            return gray(folder / path.name)
        fetch(pid, folder)
        return gray(folder / pid / path.name)


def _geometry(matrix, hull):
    # Check the local derivative throughout the supported region, never at
    # an arbitrary origin outside a cropped panel.
    points = np.vstack([hull, hull.mean(0)])
    denom = points @ matrix[2, :2] + matrix[2, 2]
    if not (np.all(denom > 1e-6) or np.all(denom < -1e-6)):
        return
    mapped = (points @ matrix[:2, :2].T + matrix[:2, 2]) / denom[:, None]
    jac = (matrix[:2, :2] - mapped[:, :, None] * matrix[2, :2]) / denom[:, None, None]
    if not np.isfinite(jac).all() or np.any(np.linalg.det(jac) <= 0):
        return
    major, minor = np.linalg.svd(jac, compute_uv=False).T
    if np.any((minor < 0.32) | (major > 3.15) | (major > 1.8 * minor)):
        return
    u, v = jac[-1].T
    sx = np.linalg.norm(u)
    sy = np.linalg.det(jac[-1]) / sx
    return {
        "rotation_deg": float(np.degrees(np.arctan2(u[1], u[0]))),
        "scale_x": float(sx),
        "scale_y": float(sy),
        "shear_deg": float(np.degrees(np.arctan2(u @ v, sx * sy))),
    }


def _dog(plane):
    p = plane.astype("f")
    return cv.GaussianBlur(p, (0, 0), 1) - cv.GaussianBlur(p, (0, 0), 3)


def _corr(a, b):
    a, b = a - a.mean(), b - b.mean()
    energy = np.sqrt(np.mean(a * a) * np.mean(b * b))
    return float(np.mean(a * b) / energy) if energy > 1 else 0.0


def _score(a, b, matrix, points):
    aligned = cv.warpPerspective(a, matrix, b.shape[::-1])
    mask = np.zeros_like(b)
    cv.fillConvexPoly(mask, cv.convexHull(np.int32(points)), 255)
    y, x = np.nonzero(cv.erode(mask, np.ones((9, 9), "B")))
    if len(x) < 1400:
        return
    u, v = _dog(aligned), _dog(b)
    signal = u[y, x]
    score = _corr(signal, v[y, x])
    if score < 0.68 or min(signal.std(), v[y, x].std()) < 2:
        return
    null = []
    for dx, dy in ((13, 0), (-13, 0), (0, 13), (0, -13), (23, 17), (-23, -17)):
        xx, yy = x + dx, y + dy
        valid = (xx >= 0) & (yy >= 0) & (xx < b.shape[1]) & (yy < b.shape[0])
        if valid.sum() >= 500:
            null.append(_corr(signal[valid], v[yy[valid], xx[valid]]))
    if not null or score - max(null) < 0.25:
        return
    return {
        "dog_zncc": score,
        "null_zncc": max(null),
        "overlap_px": len(x),
        "ncc": _corr(aligned[y, x].astype("f"), b[y, x].astype("f")),
    }


def _fits(x, y):
    affine, mask = cv.estimateAffine2D(
        x, y, method=cv.RANSAC, ransacReprojThreshold=2.5
    )
    if affine is not None:
        yield "affine", np.vstack([affine, [0, 0, 1]]), mask
    matrix, mask = cv.findHomography(x, y, getattr(cv, "USAC_MAGSAC", cv.RANSAC), 2.5)
    if matrix is not None:
        yield "homography", matrix, mask


def _targets(b, target):
    """Build both search trees once per target figure in a cluster."""
    for inverted in (False, True):
        plane = 255 - b if inverted else b
        xy, d = sift_features(plane) if inverted else target
        if len(d) >= 20:
            yield (
                inverted,
                plane,
                xy,
                cv.flann_Index(root(d), {"algorithm": 1, "trees": 4}),
            )


def _verify(a, b, source, targets):
    pt, src = source
    if len(src) < 20:
        return
    src = root(src)
    best = None
    for inverted, plane, xy, tree in targets:
        for mirror, desc in ((False, src), (True, reflect(src))):
            ids, dist = tree.knnSearch(desc, 2, params={"checks": 64})
            ok = np.flatnonzero(dist[:, 0] < 0.77**2 * dist[:, 1])
            ok = ok[np.argsort(dist[ok, 0])]
            ok = ok[np.unique(ids[ok, 0], return_index=True)[1]]
            if len(ok) < 20:
                continue
            x = pt[ok].copy()
            if mirror:
                x[:, 0] *= -1
            y = xy[ids[ok, 0]]
            for kind, mat, mask in _fits(x, y):
                keep = mask.ravel() > 0
                if keep.sum() < 20:
                    continue
                start, end = x[keep], y[keep]
                hull = cv.convexHull(start).reshape(-1, 2)
                if any(
                    cv.contourArea(cv.convexHull(p)) < 1800
                    or min(cv.minAreaRect(p)[1]) < 32
                    for p in (start, end)
                ):
                    continue
                geometry = _geometry(mat, hull)
                if not geometry:
                    continue
                residual = cv.perspectiveTransform(start[:, None], mat)[:, 0] - end
                error = float(np.median(np.linalg.norm(residual, axis=1)))
                if error > 1.5:
                    continue
                if mirror:
                    mat[:, 0] *= -1
                score = _score(a, plane, mat, end)
                if not score or (
                    best and score["dog_zncc"] <= best["dog_zncc"] + 0.005
                ):
                    continue
                best = dict(
                    **geometry,
                    **score,
                    mirror=mirror,
                    inverted=inverted,
                    model=kind,
                    matrix=mat.tolist(),
                    inliers=len(end),
                    median_error_px=error,
                    box_a=cv.boundingRect(pt[ok][keep]),
                    box_b=cv.boundingRect(end),
                    shape_a=a.shape,
                    shape_b=b.shape,
                )
    return best


def verify_pair_invariant(img_a, img_b):
    """Return evidence or None. Matrix maps original A pixels to B (x right, y down)."""
    a, b = map(normalize_luminance_clahe, (img_a, img_b))
    return _verify(a, b, sift_features(a), _targets(b, sift_features(b)))


def _cached_features(path):
    with np.load(str(path) + ".npz") as z:
        return z["xy"], z["d"]


def verify_group(group):
    b, others, *metadata = group
    im = verification_image(b)
    if im is None:
        raise ValueError(f"Cannot recover verification image {b}")
    targets = list(_targets(im, _cached_features(b)))
    hits = []
    for a in others:
        original = verification_image(a)
        if original is None:
            raise ValueError(f"Cannot recover verification images {a}, {b}")
        hit = _verify(original, im, _cached_features(a), targets)
        if hit:
            hit.update(
                pmcid_a=metadata[0][a] if metadata else Path(a).parent.name,
                pmcid_b=metadata[0][b] if metadata else Path(b).parent.name,
                figure_a=Path(a).name,
                figure_b=Path(b).name,
                horizontal_flip=hit["mirror"],
                highpass_ncc=hit["dog_zncc"],
                mask_pixels=hit["overlap_px"],
            )
            if hit["model"] == "affine":
                hit["affine_a_to_b"] = hit["matrix"][:2]
            hits.append(hit)
    return hits


def verify(workers=8):
    groups = {}
    for a, b in json.loads((D / "pairs.json").read_text()):
        groups.setdefault(b, []).append(a)
    with ProcessPoolExecutor(workers) as pool, (D / "verified.jsonl").open("w") as out:
        for i, hits in enumerate(pool.map(verify_group, groups.items()), 1):
            if i % 200 == 0 or i == len(groups):
                print(f"Verified {i}/{len(groups)} target figures", flush=True)
            for hit in hits:
                print(json.dumps(hit), file=out, flush=True)


SCANNER = "batch_v4/cross_paper_image_reuse"


def known(db):
    pairs = set()
    for paper, partner in db.execute("""select paper_id,upper(m[1]) from findings,
        lateral regexp_matches(concat_ws(' ',summary,title,evidence_json::text),'(PMC[0-9]+)','gi') m"""):
        pairs.add(tuple(sorted([paper, partner])))
    for a, b in db.execute(
        "select paper_id,evidence_json->>'pmcid_b' from scanner_hits where scanner_name=%s",
        (SCANNER,),
    ):
        if b:
            pairs.add(tuple(sorted((a, b))))
    return pairs


def institutions(meta):
    return {
        s.strip().casefold()
        for aff in meta["aff"]
        for s in re.split("[,;]", aff)
        if re.search(
            r"university|hospital|institute|academy|college|cancer center",
            s,
            re.IGNORECASE,
        )
    }


def review(write=False):
    papers = json.loads((D / "papers.json").read_text())
    decisions = json.loads((D / "approved.json").read_text()) if write else {}
    with database() as db:
        if write:
            db.execute("select pg_advisory_xact_lock(99001)")
        excluded = known(db)
        for i, line in enumerate((D / "verified.jsonl").read_text().splitlines()):
            h = json.loads(line)
            a, b = h["pmcid_a"], h["pmcid_b"]
            assert a < b
            if (a, b) in excluded:
                continue
            ma, mb = [json.loads((D / p / "meta.json").read_text()) for p in (a, b)]
            if any(m["kind"] != "research-article" for m in (ma, mb)):
                continue
            names = [{s.casefold() for s in m["authors"]} for m in (ma, mb)]
            h.update(
                title_a=papers[a][0],
                title_b=papers[b][0],
                journal_a=papers[a][1],
                journal_b=papers[b][1],
                citations_a=papers[a][2],
                citations_b=papers[b][2],
                shared_author_names=sorted(
                    {s.casefold() for s in ma["author_names"]}
                    & {s.casefold() for s in mb["author_names"]}
                )
                if ma.get("author_names") and mb.get("author_names")
                else None,
                shared_surnames=sorted(names[0] & names[1]),
                shared_institutions=sorted(institutions(ma) & institutions(mb)),
                affiliation_available=bool(ma["aff"] and mb["aff"]),
            )
            if not write:
                print(i, json.dumps(h))
                continue
            # Approval requires checking the pixels, incompatible labels, author
            # identities and attribution. Shared surnames alone are ambiguous.
            if str(i) not in decisions:
                continue
            decision = decisions[str(i)]
            if decision["pair"] != [a, b] or not decision["rationale"].strip():
                raise ValueError(i)
            h["review"] = decision
            db.execute(
                """insert into scanner_hits(id,paper_id,scanner_name,score,status,summary,evidence_json)
                values((select coalesce(max(id),0)+1 from scanner_hits),%s,%s,0.96,'new',%s,%s)""",
                (a, SCANNER, decision["rationale"], psycopg.types.json.Jsonb(h)),
            )
            excluded.add((a, b))
            print("staged", a, b)


def clean():
    for p in paths():
        p.unlink(missing_ok=True)
        p.with_name(p.name + ".npz").unlink(missing_ok=True)
    for pid in json.loads((D / "papers.json").read_text()):
        folder = D / pid
        (folder / "meta.json").unlink(missing_ok=True)
        if folder.is_dir():
            folder.rmdir()
    for name in ("papers.json", "pairs.json", "verified.jsonl", "approved.json"):
        (D / name).unlink(missing_ok=True)


def directory_search(args):
    """Paper IDs are top-level subdirectories or stems for standalone figures."""
    manifest = D / "image_roots.json"
    roots = set(json.loads(manifest.read_text())) if manifest.exists() else set()
    if args.index_dir:
        roots.add(str(args.index_dir.resolve()))
    if args.verify_cluster:
        roots = {str(args.verify_cluster.resolve())}
    records = []
    for folder in sorted(roots):
        base = Path(folder)
        if not base.is_dir():
            raise ValueError(f"Missing figure directory {base}")
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.suffix.lower() in FIGURES:
                paper = (
                    path.stem
                    if path.parent == base
                    else path.relative_to(base).parts[0]
                )
                records.append((paper, path))
    if not records:
        raise ValueError("No figures found. Supply --index-dir DIR first.")
    records.sort()
    with ProcessPoolExecutor(args.workers) as pool:
        list(pool.map(features, (p for _, p in records)))
        if args.index_dir:
            D.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps(sorted(roots)))
        if not (args.verify_cluster or args.global_search):
            return
        indexed = [
            (paper, path)
            for paper, path in records
            if Path(str(path) + ".npz").exists()
        ]
        if len(indexed) < 2:
            return
        ids, images = zip(*indexed)
        if args.verify_cluster:
            pairs = combinations(range(len(images)), 2)
        else:
            pairs = retrieve([Path(str(p) + ".npz") for p in images], args.top_k, ids)
        groups = {}
        paper_by_path = {str(path): paper for paper, path in indexed}
        for i, j in pairs:
            if ids[i] != ids[j]:
                groups.setdefault(str(images[j]), []).append(str(images[i]))
        jobs = (
            (b, others, {p: paper_by_path[p] for p in [b, *others]})
            for b, others in groups.items()
        )
        for hits in pool.map(verify_group, jobs):
            for hit in hits:
                print(json.dumps(hit), flush=True)


if __name__ == "__main__":
    commands = {
        "fetch": lambda: download(args),
        "index": lambda: index(args.workers),
        "candidates": candidates,
        "verify": lambda: verify(args.workers),
        "review": review,
        "write": lambda: review(True),
        "clean": clean,
    }
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("stage", nargs="?", choices=commands)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--index-dir",
        type=Path,
        help="Register and index DIR/paper/figure files in SWEEP_DIR",
    )
    mode.add_argument(
        "--verify-cluster",
        type=Path,
        help="Verify every cross-paper pair under DIR and emit JSONL",
    )
    parser.add_argument(
        "--global-search",
        action="store_true",
        help="Search registered directories and emit JSONL",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--write-db",
        action="store_true",
        help="Stage only vetted approved.json rows from a reviewed sweep",
    )
    parser.add_argument(
        "--journals",
        nargs="+",
        default=["Cell Death Dis", "Theranostics", "Mol Cancer", "Redox Biol"],
    )
    parser.add_argument("--min-citations", type=int, default=50)
    parser.add_argument("--max-flagged", type=int)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Index research articles during fetch and discard images",
    )
    args = parser.parse_args()
    if args.index_dir or args.verify_cluster or args.global_search:
        if (
            args.stage
            or args.write_db
            or (args.verify_cluster and args.global_search)
            or args.top_k < 1
        ):
            parser.error(
                "Use one search mode with positive --top-k. Database writes require a separate reviewed sweep."
            )
        directory_search(args)
    elif args.write_db and args.stage in (None, "review", "write"):
        review(True)
    elif not args.stage or args.stage == "write" or args.write_db:
        parser.error(
            "Choose a stage or directory mode. Use write --write-db for approved rows."
        )
    else:
        commands[args.stage]()
