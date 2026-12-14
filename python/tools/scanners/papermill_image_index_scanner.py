"""Cross-publication raster triage. Run as a module from the workspace root.

Duplicates are collapsed by (PMCID, SHA256), never across papers. Coordinates
are in the working raster (long edge capped at 1400). Index hits are leads
only. Publication context and uncropped panels require independent review.
"""

import argparse
import hashlib
import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import cv2 as cv
import numpy as np
from lxml import etree

from tools.scanners import intrapaper_image_forensics_scanner as photo

OUT = Path("data/sweeps/papermill_image_index_w10")
PMCID = re.compile(r"PMC\d+")
cv.setNumThreads(1)


@dataclass(frozen=True)
class Raster:
    paper: str
    path: str
    sha: str


def inventory(root=Path("data")):
    seen = set()
    loose = (
        json.loads((OUT / "loose.json").read_text())
        if (OUT / "loose.json").exists()
        else {}
    )
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            continue
        pmc = PMCID.search(loose.get(str(path), str(path)))
        if not pmc:
            continue
        if (
            str(path) not in loose
            and not path.parent.name.endswith("-embedded")
            and not {"figures", "supp_figures", "all_figs", "appendix"}.intersection(
                path.parts
            )
            and not (
                path.parent.parent.name == "papers"
                and re.match(r"gr\d+\.|\d+_.*_(Fig|MOESM)", path.name)
            )
        ):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        key = (pmc[0], digest)
        if key not in seen:
            seen.add(key)
            yield Raster(pmc[0], str(path), digest)


def read(path):
    g = cv.imread(str(path), cv.IMREAD_GRAYSCALE)
    if g is None:
        raise ValueError(path)
    if max(g.shape) > 1400:
        s = 1400 / max(g.shape)
        g = cv.resize(g, None, fx=s, fy=s, interpolation=cv.INTER_AREA)
    return g


DCT = cv.dct(np.eye(32, dtype=np.float32), flags=cv.DCT_ROWS).T[:8]


def hashes(im):
    """Full field plus four overlapping corner crops. [crop, D4, p/d]."""
    h, w = im.shape
    a, b = round(0.67 * h), round(0.67 * w)
    parts = [im] + [im[y : y + a, x : x + b] for y in (0, h - a) for x in (0, w - b)]
    small = np.float32(
        [cv.resize(p, (32, 32), interpolation=cv.INTER_AREA) for p in parts]
    )
    sym = np.stack(
        [
            np.rot90(t, k, axes=(1, 2))
            for t in (small, small[:, :, ::-1])
            for k in range(4)
        ],
        axis=1,
    ).copy()
    coeff = (DCT @ sym @ DCT.T).reshape(5, 8, 64)
    p = coeff > np.median(coeff, axis=-1, keepdims=True)
    # Smooth each cell before differencing to resist compression noise.
    cells = sym.reshape(5, 8, 8, 4, 8, 4).mean(axis=(3, 5))
    d = (cells > np.roll(cells, 1, axis=-1)).reshape(5, 8, 64)
    return np.packbits(np.stack([p, d], axis=2), axis=-1).view(np.uint64)[..., 0]


