"""Wave 15. Candidate generation only. No automated writes to the audit database."""

import concurrent.futures as cf
import gzip
import hashlib
import itertools
import json
import os
import re
import sqlite3
import sys
import time
import zipfile
from fractions import Fraction as F
from functools import lru_cache
from pathlib import Path

import cv2 as cv
import numpy as np
import requests
from lxml import etree as et

cv.setNumThreads(1)
OUT = Path("data/sweeps/facs_corpus_w15")
S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
CUE = re.compile(
    r"flow[- ]cytom|\bFACS\b|annexin|apoptos|cell cycle|\b(?:CD[348]|FITC|PE|APC|PI)\b",
    re.IGNORECASE,
)
FLOW = re.compile(r"flow[- ]cytom|\bFACS\b|annexin", re.IGNORECASE)
PMC = re.compile(r"PMC\d{5,}", re.IGNORECASE)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=1) + "\n")


def parse(data):
    return et.fromstring(
        data, et.XMLParser(resolve_entities=False, no_network=True, recover=True)
    )


def plain(node):
    return " ".join("".join(node.itertext()).split())


def captions(root):
    return {
        Path(x.get("{http://www.w3.org/1999/xlink}href", "")).stem: " ".join(
            map(plain, fig.findall("caption"))
        )
        for fig in root.iter("fig")
        for x in fig.iter("graphic")
    }


def paths():
    for root in ("data/papers", "data/sweeps"):
        for directory, dirs, files in os.walk(root):
            dirs.sort()
            for f in sorted(files):
                yield Path(directory) / f


def fetch(url, **params):
    for attempt in range(4):
        try:
            r = requests.get(url, params=params, timeout=25)
            if r.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                r.raise_for_status()
                return r
        except requests.ConnectionError:
            if attempt == 3:
                raise
        time.sleep(2**attempt)


def eutils(api, **params):
    time.sleep(0.36)
    return fetch(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + api + ".fcgi",
        db="pubmed",
        retmode="json",
        **params,
    ).json()


def harvest(record):
    pmc = record["pmcid"]
    version = pmc + ".1"
    try:
        raw = fetch(S3 + version + "/" + version + ".xml").content
        root = parse(raw)
        if root.get("article-type") != "research-article":
            return
        caps = captions(root)
        if not any(FLOW.search(c) for c in caps.values()):
            return
        if not any(
            record["doi"].lower() == plain(a).lower()
            for a in root.findall(".//article-meta/article-id")
        ):
            return
        cr = fetch("https://api.crossref.org/works/" + record["doi"]).json()["message"]
        if cr["is-referenced-by-count"] < 50:
            return
        files = [
            a.get("{http://www.w3.org/1999/xlink}href", "")
            for a in root.findall(".//fig/graphic")
        ]
        assets = {}
        for f in files:
            if Path(f).name != f or not f:
                continue
            try:
                img = fetch(S3 + version + "/" + f).content
                if cv.imdecode(np.frombuffer(img, np.uint8), 1) is not None:
                    assets[f] = img
            except requests.HTTPError:
                continue
        matches = [f for f in assets if FLOW.search(caps.get(Path(f).stem, ""))]
        if not matches:
            return
        record.update(
            citations=cr["is-referenced-by-count"],
            crossref_indexed=cr["indexed"]["date-time"],
            flow_figures=matches,
        )
        assets[version + ".xml"] = raw
        return record, assets
    except (
        requests.RequestException,
        KeyError,
        ValueError,
        OSError,
        cv.error,
        et.Error,
    ) as e:
        print(pmc, str(e)[:150], flush=True)


def discover():
    dest = OUT / "fresh"
    dest.mkdir(exist_ok=True)
    snapshot = OUT / "prior.json"
    if not snapshot.exists():
        known = {m.upper() for f in paths() for m in PMC.findall(str(f))}
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            for q in [
                "select pmcid from mission_queue",
                "select pmcid from papers",
                "select paper_id from scanner_hits",
            ]:
                known.update(str(r[0]).upper() for r in db.execute(q))
        save(snapshot, sorted(known))
    known = set(json.loads(snapshot.read_text()))
    selected = [json.loads(p.read_text()) for p in dest.glob("*/metadata.json")]
    known.update(x["pmcid"] for x in selected)
    for topic in ("sepsis", "stem cell", "cancer", "immun*"):
        term = f'("{topic}"[tiab]) AND ("flow cytometry"[tiab] OR "Annexin V"[tiab] OR "FACS"[tiab]) AND "pubmed pmc"[sb] AND 2012:2021[dp] NOT review[pt]'
        ids = eutils("esearch", term=term, retmax=1500, sort="relevance")[
            "esearchresult"
        ]["idlist"]
        print(topic, len(ids), flush=True)
        for start in range(0, len(ids), 80):
            if sum(x["topic"] == topic for x in selected) >= 20:
                break
            batch = ids[start : start + 80]
            info = eutils("esummary", id=",".join(batch))["result"]
            records = []
            for uid in batch:
                meta = info[uid]
                a = {d["idtype"]: d["value"] for d in meta["articleids"]}
                if a.get("pmc") and a["pmc"] not in known and a.get("doi"):
                    records.append(
                        {
                            "pmid": uid,
                            "pmcid": a["pmc"],
                            "doi": a["doi"],
                            "title": meta["title"],
                            "topic": topic,
                            "query": term,
                            "journal": meta["source"],
                            "year": meta["pubdate"][:4],
                        }
                    )
            links = {}
            for i in range(0, len(records), 35):
                group = records[i : i + 35]
                data = eutils(
                    "elink",
                    dbfrom="pubmed",
                    linkname="pubmed_pubmed_citedin",
                    id=[x["pmid"] for x in group],
                )
                for link in data["linksets"]:
                    links[link["ids"][0]] = sum(
                        len(d["links"]) for d in link.get("linksetdbs", [])
                    )
            for r in records:
                r["citedin"] = links.get(r["pmid"], 0)
            candidates = sorted(
                [r for r in records if r["citedin"] >= 24], key=lambda r: -r["citedin"]
            )
            print(start, len(records), len(candidates), flush=True)
            with cf.ThreadPoolExecutor(5) as pool:
                for i in range(0, len(candidates), 6):
                    if sum(x["topic"] == topic for x in selected) >= 20:
                        break
                    for result in pool.map(harvest, candidates[i : i + 6]):
                        if not result:
                            continue
                        r, assets = result
                        if r["pmcid"] in known:
                            continue
                        directory = dest / r["pmcid"]
                        directory.mkdir(exist_ok=True)
                        for f, b in assets.items():
                            (directory / f).write_bytes(b)
                        r["sha256"] = {f: sha(b) for f, b in assets.items()}
                        save(directory / "metadata.json", r)
                        known.add(r["pmcid"])
                        selected.append(r)
                        print(len(selected), r["pmcid"], r["citations"], flush=True)
                        if sum(x["topic"] == topic for x in selected) >= 20:
                            break
    save(OUT / "discovery.json", sorted(selected, key=lambda r: r["pmcid"]))


