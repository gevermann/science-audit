"""Screen PMC figures for cross-paper reuse.

SWEEP_CACHE defaults to ~/.cache/science-audit/figures (or gs://bucket/prefix
with google-cloud-storage). Set SWEEP_DINO_ONNX to a local DINOv2-small model
and install onnxruntime for additional global retrieval candidates.
Requires numpy>=2, opencv-python-headless, psycopg[binary], requests and defusedxml.
Use a dedicated SWEEP_DIR and run fetch, index, candidates, verify, review in order.
The review output gives zero-based row IDs from verified.jsonl. Inspect the boxes
in the resized grayscale images and compare captions, authors and attribution.
For write, put only vetted rows in approved.json in SWEEP_DIR, for example
{"3": {"pair": ["PMC123", "PMC456"], "rationale": "Describe the conflicting labels here"}}.
For a large sweep use fetch --stream in an empty SWEEP_DIR, skip index, then
run candidates, verify, review and write. The citation cap applies only to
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
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache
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
    embedding,
    save_archive,
)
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
    a = cv.imread(str(path), 0)
    if a is None or min(a.shape) < 180:
        return
    if max(a.shape) > 1400:
        scale = 1400 / max(a.shape)
        a = cv.resize(a, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    return a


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
    key = f"{sha}-sift-v1"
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
                    f"{sha}-dino-v1-{version}",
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
    # Limit feature density in text and avoid blank margins.
    mask = cv.inRange(cv.blur(a, (11, 11)), 6, 245)
    # Use the high-contrast subset for retrieval only. Small Transwell
    # overlaps can disappear under this cap during geometric verification.
    _, sparse = cv.SIFT_create(
        nfeatures=1800, contrastThreshold=0.025
    ).detectAndCompute(a, mask)
    kp, d = cv.SIFT_create(nfeatures=12000, contrastThreshold=0.02).detectAndCompute(
        a, mask
    )
    xy = np.float32([p.pt for p in kp])
    return {
        "xy": xy,
        "sparse": np.uint8(sparse[:500])
        if sparse is not None
        else np.empty((0, 128), "B"),
        "d": np.uint8(d) if d is not None else np.empty((0, 128), "B"),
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


def root(d):
    return np.sqrt(d.astype("f") / np.maximum(d.sum(1, keepdims=True, dtype="f"), 1))


def retrieve(files):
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
    center = sample.mean(0)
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
    papers = np.array([p.parent.name for p in files])
    pairs = set()
    # Keep model versions separate. Global similarity only proposes pairs,
    # which still have to pass the same local geometric verification.
    for group in vectors.values():
        indices, features = zip(*group)
        matrix = np.float32(features)
        for k, i in enumerate(indices):
            similarity = matrix @ matrix[k]
            for j in np.argsort(-similarity)[:6]:
                if similarity[j] >= 0.95 and papers[i] != papers[indices[j]]:
                    pairs.add(tuple(sorted((i, indices[j]))))
    for arrays, threshold, minvotes in [(tilesets, 6, 2), (bits, 21, 6)]:
        owner = np.repeat(np.arange(n), list(map(len, arrays)))
        codes = np.concatenate(arrays)
        votes = np.zeros(n * n, "i")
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
                np.add.at(votes, np.minimum(x, y) * n + np.maximum(x, y), 1)
        scores = votes.reshape(n, n)
        for i in range(n):
            row = scores[i] + scores[:, i]
            row[papers == papers[i]] = 0
            for j in np.argsort(row)[-5:]:
                if row[j] >= minvotes:
                    pairs.add(tuple(sorted((int(i), int(j)))))
        print("candidate figures", len(pairs), flush=True)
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


def verify_group(group):
    b, others = group
    with np.load(b + ".npz") as z:
        target, xy = root(z["d"]), z["xy"]
    if len(target) < 20:
        return []
    tree = cv.flann_Index(target, {"algorithm": 1, "trees": 3})
    hits = []
    for a in others:
        with np.load(a + ".npz") as z:
            src, pt = root(z["d"]), z["xy"]
        if len(src) < 20:
            continue
        for flip, desc in enumerate((src, reflect(src))):
            ids, dist = tree.knnSearch(desc, 2, params={"checks": 24})
            ok = np.flatnonzero(dist[:, 0] < 0.75**2 * dist[:, 1])
            if len(ok) < 20:
                continue
            ok = ok[np.argsort(dist[ok, 0])]
            ok = ok[np.unique(ids[ok, 0], return_index=True)[1]]
            if len(ok) < 20:
                continue
            x = pt[ok].copy()
            if flip:
                x[:, 0] *= -1
            y = xy[ids[ok, 0]]
            mat, inliers = cv.estimateAffinePartial2D(
                x, y, method=cv.RANSAC, ransacReprojThreshold=2.5
            )
            if mat is None or inliers.sum() < 20:
                continue
            if flip:
                mat[:, 0] *= -1
            src_pts = pt[ok][inliers.ravel() > 0]
            dst_pts = y[inliers.ravel() > 0]
            err = np.linalg.norm(src_pts @ mat[:, :2].T + mat[:, 2] - dst_pts, axis=1)
            if np.median(err) > 1.5:
                continue
            if any(
                min(np.ptp(p, axis=0)) < 40 or cv.contourArea(cv.convexHull(p)) < 1800
                for p in (src_pts, dst_pts)
            ):
                continue
            im = verification_image(b)
            original = verification_image(a)
            if im is None or original is None:
                raise ValueError(f"Cannot recover verification images {a}, {b}")
            aligned = cv.warpAffine(original, mat, im.shape[::-1])
            mask = np.zeros_like(im)
            cv.fillConvexPoly(mask, cv.convexHull(dst_pts.astype("i")), 255)
            for plane in (aligned, im):
                mask &= cv.inRange(plane, 8, 247)
            sel = mask > 0
            if sel.sum() < 1400:
                continue

            def corr(u, v):
                if min(u.std(), v.std()) < 2:
                    return -1
                return float(np.corrcoef(u, v)[0, 1])

            ncc = corr(aligned[sel], im[sel])
            if ncc < 0.72:
                continue
            u, v = [
                p.astype("f") - cv.GaussianBlur(p, (0, 0), 2) for p in (aligned, im)
            ]
            hp = corr(u[sel], v[sel])
            hits.append(
                {
                    "pmcid_a": Path(a).parent.name,
                    "pmcid_b": Path(b).parent.name,
                    "figure_a": Path(a).name,
                    "figure_b": Path(b).name,
                    "affine_a_to_b": mat.tolist(),
                    "horizontal_flip": bool(flip),
                    "inliers": len(src_pts),
                    "median_error_px": float(np.median(err)),
                    "ncc": ncc,
                    "highpass_ncc": hp,
                    "shape_b": im.shape,
                    "shape_a": original.shape,
                    "box_a": cv.boundingRect(src_pts),
                    "box_b": cv.boundingRect(dst_pts),
                    "mask_pixels": int(sel.sum()),
                }
            )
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
    parser.add_argument("stage", choices=commands)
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
    commands[args.stage]()
