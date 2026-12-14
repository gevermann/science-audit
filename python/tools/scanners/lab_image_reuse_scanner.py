"""Cross-paper photo reuse triage. Run as a module with --author A5088998527
or --pmcids PMC... PMC... (one group). A match requires contextual review.
"""

import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from urllib.parse import quote, unquote

import cv2 as cv
import numpy as np
import requests
from lxml import etree

from tools import db
from tools.ingest import OPENALEX_BASE, PMC_S3_BASE

OUT = db.ROOT_DIR / "data/sweeps/clinical_scanners"
SCANNER = "lab_image_reuse"
cv.setNumThreads(1)


def get(url, **params):
    for i in range(3):
        response = requests.get(url, params=params, timeout=40)
        if response.status_code not in (429, 500, 502, 503, 504) or i == 2:
            response.raise_for_status()
            return response
        time.sleep(int(response.headers.get("Retry-After", 40 if response.status_code == 429 else 2**i)))


def discover(author, target):
    if not re.fullmatch("A[0-9]+", author):
        raise ValueError("Use an OpenAlex author ID to disambiguate names")
    path = OUT / f"{author}.json"
    if path.exists() and json.loads(path.read_text()):
        return json.loads(path.read_text())
    rows = {}
    for page in range(1, 11):
        works = get(
            OPENALEX_BASE + "/works",
            filter=f"author.id:{author},is_oa:true,type:article,has_pmcid:true",
            select="id,title,cited_by_count,ids,authorships",
            sort="cited_by_count:desc",
            per_page=100,
            page=page,
        ).json()["results"]
        for w in works:
            if not w["authorships"]:
                continue
            last = w["authorships"][-1]
            if (
                last["author_position"] != "last"
                or last["author"]["id"] != "https://openalex.org/" + author
            ):
                continue
            match = re.search(r"\d+/*$", w["ids"].get("pmcid") or "")
            if match:
                pmc = "PMC" + match[0].strip("/")
                rows[pmc] = {
                    "id": w["id"],
                    "title": w["title"],
                    "citations": w["cited_by_count"],
                    "pmcid": pmc,
                    "last": last["author"]["display_name"],
                }
        if len(rows) >= target * 4 or len(works) < 100:
            break
    path.write_text(json.dumps(list(rows.values()), indent=2))
    return list(rows.values())


def graphics(root, keys):
    files = {
        Path(k).name: k for k in keys if re.search(r"\.(?:jpe?g|png|tiff?|gif|webp)$", k, re.IGNORECASE)
    }
    selected = {}
    for fig in root.xpath(
        "//fig[not(ancestor::supplementary-material or ancestor::app or ancestor::sub-article)]"
    ):
        label = "".join(fig.xpath("./label//text()"))
        if re.search(r"supp|\bS\d+", label, re.IGNORECASE):
            continue
        for href in fig.xpath(
            './/graphic[not(ancestor::supplementary-material)]/@*[local-name()="href"]'
        ):
            name = Path(unquote(href)).name
            for filename, key in files.items():
                if filename == name or Path(filename).stem == name:
                    selected[key] = label
    return selected


def fetch(row):
    pmc = row["pmcid"]
    if not re.fullmatch(r"PMC\d+", pmc):
        raise ValueError(pmc)
    folder = OUT / "figures" / pmc
    manifest = folder / "manifest.json"
    if manifest.exists():
        return json.loads(manifest.read_text())
    keys = []
    params = {"list-type": 2, "prefix": pmc + "."}
    while True:
        listing = etree.fromstring(get(PMC_S3_BASE, **params).content)
        keys.extend(k.text for k in listing.findall(".//{*}Key"))
        token = listing.findtext("{*}NextContinuationToken")
        if not token:
            break
        params["continuation-token"] = token
    xmls = [k for k in keys if re.fullmatch(rf"({pmc}\.\d+)/\1\.xml", k)]
    if not xmls:
        return dict(**row, skip="no S3 JATS")
    xml = max(xmls, key=lambda k: int(k.split(".")[1].split("/")[0]))
    version = xml.split("/")[0]
    folder.mkdir(parents=True, exist_ok=True)

    def download(key):
        path = folder / Path(key).name
        if not path.exists():
            path.write_bytes(get(PMC_S3_BASE + "/" + quote(key)).content)
        return path

    root = etree.parse(download(xml), etree.XMLParser(resolve_entities=False))
    if root.getroot().get("article-type") != "research-article":
        return dict(**row, skip="not research-article")
    figures = graphics(root, [k for k in keys if k.startswith(version + "/")])
    for key in figures:
        download(key)
    result = dict(**row, xml=xml, figures=figures)
    manifest.write_text(json.dumps(result, indent=2))
    return result