def identify(path):
    m = PMC.search(str(path))
    return m[0].upper() if m else "unknown@" + str(path.parent)


def inventory():
    seen = set()
    items = []
    for path in paths():
        if OUT in path.parents and OUT / "fresh" not in path.parents:
            continue
        name = path.name.lower()
        if name.endswith((".xml", ".xml.gz", ".jats", ".jats.gz")):
            kind = "xml"
        elif name.endswith(".xlsx"):
            kind = "xlsx"
        elif name.endswith(
            (".jpg", ".jpeg", ".webp", ".png", ".tiff", ".tif", ".bmp", ".gif")
        ):
            if any("overlay" in s.lower() for s in path.parts):
                continue
            kind = "image"
        else:
            continue
        try:
            raw = path.read_bytes()
            if name.endswith(".gz"):
                raw = gzip.decompress(raw)
        except (OSError, EOFError) as e:
            print(path, e, flush=True)
            continue
        pmc = identify(path)
        if kind == "xml":
            m = re.search(
                rb'<article-id[^>]*pub-id-type="pmc(?:id)?"[^>]*>(?:PMC)?(\d+)<',
                raw[:60000],
            )
            if m:
                pmc = "PMC" + m[1].decode()
        digest = sha(raw)
        key = (kind, pmc, digest)
        if key in seen:
            continue
        seen.add(key)
        items.append({"kind": kind, "pmc": pmc, "path": str(path), "sha": digest})
    return items


def read_xml(item):
    raw = Path(item["path"]).read_bytes()
    return parse(gzip.decompress(raw) if item["path"].endswith(".gz") else raw)


def get_caps(item):
    try:
        root = read_xml(item)
        return item["pmc"], [k for k, v in captions(root).items() if CUE.search(v)]
    except (ValueError, OSError, AttributeError, et.Error):
        return item["pmc"], []


def groups(b):
    edges = np.flatnonzero(np.diff(np.r_[False, b, False]))
    return list(zip(edges[::2], edges[1::2]))


def cloud(image, cue):
    h, w = image.shape[:2]
    ink = (cv.min(cv.min(image[:, :, 0], image[:, :, 1]), image[:, :, 2]) < 206).astype(
        "uint8"
    )
    valid = np.ones((h, w), np.uint8)
    cross = 0
    edges = 0
    for view, mask in [(ink, valid), (ink.T, valid.T)]:
        n = len(view)
        lines = groups(view.mean(axis=1) > 0.61)
        centers = [(a + b) / 2 for a, b in lines]
        edges += int(any(x < n * 0.09 for x in centers)) + int(
            any(x > n * 0.91 for x in centers)
        )
        interior = [
            (a, b)
            for a, b in lines
            if 0.14 * n < (a + b) / 2 < 0.86 * n and b - a < 0.06 * n
        ]
        if len(interior) > 3:
            return
        cross += int(bool(interior))
        pad = max(2, round(0.014 * n))
        for a, b in lines:
            mask[max(0, a - pad) : b + pad] = 0
        mask[: pad + 1] = mask[-pad - 1 :] = 0
    if edges < 4 or (cross < 2 and not cue):
        return
    y, x = np.ogrid[:h, :w]
    valid[
        (np.minimum(y, h - 1 - y) < 0.20 * h) & (np.minimum(x, w - 1 - x) < 0.34 * w)
    ] = 0
    ink *= valid
    if not 0.005 < ink.mean() < 0.32:
        return
    stats = cv.connectedComponentsWithStats(ink)[2][1:]
    dots = np.sum(stats[:, 4] < 0.003 * h * w)
    contour = cue and len(stats) >= 4 and (stats[:, 4] > 0.005 * h * w).sum() >= 2
    if not (len(stats) >= 11 and dots >= 9 or contour):
        return
    return cv.GaussianBlur(ink.astype("float32"), (0, 0), 0.8), valid, cross, int(dots)


def extract(image, cue=False):
    candidates = set()
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    for plane, level in [(gray, 246), (gray, 149), (np.min(image, axis=2), 206)]:
        binary = cv.threshold(plane, level, 255, cv.THRESH_BINARY_INV)[1]
        for c in cv.findContours(binary, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)[0]:
            x, y, w, h = cv.boundingRect(c)
            if (
                min(w, h) >= 60
                and 0.74 < w / h < 1.35
                and cv.contourArea(c) > 0.72 * w * h
            ):
                candidates.add((x, y, w, h))
    used = []
    for x, y, w, h in sorted(candidates, key=lambda b: (-b[2] * b[3], b)):
        if any(
            max(0, min(x + w, a + c) - max(x, a))
            * max(0, min(y + h, b + d) - max(y, b))
            > 0.78 * w * h
            for a, b, c, d in used
        ):
            continue
        result = cloud(image[y : y + h, x : x + w], cue)
        if result:
            used.append((x, y, w, h))
            yield used[-1], result


