# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "opencv-python-headless>=4.10,<5", "numpy>=2,<3", "pillow>=11",
#   "psycopg[binary]>=3.2,<4", "requests>=2.32,<3", "defusedxml>=0.7", "lxml>=5",
# ]
# ///
"""Screen within-lab PMC pairs for shared image regions. Hits require manual review.

Boxes are xywh on working images (long side at most 1600). The affine matrix
maps B onto A. Original files and hashes are retained for independent checks.
"""

import argparse
import hashlib
import json
import re
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from urllib.parse import quote

import cv2 as cv
import numpy as np
from defusedxml import ElementTree as ET
from PIL import Image
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "python")]

from batch_scanner.fetch import FIGURES, S3, XML, Package
from batch_scanner.image_embeddings import (
    FeatureCache,
    digest,
    masked_sift_features,
    normalize_luminance_clahe,
    root,
)
from scripts.audit_db import connect
from scripts.cross_paper_image_index_pg import _corr, _dog

BASE = Path.home() / ".cache/blast_radius"
SCANNER = "batch_v10/lab_cross_paper_sift"
MAX_FIGURES = 24


def seed_info(db, clusters):
    ids = sorted({p["pmcid"] for c in clusters for p in c["seed_papers"]})
    rows = db.execute(
        """SELECT f.paper_id, p.title,
                  bool_or(f.category_canonical='unexplained_image_duplication') AS image,
                  bool_or(f.effective_severity='critical') AS critical
           FROM findings f LEFT JOIN papers p ON p.pmcid=f.paper_id
           WHERE f.effective_verdict='confirmed' AND f.paper_id=ANY(%s)
           GROUP BY f.paper_id, p.title""",
        (ids,),
    )
    return {r["paper_id"]: r for r in rows}


def rank_clusters(clusters, info, minimum=2, maximum=12):
    ranked = []
    for cluster in clusters:
        seeds = {p["pmcid"]: p for p in cluster["seed_papers"] if p["pmcid"] in info}
        flags = [info[pid] for pid in seeds]
        papers = {}
        for pid, seed in seeds.items():
            pmc = pid if re.fullmatch(r"PMC\d+", pid) else seed.get("openalex_pmcid")
            if re.fullmatch(r"PMC\d+", pmc or ""):
                papers[pmc] = dict(
                    seed, pmcid=pmc, title=info[pid].get("title") or seed.get("title")
                )
        seed_ids = list(papers)
        siblings = sorted(
            (
                p
                for p in cluster["sibling_papers"]
                if p.get("pmcid") not in papers
                and re.fullmatch(r"PMC\d+", p.get("pmcid") or "")
            ),
            key=lambda p: -(p.get("citations") or 0),
        )
        for p in siblings:
            papers.setdefault(p["pmcid"], p)
        if len(papers) < max(2, minimum):
            continue
        rank = (
            any(f["image"] for f in flags),
            sum(bool(f["critical"]) for f in flags),
            len(papers),
            max((p.get("citations") or 0 for p in siblings), default=0),
        )
        ranked.append(
            {
                "rank": rank,
                "author_id": cluster["author_id"],
                "author_name": cluster["display_name"],
                "seed_papers": seed_ids,
                "papers": list(papers.values())[: max(maximum, len(seed_ids))],
            }
        )
    return sorted(ranked, key=lambda c: c["rank"], reverse=True)


def s3_files(pkg, pid):
    """List the current version. Download only XML and referenced graphics."""
    with pkg.session.get(
        S3, params={"list-type": 2, "prefix": pid + "."}, timeout=15
    ) as r:
        r.raise_for_status()
        keys = [k.text for k in ET.fromstring(r.content).findall("{*}Contents/{*}Key")]
    version = max(int(k.split("/")[0].split(".")[1]) for k in keys)
    files = {Path(k).name: k for k in keys if k.startswith(f"{pid}.{version}/")}
    xml = next(k for name, k in files.items() if Path(name).suffix.lower() in XML)
    pkg.download(S3 + quote(xml), "article.xml")
    return files