def regions(g):
    labels = photo.photo_mask(g)
    # A one-pixel gutter can disappear inside the texture window.
    white = (g >= 249).astype("uint8")
    for shape in ((1, 39), (39, 1)):
        labels[cv.morphologyEx(white, cv.MORPH_OPEN, np.ones(shape, "uint8")) > 0] = 0
    for contour in cv.findContours(
        (labels > 0).astype("uint8"), cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE
    )[0]:
        x, y, w, h = cv.boundingRect(contour)
        if min(w, h) < 30 or w * h < 1250:
            continue
        roi = g[y : y + h, x : x + w]
        if not photo.photographic_roi(roi):
            continue
        mask = (labels[y : y + h, x : x + w] > 0).astype("uint8")
        hist = np.bincount(roi[mask > 0] // 4) / mask.sum()
        if -np.sum(hist[hist > 0] * np.log2(hist[hist > 0])) < 2.65:
            continue
        yield (x, y, w, h), roi, mask


def describe(im, mask, limit):
    sift = cv.SIFT_create(contrastThreshold=0.018)
    points = sorted(sift.detect(im, mask), key=lambda p: -p.response)[:limit]
    if not points:
        return np.empty((0, 2), "f"), np.empty((0, 128), "f")
    points, d = sift.compute(im, points)
    return np.float32([p.pt for p in points]), np.sqrt(
        d / np.maximum(1, d.sum(1, keepdims=True))
    )


def extract(job):
    raster, cache = job
    dest = cache / (raster.sha + ".npz")
    if dest.exists():
        return
    boxes = []
    bits = []
    features = []
    owners = []
    for box, im, mask in regions(read(raster.path)):
        _, d = describe(im, mask, 64)
        owners.extend([len(boxes)] * len(d))
        features.append(np.rint(d * 255).astype("uint8"))
        bits.append(hashes(im))
        boxes.append(box)
    temp = dest.with_suffix(".tmp")
    with temp.open("wb") as f:
        np.savez(
            f,
            boxes=np.int32(boxes),
            hashes=np.array(bits, dtype="uint64"),
            owners=np.int32(owners),
            desc=np.vstack(features) if features else np.empty((0, 128), "uint8"),
        )
    temp.replace(dest)


def prepare(files, cache, workers):
    cache.mkdir(parents=True, exist_ok=True)
    jobs = {r.sha: (r, cache) for r in files}
    with ProcessPoolExecutor(workers) as pool:
        for i, _ in enumerate(pool.map(extract, jobs.values(), chunksize=6), 1):
            if i % 500 == 0:
                print("extracted", i, flush=True)


@dataclass(frozen=True)
class Panel:
    raster: Raster
    box: tuple


def known_pairs(db):
    pairs = set()
    for table in ("scanner_hits", "findings"):
        for row in db.execute(
            f"SELECT paper_id,title,summary,evidence_json FROM {table}"
        ):
            ids = set(PMCID.findall(" ".join(x or "" for x in row)))
            pairs.update(combinations(sorted(ids), 2))
    return pairs


def load(files, cache):
    panels = []
    bits = []
    descriptors = []
    owners = []
    for r in files:
        with np.load(cache / (r.sha + ".npz")) as z:
            boxes = z["boxes"]
            if not len(boxes):
                continue
            owners.append(z["owners"] + len(panels))
            panels.extend(Panel(r, tuple(map(int, b))) for b in boxes)
            bits.append(z["hashes"])
            descriptors.append(z["desc"])
    if not panels:
        return [], None, None, None
    return panels, np.concatenate(bits), np.vstack(descriptors), np.concatenate(owners)


def hash_pairs(bits):
    # Probe the untransformed index from all eight orientations. Stopwords
    # (common buckets) never expand to an unbounded Cartesian product.
    base = bits[:, :, 0].reshape(-1, 2)
    queries = bits.reshape(-1, 2)
    for shift in (0, 21, 42):

        def key(x, offset=shift):
            return ((x[:, 0] >> offset) & 2047) | (((x[:, 1] >> offset) & 1023) << 11)

        keys = key(base)
        order = keys.argsort()
        ordered = keys[order]
        probes = key(queries)
        lo = ordered.searchsorted(probes)
        count = ordered.searchsorted(probes, side="right") - lo
        count[count > 32] = 0
        for slot in range(count.max(initial=0)):
            i = np.flatnonzero(count > slot)
            j = order[lo[i] + slot]
            ok = (i // 40 != j // 5) & (
                np.bitwise_count(queries[i] ^ base[j]).sum(axis=1) <= 20
            )
            for a, b in zip(i[ok] // 40, j[ok] // 5):
                yield tuple(sorted((int(a), int(b))))


def reflected(x):
    # In keypoint coordinates reflection reverses y and signed angles.
    return x.reshape(-1, 4, 4, 8)[:, ::-1, :, [0, 7, 6, 5, 4, 3, 2, 1]].reshape(-1, 128)


def descriptor_pairs(d, owners, workers):
    """Bounded approximate KD search, then exact RootSIFT distance votes."""
    if len(d) < 8:
        return
    cv.setRNGSeed(31)

    # Pool adjacent orientation bins within each 4x4 spatial cell.
    def compact(x):
        return x.reshape(-1, 64, 2).sum(axis=2, dtype="float32")

    index = cv.flann_Index(compact(d), {"algorithm": 1, "trees": 3})
    offsets = np.searchsorted(owners, np.arange(int(owners[-1]) + 2))

    def query(start, flip):
        q = d[start : start + 4096]
        if flip:
            q = reflected(q)
        ids, _ = index.knnSearch(compact(q), 4, params={"checks": 24})
        a = owners[start : start + len(q)]
        i, k = np.nonzero(owners[ids] != a[:, None])
        j = ids[i, k]
        delta = np.float32(q[i]) - d[j]
        ok = np.einsum("ij,ij->i", delta, delta) < (255 * 0.43) ** 2
        keys = np.unique((i[ok].astype("int64") << 32) | owners[j[ok]])
        pairs = (a[keys >> 32].astype("int64") << 32) | (keys & 0xFFFFFFFF)
        return np.unique(pairs, return_counts=True)

    with ThreadPoolExecutor(workers) as pool:
        for flip in (False, True):
            votes = Counter()
            starts = range(0, len(d), 4096)
            for v, n in pool.map(query, starts, [flip] * len(starts)):
                votes.update(dict(zip(v.tolist(), n.tolist())))
            for pair, n in votes.items():
                if n < 3:
                    continue
                a, b = pair >> 32, pair & 0xFFFFFFFF
                x = d[offsets[a] : offsets[a + 1]]
                y = d[offsets[b] : offsets[b + 1]]
                if len(y) < 3:
                    continue
                # Repeated motifs can cast many votes at the same destination.
                # Require distinct targets and separation from the runner-up.
                matches = cv.BFMatcher().knnMatch(reflected(x) if flip else x, y, k=2)
                good = {
                    u.trainIdx
                    for u, v in matches
                    if u.distance < 0.75 * v.distance and u.distance < 0.43 * 255
                }
                if len(good) >= 3:
                    yield tuple(sorted((a, b)))


def retrieve(panels, bits, d, owners, known, workers=1):
    candidates = defaultdict(set)
    if panels:
        for method, pairs in [
            ("hash", hash_pairs(bits)),
            ("rootsift", descriptor_pairs(d, owners, workers)),
        ]:
            for i, j in pairs:
                a, b = sorted((panels[i].raster.paper, panels[j].raster.paper))
                if a != b and (a, b) not in known:
                    candidates[i, j].add(method)
    return candidates


def verify(a, b):
    def field(p):
        g = read(p.raster.path)
        x, y, w, h = p.box
        im = g[y : y + h, x : x + w]
        return photo.Figure(
            p.raster.paper, im, (photo.photo_mask(im) > 0).astype("uint8"), {}
        )

    left, right = field(a), field(b)
    xy, d = describe(right.pixels, right.mask, 1200)
    if len(d) < 8:
        return
    for flip in (False, True):
        src, q = describe(
            *[cv.flip(m, 1) if flip else m for m in (left.pixels, left.mask)], 1200
        )
        if len(q) < 8:
            continue
        if flip:
            src[:, 0] = left.pixels.shape[1] - 1 - src[:, 0]
        good = {}
        for u, v in cv.BFMatcher().knnMatch(q, d, k=2):
            if u.distance < 0.79 * v.distance:
                key = tuple(np.rint(xy[u.trainIdx]))
                if key not in good or u.distance < good[key].distance:
                    good[key] = u
        s = src[[u.queryIdx for u in good.values()]]
        t = xy[[u.trainIdx for u in good.values()]]
        for m, boxes, points in photo.fits(s, t, flip, False):
            result = photo.confirm(left, right, m, boxes[1], points)
            if result is None:
                continue
            hit, warp, target, mask = result
            hit.update(
                source_box=boxes[0],
                target_box=boxes[1],
                horizontal_flip=flip,
                clockwise_deg=float(np.degrees(np.arctan2(-m[0, 1], m[1, 1]))),
                scale=float(np.linalg.norm(m[:, 0])),
                matrix=m.tolist(),
                inliers=len(points),
            )
            yield hit, (left, right, boxes, warp, target, mask)


def scan(files, known, directory, workers, *, baseline=None):
    t = time.monotonic()
    cache = directory / "features"
    prepare(files, cache, workers)
    t1 = time.monotonic()
    panels, bits, d, owners = load(files, cache)
    stats = {
        "papers": len({r.paper for r in files}),
        "figures": len(files),
        "photo_figures": len({p.raster for p in panels}),
        "photo_papers": len({p.raster.paper for p in panels}),
        "panels": len(panels),
        "descriptors": len(d) if panels else 0,
        "prepare_sec": t1 - t,
    }
    print(stats, flush=True)
    candidates = retrieve(panels, bits, d, owners, known, workers)
    if baseline is not None:
        # Probe the joint index, then verify only pairs touching a new raster.
        def new(i):
            r = panels[i].raster
            return (r.paper, r.sha) not in baseline

        candidates = {
            pair: m for pair, m in candidates.items() if any(new(i) for i in pair)
        }
        stats["added_rasters"] = sum((r.paper, r.sha) not in baseline for r in files)
    t2 = time.monotonic()
    stats.update(
        index_sec=t2 - t1,
        candidates=len(candidates),
        retrieval=dict(
            Counter(method for methods in candidates.values() for method in methods)
        ),
    )
    print(stats, flush=True)
    hits = []

    def match(pair):
        i, j = pair
        return list(verify(panels[i], panels[j]))

    with ThreadPoolExecutor(workers) as pool:
        pairs = sorted(candidates)
        for (i, j), results in zip(pairs, pool.map(match, pairs)):
            methods = candidates[i, j]
            a, b = panels[i], panels[j]
            for hit, images in results:
                path = (
                    directory
                    / "overlays"
                    / f"{a.raster.paper}-{b.raster.paper}-{len(hits):03}.png"
                )
                photo.overlay(path, *images, hit)
                hit.update(
                    overlay_path=str(path),
                    retrieval=sorted(methods),
                    papers=[dict(**p.raster.__dict__, panel=p.box) for p in (a, b)],
                )
                hits.append(hit)
                print(path, hit["ncc"], flush=True)
    stats.update(verification_sec=time.monotonic() - t2, verified_geometry=len(hits))
    return {"stats": stats, "hits": hits}


def text(element):
    return " ".join("".join(element.itertext()).split()) if element is not None else ""


def metadata(raster):
    path = Path(raster.path)
    p = raster.paper
    for parent in (
        path.parent,
        path.parent.parent,
        path.parent.parent.parent / "nct",
        Path("data/papers") / p,
    ):
        for file in sorted(parent.glob(p + "*.xml"), reverse=True):
            root = etree.parse(str(file), etree.XMLParser(resolve_entities=False))
            meta = root.find("front/article-meta")
            if meta is None:
                continue
            ids = meta.xpath(
                './article-id[@pub-id-type="pmc" or @pub-id-type="pmcid"]/text()'
            )
            if ids and not any(v.removeprefix("PMC") == p[3:] for v in ids):
                continue
            authors = []
            for person in meta.xpath('./contrib-group/contrib[@contrib-type="author"]'):
                name = person.find(".//name")
                if name is not None:
                    authors.append(
                        " ".join(
                            [text(name.find("given-names")), text(name.find("surname"))]
                        ).strip()
                    )
                else:
                    authors.append(
                        text(person.find("collab")) or text(person.find("string-name"))
                    )
            affs = []
            for aff in meta.xpath(".//aff"):
                org = aff.xpath(".//institution")
                if org:
                    affs.extend(map(text, org))
                else:
                    affs.append(re.sub(r"^\d+\s*", "", text(aff)))
            figs = [
                f
                for f in root.xpath("//fig")
                if any(
                    Path(u).name in (path.name, path.stem)
                    for u in f.xpath('.//graphic/@*[local-name()="href"]')
                )
            ]
            return {
                "xml": str(file),
                "title": text(meta.find("title-group/article-title")),
                "doi": meta.findtext('article-id[@pub-id-type="doi"]'),
                "journal": text(
                    root.find("front/journal-meta/journal-title-group/journal-title")
                ),
                "year": meta.findtext("pub-date/year"),
                "authors": authors,
                "institutions": affs,
                "figures": [
                    {"label": text(f.find("label")), "caption": text(f.find("caption"))}
                    for f in figs
                ],
            }
    return {}


def relationship(a, b):
    """Exact normalized bylines are a proxy for identity. Abstain on missing data."""

    def keys(record, field):
        return {re.sub(r"[\W_]+", "", v.casefold()) for v in record.get(field, []) if v}

    authors = keys(a, "authors") & keys(b, "authors")
    institutions = keys(a, "institutions") & keys(b, "institutions")
    complete = all(r.get("authors") and all(r["authors"]) for r in (a, b))
    classification = (
        "shared_author_cross_paper"
        if authors
        else (
            "unrelated_authors_mill_signal" if complete else "missing_author_metadata"
        )
    )
    return {
        "classification": classification,
        "author_overlap": len(authors) if complete else None,
        "shared_authors": sorted(authors),
        "shared_institutions": sorted(institutions),
    }


def non_assay(papers):
    """Preserve raw geometry for auditing, suppress explicit non-assay figures."""
    for paper in papers:
        for fig in paper.get("figures", []):
            c = fig["caption"]
            if photo.is_diagram(c) or re.match(
                r"^(?:patient flow diagram|a proposed model of|schematic |consort flow|study flow diagram)",
                c,
                re.IGNORECASE,
            ):
                return "diagram"
            if re.match(
                r"^cryo-em (?:maps|structures|cross-sections)", c, re.IGNORECASE
            ):
                return "structural reconstruction"
    return None


def enrich(result):
    for h in result["hits"]:
        for item in h["papers"]:
            item.update(metadata(Raster(item["paper"], item["path"], item["sha"])))
        h.update(relationship(*h["papers"]))
        h["context_exclusion"] = non_assay(h["papers"])
    result["stats"]["context_excluded"] = sum(
        bool(h["context_exclusion"]) for h in result["hits"]
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument(
        "--output", type=Path, default=OUT / "runs" / str(time.time_ns())
    )
    parser.add_argument(
        "--since",
        type=Path,
        help="Prior inventory. Verify pairs touching a newly added raster.",
    )
    parser.add_argument("--inventory", type=Path, help="replay a saved inventory")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.inventory:
        files = [Raster(**r) for r in json.loads(args.inventory.read_text())]
        for r in files:
            if hashlib.sha256(Path(r.path).read_bytes()).hexdigest() != r.sha:
                raise ValueError(r.path)
    else:
        files = list(inventory())
    (args.output / "inventory.json").write_text(
        json.dumps([r.__dict__ for r in files], indent=1)
    )
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        known = known_pairs(db)
    baseline = None
    if args.since:
        baseline = {(r["paper"], r["sha"]) for r in json.loads(args.since.read_text())}
    result = enrich(scan(files, known, args.output, args.workers, baseline=baseline))
    (args.output / "screen.json").write_text(json.dumps(result, indent=1))
    print(result["stats"])


if __name__ == "__main__":
    main()