def collect(rows, limit):
    def attempt(row):
        try:
            return fetch(row)
        except (requests.RequestException, etree.XMLSyntaxError) as exc:
            return dict(**row, skip=str(exc))

    papers, skipped = [], []
    with ThreadPoolExecutor(6) as pool:
        while rows and len(papers) < limit:
            n = min(6, limit - len(papers))
            for record in pool.map(attempt, rows[:n]):
                (papers if record.get("figures") else skipped).append(record)
                print(record["pmcid"], record.get("skip", len(record.get("figures", {}))), flush=True)
            rows = rows[n:]
    return papers, skipped


@dataclass
class Features:
    points: np.ndarray
    descriptors: np.ndarray


@dataclass
class Figure:
    key: str
    pixels: np.ndarray
    texture: np.ndarray
    features: dict


def extract(key, gray):
    scale = min(1.0, 1450 / max(gray.shape))
    if scale < 1:
        gray = cv.resize(gray, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)

    # Local variability and a high fraction of non-flat, non-saturated pixels
    # reject blank margins, axes and most black-on-white lettering.
    def average(x):
        return cv.boxFilter(x.astype(np.float32), -1, (23, 23))

    levels = gray.astype(np.float32)
    detail = cv.absdiff(gray, cv.GaussianBlur(gray, (0, 0), 1.5))
    mask = (
        (average(levels**2) - average(levels) ** 2 > 36)
        & (average((gray > 6) & (gray < 249)) > 0.60)
        & (average(detail >= 3) > 0.32)
    ).astype(np.uint8)
    sift = cv.SIFT_create(contrastThreshold=0.023)
    variants = {}
    for flip in (False, True):
        image = cv.flip(gray, 1) if flip else gray
        region = cv.flip(mask, 1) if flip else mask
        for invert in (False, True):
            # SIFT's nfeatures is applied before masking. Select after masking
            # so that an abundance of text cannot crowd out the photo regions.
            pixels = 255 - image if invert else image
            points = sorted(sift.detect(pixels, region), key=lambda p: -p.response)[:650]
            if len(points) < 8:
                continue
            points, descriptors = sift.compute(pixels, points)
            rootsift = np.sqrt(descriptors / np.maximum(descriptors.sum(axis=1, keepdims=True), 1))
            xy = np.float32([p.pt for p in points])
            if flip:
                xy[:, 0] = gray.shape[1] - 1 - xy[:, 0]
            variants[flip, invert] = Features(xy, rootsift)
    return Figure(key, gray, mask, variants)


def ncc(x, y):
    x = x - x.mean()
    y = y - y.mean()
    return float((x * y).sum() / max(1.0, np.sqrt((x * x).sum() * (y * y).sum())))


def confirm(a, b, src, dst, invert, overlay):
    affine, keep = cv.estimateAffine2D(
        src, dst, method=cv.RANSAC, ransacReprojThreshold=2.5, maxIters=1500
    )
    if affine is None or keep.sum() < 8:
        return
    scales = np.linalg.svd(affine[:, :2], compute_uv=False)
    if scales[-1] < 0.2 or scales[0] > 5 or scales[0] > 2 * scales[-1]:
        return
    hull = cv.convexHull(dst[keep.ravel().astype(bool)]).astype(np.int32)
    if cv.contourArea(hull) < 1200:
        return
    x, y, w, h = cv.boundingRect(hull)
    local = affine.copy()
    local[:, 2] -= [x, y]
    warp = cv.warpAffine(a.pixels, local, (w, h))
    if invert:
        warp = 255 - warp
    target = b.pixels[y : y + h, x : x + w]
    region = cv.fillConvexPoly(np.zeros_like(target), hull - [x, y], 1)
    region &= cv.warpAffine(a.texture, local, (w, h), flags=cv.INTER_NEAREST)
    region &= b.texture[y : y + h, x : x + w]
    mask = cv.erode(region, np.ones((3, 3), np.uint8)).astype(bool)
    if mask.sum() < 1000:
        return

    def highpass(im):
        plane = im.astype(np.float32)
        return plane - cv.GaussianBlur(plane, (0, 0), 1.8)

    u, v = highpass(warp), highpass(target)
    score = ncc(u[mask], v[mask])
    if score <= 0.50:
        return
    controls = []
    for axis in [0, 1]:
        for offset in [-13, 13]:
            usable = mask & np.roll(mask, offset, axis)
            edge = slice(0, offset) if offset > 0 else slice(offset, None)
            if axis:
                usable[:, edge] = False
            else:
                usable[edge, :] = False
            if usable.sum() >= 300:
                controls.append(ncc(u[usable], np.roll(v, offset, axis)[usable]))
    if len(controls) < 2 or max(map(abs, controls)) >= 0.15:
        return
    overlay.parent.mkdir(parents=True, exist_ok=True)
    if not cv.imwrite(str(overlay), cv.merge((target, warp, target))):
        raise OSError(overlay)
    return {
        "source": a.key,
        "target": b.key,
        "inverted": invert,
        "reflected": bool(np.linalg.det(affine[:, :2]) < 0),
        "inliers": int(keep.sum()),
        "matrix": affine.tolist(),
        "target_box": [x, y, w, h],
        "source_shape": a.pixels.shape,
        "target_shape": b.pixels.shape,
        "pixels": int(mask.sum()),
        "ncc": score,
        "controls": controls,
        "overlay": str(overlay.relative_to(OUT)),
    }