def figure_files(doc, files):
    graphics = [
        (i, g.get("{http://www.w3.org/1999/xlink}href", ""))
        for fig in doc.findall(".//fig")
        for i, g in enumerate(fig.findall(".//graphic"))
    ]
    selected = {}
    for _, href in sorted(graphics, key=lambda item: item[0]):
        name = Path(href).name
        if Path(name).suffix.lower() in FIGURES:
            name = Path(name).stem
        for filename, source in files.items():
            path = Path(filename)
            if path.suffix.lower() in FIGURES and (
                path.stem == name or path.stem.endswith("-" + name)
            ):
                selected[filename] = source
                break
        if len(selected) == MAX_FIGURES:
            break
    return selected


def fetch_provider(pkg, provider, pid):
    """Stage original figures and a manifest in the temporary package directory."""
    folder = pkg.root
    if provider == "s3":
        files = s3_files(pkg, pid)
    else:
        getattr(pkg, provider)({"pmcid": pid})
        # Package.unpack prefixes archive members with stem and index.
        files = {
            re.sub(r"^(article|supp)-\d+-", "", p.name): p for p in folder.iterdir()
        }
    xml = max(
        (p for p in folder.iterdir() if p.suffix.lower() in XML),
        key=lambda p: p.stat().st_size,
    )
    doc = ET.parse(xml)
    figures = {}
    for name, source in figure_files(doc, files).items():
        if provider == "s3":
            pkg.download(S3 + quote(source), name)
            source = folder / name
        try:
            with Image.open(source) as im:
                if im.width * im.height > 25_000_000 or min(im.size) < 48:
                    continue
        except (OSError, Image.DecompressionBombError):
            continue
        figures[name] = digest(source)
        if source.name != name:
            source.replace(folder / name)
    title = doc.find(".//article-title")
    return {
        "source": provider,
        "kind": doc.getroot().get("article-type"),
        "title": "".join(title.itertext()) if title is not None else "",
        "figures": figures,
    }


def fetch_paper(pid, cache_dir):
    dest = cache_dir / pid
    marker = dest / ".done"
    if marker.exists():
        meta = json.loads(marker.read_text())
        if all((dest / name).is_file() for name in meta["figures"]):
            return dict(meta, cached=True)
    dest.mkdir(parents=True, exist_ok=True)
    errors = []
    for provider in ("s3", "ftp", "europe"):
        try:
            with tempfile.TemporaryDirectory(dir=dest) as tmp:
                folder = Path(tmp)
                pkg = Package(folder)
                with pkg.session:
                    meta = fetch_provider(pkg, provider, pid)
                if not meta["figures"]:
                    errors.append(provider + "=no-figures")
                    continue
                for name in meta["figures"]:
                    (folder / name).replace(dest / name)
                (folder / ".done").write_text(json.dumps(meta))
                (folder / ".done").replace(marker)
                return meta
        except Exception as exc:  # noqa: BLE001 - isolate malformed provider packages
            errors.append(f"{provider}={type(exc).__name__}")
    print(pid, *errors, file=sys.stderr, flush=True)
    return {"figures": {}, "source": "failed"}


def working_image(path):
    bgr = cv.imread(str(path), cv.IMREAD_COLOR | cv.IMREAD_IGNORE_ORIENTATION)
    if bgr is None:
        raise ValueError("undecodable image")
    ratio = 1600 / max(bgr.shape[:2])
    if ratio < 1:
        size = tuple(max(1, round(dim * ratio)) for dim in bgr.shape[1::-1])
        bgr = cv.resize(bgr, size, interpolation=cv.INTER_AREA)
    return bgr


@dataclass
class Figure:
    path: Path
    sha: str
    xy: np.ndarray
    desc: np.ndarray
    keep: np.ndarray
    tree: cv.flann_Index


