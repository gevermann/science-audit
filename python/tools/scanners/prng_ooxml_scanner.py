"""PMC workbook triage. Run fetch, scan, then log with explicitly reviewed IDs.
Raw features (including formatting, authorship and repeated data) are leads only.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import itertools
import json
import math
import posixpath
import random
import re
import sys
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import quote

import httpx
import numpy as np
from lxml import etree as ET
from scipy.optimize import linprog
from scipy.stats import binom

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data/sweeps/prng_ooxml"
NAME = "prng_ooxml_scanner"
S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
QUERIES = {
    "nature": 'OPEN_ACCESS:y AND HAS_SUPPL:y AND "Source Data" AND JOURNAL:"Nat Commun"',
    "mixed": 'OPEN_ACCESS:y AND HAS_SUPPL:y AND xlsx AND (JOURNAL:"Sci Rep" OR JOURNAL:"Cell Death Dis" OR JOURNAL:"PLoS One" OR JOURNAL:"eLife")',
}
MAX_BYTES = 12 * 1024**2


def save(name, obj):
    (OUT / name).write_text(json.dumps(obj, indent=2, allow_nan=False))


def read(name):
    return json.loads((OUT / name).read_text())


async def fetch(limit=350):
    started = time.monotonic()
    files = OUT / "books"
    files.mkdir(parents=True, exist_ok=True)
    errors, selected = {}, []
    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:

        async def search(key):
            path = OUT / (key + ".json")
            if not path.exists():
                r = await client.get(
                    SEARCH, params={"query": QUERIES[key], "format": "json", "pageSize": 500}
                )
                r.raise_for_status()
                path.write_bytes(r.content)
            return read(path)["resultList"]["result"]

        async def listing(paper):
            pmc = paper["pmcid"]
            try:
                params = {"list-type": 2, "prefix": pmc + "."}
                objects = defaultdict(list)
                while True:
                    r = await client.get(S3, params=params)
                    r.raise_for_status()
                    xml = ET.fromstring(r.content, ET.XMLParser(resolve_entities=False))
                    for item in xml.findall("{*}Contents"):
                        key = item.findtext("{*}Key")
                        version = int(key.split("/")[0].split(".")[1])
                        objects[version].append((key, int(item.findtext("{*}Size"))))
                    token = xml.findtext("{*}NextContinuationToken")
                    if not token:
                        break
                    params["continuation-token"] = token
                books = [
                    (k, s)
                    for k, s in objects.get(max(objects, default=0), [])
                    if k.lower().endswith(".xlsx") and 0 < s <= MAX_BYTES
                ]
                if books:
                    # Favor named source data, then the largest moderately sized workbook.
                    key, size = max(books, key=lambda b: ("source" in b[0].lower(), b[1] <= 600000, b[1]))
                    return dict(paper, key=key, size=size, eligible_books=len(books))
            except (httpx.HTTPError, OSError, ValueError, ET.XMLSyntaxError) as exc:
                errors[pmc] = repr(exc)

        async def download(book):
            pmc = book["pmcid"]
            path = files / (pmc + ".xlsx")
            try:
                async with client.stream("GET", S3 + quote(book["key"])) as r:
                    r.raise_for_status()
                    with path.open("wb") as f:
                        async for chunk in r.aiter_bytes():
                            if f.tell() + len(chunk) > MAX_BYTES:
                                raise ValueError("size limit")
                            f.write(chunk)
                if path.stat().st_size != book["size"] or not zipfile.is_zipfile(path):
                    raise ValueError("size or signature mismatch")
                book["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                return book
            except (httpx.HTTPError, OSError, ValueError, ET.XMLSyntaxError) as exc:
                errors[pmc] = repr(exc)

        groups = await asyncio.gather(*(search(key) for key in QUERIES))
        papers = {
            p["pmcid"]: p
            for pair in itertools.zip_longest(*groups)
            for p in pair
            if p and p.get("pmcid") and p["isOpenAccess"] == "Y" and "research-article" in p["pubType"]
        }
        listed = discovered = 0
        for batch in itertools.batched(papers.values(), 24):
            results = await asyncio.gather(*map(listing, batch))
            listed += len(results)
            books = [b for b in results if b]
            discovered += len(books)
            selected.extend(
                b for b in await asyncio.gather(*map(download, books[: limit - len(selected)])) if b
            )
            save(
                "manifest.json",
                {
                    "queries": QUERIES,
                    "listed": listed,
                    "discovered": discovered,
                    "errors": errors,
                    "seconds": time.monotonic() - started,
                    "books": selected,
                },
            )
            print(listed, discovered, len(selected), len(errors), flush=True)
            if len(selected) >= limit:
                break


SEEDS = sorted({*range(1001), 1234, 12345, 123456, 1337, *range(2015, 2027), 31415, 9999, 4242, 99999})
METHODS = (
    "py.random",
    "py.gauss",
    "py.normalvariate",
    "legacy.rand",
    "legacy.randn",
    "default.random",
    "default.standard_normal",
)
FACT = [math.factorial(i) for i in reversed(range(10))]


def stream(method, seed, n):
    source, attr = method.split(".")
    if source == "py":
        draw = getattr(random.Random(seed), attr)
        return np.fromiter((draw() for _ in range(n)), float, n)
    rng = (np.random.RandomState if source == "legacy" else np.random.default_rng)(seed)
    return getattr(rng, attr)(n)


def codes(values):
    """Enumerate all strict Lehmer codes consistent with decimal ties."""
    order = sorted(range(10), key=values.__getitem__)
    groups = [tuple(group) for _, group in itertools.groupby(order, key=values.__getitem__)]
    for parts in itertools.product(*(itertools.permutations(g) for g in groups)):
        remaining = list(range(10))
        code = 0
        for weight, index in zip(FACT, itertools.chain.from_iterable(parts)):
            code += weight * remaining.index(index)
            remaining.remove(index)
        yield code


def feasible(z, x, d):
    """Two-variable rounding LP. Solve in units of half a rounding step,
    about an initial affine line, then verify the actual inequalities.
    """
    half = np.longdouble("0.5") * np.longdouble(10) ** (-d)
    z, x = np.asarray(z, np.longdouble), np.asarray(x, np.longdouble)
    lo, hi = z.argmin(), z.argmax()
    slope = (x[hi] - x[lo]) / (z[hi] - z[lo])
    delta = z - z[lo]
    target = ((x - x[lo]) - slope * delta) / half
    # Normalize mixed-scale columns (e.g. ordinary values plus subnormal
    # p-values) before the float64 solver. Verify on the original scale below.
    unit = max(np.longdouble(1), abs(target).max() / 1e6)
    A = np.column_stack((np.ones(len(z)), delta)).astype(float)
    b = (target / unit).astype(float)
    tol = float(1 / unit)
    lower = max(-slope / (half * unit), -2 / (unit * (z[hi] - z[lo])))
    lp = linprog(
        [0.0, 0.0],
        A_ub=np.vstack((A, -A)),
        b_ub=np.r_[tol + b, tol - b],
        bounds=[(None, None), (float(lower), None)],
        method="highs",
    )
    if not lp.success:
        return None
    # The solver may return a vertex. Center the intercept in the feasible interval.
    sigma = slope + half * unit * lp.x[1]
    intercepts = x - sigma * z
    mu = (intercepts.min() + intercepts.max()) / 2
    err = abs(mu + sigma * z - x).max()
    if sigma <= 0 or err > half + 8 * np.finfo(np.longdouble).eps * max(abs(x).max(), 1):
        return None
    return {
        "mu": float(mu),
        "sigma": float(sigma),
        "max_abs_error": float(err),
        "rounding_excess": float(max(0, err - half)),
        "decimals": d,
    }


class SeedIndex:
    def __init__(self):
        self.keys = list(itertools.product(METHODS, SEEDS))
        self.draws = np.stack([stream(*key, 60) for key in self.keys])
        windows = np.lib.stride_tricks.sliding_window_view(self.draws, 10, axis=1)
        order = np.argsort(windows, axis=-1, kind="stable")
        ranks = np.zeros(order.shape[:2], np.int32)
        for i in range(9):
            ranks += FACT[i] * (order[:, :, i + 1 :] < order[:, :, i, None]).sum(axis=2).astype(np.int32)
        self.entries = ranks.ravel().argsort()
        self.starts = np.searchsorted(ranks.ravel()[self.entries], np.arange(math.factorial(10) + 1)).astype(
            np.int32
        )

    def match(self, x, d, stats):
        # Prefer the first sufficiently diverse window. Expand its rounding ties.
        windows = [x[i : i + 10] for i in range(min(51, len(x) - 9))]
        if not windows:
            return
        start = 0
        while start < len(windows) and len(set(windows[start])) < 6:
            start += 1
        if start == len(windows):
            stats["low_diversity_prefix"] += 1
            return
        stats["seed_tested"] += 1
        for code in codes(windows[start]):
            for entry in self.entries[self.starts[code] : self.starts[code + 1]]:
                index, offset = divmod(int(entry), 51)
                offset -= start
                if offset < 0:
                    continue
                method, seed = self.keys[index]
                n = len(x)
                z = self.draws[index, offset : offset + 10]
                stats["rank_candidates"] += 1
                fit = feasible(z, x[:10], d)
                if not fit:
                    continue
                stats["prefix_fits"] += 1
                if n > 10:
                    fit = feasible(stream(method, seed, offset + n)[offset:], x, d)
                if fit:
                    yield dict(method=method, seed=seed, offset=offset, n=n, continuation_rows=n - 10, **fit)


def self_test(index):
    stats = Counter()
    np.random.seed(42)
    random.seed(0)
    cases = [
        ("legacy.randn", 42, 0, np.random.randn(85)),
        ("py.random", 0, 0, np.array([random.random() for _ in range(52)])),
    ]
    cases += [(m, 12345, 50, stream(m, 12345, 91)[50:]) for m in METHODS]
    errors = []
    for method, seed, offset, z in cases:
        x = np.round(-12.38 + 5.2 * z, 2)
        (hit,) = index.match(x, 2, stats)
        assert (hit["method"], hit["seed"], hit["offset"]) == (method, seed, offset)
        assert hit["rounding_excess"] < 1e-15 and hit["continuation_rows"] == len(x) - 10
        errors.append(hit)
        x[-1] += 0.1
        assert not list(index.match(x, 2, stats))
    ties = np.round(4 + 0.12 * stream("legacy.randn", 42, 10), 2)
    assert len(set(ties)) < 10 and next(index.match(ties, 2, stats))["seed"] == 42
    return {
        "recall": 1,
        "positives": len(cases) + 1,
        "rejected_corruptions": len(cases),
        "max_rounding_excess": max(h["rounding_excess"] for h in errors),
        "fits": errors,
    }


LIVE = re.compile(r"\bRAND(?:ARRAY|BETWEEN)?\s*\(", re.IGNORECASE)
SKIP = re.compile(r"^\s*(randomi[sz]|allocat|simul|power)", re.IGNORECASE)
LEAK = re.compile(r"\bas an AI\b|certainly!|here is a synthetic|regenerate response|\u202f", re.IGNORECASE)
ADDRESS = re.compile(r"([A-Z]+)(\d+)")
GENERIC = re.compile(
    r"^(?:user|admin(?:istrator)?|author|owner|unknown|guest|default|personal|pc|windows|desktop|office|root|test|home|student|lab|mac|apple|dell|acer|asus|hp|lenovo|microsoft|springer|nature|plos|elsevier|wiley|publisher|adobe|openpyxl|python|xlsxwriter|apache|libreoffice|generated|ibm spss|system|anonymous|none|n/a|nan|researcher|workstation|computer)(?:\b|\d|_)",
    re.IGNORECASE,
)


def elements(archive, name, tag):
    with archive.open(name) as src:
        for _, el in ET.iterparse(
            src, tag="{*}" + tag, events=("end",), resolve_entities=False, no_network=True
        ):
            yield el
            el.clear()
            parent = el.getparent()
            while el.getprevious() is not None:
                del parent[0]


def decimal_places(value):
    mantissa, _, exp = repr(value).lower().partition("e")
    return max(0, len(mantissa.partition(".")[2].rstrip("0")) - int(exp or 0))


def colnum(col):
    number = 0
    for char in col:
        number = number * 26 + ord(char) - 64
    return number


def block_matches(runs):
    """Hash every contiguous 10 x 2 numeric window, then verify and extend.
    Runs are eligible adjacent columns with the same row coordinates.
    """
    seen = {}
    for i, (sheet, cols, first, values) in enumerate(runs):
        bits = values.view(np.uint64)
        hashes = bits[:, 0] * np.uint64(11400714819323198485) ^ bits[:, 1]
        keys = np.lib.stride_tricks.sliding_window_view(hashes, 10) @ np.array(
            [pow(1000003, k, 2**64) for k in range(10)], dtype=np.uint64
        )
        end = 0
        for j, key in enumerate(keys.tolist()):
            if key not in seen:
                seen[key] = i, j
                continue
            idx, k = seen[key]
            prev, pcols, pfirst, other = runs[idx]
            if j < end or (idx == i and j - k < 10):
                continue
            length = min(len(values) - j, len(other) - k, j - k if i == idx else len(values))
            if not np.array_equal(values[j : j + 10], other[k : k + 10]):
                continue
            if any(len(set(v)) < 6 for v in values[j : j + 10].T):
                continue
            size = 10
            while size < length and np.array_equal(values[j + size], other[k + size]):
                size += 1
            end = j + size

            def loc(name, pair, row, size=size):
                return {"sheet": name, "cells": f"{pair[0]}{row}:{pair[1]}{row + size - 1}"}

            evidence = {
                "left": loc(prev, pcols, pfirst + k),
                "right": loc(sheet, cols, first + j),
                "rows": size,
                "first_two_rows": values[j : j + 2].tolist(),
                "sha256_f64le": hashlib.sha256(values[j:end].astype("<f8").tobytes()).hexdigest(),
            }
            if prev != sheet and k == j and len(other) == len(values):
                diff = np.argwhere(values != other)
                if 0 < len(diff) <= 5:
                    evidence["differences"] = [
                        [
                            f"{pcols[c]}{pfirst + r}",
                            float(other[r, c]),
                            f"{cols[c]}{first + r}",
                            float(values[r, c]),
                        ]
                        for r, c in diff
                    ]
            yield evidence


def analyze_columns(sheet, columns, chain, stats, emit, index, runs):
    by_number = {colnum(col): col for col in columns}
    eligible = {}
    for col, cells in columns.items():
        n = len(cells)
        stats["numeric_columns"] += 1
        stats["numeric_cells"] += n
        if n < 10:
            continue
        rows, raw, ids = zip(*cells)
        common, count = Counter(ids).most_common(1)[0]
        if n >= 20 and 0.95 * n <= count < n:
            for i in range(1, n - 1):
                if ids[i] != common and ids[i - 1] == ids[i + 1] == common and rows[i + 1] - rows[i - 1] == 2:
                    emit(
                        "style_fracture",
                        sheet=sheet,
                        cell=col + str(rows[i]),
                        value=raw[i],
                        normal_font_numfmt=common,
                        actual_font_numfmt=ids[i],
                        n=n,
                        usual_count=count,
                    )
        if chain.get(col):
            order = chain[col]
            if len(order) >= 10:
                changes = np.diff(order)
                inversions = np.flatnonzero(changes < 0)
                if 0 < len(inversions) <= max(1, len(order) // 10):
                    emit(
                        "calc_order",
                        sheet=sheet,
                        column=col,
                        n=len(order),
                        reversals=[[col + str(order[t]), col + str(order[t + 1])] for t in inversions[:10]],
                    )
        x = np.asarray(raw)
        diff = np.diff(x)
        if diff.min() >= 0 or diff.max() <= 0:
            continue
        distinct = len(set(raw))
        if distinct < 6:
            continue
        d = max(map(decimal_places, raw))
        if d >= 2 or distinct >= 0.8 * n:
            for hit in index.match(raw, d, stats):
                neighbor = by_number.get(colnum(col) + 1)
                if neighbor and len(columns[neighbor]) >= 10:
                    y = [v for _, v, _ in columns[neighbor]]
                    yrows = [r for r, _, _ in columns[neighbor]]
                    offset = hit["offset"] + n
                    yd = max(map(decimal_places, y))
                    # Test the next draw position, distinguishing a true continuation
                    # from a different seed at that same position.
                    hit["next_column"] = neighbor
                    hit["same_seed_continuation"] = False
                    if len(set(y)) >= 6 and np.diff(y).min() < 0 < np.diff(y).max():
                        for seed in SEEDS:
                            z = stream(hit["method"], seed, offset + len(y))[offset:]
                            stats["adjacent_streams"] += 1
                            if (
                                not np.array_equal(np.argsort(z[:10]), np.argsort(y[:10]))
                                and len(set(y[:10])) == 10
                            ):
                                continue
                            fit = feasible(z, y, yd)
                            if fit:
                                hit["same_seed_continuation"] |= seed == hit["seed"]
                                emit(
                                    "prng",
                                    sheet=sheet,
                                    cells=f"{neighbor}{yrows[0]}:{neighbor}{yrows[-1]}",
                                    method=hit["method"],
                                    seed=seed,
                                    offset=offset,
                                    n=len(y),
                                    adjacent_to=col,
                                    continuation_rows=len(y) - 10,
                                    **fit,
                                )
                emit("prng", sheet=sheet, cells=f"{col}{rows[0]}:{col}{rows[-1]}", **hit)
        if n < 40:
            continue
        # Fixed decimal grid, including zeros suppressed in OOXML. Do not
        # infer a terminal digit beyond the available floating point precision.
        if d > 15 or np.max(abs(x)) * 10**d > 2**52:
            digits = np.array(
                [int(repr(abs(v)).split("e")[0].replace(".", "").rstrip("0")[-1:] or 0) for v in raw]
            )
            grid = "last significant"
        else:
            digits = np.rint(abs(x) * 10**d).astype(np.int64) % 10
            grid = d
        if len(set(digits)) < 8:
            continue
        stats["digit_tests"] += 1
        equal = int((digits[1:] == digits[:-1]).sum())
        if equal < 0.1 * (n - 1):
            p = float(binom.cdf(equal, n - 1, 0.1))
            if p < 1e-5:
                emit(
                    "anti_repeat",
                    sheet=sheet,
                    cells=f"{col}{rows[0]}:{col}{rows[-1]}",
                    n=n,
                    repeats=equal,
                    p_value=p,
                    grid=grid,
                    counts=np.bincount(digits, minlength=10).tolist(),
                )
        eligible[colnum(col)] = (col, rows, x)
    for c, (col, rows, x) in eligible.items():
        if c + 1 not in eligible:
            continue
        other, r, y = eligible[c + 1]
        if rows != r:
            shared, ix, iy = np.intersect1d(rows, r, return_indices=True)
            rows, x, y = shared, x[ix], y[iy]
        boundaries = [0, *(np.flatnonzero(np.diff(rows) != 1) + 1), len(rows)]
        for lo, hi in itertools.pairwise(boundaries):
            if hi - lo >= 10:
                runs.append((sheet, (col, other), int(rows[lo]), np.column_stack((x[lo:hi], y[lo:hi]))))


def scan_book(path, index):
    stats, hits, metadata, hidden, runs = Counter(), [], {}, {}, []

    def emit(kind, **evidence):
        hits.append(dict(kind=kind, **evidence))

    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 512 * 1024**2:
            raise ValueError("oversize archive")
        names = set(z.namelist())

        def doc(part):
            return ET.fromstring(z.read(part), ET.XMLParser(resolve_entities=False, no_network=True))

        if "docProps/core.xml" in names:
            props = doc("docProps/core.xml")
            for field in ["creator", "lastModifiedBy"]:
                text = " ".join(props.findtext("{*}" + field, "").split()).casefold()
                if len(text) >= 4 and sum(c.isalpha() for c in text) >= 3 and not GENERIC.match(text):
                    metadata[field] = text
        for name in sorted(names):
            if name == "xl/sharedStrings.xml":
                tag = "si"
            elif re.search(r"/[^/]*comment[^/]*\.xml$", name, re.IGNORECASE):
                tag = "threadedComment" if "threaded" in name.lower() else "comment"
            else:
                continue
            counts = Counter()
            for j, el in enumerate(elements(z, name, tag)):
                text = "".join(el.itertext())
                for m in LEAK.finditer(text):
                    marker = m.group().lower()
                    counts[marker] += 1
                    if counts[marker] == 1:
                        emit(
                            "text_marker",
                            part=name,
                            ref=el.get("ref", str(j)),
                            marker=marker,
                            excerpt=text[max(0, m.start() - 45) : m.end() + 65],
                        )
        styles = {}
        if "xl/styles.xml" in names:
            for i, xf in enumerate(doc("xl/styles.xml").findall("{*}cellXfs/{*}xf")):
                styles[str(i)] = (xf.get("fontId", "0"), xf.get("numFmtId", "0"))
        chains = defaultdict(lambda: defaultdict(list))
        if "xl/calcChain.xml" in names:
            sid = "1"
            for cell in elements(z, "xl/calcChain.xml", "c"):
                sid = cell.get("i", sid)
                addr = ADDRESS.fullmatch(cell.get("r", ""))
                if addr:
                    chains[sid][addr[1]].append(int(addr[2]))
        rels = {
            r.get("Id"): posixpath.normpath(posixpath.join("xl", r.get("Target"))).lstrip("/")
            for r in doc("xl/_rels/workbook.xml.rels")
            if r.get("Target")
        }
        for sheet in doc("xl/workbook.xml").findall("{*}sheets/{*}sheet"):
            title = sheet.get("name")
            part = rels[next(v for k, v in sheet.items() if ET.QName(k).localname == "id")]
            if "/worksheets/" not in part:
                continue
            stats["sheets"] += 1
            if sheet.get("state", "visible") != "visible":
                hidden[title] = sheet.get("state")
                stats[sheet.get("state")] += 1
            columns = defaultdict(list)
            skip = SKIP.match(title)
            for row in elements(z, part, "row"):
                for cell in row:
                    ref = cell.get("r", "")
                    formula = cell.find("{*}f")
                    if formula is not None:
                        stats["formulas"] += 1
                        text = formula.text or ""
                        if LIVE.search(re.sub(r'"(?:[^"]|"")*"', "", text)):
                            if skip:
                                stats["excluded_random"] += 1
                            else:
                                emit("live_random", sheet=title, cell=ref, formula=text)
                    if cell.get("t", "n") != "n":
                        continue
                    val = cell.findtext("{*}v")
                    if not val:
                        continue
                    addr = ADDRESS.fullmatch(ref)
                    if not addr:
                        continue
                    try:
                        v = float(val)
                    except ValueError:
                        continue
                    if math.isfinite(v):
                        columns[addr[1]].append((int(addr[2]), v, styles.get(cell.get("s", "0"), ("0", "0"))))
            analyze_columns(title, columns, chains[sheet.get("sheetId")], stats, emit, index, runs)
        for evidence in block_matches(runs):
            emit("duplicate_block", **evidence)
        for hit in hits:
            titles = [hit.get("sheet"), *(hit.get(side, {}).get("sheet") for side in ("left", "right"))]
            states = {s: hidden[s] for s in titles if s in hidden}
            if states:
                hit["hidden"] = states
    return {"stats": stats, "hits": hits, "metadata": metadata, "hidden": hidden}


def worker_init():
    global INDEX
    INDEX = SeedIndex()


def scan_one(book):
    pmc = book["pmcid"]
    try:
        path = OUT / "books" / (pmc + ".xlsx")
        if hashlib.sha256(path.read_bytes()).hexdigest() != book["sha256"]:
            raise ValueError("checksum mismatch")
        return dict(pmcid=pmc, **scan_book(path, INDEX))
    except Exception as e:  # noqa: BLE001 - preserve per-workbook failures in the manifest
        import traceback

        return {"pmcid": pmc, "error": repr(e), "trace": traceback.format_exc()}


def scan(workers=6):
    started = time.monotonic()
    manifest = read("manifest.json")
    books = sorted(manifest["books"], key=lambda b: -b["size"])
    with (
        ProcessPoolExecutor(workers, initializer=worker_init) as pool,
        (OUT / "results.jsonl").open("w") as f,
    ):
        for i, result in enumerate(pool.map(scan_one, books), 1):
            print(json.dumps(result, allow_nan=False), file=f, flush=True)
            if i % 25 == 0 or "error" in result:
                print(i, result.get("error", ""), round(time.monotonic() - started, 2), flush=True)
    save("timing.json", {"scan_seconds": time.monotonic() - started, "workers": workers})


def test_ooxml(index):
    import io

    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font

    workbook = Workbook()
    measured = workbook.active
    measured.title = "Outcome"
    rng = np.random.default_rng(932713)
    for i, (x, y) in enumerate(rng.integers(10, 10000, (160, 2))):
        measured.append([float(x) / 100, float(y) / 100, (i % 10) * 31])
    clone = workbook.copy_worksheet(measured)
    clone.sheet_state = "veryHidden"
    clone["A88"] = 999
    measured["A30"].font = Font(name="Courier New")
    measured["E2"] = "=NORM.INV(RAND(),0,1)"
    measured["E3"].comment = Comment("Certainly! Here is a synthetic dataset", "tester")
    workbook.create_sheet("Allocation")["A1"] = "=RANDBETWEEN(1,5)"
    buf = io.BytesIO()
    workbook.save(buf)
    with zipfile.ZipFile(buf, "a") as z:
        z.writestr(
            "xl/calcChain.xml",
            "<calcChain>"
            + "".join(f'<c r="B{i}" i="1"/>' for i in [1, 2, 3, 4, 6, 5, 7, 8, 9, 10])
            + "</calcChain>",
        )
        z.writestr("xl/sharedStrings.xml", "<sst><si><t>As an AI</t></si></sst>")
    result = scan_book(buf, index)
    hits = result["hits"]
    counts = Counter(h["kind"] for h in hits)
    assert counts["live_random"] == 1 and result["stats"]["excluded_random"] == 1
    assert counts["style_fracture"] == 1 and counts["calc_order"] == 1 and counts["text_marker"] == 3
    assert counts["anti_repeat"] == 2
    paired = defaultdict(list)
    for c, seed, offset in [("A", 42, 0), ("B", 0, 80)]:
        vals = np.round(11.1 + 3.4 * stream("default.standard_normal", seed, offset + 80)[offset:], 3)
        paired[c] = [(i + 1, float(v), ("0", "0")) for i, v in enumerate(vals)]
    matches = []
    analyze_columns(
        "example",
        paired,
        {},
        Counter(),
        lambda kind, **h: matches.append(h) if kind == "prng" else None,
        index,
        [],
    )
    assert sorted((h["seed"], h["offset"]) for h in matches) == [(0, 80), (42, 0)]
    assert any(h.get("hidden") and h.get("differences") for h in hits)
    return counts


def provenance(results, books):
    groups = defaultdict(dict)
    for r in results:
        for field, identity in r["metadata"].items():
            groups[identity].setdefault(r["pmcid"], []).append(field)

    def authors(pmc):
        return {
            author.strip().lower()
            for author in books[pmc].get("authorString", "").strip(".").split(",")
            if author
        }

    for identity, papers in groups.items():
        for a, b in itertools.combinations(papers, 2):
            if authors(a) & authors(b) or books[a].get("doi") == books[b].get("doi"):
                continue
            yield {
                "kind": "provenance",
                "value": identity,
                "part": "docProps/core.xml",
                "fields": {a: papers[a], b: papers[b]},
                "same_journal": books[a]["journalTitle"] == books[b]["journalTitle"],
            }


def summarize():
    started = time.monotonic()
    manifest = read("manifest.json")
    books = {b["pmcid"]: b for b in manifest["books"]}
    results = [json.loads(line) for line in (OUT / "results.jsonl").read_text().splitlines()]
    if (
        len(results) != len(books)
        or {r["pmcid"] for r in results} != books.keys()
        or any("error" in r for r in results)
    ):
        raise RuntimeError("Incomplete sweep. Inspect results.jsonl before logging.")
    collisions = list(provenance(results, books))
    save("provenance.json", collisions)
    counts = Counter(h["kind"] for r in results for h in r["hits"])
    counts["provenance"] = len(collisions)
    stats = Counter()
    for r in results:
        stats.update(r["stats"])
    metrics = dict(
        **read("timing.json"),
        **stats,
        raw_by_kind=counts,
        seeds=len(SEEDS),
        streams=len(SEEDS) * len(METHODS),
        windows=len(SEEDS) * len(METHODS) * 51,
        workbooks=len(books),
        bytes=sum(b["size"] for b in books.values()),
        journals=Counter(b["journalTitle"] for b in books.values()),
        listed=manifest["listed"],
        discovered=manifest["discovered"],
        download_errors=manifest["errors"],
        fetch_seconds=manifest["seconds"],
        manifest_sha256=hashlib.sha256((OUT / "manifest.json").read_bytes()).hexdigest(),
        results_sha256=hashlib.sha256((OUT / "results.jsonl").read_bytes()).hexdigest(),
        summary_seconds=time.monotonic() - started,
    )
    metrics["duration_sec"] = sum(metrics[k] for k in ["fetch_seconds", "scan_seconds", "summary_seconds"])
    save("summary.json", metrics)
    return metrics


def log_reviewed(review):
    from tools import db

    metrics = read("summary.json")
    for part, key in [("manifest.json", "manifest_sha256"), ("results.jsonl", "results_sha256")]:
        if hashlib.sha256((OUT / part).read_bytes()).hexdigest() != metrics[key]:
            raise ValueError("Run summarize again after changes")
    books = {b["pmcid"]: b for b in read("manifest.json")["books"]}
    results = {r["pmcid"]: r for r in map(json.loads, (OUT / "results.jsonl").read_text().splitlines())}
    matches = []
    for item in review:
        pmc = item["pmcid"]
        b = books[pmc]
        evidence = item["evidence"]
        raw = [h for h in results[pmc]["hits"] if h["kind"] == item["kind"]]
        if item["kind"] == "provenance":
            raw = [h for h in read("provenance.json") if pmc in h["fields"]]
        if not raw or b["sha256"] != item["sha256"]:
            raise ValueError(f"Unmatched review for {pmc}")
        matches.append(
            {
                "scanner_name": NAME,
                "detector_type": item["kind"],
                "paper_id": pmc,
                "title": b["title"],
                "doi": b.get("doi"),
                "journal": b["journalTitle"],
                "year": int(b["pubYear"]),
                "summary": item["summary"],
                "score": item["score"],
                "p_value": evidence.get("p_value"),
                "evidence": dict(**evidence, url=S3 + quote(b["key"]), sha256=b["sha256"]),
            }
        )
    db.init_db()
    with db.db_session() as conn:
        if conn.execute(
            "SELECT id FROM sweep_runs WHERE scanner_name=? AND json_extract(metrics_json,'$.results_sha256')=?",
            (NAME, metrics["results_sha256"]),
        ).fetchone():
            raise ValueError("Results already logged")
    metrics["reviewed_by_kind"] = Counter(i["kind"] for i in review)
    sid = db.log_sweep_run(
        scanner_name=NAME,
        corpus_description="Europe PMC OA articles with supplements, one latest-version PMC S3 XLSX per paper up to 12 MiB. See manifest for selection.",
        papers_scanned=len(books),
        items_scanned=metrics["workbooks"],
        raw_hits=sum(metrics["raw_by_kind"].values()),
        high_precision_hits=len(matches),
        duration_sec=metrics["duration_sec"],
        metrics=metrics,
    )
    ids = [db.add_scanner_hit(**match, sweep_id=sid) for match in matches]
    save("receipt.json", {"sweep_id": sid, "hit_ids": ids, "metrics": metrics})
    return sid, ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["fetch", "scan", "summarize", "test", "log"])
    parser.add_argument("--limit", type=int, default=350)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.mode == "fetch":
        asyncio.run(fetch(args.limit))
    elif args.mode == "test":
        idx = SeedIndex()
        report = {"prng": self_test(idx), "ooxml": test_ooxml(idx)}
        save("tests.json", report)
        print(report)
    elif args.mode == "log":
        print(log_reviewed(read("reviewed.json")))
    else:
        if args.mode == "scan":
            scan(args.workers)
        print(summarize())