def load_image(path):
    image = cv.imread(path)
    if image is None:
        raise ValueError("decode")
    if max(image.shape) > 2400:
        scale = 2400 / max(image.shape)
        image = cv.resize(image, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    return image


def image_job(item):
    try:
        image = load_image(item["path"])
        return [
            dict(item, box=box, cross=cross, dots=dots, size=image.shape[:2])
            for box, (_, _, cross, dots) in extract(image, item["cue"])
        ]
    except (ValueError, OSError, cv.error) as e:
        return str(e)


def index():
    t = time.time()
    items = inventory()
    save(OUT / "inventory.json", items)
    with cf.ProcessPoolExecutor(6) as pool:
        hints = set()
        for pmc, keys in pool.map(
            get_caps, [i for i in items if i["kind"] == "xml"], chunksize=12
        ):
            hints.update((pmc, key) for key in keys)
        figures = [i for i in items if i["kind"] == "image"]
        for i in figures:
            i["cue"] = (i["pmc"], Path(i["path"]).stem) in hints
        print(
            "index",
            len(figures),
            len(hints),
            sum(i["cue"] for i in figures),
            flush=True,
        )
        panels = []
        failures = []
        for j, (i, result) in enumerate(
            zip(figures, pool.map(image_job, figures, chunksize=8))
        ):
            if isinstance(result, str):
                failures.append([i, result])
            else:
                panels.extend(result)
            if j % 1000 == 0:
                print(j, len(panels), time.time() - t, flush=True)
    save(OUT / "panels.json", panels)
    save(OUT / "decode_errors.json", failures)
    print(len(panels), len(failures), time.time() - t)


def zncc(a, b):
    x = a - a.mean()
    y = b - b.mean()
    return float(
        np.clip(
            (x * y).sum() / max(1e-9, np.sqrt((x * x).sum() * (y * y).sum())), -1, 1
        )
    )


def high(a):
    return a - cv.GaussianBlur(a, (0, 0), 2)


def resize(a, size):
    return cv.resize(a, (size, size), interpolation=cv.INTER_AREA)


def descriptor(a):
    blocks = []
    for img, n in [(a, 8), (high(a), 16)]:
        block = resize(img, n).ravel()
        block -= block.mean()
        blocks.append(block / max(1e-8, np.linalg.norm(block)))
    return np.concatenate(blocks)


def rootsift(a, b):
    sift = cv.SIFT_create(contrastThreshold=0.015)
    clahe = cv.createCLAHE(2, (4, 4))

    def features(x):
        kp, d = sift.detectAndCompute(clahe.apply(np.uint8(x * 255)), None)
        if d is None:
            return [], None
        return kp, np.sqrt(d / np.maximum(1, d.sum(1, keepdims=True)))

    ka, da = features(a)
    kb, db = features(b)
    if min(len(ka), len(kb)) < 2:
        return 0
    return sum(
        1
        for m, n in cv.BFMatcher().knnMatch(da, db, k=2)
        if m.distance < 0.8 * n.distance
        and np.linalg.norm(np.subtract(ka[m.queryIdx].pt, kb[m.trainIdx].pt)) < 3
    )


def verify(first, second):
    a, ma = first[:2]
    b, mb = second[:2]
    h, w = b.shape
    a = cv.resize(a, (w, h))
    ma = cv.resize(ma, (w, h), interpolation=cv.INTER_NEAREST)
    pad = round(0.09 * min(h, w))
    target = cv.copyMakeBorder(high(b), pad, pad, pad, pad, cv.BORDER_CONSTANT)
    best = (-1,)
    for scale in (
        1.0,
        0.96,
        1.04,
        0.92,
        1.08,
        0.98,
        1.02,
        0.97,
        1.03,
        0.95,
        1.05,
        0.99,
        1.01,
    ):
        if scale == 0.97 and best[0] < 0.43:
            break
        mat = cv.getRotationMatrix2D((w / 2, h / 2), 0, scale)
        u = cv.warpAffine(a, mat, (w, h))
        _, peak, _, (x, y) = cv.minMaxLoc(
            cv.matchTemplate(target, high(u), cv.TM_CCOEFF_NORMED)
        )
        if peak > best[0]:
            best = peak, mat, x - pad, y - pad, scale
        if peak > 0.94:
            break
    peak, mat, dx, dy, scale = best
    if peak < 0.43:
        return
    mat[:, 2] += (dx, dy)
    u = cv.warpAffine(a, mat, (w, h))
    m = cv.warpAffine(ma, mat, (w, h), flags=cv.INTER_NEAREST) & mb
    valid = cv.erode(m, np.ones((5, 5), np.uint8)).astype(bool)
    if valid.mean() < 0.21 or min(u[valid].sum(), b[valid].sum()) < 32:
        return
    z = zncc(u[valid], b[valid])
    hu, hb = high(u), high(b)
    hp = zncc(hu[valid], hb[valid])
    if z < 0.86 or hp < 0.68:
        return
    shifts = []
    for x, y in [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)]:
        sx, sy = x * pad, y * pad
        warp = np.float32([[1, 0, sx], [0, 1, sy]])
        ok = valid & (cv.warpAffine(m, warp, (w, h)) > 0)
        if ok.sum() < 100:
            return
        shifts.append(zncc(cv.warpAffine(hu, warp, (w, h))[ok], hb[ok]))
    if hp - max(shifts) < 0.42:
        return
    return (
        {
            "zncc": z,
            "hp_ncc": hp,
            "shift": [dx, dy],
            "scale": scale,
            "controls": shifts,
            "margin": hp - max(shifts),
            "valid_px": int(valid.sum()),
            "rootsift": rootsift(u * valid, b * valid),
        },
        u * valid,
        b * valid,
    )


@lru_cache(10)
def cached(path):
    return load_image(path)


def crop(panel):
    x, y, w, h = panel["box"]
    return cached(panel["path"])[y : y + h, x : x + w]


