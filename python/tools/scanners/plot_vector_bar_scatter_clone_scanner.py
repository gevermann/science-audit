"""Intra-PDF geometric screening. Coordinates in unrotated PDF page points from top left."""

import argparse
import gzip
import hashlib
import json
import multiprocessing as mp
import re
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import openpyxl
import pymupdf as fitz
import requests
from PIL import Image, ImageDraw, ImageFont
from scipy.sparse.csgraph import maximum_bipartite_matching
from scipy.spatial import cKDTree

ROOT = Path("data/sweeps/vector_plot_clones_w20")
NAME = Path(__file__).stem
PMC = re.compile(r"PMC[0-9]+")
S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
TOPICS = {
    "Oncology": "cancer OR carcinoma OR tumour OR tumor",
    "Neurodegeneration": "Alzheimer* OR Parkinson* OR neurodegenerat*",
    "Cardiology": "cardiac OR myocardial OR cardiomyopath* OR heart",
    "Immunology": "immune OR immunity OR immunolog* OR lymphocyte* OR T-cell*",
    "Nanomedicine": "nanoparticle* OR nanomedicine OR nanocarrier* OR nanomaterial* OR nanotherapeutic*",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(name, obj):
    path = ROOT / name
    path.with_suffix(".tmp").write_text(json.dumps(obj, indent=1))
    path.with_suffix(".tmp").replace(path)


def load(name):
    return json.loads((ROOT / name).read_text())


def fetch(url, **params):
    for i in range(4):
        try:
            r = requests.get(
                url,
                params=params,
                timeout=35,
                headers={
                    "User-Agent": "VectorPlotAudit/1.0 (scientific reproducibility screening)"
                },
            )
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            if i == 3 or (
                e.response is not None and e.response.status_code in (400, 403, 404)
            ):
                raise
            time.sleep(2 ** (i + 1))


def eutils(api, **params):
    key = "api/" + api + "-" + sha(json.dumps(params).encode())[:16] + ".json"
    if not (ROOT / key).exists():
        time.sleep(0.45)
        raw = fetch(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + api + ".fcgi",
            db="pubmed",
            retmode="json",
            **params,
        )
        save(key, {"params": params, "result": json.loads(raw)})
    return load(key)["result"]


def harvest(r):
    pmc = r["pmcid"]
    prefix = pmc + ".1/" + pmc + ".1"
    xml = fetch(S3 + prefix + ".xml")
    root = ElementTree.fromstring(xml)
    if root.get("article-type") != "research-article" or not any(
        (a.text or "").lower() == r["doi"].lower()
        for a in root.findall(".//article-meta/article-id")
    ):
        return False
    time.sleep(1.1)
    cr = json.loads(fetch("https://api.crossref.org/works/" + r["doi"]))["message"]
    if cr["is-referenced-by-count"] < 50 or cr["DOI"].lower() != r["doi"].lower():
        return False
    url = S3 + prefix + ".pdf"
    pdf = fetch(url)
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        if not any(features((p.number + 1, primitives(p)) for p in doc)):
            return False
    r.update(
        citations=cr["is-referenced-by-count"],
        indexed=cr["indexed"]["date-time"],
        url=url,
        sha256=sha(pdf),
        xml_sha256=sha(xml),
    )
    (ROOT / "pdf" / (pmc + ".pdf")).write_bytes(pdf)
    (ROOT / "api" / (pmc + ".xml")).write_bytes(xml)
    save(
        "api/" + pmc + ".json",
        {k: cr[k] for k in ("DOI", "indexed", "is-referenced-by-count", "title")},
    )
    return True


def discover():
    for subdir in ("api", "pdf"):
        (ROOT / subdir).mkdir(exist_ok=True, parents=True)
    if not (ROOT / "prior.json").exists():
        prior = {
            m
            for p in Path("data").rglob("*")
            if ROOT not in p.parents
            for m in PMC.findall(p.name.upper())
        }
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            for row in db.execute(
                "select pmcid,doi from papers union select pmcid,doi from mission_queue union select paper_id,doi from scanner_hits"
            ):
                prior.update(str(x).upper() for x in row if x)
        save("prior.json", sorted(prior))
    selected = load("fresh.json") if (ROOT / "fresh.json").exists() else []
    known = set(load("prior.json"))
    for skip in ("excluded_topics.json", "screened_extra.json"):
        if (ROOT / skip).exists():
            known.update(r["pmcid"] for r in load(skip))
    for r in selected:
        known.update([r["pmcid"], r["doi"].upper()])
    for topic, terms in TOPICS.items():
        count = sum(r["topic"] == topic for r in selected)
        if count >= 12:
            continue
        journals = " OR ".join(
            f'"{j}"[jour]'
            for j in [
                "Nat Commun",
                "Elife",
                "Sci Adv",
                "PLoS Biol",
                "J Clin Invest",
                "Proc Natl Acad Sci U S A",
                "BMC Med",
                "Mol Cancer",
            ]
        )
        query = (
            "("
            + " OR ".join(t + "[ti]" for t in terms.split(" OR "))
            + f') AND ({journals}) AND "pubmed pmc"[sb] AND 2014:2021[dp] NOT (review[pt] OR retracted publication[pt])'
        )
        ids = eutils("esearch", term=query, retmax=500, sort="relevance")[
            "esearchresult"
        ]["idlist"]
        print(topic, len(ids), flush=True)
        for start in range(0, len(ids), 80):
            batch = ids[start : start + 80]
            info = eutils("esummary", id=",".join(batch))["result"]
            candidates = {}
            for uid in batch:
                meta = info[uid]
                a = {d["idtype"]: d["value"] for d in meta.get("articleids", [])}
                if (
                    a.get("pmc")
                    and a["pmc"] not in known
                    and a.get("doi")
                    and a["doi"].upper() not in known
                ):
                    candidates[uid] = {
                        "pmid": uid,
                        "pmcid": a["pmc"],
                        "doi": a["doi"],
                        "title": meta["title"],
                        "topic": topic,
                        "query": query,
                        "journal": meta["source"],
                        "year": meta["pubdate"][:4],
                    }
            for i in range(0, len(candidates), 20):
                links = eutils(
                    "elink",
                    dbfrom="pubmed",
                    linkname="pubmed_pubmed_citedin",
                    id=list(candidates)[i : i + 20],
                )
                for link in links["linksets"]:
                    candidates[link["ids"][0]]["citedin"] = sum(
                        len(d["links"]) for d in link.get("linksetdbs", [])
                    )
            for r in sorted(candidates.values(), key=lambda t: -t.get("citedin", 0)):
                if (
                    r.get("citedin", 0) < 25
                    or r["pmcid"] in known
                    or r["journal"]
                    not in (
                        "Nat Commun",
                        "Sci Adv",
                        "PLoS Biol",
                        "J Clin Invest",
                        "Proc Natl Acad Sci U S A",
                    )
                ):
                    continue
                try:
                    if harvest(r):
                        selected.append(r)
                        save("fresh.json", selected)
                        known.update([r["pmcid"], r["doi"].upper()])
                        count += 1
                        print(
                            len(selected),
                            r["pmcid"],
                            r["citations"],
                            r["title"],
                            flush=True,
                        )
                except (
                    requests.RequestException,
                    ValueError,
                    KeyError,
                    RuntimeError,
                    ElementTree.ParseError,
                ) as e:
                    print(r["pmcid"], e, flush=True)
                if count >= 12:
                    break
            if count >= 12:
                break


def inventory():
    rows = []
    for base in (Path("data/papers"), Path("data/sweeps")):
        for p in sorted(base.rglob("*.pdf")):
            if ROOT in p.parents:
                continue
            m = re.fullmatch(r"(PMC\d+)(?:\.(\d+))?\.pdf", p.name)
            if m or p.name == "article.pdf" and PMC.fullmatch(p.parent.name):
                rows.append(
                    (m[1] if m else p.parent.name, int(m[2] or 0) if m else 0, str(p))
                )
    used = set()
    hashes = set()
    files = []
    for pmc, version, path in sorted(rows, key=lambda t: (t[0], -t[1], t[2])):
        digest = sha(Path(path).read_bytes())
        take = pmc not in used and digest not in hashes
        files.append({"pmcid": pmc, "path": path, "sha256": digest, "selected": take})
        if take:
            used.add(pmc)
            hashes.add(digest)
    save("cache.json", files)


def subpaths(items):
    lines = []
    for item in items:
        if lines and (item[0] == "re" or item[0] == "qu" or item[1] != lines[-1][-1]):
            yield lines
            lines = []
        if item[0] in ("re", "qu"):
            yield [item]
        elif item[0] in ("l", "c"):
            lines.append(item)
    if lines:
        yield lines


def primitives(page):
    curves, markers, rects, segments = [], [], [], []
    for path in page.get_cdrawings():
        fill = path.get("fill") if path.get("fill_opacity", 0) > 0.1 else None
        line = path.get("color") if path.get("stroke_opacity", 0) > 0.1 else None
        if line is None and fill is None:
            continue
        ink = fill or line
        if min(ink) > 0.97 and line is None:
            continue
        color = "".join(f"{round(255 * c):02x}" for c in ink)
        for piece in subpaths(path["items"]):
            kind = piece[0][0]
            if len(piece) == 1 and kind == "l":
                a, b = piece[0][1:]
                if (abs(a[0] - b[0]) < 0.1 or abs(a[1] - b[1]) < 0.1) and max(
                    abs(a[k] - b[k]) for k in (0, 1)
                ) >= 2:
                    segments.append((*a, *b))
                continue
            rectangle = kind == "re"
            if rectangle:
                x, y, u, v = piece[0][1]
                x, u = sorted((x, u))
                y, v = sorted((y, v))
                shape = "square"
            else:
                if kind == "qu":
                    q = piece[0][1]
                    pts = q
                else:
                    pts = [piece[0][1]] + [s[-1] for s in piece]
                if (
                    len(pts) >= 20
                    and line
                    and not path.get("closePath")
                    and all(s[0] == "l" for s in piece)
                ):
                    if abs(pts[0][0] - pts[-1][0]) >= 30:
                        curves.append((color, pts))
                    continue
                if not 3 <= len(pts) <= 13:
                    continue
                xs, ys = zip(*pts)
                x, y, u, v = min(xs), min(ys), max(xs), max(ys)
                if (
                    kind == "c"
                    and len(piece) in (4, 8)
                    and all(s[0] == "c" for s in piece)
                ):
                    shape = "circle"
                elif kind in ("l", "qu"):
                    corners = {(round(a, 2), round(b, 2)) for a, b in pts}
                    if len(corners) not in (3, 4):
                        continue
                    rectangle = (
                        len(corners) == 4
                        and len({a for a, b in corners})
                        == len({b for a, b in corners})
                        == 2
                    )
                    shape = (
                        "square"
                        if rectangle
                        else "triangle"
                        if len(corners) == 3
                        else "diamond"
                    )
                else:
                    continue
            w, h = u - x, v - y
            if rectangle and w >= 1.5 and h >= 1.5:
                rects.append((x, y, u, v))
            if 1 <= w <= 16 and 1 <= h <= 16 and 0.72 <= w / h <= 1.38:
                markers.append(
                    (shape, color, round((w + h) * 0.5, 1), (x + u) / 2, (y + v) / 2)
                )
    return curves, markers, rects, segments


def extract(row):
    dest = ROOT / "geometry" / (row["pmcid"] + ".json.gz")
    if dest.exists():
        with gzip.open(dest) as f:
            if json.load(f)["sha256"] == row["sha256"]:
                return
    fitz.TOOLS.mupdf_display_errors(False)
    fitz.TOOLS.mupdf_display_warnings(False)
    started = time.monotonic()
    result = dict(row, pages=[], errors=[])
    try:
        with fitz.open(row["path"]) as doc:
            result["n"] = len(doc)
            for i in range(len(doc)):
                try:
                    data = primitives(doc[i])
                    if data[0] or len(data[1]) >= 10 or len(data[2]) >= 5:
                        result["pages"].append((i + 1, data))
                except (
                    RuntimeError,
                    ValueError,
                    TypeError,
                    OSError,
                    IndexError,
                    OverflowError,
                ) as e:
                    result["errors"].append((i + 1, str(e)))
    except (
        RuntimeError,
        ValueError,
        TypeError,
        OSError,
        IndexError,
        OverflowError,
    ) as e:
        result["errors"].append((0, str(e)))
    result["seconds"] = time.monotonic() - started
    with gzip.open(dest.with_suffix(".tmp"), "wt", compresslevel=1) as f:
        json.dump(result, f, separators=(",", ":"))
    dest.with_suffix(".tmp").replace(dest)
    fitz.TOOLS.store_shrink(100)


def batch(rows, fn, workers=6):
    start = time.monotonic()
    with mp.Pool(workers, maxtasksperchild=50) as pool:
        for i, _ in enumerate(pool.imap_unordered(fn, rows), 1):
            if i % 100 == 0 or i == len(rows):
                print(
                    fn.__name__,
                    i,
                    len(rows),
                    round(time.monotonic() - start, 2),
                    flush=True,
                )
    return time.monotonic() - start


def cache():
    (ROOT / "geometry").mkdir(exist_ok=True)
    if not (ROOT / "cache.json").exists():
        inventory()
    elapsed = batch([r for r in load("cache.json") if r["selected"]], extract)
    save("cache_seconds.json", elapsed)


def normalize(a):
    return (a - a.min(axis=0)) / np.ptp(a, axis=0)


def turns(y):
    dy = np.diff(y)
    dy = dy[np.abs(dy) > 0.001]
    return np.count_nonzero(dy[1:] * dy[:-1] < 0)


def feature(kind, page, box, xy, **meta):
    return dict(
        kind=kind, page=page, box=list(map(float, box)), points=xy.tolist(), **meta
    )


def traces(page, curves):
    grid = np.linspace(0, 1, 128)
    seen = set()
    for color, pts in curves:
        a = np.asarray(pts)
        if a[0, 0] > a[-1, 0]:
            a = a[::-1]
        if np.ptp(a[:, 1]) < 6 or (np.diff(a[:, 0]) < 0).any():
            continue
        if len(np.unique(a[:, 0])) < 20 or len(np.unique(a[:, 1])) < 12:
            continue
        delta = np.diff(normalize(a), axis=0)
        if (
            np.count_nonzero(
                np.abs(np.diff(np.arctan2(delta[:, 1], delta[:, 0]))) > 0.003
            )
            < 18
        ):
            continue
        x, y = normalize(a).T
        values = np.interp(grid, x, 1 - y)
        if turns(values) < 7 or np.std(np.diff(values, 2)) < 0.008:
            continue
        box = (*a.min(axis=0), *a.max(axis=0))
        key = tuple(np.round(box, 2)) + tuple(values.round(4))
        if key in seen:
            continue
        seen.add(key)
        yield feature(
            "VP1", page, box, np.column_stack([grid, values]), color=color, n=len(pts)
        )


def partition(a):
    """Split on empty gutters with enough points on both sides."""
    pending = [a]
    while pending:
        a = pending.pop()
        cuts = []
        for axis in (0, 1):
            coords = np.sort(a[:, axis])
            gaps = np.diff(coords)
            for i in np.flatnonzero(gaps > max(12, 2.7 * np.percentile(gaps, 80))):
                if i >= 9 and len(a) - i >= 11:
                    cuts.append((gaps[i], axis, coords[i]))
        if not cuts:
            yield a
        else:
            _, axis, bound = max(cuts)
            mask = a[:, axis] <= bound
            pending.extend((a[mask], a[~mask]))


def clouds(page, markers):
    groups = defaultdict(set)
    for shape, color, size, x, y in markers:
        groups[shape, color, round(size * 2)].add((round(x, 4), round(y, 4)))
    for (shape, color, d), points in groups.items():
        if len(points) < 10:
            continue
        for a in partition(np.array(sorted(points))):
            w, h = np.ptp(a, axis=0)
            if h < 18:
                continue
            strip = w <= max(4, 1.5 * d) and w < h * 0.22
            if not strip and w < 15:
                continue
            y = normalize(a[:, 1])
            if len(np.unique(y.round(3))) < max(9, len(y) * 0.6):
                continue
            if np.std(np.diff(np.sort(y))) * (len(y) - 1) < 0.22:
                continue
            if strip:
                data = np.column_stack([np.zeros(len(a)), np.sort(1 - y)])
            else:
                x = normalize(a[:, 0])
                if (
                    len(np.unique(x.round(3))) < 8
                    or abs(np.corrcoef(x, y)[0, 1]) > 0.995
                ):
                    continue
                data = np.column_stack([x, 1 - y])
            yield feature(
                "VP2",
                page,
                (*a.min(axis=0), *a.max(axis=0)),
                data,
                strip=bool(strip),
                shape=shape,
                color=color,
                n=len(a),
            )


def bars(page, rects, segments):
    for horizontal in (False, True):
        baselines = defaultdict(dict)
        for x, y, u, v in rects:
            if horizontal:
                x, y, u, v = y, -u, v, -x
            if not 2 <= u - x <= 40:
                continue
            baselines[round(v * 2), round((u - x) * 2)][round(x, 1)] = (x, y, u, v)
        for group in baselines.values():
            if len(group) < 5:
                continue
            data = np.asarray(sorted(group.values()))
            step = np.diff(data[:, 0])
            for a in np.split(data, np.flatnonzero(step > np.median(step) * 2.3) + 1):
                if len(a) < 5:
                    continue
                x, y, u, v = a.T
                pitch = np.diff(x)
                if (
                    x[-1] - x[0] < 25
                    or min(pitch) < 0.9 * np.median(u - x)
                    or max(pitch) > 1.8 * min(pitch)
                ):
                    continue
                height = v - y
                if np.ptp(height) < 8 or len(set(height.round(1))) < max(
                    5, len(a) * 0.6
                ):
                    continue
                z = normalize(height)
                if turns(z) < 2:
                    continue
                box = (
                    (-max(v), min(x), -min(y), max(u))
                    if horizontal
                    else (min(x), min(y), max(u), max(v))
                )
                errors = []
                for center, top in zip((x + u) / 2, y):
                    stems = []
                    for p, q, r, s in segments:
                        if horizontal:
                            p, q, r, s = q, -p, s, -r
                        if (
                            abs(p - center) < 0.4
                            and abs(r - center) < 0.4
                            and min(q, s) < top - 0.5
                            and max(q, s) >= top - 0.4
                        ):
                            stems.append(top - min(q, s))
                    errors.append(float(max(stems)) if stems else None)
                yield feature(
                    "VP3",
                    page,
                    box,
                    np.column_stack([np.linspace(0, 1, len(a)), z]),
                    horizontal=horizontal,
                    n=len(a),
                    heights=height.tolist(),
                    upper_errors=errors,
                )


def features(pages):
    for page, (curves, markers, rects, segments) in pages:
        yield from traces(page, curves)
        yield from clouds(page, markers)
        yield from bars(page, rects, segments)


def corr(a, b):
    return float(np.corrcoef(a, b)[0, 1])


def rms(a, b):
    return float(np.sqrt(np.mean(np.sum((a - b) ** 2, axis=1))))


def haus(a, b):
    return float(max(cKDTree(a).query(b)[0].max(), cKDTree(b).query(a)[0].max()))


def distinct(a, b):
    if a["page"] != b["page"]:
        return True
    x, y, u, v = a["box"]
    p, q, r, s = b["box"]
    if max(x, p) >= min(u, r) + 2 or max(y, q) >= min(v, s) + 2:
        return True
    return (
        a["kind"] == "VP1"
        and a["color"] != b["color"]
        and max(abs(x - p), abs(y - q), abs(u - r), abs(v - s)) > 2
    )


def compare(a, b):
    if not distinct(a, b):
        return
    kind = a["kind"]
    x, y = np.asarray(a["points"]), np.asarray(b["points"])
    if kind == "VP2":
        if a["strip"]:
            if np.max(abs(x - y)) >= 0.005:
                return
        else:
            tree = cKDTree(y)
            if tree.query(x)[0].max() >= 0.005:
                return
            graph = cKDTree(x).sparse_distance_matrix(
                tree, np.nextafter(0.005, 0), output_type="coo_matrix"
            )
            order = maximum_bipartite_matching(graph.tocsr(), perm_type="column")
            if min(order) < 0:
                return
            y = y[order]
    r = corr(x[:, 1], y[:, 1])
    rd = corr(np.diff(x[:, 1]), np.diff(y[:, 1]))
    if kind == "VP1" and (r < 0.9995 or rd < 0.998):
        return
    if kind == "VP3" and r < 0.9998:
        return
    if not np.isfinite(r):
        return
    shifted = np.column_stack([y[:, 0], np.roll(y[:, 1], 1)])
    # A one-position cyclic shift and a fixed shuffle are descriptive controls.
    shuffled = np.column_stack(
        [y[:, 0], np.random.default_rng(20).permutation(y[:, 1])]
    )
    stats = {
        "r": r,
        "r_diff": rd if kind != "VP2" else None,
        "rmse": rms(x, y),
        "hausdorff": haus(x, y),
        "max_distance": float(np.max(np.linalg.norm(x - y, axis=1))),
        "shift_rmse": rms(x, shifted),
        "shift_r": corr(x[:, 1], shifted[:, 1]),
        "shuffle_rmse": rms(x, shuffled),
        "shuffle_r": corr(x[:, 1], shuffled[:, 1]),
    }
    if kind == "VP3" and all(a["upper_errors"]) and all(b["upper_errors"]):
        stats["error_rmse"] = float(
            np.sqrt(
                np.mean(
                    (
                        np.array(a["upper_errors"]) / max(a["heights"])
                        - np.array(b["upper_errors"]) / max(b["heights"])
                    )
                    ** 2
                )
            )
        )
    return {"a": a, "b": b, "stats": stats}


def matches(items):
    groups = defaultdict(list)
    for item in items:
        groups[item["kind"], len(item["points"]), item.get("strip")].append(item)
    for (kind, n, strip), group in groups.items():
        if len(group) < 2:
            continue
        data = np.array([t["points"] for t in group])
        if kind == "VP2":
            # Coordinate order statistics are a necessary bound on a bijection.
            key = np.sort(data, axis=1).reshape(len(group), -1)
            pairs = cKDTree(key).query_pairs(0.005, p=np.inf)
        else:
            y = data[:, :, 1]
            key = y - y.mean(axis=1, keepdims=True)
            key /= np.linalg.norm(key, axis=1, keepdims=True)
            pairs = cKDTree(key).query_pairs(
                np.sqrt(0.001 if kind == "VP1" else 0.0004) + 1e-10
            )
        for i, j in sorted(pairs):
            m = compare(group[i], group[j])
            if m:
                yield m


def empirical(m):
    """Second-stage template veto. Keep the unfiltered matches for auditing."""
    for f in (m["a"], m["b"]):
        if f["kind"] != "VP2":
            continue
        xy = np.array(f["points"])
        if f["strip"]:
            gaps = np.diff(xy[:, 1])
            # Repeating typographic leading, grid rules and periodic delimiters.
            if np.mean(abs(gaps - np.median(gaps)) < 0.08 / len(gaps)) > 0.65:
                return False
            if len(gaps) > 6 and np.std(gaps[2:] - gaps[:-2]) * len(gaps) < 0.07:
                return False
        else:
            if np.std(np.linalg.norm(xy - 0.5, axis=1)) < 0.015:
                return False
            if len(set(np.round(xy[:, 1], 1))) < 4:
                return False
    return True


def scan(doc):
    return [
        m
        for m in matches(features((p.number + 1, primitives(p)) for p in doc))
        if empirical(m)
    ]


def analyze(row):
    with gzip.open(ROOT / "geometry" / (row["pmcid"] + ".json.gz")) as f:
        obj = json.load(f)
    items = list(features(obj.pop("pages")))
    obj.update(
        counts=dict(Counter(i["kind"] for i in items)), matches=list(matches(items))
    )
    save("results/" + row["pmcid"] + ".json", obj)


def analyze_all():
    (ROOT / "results").mkdir(exist_ok=True)
    rows = [
        {"pmcid": p.name.split(".")[0]}
        for p in sorted((ROOT / "geometry").glob("*.json.gz"))
    ]
    save("analysis_seconds.json", batch(rows, analyze))


def known_ids():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        return {
            r[0]
            for r in db.execute(
                "select paper_id from scanner_hits union select paper_id from findings union select p.pmcid from papers p join findings f on f.paper_id=p.id union select p.pmcid from papers p join scanner_hits s on p.doi=s.doi"
            )
        }


def review_key(r, i):
    return r["pmcid"] + "_" + str(i)


def render(row):
    result = load("results/" + row + ".json")
    with fitz.open(result["path"]) as doc:
        captions = {}
        for i, m in enumerate(result["matches"]):
            key = review_key(result, i)
            dest = ROOT / "overlays" / (key + ".png")
            img = Image.new("RGB", (1480, 540), "white")
            draw = ImageDraw.Draw(img)
            font = ImageFont.truetype("DejaVuSans.ttf", 17)
            draw.text(
                (10, 4),
                f"{key} {m['a']['kind']}   RMS {m['stats']['rmse']:.6g}   Hausdorff {m['stats']['hausdorff']:.6g}   r {m['stats']['r']:.7f}  Shift RMS {m['stats']['shift_rmse']:.5f}",
                font=font,
                fill="black",
            )
            for side, part in enumerate(["a", "b"]):
                f = m[part]
                page = doc[f["page"] - 1]
                if str(f["page"]) not in captions:
                    captions[str(f["page"])] = page.get_text()
                col = ["#005eb8", "#e74a20"][side]
                box = fitz.Rect(f["box"])
                size = max(box.width, box.height, 65) + 76
                cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
                clip = (
                    fitz.Rect(
                        cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2
                    )
                    & page.rect
                )
                scale = 465 / size
                pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip)
                crop = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                ox = 10 + side * 490
                img.paste(crop, (ox, 56))
                draw.text(
                    (ox, 30),
                    f"p.{f['page']}   {', '.join(f'{t:.2f}' for t in box)}  n={f['n']}",
                    font=font,
                    fill=col,
                )
                draw.rectangle(
                    (
                        ox + box.x0 * scale - pix.x - 4,
                        56 + box.y0 * scale - pix.y - 4,
                        ox + box.x1 * scale - pix.x + 4,
                        56 + box.y1 * scale - pix.y + 4,
                    ),
                    outline=col,
                    width=2,
                )
                coords = [(1010 + 430 * x, 490 - 420 * y) for x, y in f["points"]]
                if f["kind"] != "VP2":
                    draw.line(coords, fill=col, width=[6, 2][side])
                else:
                    for x, y in coords:
                        radius = [6, 3][side]
                        draw.ellipse(
                            (x - radius, y - radius, x + radius, y + radius),
                            outline=col,
                            width=2,
                        )
            draw.text(
                (1000, 30),
                "Normalized coordinates  •  A blue / B orange",
                font=font,
                fill="black",
            )
            img.save(dest)
        save("texts/" + row + ".json", captions)


