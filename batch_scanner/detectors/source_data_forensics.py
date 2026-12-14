"""Screen labeled workbook columns. Stream each sheet twice for formula and cached values."""

import csv
import math
import re
import zipfile
from collections import defaultdict
from functools import cache
from itertools import islice

import numpy as np
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from scipy.special import ndtri

SUMMARY = re.compile(
    r"\b(mean|avg|average|sd|sem|stdev|se|median|sum|total|ratio|normalized|fold|time|index|id|date|dose|concentration)\b",
    re.IGNORECASE,
)
INTERVAL = re.compile(
    r"\b(ci|lci|uci|lower|upper|lo|hi|min|max|iqr|est|estimate|diff|margin|bound|confidence interval)\b",
    re.IGNORECASE,
)
REP = re.compile(r"\b(?:raw|rep(?:licate)?|sample|r)\s*[-#]?\s*\d+\b", re.IGNORECASE)


ID_HEADER = re.compile(
    r"(?i)^(?:(?:sample|tumou?r|patient|subject|gene|specimen|participant|case)\s*(?:id|identifier|name)?|id)$"
)
NUMBERED = re.compile(r"#\s*\d+")
MASTER = re.compile(r"(?i)\b(?:summary|master)\b")
STRONG = {
    "exact_midpoint",
    "raw_replicate_formula",
    "seeded_stream",
    "duplicate_column",
    "duplicate_replicate_row",
}


def normalized(value):
    return re.sub(r"[\W_]+", " ", str(value).casefold()).strip()


def same_samples(left, right):
    # Compare IDs aligned to the actual numeric observations, including gaps.
    matches = {a for a, b in zip(left, right) if a and a == b}
    return len(matches) >= 0.7 * len(left)


def precise_series(x, label):
    # Numbered replicates often use significant figures. Values above ten
    # may have just one decimal place in an otherwise precise series.
    precise = np.count_nonzero(abs(x - x.round(1)) > 1e-8)
    return precise >= 8 or (
        NUMBERED.fullmatch(label)
        and len(x) >= 10
        and precise >= 4
        and np.count_nonzero(abs(x - x.round()) > 1e-8) >= 8
    )


def r_draws(seed):
    # R MT initialization and INVERSION, as in the existing prng_v2 scanner.
    for _ in range(51):
        seed = (69069 * seed + 1) & 0xFFFFFFFF
    key = []
    for _ in range(624):
        seed = (69069 * seed + 1) & 0xFFFFFFFF
        key.append(seed)
    mt = np.random.RandomState(0)
    mt.set_state(("MT19937", np.array(key, "u4"), 624, 0, 0.0))
    u = mt.randint(0, 2**32, 16, dtype="u4") * 2.0**-32
    u[u == 0] = 0.5 / (2**32 - 1)
    return u[:8], ndtri((np.floor(2**27 * u[::2]) + u[1::2]) / 2**27)


@cache
def ziggurat():
    x = np.zeros(257)
    x[255:] = 3.654152885361009, 3.91075795952492
    for i in range(254, 0, -1):
        a = x[i + 1]
        x[i] = math.sqrt(-2 * math.log(0.004928673233974655 / a + math.exp(-a * a / 2)))
    return x, np.exp(-x * x / 2)


def matlab_normal(seed):
    # Twister state zero in MATLAB maps to the MT reference seed.
    mt = np.random.RandomState(seed or 5489)
    x, density = ziggurat()
    words = iter(mt.randint(0, 2**32, 128, dtype="u4").tolist())

    def uniform():
        return ((next(words) >> 5) * 2**26 + (next(words) >> 6)) * 2.0**-53

    out = []
    while len(out) < 8:
        a, b = next(words), next(words)
        i = (b >> 24) + 1
        v = (((a >> 3) * 2**24 + (b & 0xFFFFFF)) * 2.0**-52 - 1) * x[i]
        if abs(v) >= x[i - 1]:
            if i == 256:
                while True:
                    t = -math.log(uniform()) / x[255]
                    if -2 * math.log(uniform()) >= t * t:
                        v = math.copysign(x[255] + t, v)
                        break
            elif density[i] + uniform() * (density[i - 1] - density[i]) >= math.exp(
                -0.5 * v * v
            ):
                continue
        out.append(v)
    return np.array(out)


