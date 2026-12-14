"""Offline screens for workbook consistency. Run with python -m tools.scanners.preclinical_workbook_physics_scanner fetch|extract|scan.
Raw matches and invariant violations are review leads only. No automatic audit writes.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import posixpath
import re
import time
import unicodedata
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from decimal import Decimal
from itertools import combinations, pairwise
from pathlib import Path
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile

import numpy as np
import requests
from lxml import etree as ET
from numpy.lib.stride_tricks import sliding_window_view
from openpyxl.utils import column_index_from_string as number
from openpyxl.utils import get_column_letter as letter

from tools import corpus_prep as cp

ROOT = cp.ROOT
OUT = cp.SWEEPS / "workbook_physics_w5"
CACHE = OUT / "numeric"
FRESH = OUT / "fresh"
S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"


def save(name, obj):
    (OUT / name).write_text(
        json.dumps(obj, indent=1, allow_nan=False, ensure_ascii=False)
    )


def read(name):
    return json.loads((OUT / name).read_text())


def get(url, params=None):
    response = requests.get(url, params=params, timeout=35)
    response.raise_for_status()
    return response.content


def fetch():
    from tools.ingest import list_pmc_s3_objects
    from tools.mission_control import get_seen_pmcids

    FRESH.mkdir(parents=True, exist_ok=True)
    seen = get_seen_pmcids()
    for path in cp.DATA.rglob("*"):
        if m := cp.PMCID.search(str(path)):
            seen.add(m[0])
    query = 'OPEN_ACCESS:y AND IN_PMC:y AND HAS_SUPPL:y AND "source data" AND JOURNAL:"Nat Commun" AND (cancer OR neuron OR oncology) AND CITED:[100 TO 5000]'
    results = json.loads(
        get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            {"query": query, "format": "json", "pageSize": 500},
        )
    )
    queue = []
    for row in sorted(
        results["resultList"]["result"], key=lambda x: -x["citedByCount"]
    ):
        pid = row.get("pmcid")
        if pid and pid not in seen and row["isOpenAccess"] == "Y":
            seen.add(pid)
            queue.append(row)
    selected = read("fresh.json")["books"] if (OUT / "fresh.json").exists() else []
    errors = {}

    def acquire(row):
        pid = row["pmcid"]
        try:
            prefix, objects = list_pmc_s3_objects(pid)
            sizes = {o["key"]: o["size"] for o in objects}
            xml_key = f"{prefix}/{prefix}.xml"
            if xml_key not in sizes:
                return
            xml = get(S3 + xml_key)
            root = cp.xml_root(xml)
            if root.get("article-type") != "research-article":
                return
            for media in root.xpath("//supplementary-material"):
                label = " ".join("".join(media.itertext()).split())
                if not re.search(r"source\s*data", label, re.IGNORECASE):
                    continue
                for href in media.xpath('.//@*[local-name()="href"]'):
                    key = f"{prefix}/{Path(href).name}"
                    if (
                        not key.lower().endswith(".xlsx")
                        or not 0 < sizes.get(key, 0) < 30_000_000
                    ):
                        continue
                    raw = get(S3 + quote(key))
                    if len(raw) != sizes[key]:
                        raise ValueError("size mismatch")
                    from io import BytesIO

                    with ZipFile(BytesIO(raw)) as z:
                        z.getinfo("xl/workbook.xml")
                        if sum(i.file_size for i in z.infolist()) > 512 * 1024**2:
                            continue
                    (FRESH / f"{pid}.xml").write_bytes(xml)
                    (FRESH / f"{pid}.xlsx").write_bytes(raw)
                    return dict(
                        pmcid=pid,
                        key=key,
                        xml=xml_key,
                        label=label[:300],
                        sha256=hashlib.sha256(raw).hexdigest(),
                        **{
                            k: row.get(k)
                            for k in [
                                "title",
                                "doi",
                                "pubYear",
                                "citedByCount",
                                "journalTitle",
                            ]
                        },
                    )
        except (
            requests.RequestException,
            OSError,
            ValueError,
            KeyError,
            BadZipFile,
            ET.XMLSyntaxError,
        ) as exc:
            errors[pid] = repr(exc)

    with ThreadPoolExecutor(7) as pool:
        while queue and len(selected) < 80:
            n = min(24, 80 - len(selected))
            selected.extend(x for x in pool.map(acquire, queue[:n]) if x)
            del queue[:n]
            save("fresh.json", {"query": query, "books": selected, "errors": errors})
            print(len(selected), len(errors), len(queue), flush=True)


def inventory():
    books = {}
    aliases = defaultdict(set)
    files = [
        p
        for p in sorted(ROOT.rglob("*"))
        if p.suffix.lower() == ".xlsx" and p.is_file()
    ]
    for path in files:
        if m := cp.PMCID.search(str(path)):
            aliases[path.resolve()].add(m[0])
    for path in files:
        m = cp.PMCID.search(str(path))
        ids = aliases[path.resolve()]
        pid = m[0] if m else next(iter(ids)) if len(ids) == 1 else "unassigned"
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        book = books.setdefault((pid, sha), {"pid": pid, "sha": sha, "paths": []})
        book["paths"].append(str(path.relative_to(ROOT)))
    for packet in sorted((cp.CACHE / "bundles").glob("PMC*.json.gz")):
        pid = packet.name.split(".")[0]
        if not cp.array_path(pid).exists():
            continue
        bundle = json.loads(gzip.decompress(packet.read_bytes()))
        for i, book in enumerate(bundle["xlsx_extracts"]):
            sha = book["sha256"]
            rec = books.setdefault((pid, sha), {"pid": pid, "sha": sha, "paths": []})
            rec.update(cache_index=i, cached_path=book["path"])
    # Resolve unlabelled mirrors only when exactly one paper has the same digest.
    by_hash = defaultdict(list)
    for (pid, sha), rec in books.items():
        if pid != "unassigned":
            by_hash[sha].append(rec)
    for sha, known in by_hash.items():
        if len(known) == 1 and (alias := books.pop(("unassigned", sha), None)):
            known[0]["paths"].extend(alias["paths"])
    # Keep book IDs stable when another sweep adds assets during review.
    previous = read("inventory.json") if (OUT / "inventory.json").exists() else []
    keys = [(b["pid"], b["sha"]) for b in previous]
    return [books.pop(k) for k in keys if k in books] + list(books.values())


def bookfile(book):
    return CACHE / (book["pid"] + "-" + book["sha"])


def extract_one(book):
    """Use every finite numeric cell, including formula caches, retaining sparse row/column positions."""
    dest = bookfile(book)
    if dest.with_suffix(".json.gz").exists() and dest.with_suffix(".npz").exists():
        return
    sheets = {}
    packed = {}
    cached = "cache_index" in book
    if cached:
        source = cp.load_bundle(book["pid"], as_arrays=True)["xlsx_extracts"][
            book["cache_index"]
        ]
        assert source["sha256"] == book["sha"] and not source["truncated"]
        bysheet = defaultdict(list)
        for col in source["numeric_columns"]:
            bysheet[col["sheet"]].append(col)
        for idx, name in enumerate(source["sheets"]):
            sheets[name] = []
            cols = bysheet[name]
            for k in ("rows", "cols", "values"):
                packed[str(idx) + k] = (
                    np.concatenate(
                        [
                            c[k]
                            if k != "cols"
                            else np.full(len(c["rows"]), number(c["col"]), np.uint16)
                            for c in cols
                        ]
                    )
                    if cols
                    else np.array([])
                )
    if book["paths"]:
        with ZipFile(ROOT / book["paths"][0]) as z:
            strings = (
                [
                    "".join(el.itertext())
                    for el in cp.elements(z, "xl/sharedStrings.xml", "si")
                ]
                if "xl/sharedStrings.xml" in z.namelist()
                else []
            )
            rels = {
                r.get("Id"): posixpath.normpath(
                    posixpath.join("xl", r.get("Target"))
                ).lstrip("/")
                for r in cp.xml_root(z.read("xl/_rels/workbook.xml.rels"))
                if r.get("Target")
            }
            for idx, s in enumerate(
                cp.xml_root(z.read("xl/workbook.xml")).findall("{*}sheets/{*}sheet")
            ):
                name = s.get("name")
                part = rels[next(v for k, v in s.items() if k.endswith("}id"))]
                if cached:
                    assert name == source["sheets"][idx]
                labels = sheets.setdefault(name, [])
                rows, cols, values = array("I"), array("H"), array("d")
                if "/worksheets/" in part:
                    for row in cp.elements(z, part, "row"):
                        for cell in row:
                            kind = cell.get("t", "n")
                            if (kind == "n" and cached) or kind not in (
                                "s",
                                "str",
                                "inlineStr",
                                "n",
                            ):
                                continue
                            ref = cell.get("r", "")
                            if not (m := cp.ADDRESS.fullmatch(ref)):
                                continue
                            v = (
                                "".join(cell.itertext())
                                if kind == "inlineStr"
                                else next(
                                    (n.text for n in cell if n.tag.endswith("}v")), None
                                )
                            )
                            if not v:
                                continue
                            if kind == "n":
                                try:
                                    x = float(v)
                                except ValueError:
                                    continue
                                if math.isfinite(x):
                                    rows.append(int(m[2]))
                                    cols.append(number(m[1]))
                                    values.append(x)
                            else:
                                label = (strings[int(v)] if kind == "s" else v).strip()
                                if label:
                                    labels.append((int(m[2]), number(m[1]), label))
                if not cached:
                    for k, a in zip(("rows", "cols", "values"), (rows, cols, values)):
                        packed[str(idx) + k] = np.asarray(a)
    np.savez_compressed(dest.with_suffix(".npz"), **packed)
    dest.with_suffix(".json.gz").write_bytes(
        gzip.compress(cp.compact(sheets).encode(), compresslevel=1)
    )


def extract():
    CACHE.mkdir(exist_ok=True)
    books = inventory()
    save("inventory.json", books)
    print(len(books), sum(len(b["paths"]) for b in books), flush=True)
    with ProcessPoolExecutor(5) as pool:
        jobs = [pool.submit(extract_one, b) for b in books]
        for i, (book, job) in enumerate(zip(books, jobs)):
            job.result()
            if i % 100 == 0:
                print(i, flush=True)


def sheets(book):
    path = bookfile(book)
    names = json.loads(gzip.decompress(path.with_suffix(".json.gz").read_bytes()))
    with np.load(path.with_suffix(".npz"), allow_pickle=False) as z:
        for i, (name, labels) in enumerate(names.items()):
            yield name, labels, *(z[str(i) + k] for k in ("rows", "cols", "values"))


W = 15
WEIGHTS = np.random.default_rng(178).integers(1, 2**63, W, dtype=np.int64)


def fingerprints(x):
    """Hash shape, so exact, offset and increasing affine matches share one index."""
    windows = sliding_window_view(x, W)
    diff = np.diff(windows, axis=1)
    # Exclude monotone grids, integer indices, round percentage ladders and plateaus.
    select = np.where(
        ((diff > 0).sum(1) >= 2)
        & ((diff < 0).sum(1) >= 2)
        & ((abs(windows - np.rint(windows)) > 1e-10).sum(1) >= 6)
    )[0]
    a = windows[select]
    scale = np.ptp(a, axis=1)
    norm = (a - a.min(axis=1)[:, None]) / scale[:, None]
    distinct = (np.diff(np.sort(norm, axis=1), axis=1) > 1e-7).sum(1) >= 11
    return select[distinct], np.rint(norm[distinct] * 1e5).astype(np.int64) @ WEIGHTS


def runs(rows, cols, values):
    """Maximal consecutive numeric runs, both orientations. Never bridge a missing cell."""
    if len(values) < W:
        return
    for horizontal, major, minor in [(False, cols, rows), (True, rows, cols)]:
        if np.max(minor) < W:
            continue
        order = np.lexsort((minor, major))
        p, q, x = major[order], minor[order], values[order]
        edges = np.r_[
            0, np.flatnonzero((p[1:] != p[:-1]) | (q[1:] != q[:-1] + 1)) + 1, len(x)
        ]
        for i in np.flatnonzero(np.diff(edges) >= W):
            a, b = edges[i : i + 2]
            if (x[a:b] == np.rint(x[a:b])).all():
                continue
            yield horizontal, int(p[a]), int(q[a]), x[a:b]


def coords(meta, start, size):
    book, sheet, h, axis, first = meta

    def cell(k):
        return f"{letter(k)}{axis}" if h else f"{letter(axis)}{k}"

    return {
        "book": book,
        "sheet": sheet,
        "cells": f"{cell(first + start)}:{cell(first + start + size - 1)}",
    }


def relation(a, b):
    """Confirm all points in original precision. Equal shapes alone are insufficient."""
    i, j = np.argmin(a), np.argmax(a)
    scale = float((b[j] - b[i]) / (a[j] - a[i]))
    if scale <= 0:
        return
    offset = float(b[i] - scale * a[i])
    tol = 1e-8 * np.ptp(b) + 8 * np.spacing(np.max(np.abs(b)))
    err = float(np.max(abs(scale * a + offset - b)))
    if err > tol:
        return
    kind = "affine"
    if np.max(abs(a - b)) <= tol:
        kind = "exact"
    elif np.ptp(a - b) <= tol:
        kind = "offset"
    return {"transform": kind, "slope": scale, "offset": offset, "residual": err}


class SeriesIndex:
    def __init__(self):
        self.meta = []
        self.values = []
        self.posts = []
        self.count = 0

    def add(self, meta, values):
        run = len(self.meta)
        before = self.count
        for base in range(0, len(values) - W + 1, 50000):
            idx, keys = fingerprints(values[base : base + 50000 + W - 1])
            if not len(keys):
                continue
            post = np.empty(
                len(keys), dtype=[("key", "i8"), ("run", "u4"), ("pos", "u4")]
            )
            post["key"], post["run"], post["pos"] = keys, run, idx + base
            self.posts.append(post)
            self.count += len(keys)
        if self.count > before:
            self.meta.append(meta)
            self.values.append(values.copy())

    def matches(self):
        if not self.posts:
            return
        posts = np.concatenate(self.posts)
        self.posts.clear()
        if self.count > 100000:
            print("Sorting", self.count, "windows", flush=True)
        order = np.argsort(posts["key"], kind="stable")
        keys = posts["key"][order]
        repeated = np.flatnonzero(keys[1:] == keys[:-1])
        if not len(repeated):
            return
        edges = np.r_[0, np.flatnonzero(np.diff(repeated) > 1) + 1, len(repeated)]
        # Bucket equal keys by diagonal, extend maximal matches once per aligned run.
        covered = {}
        # Adjacent seeds far inside the same two aligned series can be skipped
        # after the first has been confirmed and extended.
        for start, end in pairwise(edges):
            group = order[repeated[start] : repeated[end - 1] + 2]
            # Ubiquitous signatures are reference series, not rare provenance signals.
            if len(group) > 24:
                continue
            for left, right in combinations(group, 2):
                _, r, i = map(int, posts[left])
                _, s, j = map(int, posts[right])
                if self.meta[r][:2] == self.meta[s][:2]:
                    continue
                key = (r, s, i - j)
                if any(a <= i < b for a, b in covered.get(key, ())):
                    continue
                x, y = self.values[r], self.values[s]
                fit = relation(x[i : i + W], y[j : j + W])
                if not fit:
                    continue
                # Grow geometrically to avoid rescanning whole long traces for every splice.
                lo, hi = i, i + W
                for direction in (-1, 1):
                    limit = (
                        min(i, j)
                        if direction < 0
                        else min(len(x) - hi, len(y) - (j + W))
                    )
                    step = W
                    while limit:
                        n = min(limit, step)
                        a = lo - n if direction < 0 else hi
                        b = lo if direction < 0 else hi + n
                        target = y[a + j - i : b + j - i]
                        ok = abs(
                            x[a:b] * fit["slope"] + fit["offset"] - target
                        ) <= 1e-8 * np.ptp(y[j : j + W]) + 8 * np.spacing(
                            np.max(abs(target))
                        )
                        bad = np.flatnonzero(~(ok[::-1] if direction < 0 else ok))
                        grow = int(bad[0]) if len(bad) else n
                        if direction < 0:
                            lo -= grow
                        else:
                            hi += grow
                        if grow < n:
                            break
                        limit -= grow
                        step *= 2
                fit = relation(x[lo:hi], y[lo + j - i : hi + j - i])
                if not fit:
                    continue
                covered.setdefault(key, []).append((lo, hi - W + 1))
                # Step diversity excludes repeated potential sweeps. Smooth single peaks
                # at coarse precision also have little shape information.
                d = np.diff(x[lo:hi])
                steps = np.rint(1e6 * d / np.ptp(x[lo:hi]))
                if np.unique(steps).size < 6 or np.sum(d[1:] * d[:-1] < 0) < 2:
                    continue
                yield dict(
                    a=coords(self.meta[r], lo, hi - lo),
                    b=coords(self.meta[s], lo + j - i, hi - lo),
                    length=hi - lo,
                    spans=[[r, lo, hi, len(x)], [s, lo + j - i, hi + j - i, len(y)]],
                    **fit,
                )


def splices(pairs):
    """Two disjoint spans from distinct sources cover >=80% of the same target run."""
    targets = defaultdict(list)
    for idx, p in enumerate(pairs):
        for j, (run, a, b, n) in enumerate(p["spans"]):
            if b - a >= W and n >= 2 * W:
                targets[run].append((a, b, n, idx, p["spans"][1 - j][0]))
    for run, segments in targets.items():
        segments.sort()
        for a, b, n, i, r in segments:
            if a > 0.2 * n or b > n - W:
                continue
            for k in range(bisect_left(segments, (b,)), len(segments)):
                c, d, _, j, s = segments[k]
                if c - b + a > 0.2 * n:
                    break
                if r != s and b - a + d - c >= 0.8 * n:
                    yield {
                        "target": run,
                        "links": [i, j],
                        "gap": c - b,
                        "coverage": (b - a + d - c) / n,
                    }


def book_index(item):
    i, book = item
    index = SeriesIndex()
    counts = Counter()
    for name, _, rows, cols, values in sheets(book):
        counts["sheets"] += 1
        counts["cells"] += len(values)
        for h, axis, first, x in runs(rows, cols, values):
            index.add((i, name, h, axis, first), x)
    if index.posts:
        index.posts = [np.concatenate(index.posts)]
    return counts, index


def build_index(books):
    started = time.monotonic()
    index = SeriesIndex()
    counts = Counter()
    with ProcessPoolExecutor(4) as pool:
        for i, (stats, local) in enumerate(pool.map(book_index, enumerate(books))):
            counts.update(stats)
            for post in local.posts:
                post["run"] += len(index.meta)
            index.meta.extend(local.meta)
            index.values.extend(local.values)
            index.posts.extend(local.posts)
            index.count += local.count
            if i % 100 == 0:
                print(i, counts, index.count, flush=True)
    counts.update(runs=len(index.meta), windows=index.count)
    pairs = list(index.matches())
    save("matches.json", pairs)
    split = list(splices(pairs))
    save("splices.json", split)
    counts.update(
        seconds=time.monotonic() - started, matches=len(pairs), splices=len(split)
    )
    save("index.json", counts)
    print(counts)


QMARK = re.compile(
    r"\b(?:rt[- ]?)?q?pcr\b|\b(?:d{0,2}|[Δδ]{1,2})c[_ ]?[tq]\b|delta\s*c[tq]|relative expression|fold[- ]?change|\b(?:gapdh|actb|β[- ]?actin|u6|18s)\b",
    re.IGNORECASE,
)
REF = re.compile(
    r"\b(?:gapdh|actb|β[- ]?actin|beta[- ]?actin|u6|18s|reference|housekeeping)\b",
    re.IGNORECASE,
)
RESP = re.compile(r"viability|inhibition|survival", re.IGNORECASE)
UNIT = re.compile(r"(?<![a-z])(?:[nμµum]m|mg\s*/\s*ml)(?![a-z])", re.IGNORECASE)
REP = re.compile(r"\b(?:biological\s*)?(?:rep(?:licate)?|r)[ _-]*\d+\b", re.IGNORECASE)
STAT = re.compile(r"\b(mean|average|sd|sem|stdev)\b", re.IGNORECASE)


def norm(s):
    return (
        unicodedata.normalize("NFKC", s)
        .lower()
        .replace("δ", "d")
        .replace("delta", "d")
        .replace("_", " ")
        .strip()
    )


def radius(v):
    # Stored 2 may stand for 2.0 or 2.00. Use the widest last-digit interval.
    exp = 0 if float(v).is_integer() else Decimal(str(float(v))).as_tuple().exponent
    return 0.5 * 10.0**exp + 1e-10 * max(abs(v), 1)


def check(kind, actual, expected, inputs):
    ranges = [(float(lo), float(hi)) for lo, hi in expected]
    x = actual[1]
    if any(lo - radius(x) <= x <= hi + radius(x) for lo, hi in ranges):
        return []
    gap = min(min(abs(x - lo), abs(x - hi)) for lo, hi in ranges) - radius(x)
    return [
        {
            "kind": kind,
            "cell": actual[0],
            "reported": x,
            "allowed": ranges,
            "gap": float(gap),
            "inputs": dict(inputs),
        }
    ]


def summaries(reps, stats):
    if len(reps) < 2:
        return []
    x = np.array([v for _, v in reps])
    r = np.array([radius(v) for v in x])
    out = []
    for stat, actual in stats.items():
        expected = []
        if stat in ("mean", "average"):
            expected = [(np.mean(x - r), np.mean(x + r))]
        else:
            # Orthogonal centering cannot increase the L2 norm of perturbations.
            for df in [0, 1]:
                factor = math.sqrt(len(x)) if stat == "sem" else 1.0
                v = x.std(ddof=df) / factor
                bound = np.linalg.norm(r) / math.sqrt(len(x) - df) / factor
                expected.append((max(0, v - bound), v + bound))
        out.extend(check(stat, actual, expected, reps))
    return out


def difference(pair):
    (_a, x), (_b, y) = pair
    d = x - y
    err = radius(x) + radius(y)
    return (d - err, d + err)


def qpcr(pairs, controls=(), delta=None, dd=None, fold=None):
    """Pairs are (target, reference), each cell an (address, value) tuple."""
    out = []
    inputs = [c for pair in pairs for c in pair]
    if pairs:
        for series in zip(*pairs):
            if (
                len(series) >= 3
                and len({v for _, v in series}) == 1
                and radius(series[0][1]) < 0.001
            ):
                out.append(
                    {"kind": "constant Ct (review only)", "inputs": dict(series)}
                )
        raw = np.array([difference(pair) for pair in pairs])
        if delta:
            out.extend(check("delta", delta, [raw.mean(0)], inputs))
    elif delta:
        raw = np.array([[delta[1] - radius(delta[1]), delta[1] + radius(delta[1])]])
        inputs = [delta]
    else:
        raw = None
    if dd and fold and len(pairs) <= 1:
        x = dd[1]
        if abs(x) < 100:
            out.extend(
                check(
                    "fold from dd",
                    fold,
                    [(2 ** (-x - radius(x)), 2 ** (-x + radius(x)))],
                    [dd],
                )
            )
    if raw is None or not controls:
        return out
    ctrl = np.array([difference(pair) for pair in controls])
    inputs.extend(c for pair in controls for c in pair)
    shift = raw - ctrl.mean(0)[::-1]
    if dd:
        out.extend(check("dd", dd, [shift.mean(0)], inputs))
    if fold:

        def folds(z):
            return np.exp2(-z[..., ::-1])

        # Average cycles, average sample folds or normalize by mean control expression.
        expected = [
            folds(shift.mean(0)),
            folds(shift).mean(0),
            folds(raw).mean(0) / folds(ctrl).mean(0)[::-1],
        ]
        if len(ctrl) == len(raw):
            expected.append(folds(raw - ctrl[:, ::-1]).mean(0))
        out.extend(check("fold", fold, expected, inputs))
    return out


def qtable(header, body, counts, article=""):
    dc = []
    dd = []
    fc = []
    refs = []
    targets = []
    for col, label in header.items():
        s = norm(label)
        key = re.sub(r"[\s_-]", "", s)
        if STAT.search(s) and "2^" in s:
            continue
        if re.search("foldchange|relativeexpression|^2\\^|^fold$", key):
            fc.append(col)
        elif re.fullmatch(r"(?:mean)?ddc[tq]", key):
            dd.append(col)
        elif re.search("dc[tq]", key):
            dc.append(col)
        elif REF.search(s):
            refs.append(col)
        elif re.search("c[tq]", key) and (
            "target" in s or re.fullmatch(r"c[tq]\d*", key)
        ):
            targets.append(col)
    if (
        len(refs) == 1
        and len(dc) == 1
        and not targets
        and dc[0] - 2 == refs[0]
        and dc[0] - 1 in header
    ):
        targets = [dc[0] - 1]
    if max(len(dc), len(dd), len(fc)) > 1:
        return []
    if not (refs and len(refs) == len(targets) or dd and fc):
        return []
    groups = []
    controls = defaultdict(list)
    fields = {norm(label): j for j, label in header.items()}
    identities = [
        fields[k]
        for k in ("gene", "sample id", "subject id", "patient id")
        if k in fields
    ]
    directions = defaultdict(list)
    for data, text in body:
        if any(c not in data for c in targets + refs):
            continue
        pairs = [(data[t], data[r]) for t, r in zip(targets, refs)]
        if any(not 0 < v <= 60 for pair in pairs for _, v in pair):
            continue
        identity = tuple(text.get(k, data.get(k, ("", None))[1]) for k in identities)
        if pairs and any(
            re.fullmatch(r"(calibrator|control|ctrl|vehicle|untreated|normal)", norm(v))
            for v in text.values()
        ):
            controls[identity].append(pairs)
        groups.append((pairs, data, text, identity))
    out = []
    for pairs, data, text, identity in groups:
        delta, doubled, fold = [
            data.get(cols[0]) if cols else None for cols in [dc, dd, fc]
        ]
        if not pairs and not (doubled and fold):
            continue
        counts["qPCR rows"] += 1
        baseline = controls[identity]
        ref = baseline[0] if len(baseline) == 1 else ()
        out += qpcr(pairs, ref, delta, doubled, fold)
        gene = text.get(fields.get("gene"))
        group = norm(text.get(fields.get("group"), ""))
        if gene and group in {"tumor", "cancer", "tumour"} and ref and doubled and fold:
            directions[gene].append((doubled, fold))
    for gene, rows in directions.items():
        if len(rows) < 3:
            continue
        # Demand unanimity even before choosing arithmetic or geometric aggregation.
        up = all(x + radius(x) < 0 and y - radius(y) > 1 for (_, x), (_, y) in rows)
        down = all(x - radius(x) > 0 and y + radius(y) < 1 for (_, x), (_, y) in rows)
        if not (up or down):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", article):
            if not re.search(
                r"\b(?:tumou?r|cancer) tissues?\b", sentence, re.IGNORECASE
            ):
                continue
            for clause in re.split(
                r"\b(?:whereas|while|but)\b", sentence, flags=re.IGNORECASE
            ):
                if not re.search(r"\b" + re.escape(gene) + r"\b", clause):
                    continue
                claim = re.findall(r"\b(up|down)[- ]?regulat", clause, re.IGNORECASE)
                if len(claim) == 1 and claim[0].lower() == ("down" if up else "up"):
                    out.append(
                        {
                            "kind": "expression direction review",
                            "gene": gene,
                            "claim": sentence,
                            "inputs": dict(c for pair in rows for c in pair),
                        }
                    )
    return out


def unit(s):
    if m := UNIT.search(norm(s)):
        return re.sub(r"\s", "", m[0]).replace("μ", "u")


def convert(value, src, dst):
    if not src or not dst:
        return
    if src == dst:
        return value
    scale = {"nm": 0.001, "um": 1.0, "mm": 1000.0}
    if src in scale and dst in scale:
        return value * scale[src] / scale[dst]


MID = re.compile(r"\b[ie]c\s*50\b", re.IGNORECASE)
NUM = r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"


def claims(xml):
    result = []
    root = cp.xml_root(xml)
    for elem in root.xpath("//body//p[not(ancestor::table)]|//body//table"):

        def clean(el):
            return " ".join("".join(el.itertext()).split())

        if elem.tag == "p":
            for sentence in re.split(r"(?<=[.!?])\s+", clean(elem)):
                s = norm(sentence)
                if len(MID.findall(s)) != 1:
                    continue
                if m := re.search(
                    r"\b([ie]c\s*50)\s*(?:(?:value|was|of|is|=|:)\s*)*("
                    + NUM
                    + r")\s*("
                    + UNIT.pattern
                    + r")\b",
                    s,
                ):
                    result.append((sentence, float(m[2]), unit(m[3]), m[1]))
        else:
            heads = {}
            for row in elem.xpath(".//tr"):
                cells = list(map(clean, row.xpath("./td|./th")))
                if not cells:
                    continue
                for j, s in enumerate(cells):
                    if MID.search(s) and unit(s):
                        heads[j] = s
                    elif j in heads and re.fullmatch(NUM, s):
                        result.append(
                            (
                                " ".join([heads[j], *cells]),
                                float(s),
                                unit(heads[j]),
                                MID.search(heads[j])[0],
                            )
                        )
    return result


def panel_name(name):
    return re.sub(r"^fig(?:ure)?[. ]*", "", norm(name))


def panel_claims(xml):
    """Resolve explicit 'n, MMP3, o, MMP9' caption keys against named result lists."""
    root = cp.xml_root(xml)
    names = defaultdict(list)
    for el in root.xpath("//body//p[not(ancestor::fig)]"):
        for sentence in re.split(
            r"(?<=[.!?])\s+", " ".join("".join(el.itertext()).split())
        ):
            s = norm(sentence).replace(",", "")
            mid = MID.findall(s)
            if len(mid) != 1:
                continue
            for m in re.finditer(
                r"("
                + NUM
                + r")\s*("
                + UNIT.pattern
                + r")\s*(?:\([^()]+\)\s*)?for\s+([a-z][a-z0-9-]*\d+)\b",
                s,
            ):
                names[m[3]].append((sentence, float(m[1]), unit(m[2]), mid[0]))
    panels = {}
    for fig in root.xpath("//body//fig"):
        caption = (
            norm(" ".join("".join(fig.find("caption").itertext()).split()))
            if fig.find("caption") is not None
            else ""
        )
        if not RESP.search(caption) or not MID.search(caption):
            continue
        label = panel_name(fig.findtext("label") or "")
        for sentence in re.split(r"(?<=[.!?])\s+", caption):
            if not RESP.search(sentence) or not re.search(
                r"concentration|dose", sentence
            ):
                continue
            for k, arm in re.findall(r"\b([a-z]),?\s+([a-z][a-z0-9-]*\d+)\b", sentence):
                if len(names[arm]) == 1:
                    panels[label + k] = names[arm][0]
    return panels


def fitted_feasible(points, claim, bottom, top, up=False):
    """Fixed asymptotes. In log-odds space, bound slope h and intercept -h*log(C)."""
    from scipy.optimize import linprog

    if not 0 < claim or top <= bottom:
        return None
    lo, hi = claim - radius(claim), claim + radius(claim)
    if lo <= 0:
        return None
    matrix = [[math.log(lo), 1], [-math.log(hi), -1]]
    rhs = [0, 0]
    for x, y in points:
        if x <= 0:
            continue

        def logit(v):
            return math.log((top - v) / (v - bottom))

        v = top + bottom - y if up else y
        a, b = v - radius(y), v + radius(y)
        if a >= top or b <= bottom:
            return False
        if a > bottom:
            matrix.append([math.log(x), 1])
            rhs.append(logit(a))
        if b < top:
            matrix.append([-math.log(x), -1])
            rhs.append(-logit(b))
    solution = linprog(
        [0, 0], A_ub=matrix, b_ub=rhs, bounds=[(1e-9, None), (None, None)]
    )
    return False if solution.status == 2 else True if solution.success else None


def bracket(points, up=False):
    """Empirical 50% bracket for normalized raw percentages. No goodness-of-fit inference."""
    x = sorted(points)
    if len({d for d, _ in x}) < 3 or any(not vals for _, vals in x):
        return
    means = np.array([np.mean(vals) for _, vals in x])
    if not (np.all((-20 <= means) & (means <= 120)) and np.ptp(means) > 10):
        return
    if np.max(np.diff(means) * (-1 if up else 1)) > 10:
        return
    low, high = 0.0, math.inf
    for d, vals in x:
        if d <= 0:
            continue
        signed = [(v - 50) * (-1 if up else 1) for v in vals]
        if min(signed) > 10:
            low = max(low, d)
        if max(signed) < -10:
            high = min(high, d)
    if low < high:
        return low, high


def potency(curves):
    out = []
    for c in curves:
        if c.get("fitted") and (
            fitted_feasible(c["fitted"], c["claim"], c["bottom"], c["top"], c["up"])
            is False
        ):
            out.append({"kind": "Hill fit infeasible", "curve": c})
        if not c["points"]:
            continue
        interval = bracket(c["points"], c["up"])
        if not interval:
            continue
        lo, hi = interval
        v = c["claim"]
        r = c.get("rounding", radius(v))
        if v + r < lo or v - r > hi:
            out.append(
                {
                    "kind": "raw midpoint review",
                    "curve": c,
                    "bracket": [lo, hi if math.isfinite(hi) else None],
                    "gap": max(lo - v - r, v - r - hi),
                }
            )
    for a, b in combinations(curves, 2):
        if (a["unit"], a["up"], a["metric"]) != (b["unit"], b["up"], b["metric"]):
            continue
        if a["claim"] > b["claim"]:
            a, b = b, a
        if a["claim"] + a.get("rounding", radius(a["claim"])) >= b["claim"] - b.get(
            "rounding", radius(b["claim"])
        ):
            continue
        ia, ib = [bracket(c["points"], c["up"]) for c in [a, b]]
        if ia and ib and ia[0] > ib[1]:
            out.append(
                {
                    "kind": "rank reversal review",
                    "curves": [a, b],
                    "lower_a": ia[0],
                    "upper_b": ib[1],
                }
            )
    return out


def dosetable(header, body, pub, counts, panel=None):
    doses = [
        k
        for k, h in header.items()
        if unit(h)
        and (
            re.search(r"concentration|dose|conc\b", h, re.IGNORECASE)
            or norm(h).strip("()") == unit(h)
        )
    ]
    if len(doses) != 1:
        return []
    dose = doses[0]
    u = unit(header[dose])
    groups = defaultdict(list)
    for j, h in header.items():
        if RESP.search(h) and not re.search(r"\b(?:sd|sem|stdev)\b", h, re.IGNORECASE):
            arm = REP.sub("", RESP.sub("", norm(h)))
            arm = re.sub(
                r"\b(?:mean|fitted|fit|cell|percent|average)\b", "", arm
            ).strip(" ()%:-")
            groups[arm].append(j)
    curves = []
    for arm, columns in groups.items():
        up = "inhibition" in norm(header[columns[0]])
        if any(("inhibition" in norm(header[j])) != up for j in columns):
            continue
        reps = [j for j in columns if REP.search(header[j])]
        fits = [
            j
            for j in columns
            if re.search(r"\bfit(?:ted)?\b", header[j], re.IGNORECASE)
        ]
        raw = reps or [j for j in columns if j not in fits]
        pts = []
        fit = []
        cells = {}
        for row, _ in body:
            if dose not in row:
                continue
            d = row[dose][1]
            if raw and all(j in row for j in raw):
                pts.append((d, [row[j][1] for j in raw]))
            if len(fits) == 1 and fits[0] in row:
                fit.append((d, row[fits[0]][1]))
            cells.update(dict(row[j] for j in [dose, *columns] if j in row))
        if max(len(pts), len(fit)) < 3:
            continue
        counts["dose curves"] += 1

        def single(pattern, arm=arm):
            js = [
                j
                for j, s in header.items()
                if re.search(pattern, s, re.IGNORECASE)
                and (not arm or arm in norm(s) or len(groups) == 1)
            ]
            if len(js) == 1:
                j = js[0]
                vals = {row[j][1] for row, _ in body if j in row}
                if len(vals) == 1:
                    return j, vals.pop()

        claim = single(MID.pattern)
        if claim:
            j, v = claim
            source = header[j]
            cells.update(dict(row[j] for row, _ in body if j in row))
            src = unit(source) or u
            metric = MID.search(source)[0]
        else:
            match = [
                p
                for p in pub
                if arm
                and re.search(r"(?<!\w)" + re.escape(arm) + r"(?!\w)", norm(p[0]))
            ]
            if not arm and panel and len(groups) == 1:
                match = [panel]
            if len(match) != 1:
                continue
            source, v, src, metric = match[0]
        midpoint = convert(v, src, u)
        if midpoint is None or midpoint <= 0:
            continue
        top, bottom = single(r"\btop\b"), single(r"\bbottom\b")
        c = {
            "points": pts,
            "unit": u,
            "metric": metric.lower().replace(" ", ""),
            "up": up,
            "arm": arm,
            "source": source,
            "claim": midpoint,
            "rounding": convert(radius(v), src, u),
            "cells": cells,
        }
        if len(fit) >= 3 and top and bottom:
            c.update(fitted=fit, top=top[1], bottom=bottom[1])
        counts["linked curves"] += 1
        curves.append(c)
    return potency(curves)


def experiment_checks(byrow, rows, cols, values, counts):
    """Join a wide response block to a separate experiment-by-compound potency matrix."""
    tests = []
    if not any(
        "experiment" in v.lower() for row in byrow.values() for v in row.values()
    ):
        return []
    blocks = [
        (i, j, h)
        for i, row in byrow.items()
        for j, h in row.items()
        if re.fullmatch(r"experiment[ _-]*\d+", h, re.IGNORECASE)
    ]
    if not blocks:
        return []
    mids = [
        (i, j, h)
        for i, row in byrow.items()
        for j, h in row.items()
        if MID.search(h) and unit(h)
    ]
    if not blocks or len(mids) != 1:
        return []
    start, left, header = mids[0]
    compounds = {name: j for j, name in byrow.get(start + 1, {}).items() if j > left}
    if not compounds:
        return []
    lookup = {(int(r), int(c)): float(v) for r, c, v in zip(rows, cols, values)}

    def cell(r, c):
        return f"{letter(c)}{r}"

    for i, j, experiment in blocks:
        if j >= left:
            continue
        match = [r for r, c, name in blocks if c == left and name == experiment]
        if len(match) != 1:
            continue
        info = " ".join(byrow.get(i + 1, {}).values())
        if not RESP.search(info) or not (n := re.search(r"n\s*=\s*(\d+)", info)):
            continue
        count = int(n[1])
        if not 1 <= count <= 100:
            continue
        dose = None
        curves = []
        for c, h in sorted(byrow.get(i + 2, {}).items()):
            if c >= left:
                break
            if unit(h) and re.search(r"concentration|dose", h, re.IGNORECASE):
                dose = c
                u = unit(h)
                continue
            if dose is None or h not in compounds:
                continue
            rr, cc = match[0], compounds[h]
            if (rr, cc) not in lookup:
                continue
            v = lookup[rr, cc]
            claim = convert(v, unit(header), u)
            if not claim or claim < 0:
                continue
            pts = []
            cells = {cell(rr, cc): v}
            r = i + 3
            while (r, dose) in lookup and all(
                (r, k) in lookup for k in range(c, c + count)
            ):
                pts.append(
                    (lookup[r, dose], [lookup[r, k] for k in range(c, c + count)])
                )
                for k in [dose, *range(c, c + count)]:
                    cells[cell(r, k)] = lookup[r, k]
                r += 1
            if len(pts) < 3:
                continue
            counts["dose curves"] += 1
            counts["linked curves"] += 1
            curves.append(
                {
                    "arm": h,
                    "source": experiment,
                    "unit": u,
                    "metric": MID.search(header)[0],
                    "up": "inhibition" in norm(info),
                    "points": pts,
                    "cells": cells,
                    "claim": claim,
                    "rounding": convert(radius(v), unit(header), u),
                }
            )
        tests.extend(potency(curves))
    return tests


def sheet_checks(labels, rows, cols, values, pub, counts, article="", panel=None):
    byrow = defaultdict(dict)
    for i, j, s in labels:
        if len(s) < 240:
            byrow[i][j] = s
    headers = []
    for i, h in byrow.items():
        if len(h) < 2:
            continue
        joined = " ".join(h.values())
        q = bool(QMARK.search(joined))
        p = bool(RESP.search(joined))
        if q or p:
            headers.append((i, h, q, p))
    out = [
        dict(detector="P2", **hit)
        for hit in experiment_checks(byrow, rows, cols, values, counts)
    ]
    if not headers:
        return out
    order = np.argsort(rows, kind="stable")
    sorted_rows = rows[order]
    headers.sort()
    for k, (i, h, q, p) in enumerate(headers):
        stop = headers[k + 1][0] if k + 1 < len(headers) else 1048577
        start, end = np.searchsorted(sorted_rows, [i + 1, stop])
        if start == end or sorted_rows[start] != i + 1:
            continue
        data = defaultdict(dict)
        last = i
        for idx in order[start:end]:
            a, b = int(rows[idx]), int(cols[idx])
            if a > last + 1:
                break
            last = a
            if b in h:
                data[a][b] = (f"{letter(b)}{a}", float(values[idx]))
        body = [(d, byrow.get(a, {})) for a, d in data.items()]
        if q:
            out.extend(
                dict(detector="P1", **hit) for hit in qtable(h, body, counts, article)
            )
        if p:
            out.extend(
                dict(detector="P2", **hit)
                for hit in dosetable(h, body, pub, counts, panel)
            )
        reps = [j for j, v in h.items() if REP.search(v)]
        stats = {j: STAT.search(v)[0].lower() for j, v in h.items() if STAT.search(v)}
        if (
            len(reps) >= 3
            and stats
            and len({norm(REP.sub("", h[j])) for j in reps}) == 1
        ):
            for row, _ in body:
                if all(j in row for j in reps) and any(j in row for j in stats):
                    counts["summary rows"] += 1
                    out.extend(
                        dict(detector="P2" if p else "P1", **hit)
                        for hit in summaries(
                            [row[j] for j in reps],
                            {key: row[j] for j, key in stats.items() if j in row},
                        )
                    )
    return out


def articles():
    docs = {}
    for path in sorted(cp.DATA.rglob("*.xml")):
        if m := re.fullmatch(r"(PMC\d+)(?:\.\d+)?\.xml", path.name):
            docs[m[1]] = path
    return docs


def screen_one(args):
    idx, book, path = args
    counts = Counter()
    result = []
    pub = None
    article = ""
    panels = {}
    counted = False
    examples = []
    for name, labels, rows, cols, values in sheets(book):
        if not len(values):
            continue
        text = "\n".join([name, *(s for _, _, s in labels)])
        q = bool(QMARK.search(text))
        p = bool(RESP.search(text))
        if not q and not p:
            continue
        counts["qPCR marker sheets"] += int(q)
        counts["response marker sheets"] += int(p)
        if (
            pub is None
            and path
            and (p or re.search("(?i)(?:ΔΔ|dd|delta delta)c[tq]", text))
        ):
            xml = path.read_bytes()
            pub = claims(xml)
            panels = panel_claims(xml)
            article = " ".join(
                " ".join("".join(el.itertext()).split())
                for el in cp.xml_root(xml).xpath("//body//p[not(ancestor::fig)]")
            )
        if p and path and not counted:
            counts["XML paired workbooks"] += 1
            counts["XML claims"] += len(pub) + len(panels)
            counted = True
        if (
            p
            and UNIT.search(text)
            or q
            and re.search(r"(?i)(?:ΔΔ?|delta\s*|dd)c[tq]\b", text)
        ):
            examples.append(
                (
                    name,
                    [
                        ll
                        for ll in labels
                        if len(ll[2]) < 100
                        and (
                            RESP.search(ll[2])
                            or UNIT.search(ll[2])
                            or MID.search(ll[2])
                            or QMARK.search(ll[2])
                        )
                    ][:20],
                )
            )
        if not re.search(
            r"(?i)c[_ ]?[tq]|rep|\br\d|viability|survival|inhibition", text
        ):
            continue
        for hit in sheet_checks(
            labels,
            rows,
            cols,
            values,
            pub or [],
            counts,
            article,
            panels.get(panel_name(name)),
        ):
            result.append(dict(book=idx, sheet=name, **hit))
    return {"book": idx, "counts": counts, "result": result, "examples": examples}


def physics(books):
    timer = time.monotonic()
    docs = articles()
    with ProcessPoolExecutor(5) as pool:
        results = list(
            pool.map(
                screen_one, [(i, b, docs.get(b["pid"])) for i, b in enumerate(books)]
            )
        )
    counts = sum((Counter(r["counts"]) for r in results), Counter())
    counts["seconds"] = time.monotonic() - timer
    save(
        "physics.json",
        {"counts": counts, "details": [r for r in results if r["counts"]]},
    )
    print(counts)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["fetch", "extract", "scan", "physics", "index"]
    )
    action = parser.parse_args().action
    OUT.mkdir(exist_ok=True)
    if action == "fetch":
        fetch()
    if action == "extract":
        extract()
    if action in ("scan", "physics"):
        physics(read("inventory.json"))
    if action in ("scan", "index"):
        build_index(read("inventory.json"))