def review():
    (ROOT / "overlays").mkdir(exist_ok=True)
    (ROOT / "texts").mkdir(exist_ok=True)
    known = known_ids()
    papers = []
    for p in sorted((ROOT / "results").glob("*.json")):
        if (
            p.stem not in known
            and not (ROOT / "texts" / p.name).exists()
            and load("results/" + p.name)["matches"]
        ):
            papers.append(p.stem)
    if papers:
        batch(papers, render, 3)


def sheet(keys, width=720, cols=2):
    height = round(540 * width / 1480)
    img = Image.new(
        "RGB", (cols * width, ((len(keys) + cols - 1) // cols) * height), "#eee"
    )
    for i, key in enumerate(keys):
        with Image.open(ROOT / "overlays" / (key + ".png")) as tile:
            img.paste(
                tile.resize((width, height)), ((i % cols) * width, i // cols * height)
            )
    img.save(ROOT / "review.jpg", quality=92)


def fresh():
    selected = load("fresh.json")
    assert len(selected) == 60
    assert len(
        {r["sha256"] for r in selected} | {r["sha256"] for r in load("cache.json")}
    ) == 60 + len({r["sha256"] for r in load("cache.json")})
    save(
        "fresh_seconds.json",
        batch(
            [
                {
                    "pmcid": r["pmcid"],
                    "path": str(ROOT / "pdf" / (r["pmcid"] + ".pdf")),
                    "sha256": r["sha256"],
                    "selected": True,
                }
                for r in selected
            ],
            extract,
        ),
    )


SOURCES = {
    "PMC8460828": (
        "Fig. 6e, SARC_MFS/UPS and MESO, p. 14, caption p. 15",
        "CDK6 versus CDKN2A. The two cohorts have different printed Spearman correlations (−0.57 and −0.55) and different fitted lines. A shared layer of 164 circle centres aligns across panels. These are drawing objects, not participant counts. SuppData3 lists 80 and 85 samples. SuppData20 lists distinct correlations. Check the plot export against the underlying cohort files.",
        ROOT / "api/41467_2021_25894_MOESM3_ESM.xlsx",
        {"SuppData3": ["A17:C17", "A21:C21"], "SuppData20": ["A3:F4"]},
    ),
    "PMC12216328": (
        "Fig. 3c PGE2 and Fig. 3b PGF2α, p. 5",
        "The caption describes separate lipid measurements and gives identical P versus D1 and D3 p-values for both. The deposited Figure 3 blocks match elementwise, including all 12 nonbaseline values. Baseline normalization explains the four ones. Check the export and underlying measurements for the two analytes.",
        Path("data/sweeps/neuro_stemcell_xlsx_w13/signal/books/PMC12216328_0.xlsx"),
        {"Figure 3": ["A2:E6", "A8:E12"]},
    ),
}


def verify(pmc, row, match):
    panels, interpretation, book, ranges = SOURCES[pmc]
    wb = openpyxl.load_workbook(book, read_only=True, data_only=True)
    data = {
        s + "!" + area: [[c.value for c in line] for line in wb[s][area]]
        for s, areas in ranges.items()
        for area in areas
    }
    wb.close()
    if pmc == "PMC12216328":
        a, b = data.values()
        assert a[1:] == b[1:] and len(a) == 5
    else:
        assert (
            data["SuppData3!A17:C17"][0][2] == 85
            and data["SuppData3!A21:C21"][0][2] == 80
        )
        assert [v[3] for v in data["SuppData20!A3:F4"]] == [-0.5676, -0.552]
    assert sha(Path(row["path"]).read_bytes()) == row["sha256"]
    with fitz.open(row["path"]) as doc:
        assert match in scan(doc)
    overlay = ROOT / "overlays" / (pmc + "_0.png")
    return {
        "pmcid": pmc,
        "panels": panels,
        "interpretation": interpretation,
        "pdf": row["path"],
        "pdf_sha256": row["sha256"],
        "overlay": str(overlay),
        "overlay_sha256": sha(overlay.read_bytes()),
        "workbook": str(book),
        "workbook_sha256": sha(book.read_bytes()),
        "cells": data,
        "match": match,
    }


def measure():
    from tests.test_plot_vector_bar_scatter_clone import NEGATIVES, POSITIVES, run_case

    start = time.monotonic()
    outcomes = {
        case: [m["a"]["kind"] for m in run_case(case)]
        for case in [*POSITIVES, *NEGATIVES]
    }
    assert all(outcomes[k] == [v] for k, v in POSITIVES.items())
    assert all(not outcomes[k] for k in NEGATIVES)
    save(
        "controls.json",
        {
            "seconds": time.monotonic() - start,
            "positives": len(POSITIVES),
            "negatives": len(NEGATIVES),
            "observed": outcomes,
        },
    )


def replay_one(pmc):
    row = load("results/" + pmc + ".json")
    with gzip.open(ROOT / "geometry" / (pmc + ".json.gz")) as f:
        obj = json.load(f)
    items = list(features(obj["pages"]))
    assert not row["errors"] and row["sha256"] == obj["sha256"]
    if sha(Path(row["path"]).read_bytes()) != row["sha256"]:
        raise ValueError(f"PDF changed: {pmc}")
    assert row["counts"] == Counter(i["kind"] for i in items)
    assert row["matches"] == list(matches(items)), pmc
    return sha(
        json.dumps(
            [pmc, row["sha256"], row["counts"], row["matches"]], sort_keys=True
        ).encode()
    )


def summarize():
    measure()
    cache_rows = [r for r in load("cache.json") if r["selected"]]
    new = load("fresh.json")
    prior = set(load("prior.json"))
    assert len(new) == 60 and all(
        r["pmcid"] not in prior
        and r["doi"].upper() not in prior
        and r["citations"] >= 50
        for r in new
    )
    papers = sorted(r["pmcid"] for r in cache_rows + new)
    assert (
        len(set(papers)) == len(papers) == len({r["sha256"] for r in cache_rows + new})
    )
    with mp.Pool(6) as pool:
        replay_hash = sha("".join(pool.map(replay_one, papers)).encode())
    known = set(load("seen_before_review.json"))
    notes = {
        "PMC" + i: reason
        for reason, ids in load("review_groups.json").items()
        for i in ids.split()
    }
    counts = Counter()
    raw = Counter()
    ledger = []
    pages = eligible = 0
    for pmc in papers:
        row = load("results/" + pmc + ".json")
        pages += row["n"]
        eligible += bool(row["counts"])
        counts.update(row["counts"])
        for i, m in enumerate(row["matches"]):
            raw[m["a"]["kind"]] += 1
            entry = {
                "key": review_key(row, i),
                "prior": pmc in known,
                "template_veto": not empirical(m),
            }
            if pmc not in known:
                overlay = ROOT / "overlays" / (entry["key"] + ".png")
                entry.update(
                    overlay_sha256=sha(overlay.read_bytes()), decision=notes[pmc]
                )
                if pmc in SOURCES:
                    assert i == 0 and empirical(m)
                    save(pmc + "-verified.json", verify(pmc, row, m))
            ledger.append(entry)
    assert all(load("results/" + r["pmcid"] + ".json")["counts"] for r in new)
    save("review.json", ledger)
    seconds = sum(
        load(f + "_seconds.json")
        for f in ("cache", "initial_fresh", "fresh", "analysis")
    )
    metrics = {
        "cached": len(cache_rows),
        "cache_paths": len(load("cache.json")),
        "fresh": len(new),
        "fresh_min_citations": min(r["citations"] for r in new),
        "fresh_topics": dict(Counter(r["topic"] for r in new)),
        "papers": len(papers),
        "pages": pages,
        "with_features": eligible,
        "features": dict(counts),
        "raw_pairs": dict(raw),
        "prior_pairs": sum(x["prior"] for x in ledger),
        "reviewed_pairs": sum(not x["prior"] for x in ledger),
        "reviewed_papers": len(notes),
        "template_veto_novel": sum(
            x["template_veto"] and not x["prior"] for x in ledger
        ),
        "verified": list(SOURCES),
        "compute_seconds_including_17_extra_screens": seconds,
        "pdf_per_second": len(papers) / seconds,
        "replay_sha256": replay_hash,
        "controls": load("controls.json"),
        "hashes": {
            f: sha((ROOT / f).read_bytes())
            for f in [
                "cache.json",
                "fresh.json",
                "review.json",
                *(k + "-verified.json" for k in SOURCES),
            ]
        },
    }
    save("measurement.json", metrics)
    print(json.dumps(metrics, indent=2))


def publish():
    metrics = load("measurement.json")
    for key, digest in metrics["hashes"].items():
        if sha((ROOT / key).read_bytes()) != digest:
            raise ValueError(f"Changed evidence: {key}")
    timestamp = datetime.now(UTC).isoformat()
    started = datetime.fromtimestamp(
        (ROOT / "prior.json").stat().st_mtime, UTC
    ).isoformat()
    raw = sum(metrics["raw_pairs"].values())
    count = metrics["papers"]
    items = sum(metrics["features"].values())
    secs = metrics["compute_seconds_including_17_extra_screens"]
    db = sqlite3.connect("audit.db", timeout=30)
    db.execute("pragma foreign_keys=ON")
    assert db.execute("pragma journal_mode").fetchone()[0] == "wal"
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "select 1 from sweep_runs where scanner_name=?", (NAME,)
        ).fetchone():
            raise RuntimeError("Already registered")
        assert not known_ids().intersection(SOURCES)
        sid = db.execute(
            """insert into sweep_runs(scanner_name,corpus_description,papers_scanned,items_scanned,raw_hits,high_precision_hits,duration_sec,status,metrics_json,started_at,finished_at)
        values(?,?,?,?,?,?,?,'completed',?,?,?)""",
            (
                NAME,
                "Wave 20 intra-PDF vector geometry, deduplicated cached main papers plus 60 new PMC articles",
                count,
                items,
                raw,
                len(SOURCES),
                secs,
                json.dumps(metrics),
                started,
                timestamp,
            ),
        ).lastrowid
        ids = []
        for pmc in SOURCES:
            evidence = load(pmc + "-verified.json")
            if pmc == "PMC8460828":
                meta = next(r for r in load("fresh.json") if r["pmcid"] == pmc)
                db.execute(
                    """insert or ignore into mission_queue(pmcid,doi,title,journal,year,citations,has_pdf,has_xml,has_xlsx,source_reason,status,created_at,updated_at) values(?,?,?,?,?,?,1,1,1,?,'queued',?,?)""",
                    (
                        pmc,
                        meta["doi"],
                        meta["title"],
                        meta["journal"],
                        meta["year"],
                        meta["citations"],
                        NAME,
                        timestamp,
                        timestamp,
                    ),
                )
            doi, title, journal, year = db.execute(
                "select doi,title,journal,year from mission_queue where pmcid=?", (pmc,)
            ).fetchone()
            assert not db.execute(
                "select 1 from scanner_hits where lower(doi)=lower(?)", (doi,)
            ).fetchone()
            db.execute(
                "update mission_queue set status='queued',priority_score=max(priority_score,?), updated_at=? where pmcid=? and status in ('swept','queued')",
                (95 if pmc == "PMC8460828" else 90, timestamp, pmc),
            )
            ids.append(
                db.execute(
                    """insert into scanner_hits(sweep_id,scanner_name,detector_type,paper_id,doi,title,journal,year,score,summary,evidence_json,status,created_at) values(?,?,?,?,?,?,?,?,?,?,?,'new',?)""",
                    (
                        sid,
                        NAME,
                        "VP2",
                        pmc,
                        doi,
                        title,
                        journal,
                        year,
                        1 - evidence["match"]["stats"]["max_distance"],
                        evidence["panels"] + ". " + evidence["interpretation"],
                        json.dumps(evidence),
                        timestamp,
                    ),
                ).lastrowid
            )
        ideas = []
        for section in (
            Path("tools/ideation/vector_plot_wave20_proposals.md")
            .read_text()
            .split("\n## ")[1:]
        ):
            title, body = section.strip().split("\n\n", 1)
            ideas.append(
                db.execute(
                    "insert into detector_ideas(agent_name,domain,name,mechanism,expected_fp_risk,status,created_at) values(?,?,?,?,?,'proposed',?)",
                    (
                        NAME,
                        "biomedical measurement consistency",
                        title,
                        body,
                        "unmeasured",
                        timestamp,
                    ),
                ).lastrowid
            )
        ctl = metrics["controls"]
        for stage, n, objects, duration, hits, verified, note in [
            (
                "synthetic",
                ctl["positives"] + ctl["negatives"],
                len(ctl["observed"]),
                ctl["seconds"],
                ctl["positives"],
                ctl["positives"],
                "9/9 positive controls, 0/13 negative controls. No population accuracy estimate.",
            ),
            (
                "pdf_sweep",
                count,
                items,
                secs,
                raw,
                len(ids),
                "Includes 17 additional screen-outs in compute time. Visual and source checks required. No causal inference.",
            ),
        ]:
            db.execute(
                """insert into detector_benchmarks(detector_name,stage,papers_evaluated,items_evaluated,total_seconds,ms_per_paper,raw_hits,verified_hits,hit_rate_pct,notes,recorded_at) values(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    NAME,
                    stage,
                    n,
                    objects,
                    duration,
                    1000 * duration / n,
                    hits,
                    verified,
                    100 * verified / n,
                    note,
                    timestamp,
                ),
            )
    checks = {
        "integrity_check": db.execute("pragma integrity_check").fetchall(),
        "foreign_key_check": db.execute("pragma foreign_key_check").fetchall(),
        "queue": db.execute(
            "select pmcid,status from mission_queue where pmcid in (?,?)",
            tuple(SOURCES),
        ).fetchall(),
    }
    db.close()
    save(
        "receipt.json",
        {
            **metrics,
            "sweep_id": sid,
            "scanner_hit_ids": ids,
            "idea_ids": ideas,
            "checks": checks,
            "registered_at": timestamp,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = {
        "discover": discover,
        "cache": cache,
        "fresh": fresh,
        "analyze": analyze_all,
        "render": review,
        "replay": summarize,
        "publish": publish,
    }
    parser.add_argument("action", choices=actions)
    actions[parser.parse_args().action]()