@cache
def seeds():
    # Same uniform stream for MATLAB rand and numpy RandomState except seed zero.
    index = defaultdict(list)
    for seed in range(5001):
        old = np.random.RandomState(seed)
        new = np.random.default_rng(seed)
        streams = {
            "numpy/MATLAB uniform" if seed else "numpy uniform": old.random(8),
            "numpy Generator uniform": new.random(8),
            "MATLAB normal": matlab_normal(seed),
        }
        old.seed(seed)
        streams["numpy normal"] = old.standard_normal(8)
        streams["numpy Generator normal"] = np.random.default_rng(seed).standard_normal(
            8
        )
        streams["R uniform"], streams["R normal"] = r_draws(seed)
        if not seed:
            streams["MATLAB uniform"] = np.random.RandomState(5489).rand(8)
        for method, x in streams.items():
            index[round(float(x[0]), 8)].append((method, seed, x))
    return index


def sheets(path):
    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            yield path.name, csv.reader(f), None
        return
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 256 << 20:
            raise ValueError("oversize workbook")
    books = [
        load_workbook(path, read_only=True, data_only=b, keep_links=False)
        for b in (False, True)
    ]
    try:
        for raw, values in zip(*books):
            yield raw.title, raw.values, values.values
    finally:
        for b in books:
            b.close()