def pairs(panels, desc):
    from scipy.spatial import cKDTree

    groups = {}
    for i, p in enumerate(panels):
        groups.setdefault(p["pmc"], []).append(i)
    for ids in groups.values():
        for i, j in itertools.combinations(ids, 2):
            yield i, j, "within"
    if len(desc) < 2:
        return
    # Retrieve approximate near neighbors in normalized spatial occupancy and bandpass space.
    reduced = desc @ np.random.default_rng(15).standard_normal(
        (desc.shape[1], 36)
    ).astype("float32")
    tree = cKDTree(reduced)
    candidates = set()
    for i, near in enumerate(tree.query(reduced, k=min(len(desc), 32), eps=0.1)[1]):
        for j in near:
            if panels[i]["pmc"] != panels[j]["pmc"]:
                candidates.add((min(i, int(j)), max(i, int(j))))
    for i, j in sorted(candidates):
        yield i, j, "cross"


def overlay(path, p, q, u, v):
    y, x = np.indices(u.shape)
    check = np.where((x // 10 + y // 10) % 2, u, v)
    cells = [crop(p), crop(q)] + [
        cv.cvtColor(np.uint8(np.clip(a * 255, 0, 255)), cv.COLOR_GRAY2BGR)
        for a in (check, abs(u - v) * 2)
    ]
    image = np.hstack([cv.resize(a, (188, 188)) for a in cells])
    if not cv.imwrite(str(path), image):
        raise OSError(path)
    return sha(path.read_bytes())


def candidate_jobs(panels, desc, coarse, counts):
    for i, j, kind in pairs(panels, desc):
        p, q = panels[i], panels[j]
        counts[kind] += 1
        if p["path"] == q["path"]:
            x, y, w, h = p["box"]
            a, b, c, d = q["box"]
            if x < a + c and a < x + w and y < b + d and b < y + h:
                continue
        if np.dot(desc[i], desc[j]) < 0.22:
            continue
        counts["coarse"] += 1
        peak = cv.minMaxLoc(
            cv.matchTemplate(
                cv.copyMakeBorder(coarse[j], 6, 6, 6, 6, cv.BORDER_CONSTANT),
                coarse[i],
                cv.TM_CCOEFF_NORMED,
            )
        )[1]
        if peak < 0.35:
            continue
        counts["verified_pairs"] += 1
        yield i, j, kind


def pair_job(job):
    i, j, kind = job
    p, q = PANELS[i], PANELS[j]
    result = verify(CLOUDS[i], CLOUDS[j])
    if result:
        metrics, u, v = result
        path = OUT / "overlays" / f"{i}-{j}.png"
        return dict(
            kind=kind,
            panels=[p, q],
            overlay=str(path),
            sha256=overlay(path, p, q, u, v),
            **metrics,
        )


def match():
    import multiprocessing

    global PANELS, CLOUDS
    t = time.time()
    PANELS = json.loads((OUT / "panels.json").read_text())
    CLOUDS = [cloud(crop(i), i["cue"]) for i in PANELS]
    desc = np.array([descriptor(x[0]) for x in CLOUDS])
    coarse = [high(resize(x[0], 56)) for x in CLOUDS]
    counts = {"within": 0, "cross": 0, "coarse": 0, "verified_pairs": 0}
    hits = []
    jobs = list(candidate_jobs(PANELS, desc, coarse, counts))
    print(counts, time.time() - t, flush=True)
    with cf.ProcessPoolExecutor(
        5, mp_context=multiprocessing.get_context("fork")
    ) as pool:
        for hit in pool.map(pair_job, jobs, chunksize=8):
            if hit:
                hits.append(hit)
    save(OUT / "matches.json", hits)
    save(OUT / "pair_counts.json", counts)
    print(counts, len(hits), time.time() - t)


def interval(value, mode="nearest"):
    s = str(value).strip().rstrip("%")
    x = F(s)
    if not 0 <= x <= 100:
        raise ValueError(s)
    unit = F(1, 10 ** len(s.partition(".")[2]))
    if mode == "nearest":
        return max(0, x - unit / 2), min(100, x + unit / 2)
    if mode == "truncate":
        return x, min(100, x + unit)
    raise ValueError(mode)


def closure(values, kind):
    vals = [F(v) for v in values]
    if kind == "quadrants":
        if len(vals) != 4 or abs(sum(vals) - 100) <= F(1, 2):
            return
        weights = [1] * 4
        target = 100
    elif kind == "apoptosis":
        if len(vals) != 3:
            return
        weights = [1, 1, -1]
        target = 0
    elif kind in ("bar_mean", "bar_sum"):
        if len(vals) < 3:
            return
        weights = [F(1, len(vals) - 1) if kind == "bar_mean" else F(1)] * (
            len(vals) - 1
        ) + [-1]
        target = 0
    else:
        raise ValueError(kind)
    traces = {}
    for mode in ["nearest", "truncate"]:
        bounds = [
            sorted(w * x for x in interval(v, mode)) for v, w in zip(values, weights)
        ]
        lo, hi = map(sum, zip(*bounds))
        if lo <= target <= hi:
            return
        traces[mode] = [str(lo), str(hi)]
    return {
        "kind": kind,
        "values": values,
        "possible": traces,
        "target": target,
        "residual": str(sum(w * x for w, x in zip(weights, vals)) - target),
    }


class BudgetExceeded(Exception):
    pass


def gate_proof(tree, *, total=None, maximum=None, modes=("nearest", "truncate")):
    """Return a witness, exhaustive failure, or explicit resource abstention.
    Each child may specify pct, count, basis (parent/total/either), children.
    Siblings may overlap unless their parent says disjoint or exhaustive.
    """
    if (total is None) == (maximum is None) or (total or maximum or 0) < 1:
        raise ValueError("root")
    states = shifts = 0
    trace = []

    def tick(n=1):
        nonlocal states
        states += n
        if states > 50000:
            raise BudgetExceeded

    memo = {}

    def solve(node, parent, root, mode, path):
        key = (path, parent, root, mode)
        if key not in memo:
            memo[key] = evaluate(node, parent, root, mode, path)
        return memo[key]

    def evaluate(node, parent, root, mode, path):
        nonlocal shifts
        tick()
        low = high = node.get("count")
        if low is None:
            low, high = 0, parent
        if not 0 <= low <= high <= parent:
            return set()
        bases = [node.get("basis", "parent")]
        if bases == ["either"]:
            bases = ["parent", "total"]
        result = set()
        for basis in bases:
            if basis not in ("parent", "total"):
                raise ValueError(basis)
            den = root if basis == "total" else parent
            a, b = low, high
            if "pct" in node:
                if not den:
                    continue
                l, u = interval(node["pct"], mode)
                a = max(a, -(-l * den // 100))
                b = min(b, u * den // 100)
                if (
                    mode == "truncate"
                    and F(node["pct"]) < 100
                    and (
                        F(node["pct"])
                        + F(1, 10 ** len(str(node["pct"]).partition(".")[2]))
                    )
                    * den
                    == 100 * b
                ):
                    b -= 1
            tick(max(0, b - a + 1))
            for m in range(a, b + 1):
                kids = [
                    solve(c, m, root, mode, path + "." + str(i))
                    for i, c in enumerate(node.get("children", []))
                ]
                if any(not s for s in kids):
                    continue
                rule = node.get("partition", "overlap")
                if rule not in ("exhaustive", "disjoint", "overlap"):
                    raise ValueError(rule)
                if rule == "disjoint" and sum(map(min, kids)) > m:
                    continue
                if rule == "exhaustive":
                    if m > 2000000:
                        raise BudgetExceeded
                    bits = 1
                    for feasible in kids:
                        shifts += len(feasible)
                        if shifts > 200000:
                            raise BudgetExceeded
                        new = 0
                        for v in feasible:
                            new |= bits << v
                        bits = new & ((1 << (m + 1)) - 1)
                    if not (bits >> m) & 1:
                        continue
                result.add(m)
            if len(trace) < 128:
                trace.append([root, mode, path, basis, den, a, b, sorted(result)[:30]])
        return result

    try:
        for n in [total] if total is not None else range(1, maximum + 1):
            for mode in modes:
                if solve(dict(tree, count=n), n, n, mode, "root"):
                    return {"feasible": True, "n": n, "mode": mode}
    except BudgetExceeded:
        return {"feasible": None, "reason": "budget"}
    return {
        "feasible": False,
        "states": states,
        "shifts": shifts,
        "trace": trace,
        "tree": tree,
        "total": total,
        "maximum": maximum,
        "modes": modes,
    }


NUM = r"(?:100|[0-9]{1,2})(?:\.\d+)?"
LABEL = r"Q[1-4]|(?:early|late|total)\s+apopto(?:sis|tic)(?:\s+cells)?|[UL][RL]"
VALUE = re.compile(
    rf"\b({LABEL})\b\s*(?:[:=]|was|were|of)?\s*({NUM})\s*%", re.IGNORECASE
)
GATE = re.compile(
    rf"\b([A-Za-z0-9+_-]+)\s*[:=]?\s*({NUM})\s*%\s+of\s+([A-Za-z0-9+_-]+)",
    re.IGNORECASE,
)
ROOT = re.compile(
    r"\b(?:total events|events acquired|total patients|total subjects|total cells)\s*(?:[:=]|[Nn]\s*=)?\s*([1-9][0-9,]*)\b",
    re.IGNORECASE,
)
EXCLUDE = re.compile(
    r"\b(?:mean|average|median|pooled|weighted|quartiles?|IQR|downsampl\w*|smoothed)\b|±|\+/-",
    re.IGNORECASE,
)


def role(label):
    s = label.lower().strip()
    if re.fullmatch(LABEL, s, re.IGNORECASE):
        return s.split()[0]
    return s


def numeric(s):
    s = s.strip().rstrip("%").strip()
    return s if re.fullmatch(NUM, s) and F(s) <= 100 else None


def arithmetic(data):
    out = []
    for names, kind in [
        (("q1", "q2", "q3", "q4"), "quadrants"),
        (("ul", "ur", "ll", "lr"), "quadrants"),
        (("early", "late", "total"), "apoptosis"),
        (("lr", "ur", "total"), "apoptosis"),
    ]:
        if all(data.get(x) for x in names):
            result = closure([data[x] for x in names], kind)
            if result:
                out.append(result)
    return out


def nested(n, edges, bounded=False, counts=None):
    if not 0 < n <= 10000000:
        return []
    nodes = {name: {"name": name, "pct": pct, "children": []} for name, pct, _ in edges}
    if len(nodes) < 2 or len(nodes) != len(edges):
        return []
    for name, count in (counts or {}).items():
        if name in nodes:
            nodes[name]["count"] = count
    tree = {"children": []}
    for name, _, parent in edges:
        if parent in ("total", "events", "patients", "cells", "subjects"):
            tree["children"].append(nodes[name])
        elif parent in nodes:
            nodes[parent]["children"].append(nodes[name])
        else:
            return []
    if not any(x["children"] for x in tree["children"]):
        return []

    def size(node):
        return 1 + sum(size(c) for c in node["children"])

    if size(tree) != len(nodes) + 1:
        return []
    proof = gate_proof(tree, maximum=n) if bounded else gate_proof(tree, total=n)
    return [{"kind": "nested", "proof": proof}] if proof["feasible"] is False else []


def prose(text, context=False):
    if EXCLUDE.search(text) or "%" not in text:
        return []
    out = []
    if context or FLOW.search(text) or "quadrant" in text.lower():
        pairs = [(role(k), v) for k, v in VALUE.findall(text) if numeric(v)]
        if len(pairs) == len(dict(pairs)):
            out.extend(arithmetic(dict(pairs)))
    bounded = bool(
        re.search(
            r"(?:total events|total patients|total subjects|total cells)\s*(?:≤|<=)",
            text,
            re.IGNORECASE,
        )
    )
    roots = ROOT.findall(re.sub("≤|<=", "=", text))
    if len(roots) == 1:
        edges = [
            (k.lower(), v, p.lower()) for k, v, p in GATE.findall(text) if numeric(v)
        ]
        out.extend(nested(int(roots[0].replace(",", "")), edges, bounded))
    return out


def table(rows, context=""):
    out = []
    header = None
    for idx, row in enumerate(rows):
        if len(row) < 3:
            continue
        text = " ".join(row)
        if (
            re.search(r"[a-zA-Z]", text)
            and (
                "%" in text
                or CUE.search(context + " " + text)
                or "events" in text.lower()
            )
        ) and not EXCLUDE.search(text.lower().replace("bar mean", "")):
            labels = [role(re.sub(r"\s*\(?%\)?$", "", s.strip())) for s in row]
            if any(
                k in labels
                for k in (
                    "q1",
                    "ul",
                    "early",
                    "lr",
                    "total events",
                    "total patients",
                    "total cells",
                    "bar mean",
                    "bar sum",
                )
            ):
                header = labels
                continue
        if not header or EXCLUDE.search(text) or len(header) != len(row):
            continue
        data = {
            k: numeric(v) for k, v in zip(header, row) if k and header.count(k) == 1
        }
        hits = arithmetic(data)
        for key in ("total events", "total patients", "total cells"):
            if key in header and row[header.index(key)].isdigit():
                edges = []
                for k, v in data.items():
                    m = re.fullmatch(
                        r"([a-z0-9+_-]+)\s*\(?%?\s*of\s+([a-z0-9+_-]+)\)?", k
                    )
                    if m and v:
                        edges.append((m[1], v, m[2]))
                counts = {
                    k.removesuffix(" count"): int(v)
                    for k, v in zip(header, row)
                    if k.endswith(" count") and v.isdigit()
                }
                hits += nested(int(row[header.index(key)]), edges, counts=counts)
        if (data.get("bar mean") or data.get("bar sum")) and FLOW.search(
            context + " " + " ".join(header)
        ):
            replicates = [
                v
                for k, v in data.items()
                if re.fullmatch(r"(?:panel|replicate)\s*\d+", k)
            ]
            if len(replicates) >= 2 and all(replicates):
                for aggregate in ("bar mean", "bar sum"):
                    if data.get(aggregate):
                        hit = closure(
                            replicates + [data[aggregate]], aggregate.replace(" ", "_")
                        )
                        if hit:
                            hits.append(hit)
        for hit in hits:
            out.append(dict(hit, row=idx + 1, header=header, cells=row))
    return out


def workbook(path):
    from decimal import Decimal

    from openpyxl.utils.cell import column_index_from_string

    with zipfile.ZipFile(path) as z:
        formats = {}
        if "xl/styles.xml" in z.namelist():
            styles = parse(z.read("xl/styles.xml"))
            codes = {9: "0%", 10: "0.00%"}
            codes.update(
                {
                    int(n.get("numFmtId")): n.get("formatCode", "")
                    for n in styles.iterfind("{*}numFmts/{*}numFmt")
                }
            )
            for i, n in enumerate(styles.iterfind("{*}cellXfs/{*}xf")):
                m = re.fullmatch(
                    r"0(?:\.(0+))?%", codes.get(int(n.get("numFmtId", "0")), "")
                )
                if m:
                    formats[str(i)] = len(m[1] or "")
        raw = (
            z.read("xl/sharedStrings.xml")
            if "xl/sharedStrings.xml" in z.namelist()
            else b""
        )
        cue = re.compile(
            rb"\bQ1\b|\bUL\b|\bLR\b|\bearly\b|total (?:events|patients|cells)|bar (?:mean|sum)",
            re.IGNORECASE,
        )
        has_labels = bool(cue.search(raw))
        strings = [plain(si) for si in parse(raw)] if has_labels else []
        for name in sorted(z.namelist()):
            if not re.fullmatch("xl/worksheets/sheet[0-9]+.xml", name):
                continue
            if not has_labels:
                with z.open(name) as stream:
                    prefix = b""
                    for block in iter(lambda: stream.read(262144), b""):
                        if b"inlineStr" in prefix + block and cue.search(
                            re.sub(rb"<[^>]*>", b" ", prefix + block)
                        ):
                            break
                        prefix = block[-32:]
                    else:
                        continue
                if raw and not strings:
                    strings = [plain(si) for si in parse(raw)]
            with z.open(name) as stream:

                def rows(strings=strings):
                    for _, r in et.iterparse(
                        stream,
                        events=("end",),
                        tag="{*}row",
                        resolve_entities=False,
                        no_network=True,
                    ):
                        row = []
                        for cell in r.iterfind("{*}c"):
                            t = cell.get("t")
                            v = cell.findtext("{*}v", "")
                            if t == "s" and v:
                                v = strings[int(v)]
                            if t == "inlineStr":
                                v = plain(cell)
                            if not v:
                                continue
                            if t in (None, "n") and cell.get("s") in formats:
                                v = f"{Decimal(v) * 100:.{formats[cell.get('s')]}f}%"
                            col = column_index_from_string(
                                re.sub(r"\d", "", cell.get("r"))
                            )
                            if col > len(row):
                                row.extend([""] * (col - len(row)))
                            row[col - 1] = v
                        r.clear()
                        yield row

                yield name, rows()


def text_job(item):
    hits = []
    try:
        if item["kind"] == "xlsx":
            for name, rows in workbook(item["path"]):
                for h in table(rows, Path(item["path"]).stem):
                    hits.append(dict(h, location=name))
        else:
            root = read_xml(item)
            if root is None:
                return [], "no root"
            for node in root.iter("p", "caption", "abstract"):
                s = plain(node)
                if "%" not in s or not re.search(
                    r"early|total|events|Q1|\bUL\b|\bLR\b", s, re.IGNORECASE
                ):
                    continue
                for hit in prose(s):
                    hits.append(
                        dict(hit, location=node.getroottree().getpath(node), text=s)
                    )
            for tbl in root.iter("table-wrap"):
                if not re.search(
                    r"early|total|events|Q1|UL|LR|bar (?:mean|sum)",
                    plain(tbl),
                    re.IGNORECASE,
                ):
                    continue
                rows = [
                    [plain(cell) for cell in row if cell.tag in ("td", "th")]
                    for row in tbl.iter("tr")
                ]
                context = " ".join(map(plain, tbl.findall("caption")))
                for h in table(rows, context):
                    hits.append(dict(h, location=tbl.get("id"), context=context))
        return hits, None
    except (
        zipfile.BadZipFile,
        et.Error,
        ArithmeticError,
        LookupError,
        ValueError,
        OSError,
    ) as e:
        return hits, repr(e)


def scan_text():
    t = time.time()
    items = [
        i
        for i in json.loads((OUT / "inventory.json").read_text())
        if i["kind"] != "image"
    ]
    known = {i["path"] for i in items}
    for xml in sorted(OUT.glob("fresh/*/*.xml")):
        if str(xml) not in known:
            items.append(
                {
                    "kind": "xml",
                    "path": str(xml),
                    "pmc": xml.parent.name,
                    "sha": sha(xml.read_bytes()),
                }
            )
    hits = []
    errors = []
    with cf.ProcessPoolExecutor(5) as pool:
        for j, (item, (found, error)) in enumerate(
            zip(items, pool.map(text_job, items, chunksize=6))
        ):
            if error:
                errors.append([item, error])
            if found:
                hits.extend(dict(h, source=item) for h in found)
            if j % 1000 == 0:
                print(j, len(hits), len(errors), time.time() - t, flush=True)
    save(OUT / "text.json", hits)
    save(OUT / "text_errors.json", errors)
    print(len(items), len(hits), len(errors), time.time() - t)


def finish_index():
    """Append newly acquired papers to the frozen local inventory."""
    t = time.time()
    path = OUT / "inventory.json"
    items = json.loads(path.read_text())
    panels = json.loads((OUT / "panels.json").read_text())
    old = {r["path"] for r in items}
    errors = json.loads((OUT / "decode_errors.json").read_text())
    for meta in sorted(OUT.glob("fresh/*/metadata.json")):
        r = json.loads(meta.read_text())
        source = next(meta.parent.glob("*.xml"))
        caps = captions(parse(source.read_bytes()))
        for f, digest in r["sha256"].items():
            asset = meta.parent / f
            if str(asset) in old:
                continue
            assert sha(asset.read_bytes()) == digest
            item = {
                "kind": "xml" if f.endswith(".xml") else "image",
                "pmc": r["pmcid"],
                "path": str(asset),
                "sha": digest,
            }
            items.append(item)
            if item["kind"] == "image":
                result = image_job(
                    dict(item, cue=bool(CUE.search(caps.get(asset.stem, ""))))
                )
                if isinstance(result, str):
                    errors.append([item, result])
                else:
                    panels.extend(result)
    save(path, items)
    save(OUT / "panels.json", panels)
    save(OUT / "decode_errors.json", errors)
    print(len(items), len(panels), len(errors), time.time() - t)


def ocr_job(p):
    import tesserocr
    from PIL import Image

    global OCR_API
    if "OCR_API" not in globals():
        OCR_API = tesserocr.PyTessBaseAPI(
            path=str(OUT / "ocr"), lang="eng", psm=tesserocr.PSM.SINGLE_LINE
        )
        OCR_API.SetVariable("tessedit_char_whitelist", "0123456789.%")
    rgb = crop(p)
    h, w = rgb.shape[:2]
    vals = []
    for sy in (
        slice(int(0.03 * h), int(0.20 * h)),
        slice(int(0.80 * h), int(0.97 * h)),
    ):
        for sx in (
            slice(int(0.03 * w), int(0.34 * w)),
            slice(int(0.66 * w), int(0.97 * w)),
        ):
            region = rgb[sy, sx].max(2)
            if (region < 160).sum() < 14:
                return
            OCR_API.SetImage(
                Image.fromarray(
                    cv.resize(region, None, fx=3, fy=3, interpolation=cv.INTER_CUBIC)
                )
            )
            s = OCR_API.GetUTF8Text().strip()
            if OCR_API.MeanTextConf() < 85 or not s.endswith("%") or not numeric(s):
                return
            vals.append(numeric(s))
    return {"panel": p, "values": vals, "hit": closure(vals, "quadrants")}


def ocr():
    sys.path.insert(0, str(OUT / "ocr"))
    t = time.time()
    panels = [
        i
        for i in json.loads((OUT / "panels.json").read_text())
        if i["cross"] == 2 and min(i["box"][2:]) >= 140
    ]
    with cf.ProcessPoolExecutor(3) as pool:
        results = [r for r in pool.map(ocr_job, panels, chunksize=5) if r]
    save(OUT / "ocr.json", results)
    print(
        len(panels), len(results), sum(bool(r["hit"]) for r in results), time.time() - t
    )


def texture(u, v):
    # Insist on fine structure independent of the main dense mode or silhouette.
    combined = np.maximum(u, v)
    sparse = (cv.GaussianBlur(combined, (0, 0), 2) < 0.34) & (combined > 0.025)
    parts = min(
        cv.connectedComponents((x > 0.10).astype("uint8"))[0] - 1 for x in (u, v)
    )
    detail = zncc(high(u)[sparse], high(v)[sparse]) if sparse.sum() >= 80 else 0
    return {"parts": parts, "sparse_ncc": detail, "sparse_px": int(sparse.sum())}


def distinctive(r, data):
    return (
        data["parts"] >= 10 and data["sparse_ncc"] >= 0.70 and r["rootsift"] >= 6
    ) or (r["rootsift"] >= 35 and r["hp_ncc"] > 0.93 and data["sparse_ncc"] > 0.82)


def screen():
    records = json.loads((OUT / "matches.json").read_text())
    keep = []
    for r in records:
        a, b = r["panels"]
        _, u, v = verify(*[cloud(crop(q), q["cue"]) for q in (a, b)])
        data = texture(u, v)
        # A silhouette alone has no event-level identity. Dense contours require
        # abundant local keypoints and near-exact concordance of internal texture.
        if distinctive(r, data):
            keep.append(dict(r, **data))
    save(OUT / "survivors.json", keep)
    print(len(keep))


def raw_detail(match):
    """Independent check on continuous optical contrast with no thresholded occupancy."""
    p, q = match["panels"]
    a, b = crop(p), crop(q)
    h, w = b.shape[:2]
    mat = cv.getRotationMatrix2D((w / 2, h / 2), 0, match["scale"])
    mat[:, 2] += match["shift"]

    def warp(x):
        return cv.warpAffine(cv.resize(x, (w, h)), mat, (w, h))

    def signal(img):
        return 1 - img.min(2).astype("float32") / 255

    x, y = warp(signal(a)), signal(b)
    ma, mb = [cloud(img, t["cue"])[1] for img, t in [(a, p), (b, q)]]
    valid = cv.erode(warp(ma) & mb, np.ones((5, 5), np.uint8)).astype(bool)

    def detail(x):
        return x - cv.GaussianBlur(x, (0, 0), 1.15)

    hx, hy = detail(x), detail(y)
    sparse = valid & (cv.GaussianBlur(np.maximum(x, y), (0, 0), 2) < 0.35)
    result = {}
    for key, mask in [("interior", valid), ("sparse", sparse)]:
        if mask.sum() < 80:
            continue
        controls = []
        for dx, dy in [(5, 0), (-5, 0), (0, 5), (0, -5), (5, 5), (-5, -5)]:
            ok = mask & np.roll(mask, (dy, dx), (0, 1))
            if ok.sum() < 20:
                continue
            controls.append(zncc(np.roll(hx, (dy, dx), (0, 1))[ok], hy[ok]))
        result[key] = {
            "px": int(mask.sum()),
            "hp_ncc": zncc(hx[mask], hy[mask]),
            "controls": controls,
        }
    return result


def publication_check(record, page, xref):
    """Check actual PDF raster at its native resolution, independently of F1 density."""
    import pymupdf

    p, q = record["panels"]
    path = next((OUT / "verify" / p["pmc"]).glob("*.pdf"))
    with pymupdf.open(path) as pdf:
        assert xref in {x[0] for x in pdf[page - 1].get_images()}
        raw = pdf.extract_image(xref)["image"]
    image = cv.imdecode(np.frombuffer(raw, np.uint8), 1)
    if np.median(image) < 70:
        image = 255 - image
    h, w = image.shape[:2]

    def native(panel):
        sy, sx = np.divide((h, w), panel["size"])
        x, y, a, b = panel["box"]
        return image[
            round(y * sy) : round((y + b) * sy), round(x * sx) : round((x + a) * sx)
        ]

    a, b = native(p), native(q)
    h, w = b.shape[:2]
    a = cv.resize(a, (w, h))

    def edges(im):
        x = 1 - im.min(2).astype("float32") / 255
        return x - cv.GaussianBlur(x, (0, 0), 1.35)

    x, y = edges(a), edges(b)

    def mask(im):
        ink = im.min(2) < 195
        valid = np.ones((h, w), np.uint8)
        for view, m in [(ink, valid), (ink.T, valid.T)]:
            pad = max(3, round(len(view) * 0.017))
            for j in np.flatnonzero(view.mean(1) > 0.55):
                m[max(0, j - pad) : j + pad + 1] = 0
            m[: 2 * pad] = m[-2 * pad :] = 0
        yy, xx = np.ogrid[:h, :w]
        valid[
            (np.minimum(yy, h - 1 - yy) < 0.21 * h)
            & (np.minimum(xx, w - 1 - xx) < 0.36 * w)
        ] = 0
        return valid

    ma, mb = mask(a), mask(b)
    best = (-1,)
    pad = max(4, round(w * 0.10))
    for scale in np.arange(0.97, 1.031, 0.005):
        mat = cv.getRotationMatrix2D((w / 2, h / 2), 0, float(scale))
        u = cv.warpAffine(x * ma, mat, (w, h))
        target = cv.copyMakeBorder(y * mb, pad, pad, pad, pad, cv.BORDER_CONSTANT)
        _, peak, _, (dx, dy) = cv.minMaxLoc(
            cv.matchTemplate(target, u, cv.TM_CCOEFF_NORMED)
        )
        if peak > best[0]:
            best = peak, mat, dx - pad, dy - pad, float(scale)
    _, mat, dx, dy, scale = best
    mat[:, 2] += (dx, dy)
    u = cv.warpAffine(x, mat, (w, h))
    valid = cv.warpAffine(ma, mat, (w, h)) & mb

    def score(sx, sy):
        ok = (np.roll(valid, (sy, sx), (0, 1)) & valid) > 0
        if ok.sum() < 100:
            raise ValueError("insufficient PDF overlap")
        return zncc(np.roll(u, (sy, sx), (0, 1))[ok], y[ok])

    controls = [
        score(sx, sy)
        for sx, sy in [
            (pad, 0),
            (-pad, 0),
            (0, pad),
            (0, -pad),
            (pad, pad),
            (-pad, -pad),
        ]
    ]
    dest = path.parent / f"{page}-{xref}-{Path(record['overlay']).stem}.png"
    cv.imwrite(str(dest), np.hstack([a, b]))
    return {
        "page": page,
        "xref": xref,
        "sha256": sha(path.read_bytes()),
        "image_sha256": sha(raw),
        "shape": [h, w],
        "shift": [dx, dy],
        "scale": scale,
        "hp_ncc": score(0, 0),
        "controls": controls,
        "crops": str(dest),
    }


def replay():
    files = ["matches.json", "pair_counts.json", "survivors.json", "ocr.json"]
    before = {name: sha((OUT / name).read_bytes()) for name in files}
    match()
    screen()
    ocr()
    after = {name: sha((OUT / name).read_bytes()) for name in files}
    assert before == after
    save(OUT / "replay.json", after)


if __name__ == "__main__":
    import argparse

    actions = {
        "index": index,
        "discover": discover,
        "match": match,
        "text": scan_text,
        "screen": screen,
        "finish": finish_index,
        "ocr": ocr,
        "replay": replay,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=actions)
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / "overlays").mkdir(exist_ok=True)
    actions[parser.parse_args().action]()