def load_figure(path, sha, cache):
    def extract():
        xy, bins, keep = masked_sift_features(working_image(path))
        return {"xy": xy, "bins": bins, "keep": np.packbits(keep, axis=1)}

    try:
        data = cache.obtain(f"{sha}-masked_sift_v1", extract)
    except (cv.error, ValueError) as exc:
        print(path.name, type(exc).__name__, file=sys.stderr)
        return
    if len(data["xy"]) < 25:
        return
    desc = root(data["bins"])
    cv.setRNGSeed(0)
    tree = cv.flann_Index(desc, {"algorithm": 1, "trees": 4})
    return Figure(path, sha, data["xy"], desc, data["keep"], tree)


def ratio_matches(desc, tree):
    ids, dist = tree.knnSearch(desc, 2, params={"checks": 32})
    # FLANN reports squared L2 distances.
    ok = np.flatnonzero(dist[:, 0] < 0.72**2 * dist[:, 1])
    return ok, ids[ok, 0]


def planes(fig):
    bgr = working_image(fig.path)
    raw = cv.cvtColor(bgr, cv.COLOR_BGR2GRAY)
    keep = np.unpackbits(fig.keep, axis=1, count=raw.shape[1])
    # Exclude locally smooth fields on each side before alignment.
    detail = cv.morphologyEx(raw, cv.MORPH_GRADIENT, np.ones((5, 5), "B"))
    return raw, normalize_luminance_clahe(bgr), (keep & (detail >= 12)) * 255


def mutual_matches(a, b):
    """Query the smaller set first, then reverse-check only ratio survivors."""
    first, second = (a, b) if len(a.xy) <= len(b.xy) else (b, a)
    i, j = ratio_matches(first.desc, second.tree)
    if len(i) < 25:
        return
    valid, back = ratio_matches(second.desc[j], first.tree)
    ok = valid[back == i[valid]]
    if len(ok) < 25:
        return
    x, y = first.xy[i[ok]], second.xy[j[ok]]
    return (x, y) if first is a else (y, x)


def verify(a, b):
    matches = mutual_matches(a, b)
    if matches is None:
        return
    dst, src = matches
    matrix, inliers = cv.estimateAffine2D(
        src, dst, method=cv.RANSAC, ransacReprojThreshold=4.0
    )
    if matrix is None or not np.isfinite(matrix).all() or inliers.sum() < 20:
        return
    linear = matrix[:, :2]
    major, minor = np.linalg.svd(linear, compute_uv=False)
    if minor < 0.25 or major > 4 or major > 1.35 * minor or np.linalg.det(linear) <= 0:
        return
    keep = inliers.ravel() > 0
    dst, src = dst[keep], src[keep]
    box_a, box_b = cv.boundingRect(dst), cv.boundingRect(src)
    if any(min(box[2:]) < 48 for box in (box_a, box_b)):
        return

    raw_a, norm_a, valid_a = planes(a)
    raw_b, norm_b, valid_b = planes(b)

    def warp(plane):
        return cv.warpAffine(plane, matrix, raw_a.shape[::-1])

    # Test only the area supported by the correspondences. All interpolated
    # source pixels must be valid, including those at the edge of B.
    hull = np.zeros_like(raw_a)
    cv.fillConvexPoly(hull, cv.convexHull(np.int32(dst)), 255)
    mask = (hull & valid_a & warp(valid_b)) == 255
    overlap = int(mask.sum())
    if overlap < 1600:
        return
    raw_x, raw_y = raw_a[mask].astype("f"), warp(raw_b)[mask].astype("f")
    if min(raw_x.std(), raw_y.std()) < 12:
        return
    raw_zncc = _corr(raw_x, raw_y)
    aligned = warp(norm_b)
    zncc = _corr(norm_a[mask].astype("f"), aligned[mask].astype("f"))
    if min(zncc, raw_zncc) < 0.85:
        return
    # A common brightness ramp alone must not drive the correlation.
    x, y = _dog(norm_a)[mask], _dog(aligned)[mask]
    if min(x.std(), y.std()) < 2 or _corr(x, y) < 0.68:
        return
    return {
        "inliers": len(dst),
        "zncc": zncc,
        "raw_zncc": raw_zncc,
        "overlap_px": overlap,
        "scale": float(np.sqrt(np.linalg.det(linear))),
        "rotation_deg": float(np.degrees(np.arctan2(linear[1, 0], linear[0, 0]))),
        "bbox_a": box_a,
        "bbox_b": box_b,
        "matrix_b_to_a": matrix.tolist(),
        "shape_a": raw_a.shape,
        "shape_b": raw_b.shape,
    }