def scan(path):
    hits = []
    seen = defaultdict(list)
    replicate_rows = {}

    def add(rule, **details):
        hits.append(
            dict(
                rule=rule,
                asset=path.name,
                module="source_data",
                score=0.97 if rule in STRONG else 0.95,
                **details,
            )
        )

    for sheet, rows, cached in sheets(path):
        labels = {}
        summaries = set()
        id_column = None
        ids = {}
        master = bool(MASTER.search(normalized(sheet)))
        formulas = defaultdict(list)
        data = defaultdict(dict)
        count = 0
        last_cached = 0
        previous = ()
        block = None
        for r, raw in enumerate(rows, 1):
            numbered = []
            if r <= 10 and raw and isinstance(raw[0], str):
                master |= bool(MASTER.search(normalized(raw[0])))
            if id_column is None and r <= 20:
                id_column = next(
                    (
                        j
                        for j, v in enumerate(raw, 1)
                        if isinstance(v, str) and ID_HEADER.fullmatch(normalized(v))
                    ),
                    None,
                )
            for j, v in enumerate(raw, 1):
                if v is None:
                    continue
                if isinstance(v, str) and NUMBERED.fullmatch(v.strip()):
                    numbered.append(j)
                count += 1
                if count > 15_000_000:
                    raise ValueError("sheet limit")
                value = v
                if isinstance(v, str) and v.startswith("="):
                    formulas[j].append(r)
                    # Cached and raw rows differ only where Excel stored a
                    # formula. Consume the cached iterator up to that row.
                    if cached is None:
                        continue
                    if r != last_cached:
                        saved = next(islice(cached, r - last_cached - 1, None))
                        last_cached = r
                    value = saved[j - 1]
                if (
                    j == (id_column or 1)
                    and value is not None
                    and (id_column or isinstance(value, (str, int)))
                ):
                    ids[r] = str(value).strip().casefold()
                try:
                    num = float(value)
                except (TypeError, ValueError):
                    if (
                        not data[j]
                        and isinstance(v, str)
                        and not v.startswith("=")
                        and v.strip()
                    ):
                        labels[j] = v.strip()[:100].replace("_", " ")
                        if SUMMARY.search(labels[j]) or INTERVAL.search(labels[j]):
                            summaries.add(j)
                    continue
                if math.isfinite(num):
                    data[j][r] = num

            # A gene above the row label and #1, #2, ... across columns
            # identify a horizontal block. Keep missing positions in the key.
            if len(numbered) >= 8 and 1 < numbered[0] <= len(previous) + 1:
                gene = previous[numbered[0] - 2]
                block = (
                    (gene.strip(), numbered)
                    if isinstance(gene, str) and gene.strip()
                    else None
                )
            elif block:
                gene, columns = block
                points = tuple((j, data[j][r]) for j in columns if r in data[j])
                if not points:
                    block = None
                elif (
                    len({v for _, v in points}) >= 8
                    and sum(abs(v - round(v, 1)) > 1e-8 for _, v in points) >= 8
                ):
                    label = raw[columns[0] - 2]
                    ref_row = [sheet, r, gene[:100], str(label or "")[:100]]
                    other = replicate_rows.setdefault(points, ref_row)
                    if normalized(other[2]) != normalized(ref_row[2]):
                        add(
                            "duplicate_replicate_row",
                            a=other,
                            b=ref_row,
                            n=len(points),
                            columns=[get_column_letter(j) for j, _ in points],
                        )
            previous = raw

        def ref(j, sheet=sheet, labels=labels):
            return [sheet, get_column_letter(j), labels.get(j, "")]

        for j, idx in formulas.items():
            if REP.search(labels.get(j, "")) and not SUMMARY.search(labels[j]):
                add(
                    "raw_replicate_formula",
                    column=ref(j),
                    rows=idx[:10],
                    count=len(idx),
                )
        for j, col in sorted(data.items()):
            label = labels.get(j, "")
            if j == id_column or SUMMARY.search(label):
                continue
            x = np.array(list(col.values()))
            if len(x) >= 8 and len(np.unique(x)) >= 8:
                for method, seed, draws in seeds().get(round(float(x[0]), 8), []):
                    if np.allclose(x[:8], draws, rtol=0, atol=1e-12):
                        add(
                            "seeded_stream",
                            column=ref(j),
                            method=method,
                            seed=seed,
                            rows=list(col)[:8],
                        )
                # Index by the shape of eight spaced measurements, then verify
                # the complete series. Exclude linear ramps and integer axes.
                if precise_series(x, label) and np.std(np.diff(x)) > 1e-7:
                    z = x[np.linspace(0, len(x) - 1, 8, dtype=int)] - x[0]
                    key = (len(x), tuple(np.round(z / (abs(z).max() or 1), 7)))
                    samples = tuple(ids.get(row) for row in col)
                    for other, y, other_samples, other_master in seen[key]:
                        if other[0] == sheet and (
                            not label or not other[2] or label == other[2]
                        ):
                            continue
                        delta = x[0] - y[0]
                        factor = x[np.argmax(abs(y))] / y[np.argmax(abs(y))]
                        if np.allclose(x, y + delta, atol=1e-10, rtol=1e-12):
                            rule = (
                                "duplicate_column"
                                if abs(delta) < 1e-10
                                else "additive_offset"
                            )
                            if (
                                rule == "duplicate_column"
                                and other[0] != sheet
                                and (
                                    master
                                    or other_master
                                    or (
                                        label
                                        and normalized(label) == normalized(other[2])
                                    )
                                )
                                and same_samples(samples, other_samples)
                            ):
                                continue
                            add(rule, a=other, b=ref(j), n=len(x), delta=delta)
                        elif np.allclose(x, y * factor, rtol=1e-12, atol=1e-10):
                            add(
                                "multiplicative_offset",
                                a=other,
                                b=ref(j),
                                n=len(x),
                                factor=factor,
                            )
                    seen[key].append((ref(j), x, samples, master))
            if j < 3 or summaries.intersection((j - 2, j - 1, j)):
                continue
            a, b = data.get(j - 2, {}), data.get(j - 1, {})
            idx = sorted(col.keys() & a.keys() & b.keys())
            if (
                len(idx) >= 6
                # Consistently ordered endpoints around a center are an
                # interval unless explicitly identified as raw replicates.
                and (
                    all(REP.search(labels.get(k, "")) for k in (j - 2, j - 1, j))
                    or (any(a[i] < b[i] for i in idx) and any(a[i] > b[i] for i in idx))
                )
                and len({a[i] - b[i] for i in idx}) >= 4
                and all(abs(col[i] - (a[i] + b[i]) / 2) < 1e-4 for i in idx)
            ):
                add("exact_midpoint", column=ref(j), rows=idx[:10], n=len(idx))
    return hits
