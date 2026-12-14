"""Search whole numeric workbook columns for rounded transforms of seeded streams.

Run with .venv/bin/python -B -m tools.scanners.prng_v2_scanner fetch|test|scan|challenge|log.
Logging requires reviewed.json with direct replay evidence (see verify_s8.py).
Stream matches are provenance leads. They do not establish intent.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import io
import itertools
import json
import math
import multiprocessing
import posixpath
import sys
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

import httpx
import numpy as np
from lxml import etree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.scanners import prng_ooxml_scanner as base

OUT = ROOT / "data/sweeps/prng_v2"
NAME = "prng_v2_scanner"
JOURNALS = [
    "Sci Rep",
    "BMC Public Health",
    "Front Immunol",
    "Cell Rep",
    "Elife",
    "Heliyon",
    "PeerJ",
    "PLoS One",
    "Nat Commun",
]


def save(name, obj):
    (OUT / name).write_text(json.dumps(obj, indent=2, allow_nan=False))


def read(name):
    return json.loads((OUT / name).read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def fetch(limit=300):
    """Round-robin journals and exclude all previously scanned PMCIDs."""
    start = time.monotonic()
    old = {b["pmcid"] for b in base.read("manifest.json")["books"]}
    errors, selected = {}, []
    folder = OUT / "books"
    folder.mkdir(exist_ok=True)
    async with httpx.AsyncClient(timeout=45, follow_redirects=True) as client:

        async def search(journal):
            path = OUT / f"{journal}.json"
            query = f'OPEN_ACCESS:y AND HAS_SUPPL:y AND xlsx AND JOURNAL:"{journal}"'
            try:
                if not path.exists():
                    r = await client.get(
                        base.SEARCH,
                        params={"query": query, "format": "json", "pageSize": 200},
                    )
                    r.raise_for_status()
                    path.write_bytes(r.content)
                result = read(path.name)["resultList"]["result"]
                print(journal, len(result), flush=True)
                return result
            except (httpx.HTTPError, ValueError, KeyError) as e:
                errors[journal] = repr(e)
                print(journal, repr(e), flush=True)
                return []

        async def acquire(paper):
            pmc = paper["pmcid"]
            try:
                objects = defaultdict(list)
                params = {"list-type": 2, "prefix": pmc + "."}
                while True:
                    r = await client.get(base.S3, params=params)
                    r.raise_for_status()
                    xml = ET.fromstring(
                        r.content, ET.XMLParser(resolve_entities=False, no_network=True)
                    )
                    for item in xml.findall("{*}Contents"):
                        key = item.findtext("{*}Key")
                        objects[int(key.split("/")[0].split(".")[1])].append(
                            (key, int(item.findtext("{*}Size")))
                        )
                    token = xml.findtext("{*}NextContinuationToken")
                    if not token:
                        break
                    params["continuation-token"] = token
                books = [
                    (k, s)
                    for k, s in objects.get(max(objects, default=0), [])
                    if k.lower().endswith(".xlsx") and 0 < s <= base.MAX_BYTES
                ]
                if not books:
                    return
                key, size = max(
                    books,
                    key=lambda b: ("source" in b[0].lower(), b[1] <= 600000, b[1]),
                )
                path = folder / (pmc + ".xlsx")
                r = await client.get(base.S3 + quote(key))
                r.raise_for_status()
                if len(r.content) != size:
                    raise ValueError("size mismatch")
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    z.getinfo("xl/workbook.xml")
                    if sum(i.file_size for i in z.infolist()) > 512 * 1024**2:
                        raise ValueError("oversize archive")
                path.write_bytes(r.content)
                return dict(paper, key=key, size=size, sha256=digest(path))
            except (
                httpx.HTTPError,
                OSError,
                ValueError,
                ET.XMLSyntaxError,
                zipfile.BadZipFile,
                KeyError,
            ) as e:
                errors[pmc] = repr(e)

        groups = await asyncio.gather(*map(search, JOURNALS))
        cached = [
            base.read(f + ".json")["resultList"]["result"] for f in ("mixed", "nature")
        ]
        papers = {}
        for group in (groups, cached):
            for row in itertools.zip_longest(*group):
                for p in row:
                    if (
                        p
                        and p.get("pmcid")
                        and p["pmcid"] not in old
                        and p["isOpenAccess"] == "Y"
                        and "research-article" in p["pubType"]
                    ):
                        papers.setdefault(p["pmcid"], p)
        it = iter(papers.values())
        listed = 0
        while batch := list(itertools.islice(it, min(20, limit - len(selected)))):
            selected.extend(b for b in await asyncio.gather(*map(acquire, batch)) if b)
            listed += len(batch)
            save(
                "manifest.json",
                {
                    "books": selected,
                    "errors": errors,
                    "listed": listed,
                    "seconds": time.monotonic() - start,
                },
            )
            print(listed, len(selected), len(errors), flush=True)


SPECIAL = {
    42,
    123,
    1234,
    12345,
    123456,
    1234567,
    123456789,
    1337,
    31415,
    27182,
    9999,
    10000,
    4242,
    99999,
    111,
    222,
    333,
    777,
    888,
    999,
    *range(2015, 2027),
}
DATES = {
    int((dt.date(2020, 1, 1) + dt.timedelta(days=i)).strftime("%Y%m%d"))
    for i in range((dt.date(2027, 1, 1) - dt.date(2020, 1, 1)).days)
}
HOT = sorted({*range(475), *SPECIAL, 20251021})
SEEDS = HOT + sorted(({*range(2001), *SPECIAL} | DATES) - set(HOT))
METHODS = (
    *base.METHODS,
    "dxsm.random",
    "dxsm.standard_normal",
    "R.runif",
    "R.rnorm",
    "matlab.rand",
    "java.nextDouble",
    "java.nextGaussian",
    "cpp.uniform",
)
SIZES = (10, 12, 15, 20, 25, 30, 50, 100, 200)
# First 50 draws plus common offsets at the start of a second sample.
OFFSETS = np.array([*range(41), 50, 100, 200])
WIDTH = int(OFFSETS[-1]) + 10


def r_stream(seed, n, normal):
    from statistics import NormalDist

    # R's RNG_Init advances 50 times. The first of the next 625 words
    # is overwritten with mti=624 by FixupSeeds.
    for _ in range(51):
        seed = (69069 * seed + 1) & 0xFFFFFFFF
    key = []
    for _ in range(624):
        seed = (69069 * seed + 1) & 0xFFFFFFFF
        key.append(seed)
    mt = np.random.RandomState(0)
    mt.set_state(("MT19937", np.array(key, dtype="u4"), 624, 0, 0.0))
    u = mt.randint(0, 2**32, size=2 * n if normal else n, dtype="u4") * 2.0**-32
    u[u == 0] = 0.5 / (2**32 - 1)
    if not normal:
        return u
    # INVERSION uses two uniforms and Wichura AS 241 (NormalDist.inv_cdf).
    p = (np.floor(2**27 * u[::2]) + u[1::2]) / 2**27
    return np.fromiter(map(NormalDist().inv_cdf, p), float, n)


def java_stream(seed, n, normal):
    mask = (1 << 48) - 1
    state = (seed ^ 0x5DEECE66D) & mask

    def uniform():
        nonlocal state
        state = (state * 0x5DEECE66D + 11) & mask
        hi = state >> 22
        state = (state * 0x5DEECE66D + 11) & mask
        return ((hi << 27) + (state >> 21)) / 2**53

    if not normal:
        return np.fromiter((uniform() for _ in range(n)), float, n)
    values = []
    while len(values) < n:
        a, b = 2 * uniform() - 1, 2 * uniform() - 1
        q = a * a + b * b
        if 0 < q < 1:
            scale = math.sqrt(-2 * math.log(q) / q)
            values.extend((a * scale, b * scale))
    return np.array(values[:n])


def stream(method, seed, n):
    if method in base.METHODS:
        return base.stream(method, seed, n)
    if method.startswith("dxsm."):
        rng = np.random.Generator(np.random.PCG64DXSM(seed))
        return getattr(rng, method.split(".")[1])(n)
    if method.startswith("R."):
        return r_stream(seed, n, method == "R.rnorm")
    if method == "matlab.rand":
        return np.random.RandomState(seed or 5489).rand(n)
    if method.startswith("java."):
        return java_stream(seed, n, method == "java.nextGaussian")
    if method == "cpp.uniform":
        # libstdc++ generate_canonical<double,53> puts the first word low.
        words = np.random.RandomState(seed).randint(0, 2**32, 2 * n, dtype="u4")
        return np.minimum(
            words[1::2] * 2.0**-32 + words[::2] * 2.0**-64, np.nextafter(1.0, 0.0)
        )
    raise ValueError(method)


def build_method(method):
    return np.stack([stream(method, s, WIDTH) for s in SEEDS])


def lehmer(order):
    codes = np.zeros(order.shape[:-1], np.int32)
    for i, weight in enumerate(base.FACT[:-1]):
        codes += weight * (order[..., i + 1 :] < order[..., i, None]).sum(
            axis=-1, dtype=np.int32
        )
    return codes


def normalize(rows):
    centered = rows - rows.mean(axis=-1, keepdims=True)
    return centered / np.linalg.norm(centered, axis=-1, keepdims=True)


def line_fit(z, low, high):
    """Project the two-variable rounding LP onto slope, then recover intercept.

    For any slope s every low[i]-s*z[i] must be <= every high[j]-s*z[j].
    The tightest conflicting pair cuts the interval at each iteration. No
    solver tolerance, quadratic matrix, or least-squares acceptance criterion.
    """
    z = z.astype(np.longdouble)
    finite = np.flatnonzero(np.isfinite(low) & np.isfinite(high))
    if len(finite) < 2:
        return
    i = finite[z[finite].argmax()]
    j = finite[z[finite].argmin()]
    if z[i] == z[j]:
        return
    left = (low[i] - high[j]) / (z[i] - z[j])
    right = (high[i] - low[j]) / (z[i] - z[j])
    while left <= right:
        slope = (left + right) / 2
        a, b = low - slope * z, high - slope * z
        i, j = a.argmax(), b.argmin()
        if a[i] <= b[j]:
            return float((a[i] + b[j]) / 2), float(slope)
        delta = z[i] - z[j]
        if not delta:
            return
        bound = (low[i] - high[j]) / delta
        if delta > 0 and bound > left:
            left = bound
        elif delta < 0 and bound < right:
            right = bound
        else:
            return


def replay(z, fit):
    y = fit["mu"] + fit["sigma"] * z
    match fit["transform"]:
        case "clip":
            y = np.clip(y, fit["lo"], fit["hi"])
        case "exp":
            y = np.exp(y)
        case "square":
            y = y * y
        case "sqrt":
            y = np.sqrt(np.maximum(y, 0))
    return y


def verify(z, x, d, transforms, folded=False):
    """Invert rounded bins. Also require direct replay with exported parameters."""
    half = np.longdouble("0.5") * np.longdouble(10) ** (-d)
    center = x.astype(np.longdouble)
    a, b = center - half, center + half
    for transform in transforms:
        params = {}
        if transform == "affine":
            lo, hi = a, b
        elif transform == "clip":
            params = {"lo": float(x.min()), "hi": float(x.max())}
            lo = np.where(x == x.min(), -np.inf, a)
            hi = np.where(x == x.max(), np.inf, b)
        elif transform == "exp":
            lo = np.log(a, where=a > 0, out=np.full_like(a, -np.inf))
            hi = np.log(b)
        elif transform == "sqrt":
            lo, hi = np.where(a <= 0, -np.inf, a * a), b * b
        else:
            lo, hi = np.sqrt(np.maximum(a, 0)), np.sqrt(b)
        if folded:
            order = np.argsort(z)
            minimum = np.flatnonzero(x[order] == x.min())
            splits = range(max(1, int(minimum[0])), min(len(x), int(minimum[-1]) + 2))
        else:
            splits = (0,)
        for cut in splits:
            lower, upper = lo, hi
            if cut:
                # A linear argument changes sign at most once. By symmetry
                # take the negative branch on the left of the minimum.
                lower, upper = lo.copy(), hi.copy()
                neg = order[:cut]
                lower[neg], upper[neg] = -hi[neg], -lo[neg]
            line = line_fit(z, lower, upper)
            if line is None:
                continue
            mu, sigma = line
            fit = dict(transform=transform, mu=mu, sigma=sigma, decimals=d, **params)
            y = replay(z, fit)
            if (
                sigma
                and np.isfinite(y).all()
                and np.all(abs(y.astype(np.longdouble) - center) <= half)
                and np.array_equal(np.round(y, d), x)
            ):
                return fit


# In order of increasing draws, a squared affine function is valley shaped.
# Place largest output at either end, then second largest, etc. All 512 orders
# can be indexed using the same Lehmer table as monotone transformations.
VALLEYS = np.array(
    [
        [i for i in range(9, 0, -1) if mask & (1 << (i - 1))]
        + [0]
        + [i for i in range(1, 10) if not mask & (1 << (i - 1))]
        for mask in range(512)
    ],
    dtype=np.intp,
)


def orders(values):
    order = sorted(range(10), key=values.__getitem__)
    groups = [tuple(g) for _, g in itertools.groupby(order, key=values.__getitem__)]
    return np.array(
        [
            sum(parts, ())
            for parts in itertools.product(*(itertools.permutations(g) for g in groups))
        ],
        dtype=np.intp,
    )


def folded_filter(rows, x, half):
    """Necessary bound from linear interpolation between the extreme draws."""
    ii = np.arange(len(rows))
    i, j = rows.argmin(axis=1), rows.argmax(axis=1)
    l, r = rows[ii, i, None], rows[ii, j, None]
    t = (rows - l) / (r - l)
    low = np.sqrt(np.maximum(0, x - half))
    high = np.sqrt(x + half)
    a = -(1 - t) * high[i, None] + t * low[j, None]
    b = -(1 - t) * low[i, None] + t * high[j, None]
    tol = high.max() * 1e-13
    return np.all(
        ((a <= high + tol) & (b >= low - tol))
        | ((a <= -low + tol) & (b >= -high - tol)),
        axis=1,
    )


class SeedIndex:
    def __init__(self, workers=10):
        from scipy.spatial import cKDTree

        started = time.monotonic()
        self.draws = np.empty((len(METHODS) * len(SEEDS), WIDTH))
        with ProcessPoolExecutor(
            workers, mp_context=multiprocessing.get_context("fork")
        ) as pool:
            for i, block in enumerate(pool.map(build_method, METHODS)):
                self.draws[i * len(SEEDS) : (i + 1) * len(SEEDS)] = block
        self.hot = np.array(
            [i * len(SEEDS) + k for i in range(len(METHODS)) for k in range(len(HOT))]
        )
        self.sorted = {
            n: cKDTree(normalize(np.sort(self.draws[self.hot, :n], axis=1)))
            for n in SIZES
        }
        windows = np.lib.stride_tricks.sliding_window_view(self.draws, 10, axis=1)
        codes = np.empty((len(self.draws), len(OFFSETS)), np.int32)
        for i in range(0, len(self.draws), 2000):
            block = windows[i : i + 2000][:, OFFSETS]
            # Rank the values directly. Accumulate each inversion without
            # allocating a large array of sorted indices.
            target = codes[i : i + 2000]
            target.fill(0)
            for a, weight in enumerate(base.FACT[:-1]):
                for b in range(a + 1, 10):
                    target += (block[..., b] < block[..., a]) * np.int32(weight)
        self.entries = codes.ravel().argsort().astype(np.int32)
        self.starts = np.zeros(math.factorial(10) + 1, np.int32)
        np.cumsum(
            np.bincount(codes.ravel(), minlength=math.factorial(10)),
            out=self.starts[1:],
        )
        self.seconds = time.monotonic() - started

    def lookup(self, permutations):
        codes = lehmer(np.argsort(permutations, axis=-1))
        starts = self.starts[codes]
        lengths = self.starts[codes + 1] - starts
        offsets = np.repeat(starts - (lengths.cumsum() - lengths), lengths)
        return self.entries[offsets + np.arange(len(offsets))]

    def sorted_candidates(self, x, d):
        # ||normalize(x)-normalize(y)|| <= 2*||x-y||/||x-mean(x)||.
        # Centering is a contraction, so the rounding radius is sufficient.
        n = len(x)
        norm = np.linalg.norm(x - x.mean())
        if not np.isfinite(norm) or norm == 0:
            return
        radius = 10.0 ** (-d) * np.sqrt(n) / norm + 1e-12
        for sign in [1, -1]:
            target = normalize(np.sort(sign * x))
            positions = self.sorted[n].query_ball_point(target, radius)
            if not positions:
                continue
            # The endpoint interpolation error can be at most a full step.
            rows = self.sorted[n].data[positions]
            t = (rows - rows[:, :1]) / (rows[:, -1:] - rows[:, :1])
            y = np.sort(sign * x)
            tol = 10.0 ** (-d) + 1e-12 * max(1.0, abs(y).max())
            keep = (abs(y[0] + t * (y[-1] - y[0]) - y) <= tol).all(axis=1)
            for pos in np.asarray(positions)[keep]:
                yield int(self.hot[pos]), 0, False, sign

    def candidates(self, x, d, stats):
        # Select a diverse prefix window, expanding all permutations of tied
        # outputs. Six distinct observations cap this expansion at 120.
        end = min(40, len(x) - 10)
        best = 0
        for k in range(end + 1):
            count = len(set(x[k : k + 10]))
            if count > best:
                best, start = count, k
            if count == 10:
                break
        if best < 6:
            stats["low_diversity_prefix"] += 1
            return
        # Keep the original prefix for the extra offsets if informative.
        starts = [start]
        if start and len(set(x[:10])) >= 6:
            starts.append(0)
        for k in starts:
            sample = x[k : k + 10]
            rank = orders(sample)
            for folded in (False, True):
                if folded:
                    if x.min() < 0:
                        continue
                    permutations = rank[:, VALLEYS[1:-1]].reshape(-1, 10)
                else:
                    permutations = np.vstack([rank, rank[:, ::-1]])
                entries = self.lookup(permutations)
                idx, offsets = np.divmod(entries, len(OFFSETS))
                offsets = OFFSETS[offsets]
                keep = offsets >= k
                if k != 0:
                    keep &= offsets <= 40
                elif start != 0:
                    keep &= offsets > 40 - start
                idx, offsets = idx[keep], offsets[keep]
                if not len(idx):
                    continue
                if folded:
                    rows = self.draws[idx[:, None], offsets[:, None] + np.arange(10)]
                    keep = folded_filter(rows, sample, 0.5 * 10.0 ** (-d))
                    idx, offsets = idx[keep], offsets[keep]
                for row, offset in zip(idx, offsets):
                    yield int(row), int(offset) - k, folded, 0

    def match(self, x, d, stats):
        x = np.asarray(x, dtype=float)
        n = len(x)
        if n < 10 or len(set(x[:50])) < 6:
            return
        diff = np.diff(x)
        sorted_input = diff.min() >= 0 or diff.max() <= 0
        if sorted_input and n not in SIZES:
            return
        if sorted_input:
            stats["sorted_tested"] += 1
            candidates = self.sorted_candidates(x, d)
        else:
            stats["unsorted_tested"] += 1
            candidates = self.candidates(x, d, stats)
        transforms = ["affine"]
        if x.min() >= 0:
            transforms.extend(["exp", "square", "sqrt"])
        transforms.append("clip")
        found = set()
        for row, offset, folded, sign in candidates:
            if (row, offset) in found:
                continue
            method, seed = METHODS[row // len(SEEDS)], SEEDS[row % len(SEEDS)]
            stats["fit_candidates"] += 1
            z = self.draws[row, offset : offset + n]
            if sign:
                z = np.sort(z)
                if (diff.min() >= 0) != (sign > 0):
                    z = z[::-1]
            kinds = ["square"] if folded else (["affine"] if sign else transforms)
            if n > len(z):
                # The prefix is a necessary LP condition. Recreate a long
                # stream only if the indexed prefix is feasible.
                if not verify(z, x[: len(z)], d, kinds, folded):
                    continue
                z = stream(method, seed, offset + n)[offset:]
            fit = verify(z, x, d, kinds, folded)
            if fit:
                found.add((row, offset))
                sorting = (
                    ("ascending" if diff.min() >= 0 else "descending") if sign else None
                )
                yield dict(
                    method=method, seed=seed, offset=offset, n=n, sorting=sorting, **fit
                )


def self_test(index):
    references = [
        ("R.runif", 1, [0.26550866, 0.37212390, 0.57285336]),
        ("R.rnorm", 1, [-0.6264538, 0.1836433, -0.8356286]),
        ("R.runif", 42, [0.91480604, 0.93707541, 0.28613953]),
        ("R.rnorm", 42, [1.37095845, -0.56469817, 0.36312841]),
        ("matlab.rand", 0, [0.81472369, 0.90579194, 0.12698682]),
        (
            "java.nextDouble",
            42,
            [0.7275636800328681, 0.6832234717598454, 0.30871945533265976],
        ),
        (
            "java.nextGaussian",
            42,
            [1.1419053154730547, 0.9194079489827879, -0.9498666368908959],
        ),
        (
            "cpp.uniform",
            42,
            [0.79654298428784598, 0.18343478789336848, 0.77969099761266125],
        ),
    ]
    checks = []
    for method, seed, expected in references:
        actual = stream(method, seed, 3)
        error = float(abs(actual - expected).max())
        assert error < (1e-14 if method.startswith(("java", "cpp")) else 1e-7)
        checks.append(
            {
                "method": method,
                "seed": seed,
                "actual": actual.tolist(),
                "max_error": error,
            }
        )
    assert len(DATES) == 2557 and 20240229 in SEEDS and 20230229 not in SEEDS
    rng = np.random.default_rng(986118)
    stats, positives = Counter(), Counter()

    def plant(x, method, seed, offset, kind, sorting=None, decimals=4):
        x = np.round(x, decimals)
        hits = list(index.match(x, decimals, stats))
        target = (method, seed, offset, kind, sorting)
        assert target in [
            (h["method"], h["seed"], h["offset"], h["transform"], h["sorting"])
            for h in hits
        ], (target, hits, x)
        positives[
            sorting
            or (
                kind
                if kind != "affine"
                else "positive"
                if hits[0]["sigma"] > 0
                else "negative"
            )
        ] += 1
        k = rng.integers(len(x))
        x[k] += rng.choice([-1, 1]) * rng.uniform(0.01, 1.0)
        x = np.round(x, decimals)
        assert not list(index.match(x, decimals, stats)), (target, "corruption", k)
        control = np.round(rng.normal(20, 2, len(x)), decimals)
        if sorting:
            control = np.sort(control)
        assert not list(index.match(control, decimals, stats)), (target, "random")

    for method in METHODS:
        seed, offset = 20251021, 7
        z = stream(method, seed, offset + 45)[offset:]
        u = (z - z.mean()) / z.std()
        for kind, x in [
            ("affine", 12 + 3 * u),
            ("affine", 4 - 2 * u),
            ("exp", np.exp(0.6 + 0.3 * u)),
            ("clip", np.clip(4 + 2 * u, 2, 6)),
            ("square", (5 + u) ** 2),
            ("square", (0.3 + u) ** 2),
            ("sqrt", np.sqrt(np.maximum(0, 0.9 + u))),
        ]:
            plant(x, method, seed, offset, kind)
        for n in SIZES:
            y = np.sort(10 + 2 * stream(method, 42, n))
            plant(y, method, 42, 0, "affine", "ascending")
            plant(y[::-1], method, 42, 0, "affine", "descending")
    for seed, offset, mu, sigma, d in [
        (2025, 0, 0.5, 0.05, 5),
        (42, 200, 0.02, 0.006, 4),
    ]:
        z = stream("default.standard_normal", seed, 200 + offset)[offset:]
        plant(
            mu + sigma * z,
            "default.standard_normal",
            seed,
            offset,
            "affine",
            decimals=d,
        )
    return {
        "reference_checks": checks,
        "positives": positives.total(),
        "by_transform": positives,
        "corrupted_controls": positives.total(),
        "independent_controls": positives.total(),
        "false_positives": 0,
        "recall": 1,
        "stats": stats,
        "index_seconds": index.seconds,
    }


def columns(path, stats):
    """Numeric cells in worksheet order, including cached formula values."""
    with zipfile.ZipFile(path) as book:
        if sum(info.file_size for info in book.infolist()) > 512 * 1024**2:
            raise ValueError("oversize archive")

        def xml(part):
            return ET.fromstring(
                book.read(part), ET.XMLParser(resolve_entities=False, no_network=True)
            )

        rels = {
            r.get("Id"): posixpath.normpath(
                posixpath.join("xl", r.get("Target"))
            ).lstrip("/")
            for r in xml("xl/_rels/workbook.xml.rels")
            if r.get("Target")
        }
        for sheet in xml("xl/workbook.xml").findall("{*}sheets/{*}sheet"):
            part = rels[
                next(v for k, v in sheet.items() if ET.QName(k).localname == "id")
            ]
            if "/worksheets/" not in part:
                continue
            stats["sheets"] += 1
            data = defaultdict(list)
            for row in base.elements(book, part, "row"):
                for cell in row:
                    if cell.get("t", "n") != "n":
                        continue
                    raw = cell.findtext("{*}v")
                    if not raw:
                        continue
                    addr = base.ADDRESS.fullmatch(cell.get("r", ""))
                    if not addr:
                        continue
                    try:
                        v = float(raw)
                    except ValueError:
                        continue
                    if math.isfinite(v):
                        data[addr[1]].append((int(addr[2]), v))
            for col, values in data.items():
                stats["numeric_columns"] += 1
                stats["numeric_cells"] += len(values)
                if len(values) >= 10:
                    rows, x = zip(*values)
                    yield sheet.get("name"), col, rows, x


def scan_one(book):
    pmc = book["pmcid"]
    path = ROOT / book["path"]
    stats, hits = Counter(), []
    try:
        if digest(path) != book["sha256"]:
            raise ValueError("checksum mismatch")
        with np.errstate(all="ignore"):
            for sheet, col, rows, x in columns(path, stats):
                if len(set(x[:50])) < 6:
                    continue
                d = max(map(base.decimal_places, x))
                for h in INDEX.match(x, d, stats):
                    cells = f"{col}{rows[0]}:{col}{rows[-1]}"
                    hits.append(
                        dict(
                            sheet=sheet,
                            cells=cells,
                            distinct=len(set(x)),
                            contiguous=rows[-1] - rows[0] + 1 == len(rows),
                            **h,
                        )
                    )
        return {"pmcid": pmc, "stats": stats, "hits": hits}
    except Exception:  # noqa: BLE001 - isolate damaged workbooks and block incomplete logging
        import traceback

        return {"pmcid": pmc, "error": traceback.format_exc()}


def corpus():
    books = []
    for root, manifest in [
        (base.OUT, base.read("manifest.json")),
        (OUT, read("manifest.json")),
    ]:
        for b in manifest["books"]:
            path = (root / "books" / (b["pmcid"] + ".xlsx")).relative_to(ROOT)
            books.append(dict(b, path=str(path)))
    if len({b["pmcid"] for b in books}) != len(books):
        raise ValueError("repeated paper")
    return books


def scan(workers):
    global INDEX
    books = corpus()
    save("corpus.json", books)
    INDEX = SeedIndex(workers)
    print("Index", INDEX.seconds, flush=True)
    started = time.monotonic()
    stats = Counter()
    errors, hits = [], []
    with (
        ProcessPoolExecutor(
            workers, mp_context=multiprocessing.get_context("fork")
        ) as pool,
        (OUT / "results.jsonl").open("w") as f,
    ):
        tasks = [
            pool.submit(scan_one, b) for b in sorted(books, key=lambda b: -b["size"])
        ]
        for i, task in enumerate(as_completed(tasks), 1):
            result = task.result()
            print(json.dumps(result, allow_nan=False), file=f, flush=True)
            if "error" in result:
                errors.append(result)
                print(result, flush=True)
            else:
                stats.update(result["stats"])
                for hit in result["hits"]:
                    hits.append(dict(pmcid=result["pmcid"], **hit))

            if i % 25 == 0:
                print(i, round(time.monotonic() - started, 2), stats, flush=True)
    elapsed = time.monotonic() - started
    save("hits.json", hits)
    metrics = {
        "workbooks": len(books),
        "new_workbooks": len(read("manifest.json")["books"]),
        "journals": Counter(b["journalTitle"] for b in books),
        "workers": workers,
        "stats": stats,
        "errors": errors,
        "scan_seconds": elapsed,
        "index_seconds": INDEX.seconds,
        "ms_per_workbook": elapsed * 1000 / len(books),
        "seeds": len(SEEDS),
        "date_seeds": len(DATES),
        "streams": len(INDEX.draws),
        "methods": METHODS,
        "offsets": OFFSETS.tolist(),
        "windows": len(INDEX.entries),
        "sorted_seeds": len(HOT),
        "sorted_sizes": SIZES,
        "results_sha256": digest(OUT / "results.jsonl"),
        "corpus_sha256": digest(OUT / "corpus.json"),
        "hits_sha256": digest(OUT / "hits.json"),
        "raw_hits": len(hits),
    }
    save("summary.json", metrics)
    print(metrics)
    if errors:
        raise ValueError("incomplete scan")


def reproduce(h):
    offset, n = h["offset"], h["n"]
    z = stream(h["method"], h["seed"], offset + n)[offset:]
    y = replay(z, h)
    if h["sorting"]:
        y.sort()
        if h["sorting"] == "descending":
            y = y[::-1]
    return np.round(y, h["decimals"])


def holdout(x, d):
    """Try to disprove attribution of short sorted columns using unrelated draws.

    The endpoints constrain the line at every interior point to within one
    rounding step of the observed value. Confirm survivors with the full LP.
    """
    seed = 89413381
    rng = np.random.Generator(np.random.Philox(seed))
    n = len(x)
    x = np.sort(x)
    for i in range(100):
        z = np.sort(rng.standard_normal((10000, n)), axis=1)
        for rows in (z, -z[:, ::-1]):
            t = (rows - rows[:, :1]) / (rows[:, -1:] - rows[:, :1])
            possible = (abs(x[0] + t * (x[-1] - x[0]) - x) <= 10.0**-d + 1e-12).all(
                axis=1
            )
            for j in np.flatnonzero(possible):
                fit = verify(rows[j], x, d, ["affine"])
                if fit:
                    if rows is not z:
                        fit["sigma"] *= -1
                    assert np.array_equal(np.sort(np.round(replay(z[j], fit), d)), x)
                    return dict(
                        method="Philox.standard_normal",
                        seed=seed,
                        offset=i * 10000 * n + int(j) * n,
                        **fit,
                    )


def challenge():
    """Independently read every matched range and search for competing replays."""
    from openpyxl import load_workbook

    books = {b["pmcid"]: b for b in read("corpus.json")}
    groups = defaultdict(lambda: defaultdict(list))
    for hit in read("hits.json"):
        groups[hit["pmcid"]][hit["sheet"], hit["cells"]].append(hit)
    report = []
    for pmc, locations in groups.items():
        path = ROOT / books[pmc]["path"]
        if digest(path) != books[pmc]["sha256"]:
            raise ValueError(pmc)
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            for (sheet, cells), hits in locations.items():
                x = np.array(
                    [
                        c.value
                        for row in wb[sheet][cells]
                        for c in row
                        if c.data_type == "n" and isinstance(c.value, (float, int))
                    ]
                )
                if not all(np.array_equal(reproduce(h), x) for h in hits):
                    raise ValueError((pmc, sheet, cells))
                distinct = len(
                    {
                        (
                            h["method"].replace("matlab.rand", "legacy.rand")
                            if h["seed"]
                            else h["method"],
                            h["seed"],
                            h["offset"],
                        )
                        for h in hits
                    }
                )
                alt = None
                if distinct == 1 and hits[0]["sorting"]:
                    alt = holdout(x, hits[0]["decimals"])
                report.append(
                    {
                        "pmcid": pmc,
                        "sheet": sheet,
                        "cells": cells,
                        "n": len(x),
                        "fits": len(hits),
                        "streams": distinct,
                        "sorted": bool(hits[0]["sorting"]),
                        "holdout": alt,
                    }
                )
        finally:
            wb.close()
    save("challenge.json", report)
    print(
        "Verified ranges",
        len(report),
        "with alternatives",
        sum(x["streams"] > 1 or bool(x["holdout"]) for x in report),
    )


def log():
    """Log only reviewed, independently replayed matches without competing streams."""
    from tools import db
    from tools.ingest import fetch_pmc_paper

    metrics = read("summary.json")
    if metrics["errors"]:
        raise ValueError("Incomplete scan")
    for name, key in [
        ("corpus.json", "corpus_sha256"),
        ("results.jsonl", "results_sha256"),
        ("hits.json", "hits_sha256"),
    ]:
        if digest(OUT / name) != metrics[key]:
            raise ValueError("Sweep input or output changed")
    books = {b["pmcid"]: b for b in read("corpus.json")}
    reviewed = read("reviewed.json")
    if reviewed["hits_sha256"] != metrics["hits_sha256"]:
        raise ValueError("Review must cover current results")
    raw = read("hits.json")
    challenges = read("challenge.json")
    if sum(c["fits"] for c in challenges) != len(raw):
        raise ValueError("Incomplete challenge")

    def location(h):
        return h["pmcid"], h["sheet"], h["cells"]

    excluded = {location(r) for r in challenges if r["streams"] > 1 or r["holdout"]}
    unique = [h for h in raw if location(h) not in excluded]
    with db.db_session() as conn:
        if conn.execute(
            "SELECT id FROM sweep_runs WHERE scanner_name=? AND json_extract(metrics_json,'$.results_sha256')=?",
            (NAME, metrics["results_sha256"]),
        ).fetchone():
            raise ValueError("Sweep already logged")
        previous = {
            (
                pmc,
                h.get("sheet"),
                h.get("cells"),
                h.get("method"),
                h.get("seed"),
                h.get("offset"),
            )
            for pmc, evidence in conn.execute(
                "SELECT paper_id,evidence_json FROM scanner_hits WHERE detector_type='prng'"
            )
            if (h := json.loads(evidence))
        }

    def known(h):
        method = h["method"]
        if method == "default.standard_normal" and h["transform"] == "affine":
            method = "numpy.random.default_rng.normal"
        return (*location(h), method, h["seed"], h["offset"]) in previous or (
            *location(h),
            h["method"],
            h["seed"],
            h["offset"],
        ) in previous

    fresh = [h for h in unique if not known(h)]
    if fresh != reviewed["new_hits"]:
        raise ValueError("Review all previously unlogged, unambiguous matches first")
    reviewed_hits = [
        dict(h, **e) for h, e in zip(fresh, reviewed["evidence"], strict=True)
    ]
    followups = reviewed.get("followups", [])
    for h in followups:
        if known(h) or h["pmcid"] not in {item["pmcid"] for item in fresh}:
            raise ValueError("Follow-up must be new and linked to an indexed finding")
        if h["exact_matches"] != h["n"] or h["post_rounding_max_abs_error"] != 0:
            raise ValueError("Incomplete follow-up replay")
    reviewed_hits.extend(followups)
    for pmc in sorted({h["pmcid"] for h in fresh} - {p[0] for p in previous}):
        fetch_pmc_paper(pmc)
    tests = read("tests.json")
    metrics.update(
        matched_ranges=len(challenges),
        ambiguous_ranges=len(excluded),
        holdout_collisions=sum(bool(r["holdout"]) for r in challenges),
        previously_logged=len(unique) - len(fresh),
        indexed_new_hits=len(fresh),
        post_hoc_followups=len(followups),
        new_hits=len(reviewed_hits),
        validation={
            k: tests[k]
            for k in (
                "positives",
                "recall",
                "corrupted_controls",
                "independent_controls",
                "false_positives",
            )
        },
        review=reviewed["notes"],
    )
    n = len(books)
    sid = db.log_sweep_run(
        scanner_name=NAME,
        corpus_description="PMC OA XLSX, one per paper. 350 cached and additional latest-version supplements across nine journals. See prng_v2/corpus.json.",
        papers_scanned=n,
        items_scanned=n,
        raw_hits=len(raw),
        high_precision_hits=len(reviewed_hits),
        duration_sec=metrics["scan_seconds"] + metrics["index_seconds"],
        metrics=metrics,
    )
    bid = db.add_detector_benchmark(
        detector_name=NAME,
        stage="workbook_scan",
        papers_evaluated=n,
        items_evaluated=n,
        total_seconds=metrics["scan_seconds"],
        raw_hits=len(raw),
        verified_hits=len(unique),
        aux_dependencies=["numpy", "scipy", "lxml"],
        notes=f"Sweep {sid}. Wall time excludes retrieval, index build and independent replay. Raw counts are fitted streams. {len(unique) - len(fresh)} known ranges, {len(fresh)} new. Excludes {len(followups)} separately reviewed follow-up(s).",
    )
    ids = []
    for h in reviewed_hits:
        b = books[h["pmcid"]]
        ids.append(
            db.add_scanner_hit(
                scanner_name=NAME,
                detector_type="prng",
                paper_id=h["pmcid"],
                sweep_id=sid,
                title=b["title"],
                doi=b.get("doi"),
                journal=b["journalTitle"],
                year=int(b["pubYear"]),
                summary=h["summary"],
                evidence=dict(h, sha256=b["sha256"], url=base.S3 + quote(b["key"])),
            )
        )
    receipt = {"sweep_id": sid, "benchmark_id": bid, "hit_ids": ids, "metrics": metrics}
    save("receipt.json", receipt)
    print(sid, bid, ids)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["fetch", "test", "scan", "challenge", "log"])
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--workers", type=int, default=10)
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    if args.mode == "fetch":
        asyncio.run(fetch(args.limit))
    elif args.mode == "test":
        report = self_test(SeedIndex(args.workers))
        save("tests.json", report)
        print(report)
    elif args.mode == "scan":
        scan(args.workers)
        challenge()
    elif args.mode == "challenge":
        challenge()
    else:
        log()