def compare(a, b, directory):
    fixed = b.features.get((False, False))
    if fixed is None:
        return
    matcher = cv.BFMatcher(cv.NORM_L2)
    for (_, invert), moving in a.features.items():
        pairs = matcher.knnMatch(moving.descriptors, fixed.descriptors, k=2)
        # One vote per destination point, even for repeated labels.
        hits = {m.trainIdx: m.queryIdx for m, n in pairs if m.distance < 0.74 * n.distance}
        if len(hits) < 8:
            continue
        src = moving.points[list(hits.values())]
        dst = fixed.points[list(hits)]
        name = (a.key + "__" + b.key).replace("/", "_") + ".png"
        evidence = confirm(a, b, src, dst, invert, directory / name)
        if evidence:
            return evidence


def read_figure(key):
    version, filename = key.split("/")
    path = OUT / "figures" / version.split(".")[0] / filename
    pixels = cv.imread(str(path), cv.IMREAD_GRAYSCALE)
    if pixels is None:
        raise ValueError(f"Undecodable figure {key}")
    return extract(key, pixels)


def scan(papers, workers=5):
    keys = [key for paper in papers for key in paper["figures"]]
    with ThreadPoolExecutor(workers) as pool:
        images = dict(zip(keys, pool.map(read_figure, keys)))
        pairs = [
            (images[u], images[v])
            for a, b in combinations(papers, 2)
            if a["pmcid"] != b["pmcid"]
            for u in a["figures"]
            for v in b["figures"]
        ]
        print(len(images), "figures,", len(pairs), "pairs", flush=True)
        hits = [m for m in pool.map(lambda p: compare(*p, OUT / "overlays"), pairs) if m]
    return {
        "figures": len(images),
        "textured": sum(bool(f.features) for f in images.values()),
        "pairs": len(pairs),
        "matchable": sum(bool(a.features and b.features) for a, b in pairs),
        "hits": hits,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--author", help="OpenAlex last author ID")
    group.add_argument("--pmcids", nargs="+")
    parser.add_argument("--limit", type=int, default=10, help="Number of papers for author search")
    parser.add_argument("--log", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    if args.author:
        rows = discover(args.author, args.limit)
        label = args.author
    else:
        rows = [{"pmcid": p} for p in dict.fromkeys(args.pmcids)]
        label = "group-" + rows[0]["pmcid"]
    papers, skipped = collect(rows, args.limit if args.author else len(rows))
    if len(papers) < 2:
        raise ValueError(f"Need at least two papers with figures. Skipped {skipped}")
    ready = time.monotonic()
    result = scan(papers)
    elapsed = time.monotonic() - ready
    result.update(
        group=label,
        papers=len(papers),
        collection_sec=ready - start,
        scan_sec=elapsed,
        ms_per_paper=elapsed * 1000 / len(papers),
    )
    if args.log:
        run = db.log_sweep_run(
            SCANNER,
            f"PMC OA figures {label}",
            len(papers),
            result["pairs"],
            len(result["hits"]),
            duration_sec=elapsed,
            metrics=result,
        )
        result["sweep_id"] = run
        result["benchmark_id"] = db.add_detector_benchmark(
            SCANNER,
            "smoke",
            len(papers),
            result["pairs"],
            elapsed,
            raw_hits=len(result["hits"]),
            notes=f"{label} sweep {run}, scan only, cross-paper figure pairs",
        )
    print(json.dumps(result, indent=2))
    (OUT / (label + "-scan.json")).write_text(
        json.dumps(dict(**result, sources=papers, skipped=skipped), indent=2)
    )


if __name__ == "__main__":
    main()