def paper_pairs(cluster, seen):
    papers = {p["pmcid"]: p for p in cluster["papers"]}
    for a, b in combinations(sorted(papers), 2):
        if (a, b) not in seen:
            seen.add((a, b))
            yield papers[a], papers[b]


def is_republication(p, q):
    for key in ("doi", "title"):
        left, right = (str(item.get(key) or "").strip().casefold() for item in (p, q))
        if left and left == right:
            return True
    return any(
        item.get("kind") in {"review-article", "reprint", "correction", "translation"}
        or re.match(
            r"^(review|reprint|correction|erratum)\b",
            item.get("title") or "",
            re.IGNORECASE,
        )
        for item in (p, q)
    )


def match_pair(cluster, p, q, figures):
    a, b = p["pmcid"], q["pmcid"]
    if a >= b:
        raise ValueError("Expected distinct, ordered papers")
    republication = is_republication(p, q)
    best = None
    for fa in figures[a]:
        for fb in figures[b]:
            if fa.sha == fb.sha and republication:
                continue
            hit = verify(fa, fb)
            if not hit:
                continue
            quality = (hit["zncc"], hit["inliers"], hit["overlap_px"])
            if best is None or quality > best[0]:
                best = quality, hit, fa, fb
    if best is None:
        return
    _, hit, fa, fb = best
    fingerprint = hashlib.sha256(f"{a}:{fa.sha}:{b}:{fb.sha}".encode()).hexdigest()
    return dict(
        paper_a=a,
        paper_b=b,
        title_a=p.get("title"),
        title_b=q.get("title"),
        year_a=p.get("year"),
        year_b=q.get("year"),
        author_id=cluster["author_id"],
        author_name=cluster["author_name"],
        seed_papers=cluster["seed_papers"],
        fig_a=fa.path.name,
        fig_b=fb.path.name,
        sha256_a=fa.sha,
        sha256_b=fb.sha,
        fingerprint=fingerprint,
        **hit,
    )


def insert_hits(db, hits):
    db.execute("SELECT pg_advisory_xact_lock(99001)")
    count = 0
    for hit in hits:
        a, b = hit["paper_a"], hit["paper_b"]
        seeds = hit["seed_papers"]
        if (a in seeds) != (b in seeds):
            target, other = (b, a) if a in seeds else (a, b)
        elif (hit["year_a"] or 0) > (hit["year_b"] or 0):
            target, other = a, b
        else:
            target, other = b, a
        summary = (
            f"Cross-paper lab image match with {other} ({hit['fig_a']} vs {hit['fig_b']}, "
            f"ZNCC={hit['zncc']:.3f}, {hit['inliers']} inliers)"
        )
        result = db.execute(
            """INSERT INTO scanner_hits(id,paper_id,scanner_name,score,status,summary,evidence_json)
               SELECT (SELECT COALESCE(MAX(id),0)+1 FROM scanner_hits),%s,%s,%s,'new',%s,%s
               WHERE NOT EXISTS (
                   SELECT 1 FROM scanner_hits WHERE paper_id=%s AND scanner_name=%s
                   AND evidence_json->>'fingerprint'=%s
               )""",
            (
                target,
                SCANNER,
                min(0.99, round(hit["zncc"], 3)),
                summary,
                Jsonb(dict(hit, other_paper_id=other)),
                target,
                SCANNER,
                hit["fingerprint"],
            ),
        )
        count += result.rowcount
    return count


