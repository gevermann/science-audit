"""Screen XLSX measurements for amplitude reuse, affine copies and exact splices.

From the repository root, run .venv/bin/python -m tools.scanners.signal_clone_scanner
with extract, scan, then log. Review candidates before logging. The global index
maps 64-bit window hashes to series IDs and zero-based offsets (index.npy).
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import posixpath
import re
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import quote

import numpy as np
from lxml import etree as ET
from scipy.fft import irfft, next_fast_len, rfft
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/sweeps/signal_clone"
LOCAL = OUT.parent / "prng_ooxml"
NAME = "signal_clone_scanner"
KNOWN = "PMC13771035"
W = 15
AXIS = re.compile(
    r"^(?:x(?:[- ]?axis|\d*)|time(?:point)?|retention time|wavelength|wave ?number|frequency|m/z|mass(?: to charge)?|ppm|chemical shift|2[θt]|gene(?: id| index)?|index|position|rank|sample id|row|id|coordinate|date|elapsed time|potential \(v\)|energy \(ev\))(?:$|[\s_(/\[])",
    re.IGNORECASE,
)
IDENTIFIER = re.compile(
    r"(?:^|[ _|.])(?:start|end|stop|bin_start|bin_end|seed|index|id|gene_id|rank|m/z|precursor m/z|feature id|wavenumbers?|2 theta|potential|wavelength|nm cycle)(?:$|[ ._(#|])",
    re.IGNORECASE,
)
STACKED = re.compile(
    r"offset|shifted|stacked|vertical shift|(?:^|\b)y\d*\s*[+−-]\s*\d", re.IGNORECASE
)
DERIVED = re.compile(
    r"no[r]?mali[sz]|relative absorbance|delta ct|Δct|ΔΔ|95% ci|z[_ -]?score|p[._ -]?val|q[._ -]?val|adjusted|percent(?:age)? of total|\b(?:fit(?:ted)?|model|predicted|theory|simulated|calculated|baseline|background|sem|sd|stdev|error|ratio|log2?|fold change)\b",
    re.IGNORECASE,
)


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False))


def books():
    for base in (LOCAL, OUT):
        for b in json.loads((base / "manifest.json").read_text())["books"]:
            yield base / "books" / (b["pmcid"] + ".xlsx"), b


@dataclass(frozen=True)
class Series:
    paper: str
    sheet: str
    col: str
    row: int
    header: str
    n: int
    distinct: int

    def ref(self, offset=0, n=None):
        start = self.row + offset
        return f"{self.sheet}!{self.col}{start}:{self.col}{start + (n or self.n) - 1}"


def elements(z, name, tag):
    with z.open(name) as src:
        for _, e in ET.iterparse(
            src, tag="{*}" + tag, resolve_entities=False, no_network=True
        ):
            yield e
            e.clear()
            while e.getprevious() is not None:
                del e.getparent()[0]


def measurements(path, stats):
    # Break at every gap, text boundary or formula. Never concatenate across panels.
    with zipfile.ZipFile(path) as z:
        if sum(f.file_size for f in z.infolist()) > 512 * 1024**2:
            raise ValueError("oversize archive")

        def xml(name):
            return ET.fromstring(
                z.read(name), ET.XMLParser(resolve_entities=False, no_network=True)
            )

        strings = []
        if "xl/sharedStrings.xml" in z.namelist():
            strings = [
                "".join(e.itertext()) for e in elements(z, "xl/sharedStrings.xml", "si")
            ]
        rels = {
            e.get("Id"): posixpath.normpath(
                posixpath.join("xl", e.get("Target"))
            ).lstrip("/")
            for e in xml("xl/_rels/workbook.xml.rels")
            if e.get("Target")
        }
        for sheet in xml("xl/workbook.xml").findall("{*}sheets/{*}sheet"):
            title = sheet.get("name")
            part = rels[
                next(v for k, v in sheet.items() if ET.QName(k).localname == "id")
            ]
            if "/worksheets/" not in part:
                continue
            stats["sheets"] += 1
            cols = defaultdict(list)
            for row in elements(z, part, "row"):
                for c in row:
                    address = re.fullmatch(r"([A-Z]+)(\d+)", c.get("r", ""))
                    if not address or c.find("{*}f") is not None:
                        continue
                    typ = c.get("t", "n")
                    v = c.findtext("{*}v")
                    if typ == "inlineStr":
                        v = "".join(c.itertext())
                    elif not v:
                        continue
                    elif typ == "s":
                        v = strings[int(v)]
                    elif typ == "n":
                        try:
                            v = float(v)
                        except ValueError:
                            continue
                        if not math.isfinite(v):
                            continue
                    elif typ != "str":
                        continue
                    cols[address[1]].append((int(address[2]), v))
            for col, cells in cols.items():
                labels = []
                i = 0
                while i < len(cells):
                    start, v = cells[i]
                    if isinstance(v, str):
                        labels.append((start, " ".join(v.split())[:140]))
                        i += 1
                        continue
                    j = i + 1
                    while (
                        j < len(cells)
                        and cells[j][0] == start + j - i
                        and isinstance(cells[j][1], float)
                    ):
                        j += 1
                    block = cells[i:j]
                    i = j
                    if len(block) < 8:
                        continue
                    headers = [s for r, s in labels[-3:] if start - r <= 4 and s]
                    header = " | ".join(headers)
                    if any(AXIS.search(s) for s in headers) or STACKED.search(
                        header + " " + title
                    ):
                        continue
                    y = np.fromiter((v for r, v in block), float, count=len(block))
                    d = np.diff(y)
                    if not (np.any(d > 0) and np.any(d < 0)):
                        continue
                    distinct = len(np.unique(y))
                    if distinct >= 6:
                        yield (
                            Series(
                                path.stem, title, col, start, header, len(y), distinct
                            ),
                            y,
                        )


def extract_one(pair):
    path, b = pair
    dest = OUT / "cache" / path.stem
    if dest.with_suffix(".json").exists():
        cached = json.loads(dest.with_suffix(".json").read_text())
        if cached["sha256"] == b["sha256"]:
            return cached["stats"]
    start = time.perf_counter()
    if hashlib.sha256(path.read_bytes()).hexdigest() != b["sha256"]:
        raise ValueError(path)
    stats = Counter()
    rows = list(measurements(path, stats))
    stats.update(series=len(rows), values=sum(m.n for m, y in rows))
    np.save(dest, np.concatenate([y for m, y in rows]) if rows else np.empty(0))
    stats["parse_seconds"] = time.perf_counter() - start
    save(
        dest.with_suffix(".json"),
        {"sha256": b["sha256"], "stats": stats, "series": [asdict(m) for m, y in rows]},
    )
    return stats


def extract(workers):
    (OUT / "cache").mkdir(exist_ok=True, parents=True)
    totals = Counter()
    start = time.perf_counter()
    with ProcessPoolExecutor(workers) as pool:
        for i, stats in enumerate(pool.map(extract_one, books()), 1):
            totals.update(stats)
            if i % 50 == 0:
                print(i, totals, flush=True)
    totals["extract_wall"] = time.perf_counter() - start
    save(OUT / "extraction.json", totals)


def load_book(paper):
    base = OUT / "cache" / paper
    rows = json.loads(base.with_suffix(".json").read_text())
    data = np.load(base.with_suffix(".npy"), mmap_mode="r")
    meta = [Series(**entry) for entry in rows["series"]]
    offsets = np.cumsum([0] + [m.n for m in meta])
    keep = [i for i, m in enumerate(meta) if not IDENTIFIER.search(m.header)]
    return [meta[i] for i in keep], [
        np.asarray(data[offsets[i] : offsets[i + 1]]) for i in keep
    ]


def amplitude(y):
    z = y[y != 0]
    if len(z) < 20 or len(np.unique(z)) < max(10, 0.6 * len(z)):
        return
    return np.sort(z).tobytes()


def multiset_matches(ys):
    groups = defaultdict(list)
    for i, y in enumerate(ys):
        if len(y) >= 20 and (key := amplitude(y)):
            groups[key].append(i)
    for key, ids in groups.items():
        for i, j in itertools.combinations(ids, 2):
            x, y = ys[i], ys[j]
            yield (
                i,
                j,
                {
                    "kind": "amplitude",
                    "nonzero": len(key) // 8,
                    "identical": np.array_equal(x, y),
                    "ordered": np.array_equal(x[x != 0], y[y != 0]),
                },
            )


# Unit conversions are symmetric. Test both directions for common ratios.
UNITS = (
    27.2114,
    1,
    1.8,
    2.54,
    3.6,
    12,
    24,
    60,
    3600,
    86400,
    7,
    365,
    180 / math.pi,
    2 * math.pi,
    math.pi,
    math.log(10),
    math.log(2),
    4.184,
    101325,
    760,
    25.4,
)


def unit_factor(a):
    a = abs(a)
    return abs(math.log10(a) - round(math.log10(a))) < 1e-5 or any(
        math.isclose(max(a, 1 / a), f, rel_tol=1e-5) for f in UNITS
    )


def affine_matches(meta, ys):
    groups = defaultdict(list)
    for i, m in enumerate(meta):
        if (
            m.distinct >= max(6, 0.55 * m.n)
            and not DERIVED.search(m.header)
            and not STACKED.search(m.header + " " + m.sheet)
        ):
            groups[m.n].append(i)
    for n, ids in groups.items():
        if len(ids) < 2:
            continue
        # A coordinate projection cannot increase Euclidean distance. For
        # centered unit vectors ||u-v||²=2(1-r), so this screens without
        # dropping qualifying correlations. Include sign-reversed pairs.
        means = np.array([ys[i].mean() for i in ids])
        centered = [ys[i] - mu for i, mu in zip(ids, means)]
        norms = np.array([np.linalg.norm(x) for x in centered])
        sample = np.linspace(0, n - 1, min(16, n), dtype=int)
        proj = np.array([x[sample] / s for x, s in zip(centered, norms)])
        tree = cKDTree(proj)
        for sign in [1, -1]:
            near = tree.query_ball_point(sign * proj, math.sqrt(2e-5))
            for p, qs in enumerate(near):
                for q in qs:
                    if p >= q:
                        continue
                    i, j = ids[p], ids[q]
                    r = float(np.dot(centered[p], centered[q]) / norms[p] / norms[q])
                    if abs(r) <= 0.99999:
                        continue
                    x, y = ys[i], ys[j]
                    a = float(r * norms[q] / norms[p])
                    b = float(means[q] - a * means[p])
                    delta = y - x
                    c = float(delta.mean())
                    err = float(np.max(np.abs(delta - c)))
                    # Absolute tolerance alone would flag virtually every
                    # pair in a workbook expressed in very small units.
                    if (
                        abs(c) > max(err * 10, 1e-13 * max(abs(x).max(), abs(y).max()))
                        and (err <= 1e-5 or delta.std() < 1e-7)
                        and err <= 1e-4 * np.ptp(x)
                    ):
                        yield i, j, {"kind": "offset", "n": n, "c": c, "error": err}
                    elif not unit_factor(a):
                        yield (
                            i,
                            j,
                            {
                                "kind": "affine",
                                "n": n,
                                "a": a,
                                "b": b,
                                "r": r,
                                "error": float(np.max(np.abs(y - (a * x + b)))),
                            },
                        )


def window_sums(y, n):
    z = np.cumsum(np.r_[0, y])
    return z[n:] - z[:-n]


def windows(y):
    """Hash all eligible contiguous windows, then verify float equality on lookup."""
    if len(y) < W:
        return np.empty(0, np.uint32), np.empty(0, np.uint64)
    d = np.diff(y)
    ok = (window_sums(d > 0, W - 1) > 0) & (window_sums(d < 0, W - 1) > 0)
    # Require at least 12 measurements with >=3 significant digits, and
    # 12 changes. Ignore zero-filled tails and mostly normalized controls.
    a = np.abs(y)
    scaled = 100 * a / np.power(10.0, np.floor(np.log10(np.where(a > 0, a, 1))))
    precise = (a > 0) & (np.abs(scaled - 10 * np.rint(scaled / 10)) > 1e-8)
    ok &= (window_sums(precise, W) >= 12) & (window_sums(d != 0, W - 1) >= 12)
    offsets = np.flatnonzero(ok).astype(np.uint32)
    if not len(offsets):
        return offsets, np.empty(0, np.uint64)
    # Polynomial rolling hash modulo 2**64. Canonicalize negative zeros.
    bits = np.where(y == 0, 0.0, y).view(np.uint64)
    bits ^= bits >> 32
    hashes = bits[offsets]
    for k in range(1, W):
        hashes *= np.uint64(0x9E3779B185EBCA87)
        hashes += bits[offsets + k]
    return offsets, hashes


INDEX = np.dtype([("hash", "<u8"), ("series", "<u4"), ("offset", "<u4")])


def index_book(ys):
    chunks = []
    for i, y in enumerate(ys):
        offsets, hashes = windows(y)
        if len(offsets):
            records = np.empty(len(offsets), INDEX)
            records["hash"], records["series"], records["offset"] = hashes, i, offsets
            chunks.append(records)
    return np.concatenate(chunks) if chunks else np.empty(0, INDEX)


def extend(x, y, a, b):
    # Expand the seed to both boundaries, including monotone parts and
    # low-precision neighbors. Don't count an isolated coincidence as a hit.
    size = min(a, b)
    before = np.flatnonzero(x[a - size : a] != y[b - size : b])
    left = size - (int(before[-1]) + 1 if len(before) else 0)
    size = min(len(x) - a, len(y) - b)
    after = np.flatnonzero(x[a : a + size] != y[b : b + size])
    right = int(after[0]) if len(after) else size
    if right >= W:
        return a - left, b - left, right + left


def block_matches(index, ys, meta):
    # Equal keys occupy contiguous posting lists in the sorted index.
    h = index["hash"]
    eq = np.r_[False, h[1:] == h[:-1], False]
    bounds = np.flatnonzero(eq[1:] != eq[:-1]).reshape(-1, 2)
    # Skip a posting pair if its previous window is also a seed on
    # this diagonal. This keeps long blocks from generating O(n) tuples.
    occupied = [np.zeros(len(y), bool) for y in ys]
    order = np.argsort(index["series"], kind="stable")
    ids = index["series"][order]
    offsets = index["offset"][order]
    bounds_by_id = np.r_[0, np.flatnonzero(ids[1:] != ids[:-1]) + 1, len(ids)]
    for k, stop in itertools.pairwise(bounds_by_id):
        if k < stop:
            occupied[ids[k]][offsets[k:stop]] = True
    del order, ids, offsets
    candidates = []
    for start, end in bounds:
        entries = index[start : end + 1]
        positions = list(zip(entries["series"].tolist(), entries["offset"].tolist()))
        if len(set(ys[positions[0][0]][positions[0][1] : positions[0][1] + W])) < 10:
            continue
        groups = defaultdict(list)
        for i, a in positions:
            if a and occupied[i][a - 1] and len(set(ys[i][a - 1 : a - 1 + W])) >= 10:
                groups[ys[i][a - 1]].append((i, a))
            else:
                groups[(i, a)].append((i, a))
        for left, right in itertools.combinations(groups.values(), 2):
            for (i, a), (j, b) in itertools.product(left, right):
                if i != j:
                    candidates.append((i, j, a - b, a) if i < j else (j, i, b - a, b))
    # One extension per maximal exact run on each diagonal.
    prev = None
    for i, j, lag, a in sorted(candidates):
        if (i, j, lag) == prev and a < stop:
            continue
        match = extend(ys[i], ys[j], a, a - lag)
        if match is None:
            continue
        u, v, n = match
        prev = (i, j, lag)
        stop = u + n
        yield (
            i,
            j,
            {
                "kind": "cross_paper" if meta[i].paper != meta[j].paper else "block",
                "start1": u,
                "start2": v,
                "n": n,
                "full": n == len(ys[i]) == len(ys[j]),
            },
        )


def splice_tails(matches, ys, meta):
    """Resolve short unmatched edges jointly across aligned panel columns.

    A three-row edge cannot seed a 15-row column window. Require >=15
    cells over multiple columns with matching labels, and an exact match
    to the edge of another sheet before reporting a second source.
    """
    groups = defaultdict(dict)
    for i, j, d in matches:
        x, y = meta[i], meta[j]
        if (
            x.paper != y.paper
            or x.sheet == y.sheet
            or x.col != y.col
            or x.header != y.header
            or d["full"]
        ):
            continue
        for a, b, k in [(i, j, "start1"), (j, i, "start2")]:
            m = meta[a]
            if not (0 < m.n - d["n"] < W and d[k] in (0, m.n - d["n"])):
                continue
            edge = 0 if d[k] else d["n"]
            groups[m.paper, m.sheet, meta[b].sheet, m.row, m.n, edge, m.n - d["n"]][
                m.col
            ] = a
    panels = defaultdict(dict)
    for i, m in enumerate(meta):
        panels[m.paper, m.n, m.row, m.sheet][m.col] = i
    for (paper, target, source, row, size, edge, n), cols in groups.items():
        if n * len(cols) < W:
            continue
        values = np.concatenate([ys[i][edge : edge + n] for i in cols.values()])
        if len(np.unique(values)) < 10:
            continue
        for (p, length, r, sheet), other in panels.items():
            if (
                (p, length, r) != (paper, size, row)
                or sheet in (target, source)
                or not cols.keys() <= other.keys()
            ):
                continue
            if any(meta[i].header != meta[other[c]].header for c, i in cols.items()):
                continue
            for off in (0, size - n):
                if all(
                    np.array_equal(ys[i][edge : edge + n], ys[other[c]][off : off + n])
                    for c, i in cols.items()
                ):
                    yield {
                        "paper": paper,
                        "target": target,
                        "source": source,
                        "tail_source": sheet,
                        "target_cells": [meta[i].ref(edge, n) for i in cols.values()],
                        "source_cells": [meta[other[c]].ref(off, n) for c in cols],
                        "main_count": (size - n) * len(cols),
                        "tail_count": n * len(cols),
                    }


def global_scan():
    meta, ys, records = [], [], []
    for p, b in books():
        m, y = load_book(p.stem)
        rows = np.load(OUT / "cache" / (p.stem + ".idx.npy"))
        rows["series"] += len(meta)
        records.append(rows)
        meta.extend(m)
        ys.extend(y)
    start = time.process_time()
    index = np.concatenate(records)
    del records
    index = index[np.argsort(index["hash"], kind="stable")]
    np.save(OUT / "index.npy", index)
    matches = list(block_matches(index, ys, meta))
    tails = list(splice_tails(matches, ys, meta))
    cpu = time.process_time() - start
    save(OUT / "tails.json", tails)
    save(OUT / "series.json", [asdict(m) for m in meta])
    save(OUT / "blocks.json", matches)
    save(
        OUT / "global.json",
        {
            "seconds": cpu,
            "windows": len(index),
            "series": len(meta),
            "matches": len(matches),
            "tails": len(tails),
        },
    )


def screen_one(paper):
    meta, ys = load_book(paper)
    start = time.process_time()
    amps = list(multiset_matches(ys))
    mid = time.process_time()
    affine = list(affine_matches(meta, ys))
    end = time.process_time()
    rows = index_book(ys)
    done = time.process_time()
    np.save(OUT / "cache" / (paper + ".idx.npy"), rows)
    save(
        OUT / "cache" / (paper + ".hits.json"),
        {
            "hits": amps + affine,
            "seconds": {"S1": mid - start, "S2": end - mid, "S3": done - end},
        },
    )
    return len(amps), len(affine), len(rows)


def run_pool(fn, workers):
    start = time.perf_counter()
    papers = sorted(
        (p.stem for p, b in books()),
        key=lambda p: -(OUT / "cache" / f"{p}.npy").stat().st_size,
    )
    with ProcessPoolExecutor(workers) as pool:
        for i, r in enumerate(pool.map(fn, papers), 1):
            if i % 50 == 0:
                print(i, r, flush=True)
    return time.perf_counter() - start


def residual(y):
    if len(y) < 52 or np.count_nonzero(y) == 0 or np.mean(y == 0) > 0.02:
        return
    z = np.diff(y, 2)
    scale = np.median(np.abs(z))
    if scale <= 1e-12 * np.ptp(y):
        return
    # Reject coarse repeated sensor steps and deterministic smooth curves.
    z = z / scale
    if (
        len(np.unique(np.round(z, 5))) < 0.65 * len(z)
        or np.mean(z[1:] * z[:-1] < 0) < 0.3
    ):
        return
    return np.clip(z, -6, 6)


def prepare_fft(group, starts, overlap, nfft):
    data = np.stack([z for i, z in group])

    def segment(x):
        prefix = np.pad(x.cumsum(axis=1), ((0, 0), (1, 0)))
        return prefix[:, starts + overlap] - prefix[:, starts]

    mu = segment(data) / np.sqrt(overlap)
    norm = np.sqrt(np.maximum(segment(data**2) - mu**2, 1e-16))
    return rfft(data, nfft), mu, norm


def noise_matches(meta, ys, stats):
    groups = defaultdict(list)
    for i, m in enumerate(meta):
        if m.n < 52 or m.distinct < 0.85 * m.n or DERIVED.search(m.header):
            continue
        z = residual(ys[i])
        if z is not None:
            groups[len(z)].append((i, z))
    stats["noise_series"] = sum(map(len, groups.values()))
    # Batch by length so the centered, overlap-specific normalization
    # arrays can be reused. FFT convention is dot(x[t+lag],y[t]).
    for nx, ny in itertools.combinations_with_replacement(sorted(groups), 2):
        left, right = groups[nx], groups[ny]
        if nx == ny and len(left) == 1:
            continue
        nfft = next_fast_len(nx + ny - 1, real=True)
        lags = np.arange(50 - ny, nx - 49)
        a, b = np.maximum(lags, 0), np.maximum(-lags, 0)
        overlap = np.minimum(nx - a, ny - b)

        # Bound scratch space even for many short traces vs a long trace.
        width = max(1, 250000 // nfft)
        for u in range(0, len(left), width):
            xs = left[u : u + width]
            xf, xm, xn = prepare_fft(xs, a, overlap, nfft)
            for v in range(u if nx == ny else 0, len(right), width):
                ys_chunk = right[v : v + width]
                yf, ym, yn = prepare_fft(ys_chunk, b, overlap, nfft)
                pairs = (
                    (i, j)
                    for i in range(len(xs))
                    for j in range(len(ys_chunk))
                    if nx != ny or i + u < j + v
                )
                for batch in itertools.batched(pairs, width):
                    ii, jj = np.asarray(batch).T
                    stats["fft_pairs"] += len(batch)
                    dots = irfft(xf[ii] * yf[jj].conj(), nfft)[:, lags]
                    ncc = (dots - xm[ii] * ym[jj]) / (xn[ii] * yn[jj])
                    for row in np.flatnonzero(ncc.max(axis=1) > 0.90):
                        i, x = xs[ii[row]]
                        j, y = ys_chunk[jj[row]]
                        k = int(np.argmax(ncc[row]))
                        s, t, n = map(int, (a[k], b[k], overlap[k]))
                        for z, raw in [
                            (x[s : s + n], ys[i][s : s + n + 2]),
                            (y[t : t + n], ys[j][t : t + n + 2]),
                        ]:
                            if (
                                np.any(raw == 0)
                                or len(np.unique(raw)) < 0.85 * n
                                or len(np.unique(np.round(z, 5))) < 0.6 * n
                                or np.mean(z[:-1] * z[1:] < 0) < 0.3
                            ):
                                break
                        else:
                            r = float(np.corrcoef(x[s : s + n], y[t : t + n])[0, 1])
                            if r > 0.90:
                                yield (
                                    i,
                                    j,
                                    {
                                        "kind": "noise",
                                        "start1": s,
                                        "start2": t,
                                        "n": n,
                                        "ncc": r,
                                    },
                                )


def noise_one(paper):
    meta, ys = load_book(paper)
    start = time.process_time()
    stats = Counter()
    hits = list(noise_matches(meta, ys, stats))
    seconds = time.process_time() - start
    save(
        OUT / "cache" / (paper + ".fft.json"),
        {"seconds": seconds, "hits": hits, "stats": stats},
    )
    return stats, len(hits)


def scan(workers):
    start = time.perf_counter()
    run_pool(screen_one, workers)
    run_pool(noise_one, workers)
    global_scan()
    save(
        OUT / "timing.json",
        {"scan_wall": time.perf_counter() - start, "workers": workers},
    )


SIGNAL = re.compile(
    r"intensit|transmitt|absorb|spectr|infrared|ftir|ft-ir|raman|\bnmr\b|fluorescen|hplc|\bxrd\b|diffraction|t \(%\)|\b(?:min|sec|replicate|treated|dose|control)\b",
    re.IGNORECASE,
)


def shortlist():
    """Prioritize labeled experimental comparisons. Keep raw files for broader review."""

    def relevant(x, y):
        return bool(SIGNAL.search(f"{x.header} {y.header} {x.sheet} {y.sheet}"))

    def entry(x, y, d):
        n = d.get("n")
        if d["kind"] == "noise":
            n += 2
        return dict(
            paper=x.paper,
            other=y.paper,
            left=x.ref(d.get("start1", 0), n),
            right=y.ref(d.get("start2", 0), n),
            labels=[x.header, y.header],
            **d,
        )

    for path, book in books():
        if path.stem == KNOWN:
            continue
        m, ys = load_book(path.stem)
        for ext in [".hits.json", ".fft.json"]:
            for i, j, d in json.loads((OUT / "cache" / (path.stem + ext)).read_text())[
                "hits"
            ]:
                x, y = m[i], m[j]
                if x.header == y.header or not (x.header and y.header):
                    continue
                if d["kind"] == "amplitude":
                    if d["identical"] or (not d["ordered"] and not relevant(x, y)):
                        continue
                elif d["kind"] == "noise":
                    if (
                        d["ncc"] < 0.99
                        or (
                            not relevant(x, y)
                            and (d["n"] < 500 or d["ncc"] < 0.99999999)
                        )
                        or np.array_equal(ys[i], ys[j])
                    ):
                        continue
                elif d["kind"] == "affine" and (
                    (not relevant(x, y) and (d["n"] < 100 or d["error"] > 1e-5))
                    or (d["error"] > max(1e-5, 1e-5 * np.ptp(ys[j])))
                ):
                    continue
                yield entry(x, y, d)
    meta = [Series(**row) for row in json.loads((OUT / "series.json").read_text())]
    for i, j, d in json.loads((OUT / "blocks.json").read_text()):
        x, y = meta[i], meta[j]
        if KNOWN in (x.paper, y.paper):
            continue
        if x.paper != y.paper or (
            relevant(x, y) and x.header != y.header and d["n"] >= W
        ):
            yield entry(x, y, d)


def summary():
    totals = Counter()
    raw = Counter()
    stats = Counter()
    corpus = list(books())
    n = len(corpus)
    for path, b in corpus:
        base = OUT / "cache" / path.stem
        basic = json.loads(base.with_suffix(".hits.json").read_text())
        fft = json.loads(base.with_suffix(".fft.json").read_text())
        totals.update(basic["seconds"])
        totals["S1"] += fft["seconds"]
        stats.update(fft["stats"])
        raw.update(d["kind"] for _, _, d in basic["hits"] + fft["hits"])
    global_stats = json.loads((OUT / "global.json").read_text())
    totals["S3"] += global_stats.pop("seconds")
    raw.update(d["kind"] for _, _, d in json.loads((OUT / "blocks.json").read_text()))
    by_detector = {
        "S1": raw["amplitude"] + raw["noise"],
        "S2": raw["offset"] + raw["affine"],
        "S3": raw["block"] + raw["cross_paper"],
    }
    parse = json.loads((OUT / "extraction.json").read_text())
    result = dict(
        workbooks=n,
        papers=len({p.stem for p, b in corpus}),
        local=sum(p.parent.parent == LOCAL for p, b in corpus),
        journals=Counter(b["journalTitle"] for p, b in corpus),
        sheets=parse["sheets"],
        extract_wall=parse["extract_wall"],
        raw_by_kind=raw,
        raw_by_detector=by_detector,
        detector_cpu_seconds=totals,
        ms_per_workbook={k: v * 1000 / n for k, v in totals.items()},
        **stats,
        **global_stats,
        **json.loads((OUT / "timing.json").read_text()),
    )
    candidates = list(shortlist())
    save(OUT / "shortlist.json", candidates)
    result["shortlisted"] = len(candidates)
    save(OUT / "summary.json", result)
    return result


def log_reviewed():
    """Only reviewed workbook identities enter scanner_hits. Raw output stays local."""
    from tools import db

    receipt = OUT / "receipt.json"
    if receipt.exists():
        raise RuntimeError("This sweep has already been logged. See receipt.json.")
    metrics = summary()
    reviewed = json.loads((OUT / "reviewed.json").read_text())
    corpus = {p.stem: (p, b) for p, b in books()}
    counts = Counter()
    for h in reviewed:
        p, b = corpus[h["pmcid"]]
        if (
            h["pmcid"] == KNOWN
            or hashlib.sha256(p.read_bytes()).hexdigest() != h["sha256"]
            or b["sha256"] != h["sha256"]
        ):
            raise ValueError(p)
        counts[h["detector"]] += 1
    metrics["verified_by_detector"] = counts
    metrics["reviewed_sha256"] = hashlib.sha256(
        (OUT / "reviewed.json").read_bytes()
    ).hexdigest()
    raw = metrics["raw_by_detector"]
    n = metrics["workbooks"]
    sweep = db.log_sweep_run(
        scanner_name=NAME,
        corpus_description=f"{metrics['local']} local PRNG workbooks and {n - metrics['local']} new PMC OA S3 workbooks. One per paper. Signal matches manually screened against captions and independently checked with openpyxl.",
        papers_scanned=metrics["papers"],
        items_scanned=n,
        raw_hits=sum(raw.values()),
        high_precision_hits=len(reviewed),
        duration_sec=metrics["extract_wall"] + metrics["scan_wall"],
        metrics=metrics,
    )
    benchmarks = {}
    for name, seconds in metrics["detector_cpu_seconds"].items():
        benchmarks[name] = db.add_detector_benchmark(
            detector_name=f"{NAME}.{name}",
            stage="xlsx",
            papers_evaluated=metrics["papers"],
            items_evaluated=n,
            total_seconds=seconds,
            raw_hits=raw[name],
            verified_hits=counts[name],
            aux_dependencies=["PMC OA XLSX", "numpy", "scipy"],
            notes=f"Sweep {sweep}. Sum of process CPU seconds, excluding XML extraction and manual review. S3 includes global indexing and verification. Related hits counted once under primary detector.",
        )
    hits = []
    for h in reviewed:
        _, b = corpus[h["pmcid"]]
        evidence = dict(
            h["evidence"],
            sha256=h["sha256"],
            url="https://pmc-oa-opendata.s3.amazonaws.com/" + quote(b["key"]),
            verification="data/sweeps/signal_clone/verify.py",
        )
        hits.append(
            db.add_scanner_hit(
                scanner_name=NAME,
                sweep_id=sweep,
                detector_type=h["detector"],
                paper_id=h["pmcid"],
                doi=b.get("doi"),
                journal=b.get("journalTitle"),
                title=b["title"],
                year=int(b["pubYear"]),
                summary=h["summary"],
                evidence=evidence,
            )
        )
    save(
        receipt,
        {
            "sweep_id": sweep,
            "benchmarks": benchmarks,
            "hit_ids": hits,
            "metrics": metrics,
        },
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["extract", "scan", "summary", "log"])
    cli.add_argument("--workers", type=int, default=6)
    args = cli.parse_args()
    if args.action == "extract":
        extract(args.workers)
    elif args.action == "scan":
        scan(args.workers)
        print(json.dumps(summary(), indent=2))
    elif args.action == "summary":
        print(json.dumps(summary(), indent=2))
    else:
        log_reviewed()