def scan_cluster(cluster, meta, cache_dir, seen, pool):
    pairs = list(paper_pairs(cluster, seen))
    ids = sorted({p["pmcid"] for pair in pairs for p in pair})
    cache = FeatureCache(cache_dir / "features")
    figures = {pid: [] for pid in ids}
    jobs = [
        (pid, pool.submit(load_figure, cache_dir / pid / name, sha, cache))
        for pid in ids
        for name, sha in meta[pid]["figures"].items()
    ]
    for pid, job in jobs:
        fig = job.result()
        if fig is not None:
            figures[pid].append(fig)

    def compare(pair):
        p, q = pair
        return match_pair(cluster, p, q, figures)

    comparisons = sum(
        len(figures[p["pmcid"]]) * len(figures[q["pmcid"]]) for p, q in pairs
    )
    hits = [hit for hit in pool.map(compare, pairs) if hit]
    return comparisons, hits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clusters", type=Path, default=BASE / "lab_clusters.jsonl")
    parser.add_argument("--top-clusters", type=int, default=50)
    parser.add_argument("--max-papers-per-cluster", type=int, default=12)
    parser.add_argument("--min-papers-per-cluster", type=int, default=2)
    parser.add_argument("--cache-dir", type=Path, default=BASE / "lab_figures")
    parser.add_argument("--out", type=Path, default=BASE / "cross_paper_lab_hits.jsonl")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--insert-hits", action="store_true")
    args = parser.parse_args()
    if not 2 <= args.min_papers_per_cluster <= args.max_papers_per_cluster:
        parser.error("Require 2 <= minimum papers <= maximum papers")
    if min(args.top_clusters, args.workers) < 1:
        parser.error("Cluster and worker counts must be positive")
    start = time.monotonic()
    with args.clusters.expanduser().open() as source:
        clusters = [json.loads(line) for line in source if line.strip()]
    with connect() as db:
        info = seed_info(db, clusters)
    selected = rank_clusters(
        clusters, info, args.min_papers_per_cluster, args.max_papers_per_cluster
    )[: args.top_clusters]
    ids = {p["pmcid"] for c in selected for p in c["papers"]}
    cache_dir, out = args.cache_dir.expanduser(), args.out.expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    total = inserted = compared = 0
    print(
        f"clusters={len(selected)} papers={len(ids)} insert={args.insert_hits}",
        flush=True,
    )
    # Bound outstanding downloads and start emitting results before fetching
    # the entire sweep. Shared papers (including failed downloads) run once.
    meta = {}
    with ThreadPoolExecutor(args.workers) as pool, out.open("w") as output:
        for index, cluster in enumerate(selected):
            if index % args.workers == 0:
                batch = selected[index : index + args.workers]
                pending = sorted(
                    {p["pmcid"] for c in batch for p in c["papers"]} - meta.keys()
                )
                fetch_start = time.monotonic()
                results = pool.map(lambda pid: fetch_paper(pid, cache_dir), pending)
                meta.update(zip(pending, results))
                sources = Counter(meta[pid]["source"] for pid in pending)
                cached = sum(bool(meta[pid].get("cached")) for pid in pending)
                count = sum(len(meta[pid]["figures"]) for pid in pending)
                print(
                    f"sources={dict(sources)} cached={cached} figures={count} "
                    f"fetch_s={time.monotonic() - fetch_start:.1f}",
                    flush=True,
                )
            for paper in cluster["papers"]:
                m = meta[paper["pmcid"]]
                paper.update(
                    kind=m.get("kind"), title=paper.get("title") or m.get("title")
                )
            comparisons, hits = scan_cluster(cluster, meta, cache_dir, seen, pool)
            for hit in hits:
                print(json.dumps(hit), file=output, flush=True)
            if args.insert_hits and hits:
                with connect() as db:
                    inserted += insert_hits(db, hits)
            total += len(hits)
            compared += comparisons
            print(
                f"{cluster['author_id']} comparisons={comparisons} hits={len(hits)} "
                f"elapsed_s={time.monotonic() - start:.1f}",
                flush=True,
            )
    print(
        f"pairs={len(seen)} comparisons={compared} hits={total} inserted={inserted} "
        f"elapsed_s={time.monotonic() - start:.1f}"
    )


if __name__ == "__main__":
    main()
