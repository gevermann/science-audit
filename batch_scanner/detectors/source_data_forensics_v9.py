"""Shadow workbook evidence. All coordinates are one-based and inclusive."""

import hashlib
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from openpyxl.utils import get_column_letter, range_boundaries

from . import source_data_forensics as sdf
from . import source_data_forensics_v8 as v8

V9_RULES = {
    "fractional_carryover",
    "offset_modes",
    "zero_clipped_offset",
    "keyed_offset_pool",
    "rezeroed_windows",
    "replicate_equals_mean",
    "short_period_tile",
    "arithmetic_grid",
    "keyboard_step_runs",
}
EXCLUDE = re.compile(
    r"\b(?:x|y|schedule\w*|day|hour|minute|second|pooled?|summary|log\w*|dilution|serial|sorted)\b",
    re.IGNORECASE,
)
WINDOW = re.compile(r"window|sliding|rolling|moving average", re.IGNORECASE)
SUFFIX = tuple("01234567890123"[j : j + 5] for j in range(10))
LOG = logging.getLogger(__name__)


@dataclass(eq=False)
class Segment:
    sheet: str
    orientation: str
    index: int
    start: int
    label: str
    x: np.ndarray
    q: float
    ids: tuple = ()

    @property
    def ref(self):
        return [
            self.sheet,
            self.orientation,
            self.index,
            self.start,
            self.start + len(self.x) - 1,
            self.label,
        ]


def runs(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def compare(a, b, emit):
    x, y = a.x, b.x
    d = y - x
    n = len(d)
    if n < 8 or not np.any(abs(d) > 1e-9):
        return
    integral = abs(d - np.rint(d)) < 1e-9
    if (
        integral.mean() >= 0.95
        and np.unique(np.rint(d[integral])).size >= 3
        and np.unique((x % 1).round(6)).size >= 0.8 * n
        and (abs(d) > 1e-7).mean() >= 0.6
    ):
        emit("fractional_carryover", a, b=b.ref, n=n, matched=int(integral.sum()))
    if n < 20:
        return
    for source, target in ((a, b), (b, a)):
        pos = target.x > 0
        if pos.sum() >= 20 and (target.x == 0).sum() >= 3:
            shift = float(np.median((target.x - source.x)[pos]))
            if shift < 0 and np.max(
                abs(target.x - np.maximum(0, source.x + shift))
            ) < min(1e-10, 1e-10 * np.ptp(target.x)):
                emit(
                    "zero_clipped_offset",
                    source,
                    b=target.ref,
                    n=n,
                    delta=shift,
                    positive=int(pos.sum()),
                    clipped=int((~pos).sum()),
                )
    q = max(a.q, b.q)
    if (
        min(np.unique(x).size, np.unique(y).size) < 5
        or min(np.ptp(x), np.ptp(y)) < 6 * q
    ):
        return
    # Require multiple resolved modes. A single shift belongs to v8.
    vals, counts = np.unique(d.round(9), return_counts=True)
    if len(vals) > 6 + 0.1 * n:
        return
    modes = []
    for value, count in zip(vals, counts):
        if abs(value) < 1e-10:
            continue
        if modes and value - modes[-1][0] <= q + 1e-12:
            modes[-1][1] += int(count)
        else:
            modes.append([float(value), int(count)])
    top = sorted(modes, key=lambda m: -m[1])[:3]
    if len(top) >= 2 and top[1][1] >= 2 and sum(c for _, c in top) >= 0.9 * n:
        replay = (x + d.round(8)) == y
        emit(
            "offset_modes",
            a,
            b=b.ref,
            n=n,
            modes=top,
            q=q,
            float64_replay=int(replay.sum()),
            unrounded_replay=int((replay & (y != y.round(8))).sum()),
        )


def period(x, lo, hi, error=False):
    for k in range(lo, hi + 1):
        width = max(2 * k, 0 if error else 16)
        if len(x) < k + width:
            continue
        for l, r in runs(x[k:] == x[:-k]):
            if r - l < width:
                continue
            cycle = x[l : l + k]
            if len(np.unique(cycle)) < (2 if error else 4):
                continue
            # A dilution may begin at any phase within the cycle.
            if any(
                k % p == 0 and np.array_equal(cycle[p:], cycle[:-p])
                for p in range(1, k // 2 + 1)
            ):
                continue
            if not error and np.all(cycle > 0):
                ratios = np.diff(np.log(np.roll(cycle, -int(cycle.argmin()))))
                if np.all(ratios > 0) and np.ptp(ratios) < 1e-6:
                    continue
                ratios = np.diff(np.log(np.roll(cycle, -int(cycle.argmax()))))
                if np.all(ratios < 0) and np.ptp(ratios) < 1e-6:
                    continue
            return [k, int(l), int(r + k)]


def single(a, matrix, labels, emit):
    x = a.x
    i = a.index - 1
    l = a.start - 1
    siblings = matrix[:, l : l + len(x)]
    if tile := period(x, 4, 12):
        bars = []
        for j in range(max(i - 2, 0), min(i + 3, len(matrix))):
            if sdf.SD_HEADER.search(labels.get(j, "")) and (
                p := period(siblings[j], 2, 6, True)
            ):
                bars.append([j + 1, p])
        emit("short_period_tile", a, tile=tile, error_periods=bars)
    if (
        len(x) >= 30
        and np.unique(x).size >= 0.7 * len(x)
        and max(abs(x * 1000 - np.rint(x * 1000))) < 1e-7
    ):
        residues = np.rint(x * 1000) % 100
        if np.unique(residues).size >= 15:
            for k in range(2, 13):
                diff = (residues[k:] - residues[:-k]) % 100
                mode, count = Counter(diff).most_common(1)[0]
                if count >= 0.8 * len(diff):
                    emit("arithmetic_grid", a, lag=k, residue=int(mode), matches=count)
                    break
    if len(x) >= 20:
        w = sliding_window_view(np.diff(x), 4)
        mask = (np.ptp(w, axis=1) <= a.q + 1e-10) & (abs(w.mean(1)) > 2 * a.q)
        cells = np.count_nonzero(np.convolve(mask, np.ones(5)))
        if cells >= 20:
            for j in range(max(0, i - 6), min(i + 7, len(matrix))):
                if i == j or excluded(labels.get(j, "")):
                    continue
                suffix = [
                    l + t + 1
                    for t, v in enumerate(siblings[j])
                    if np.isfinite(v)
                    and str(abs(round(v * 1e6))).zfill(6).endswith(SUFFIX)
                ]
                if len(suffix) >= 3:
                    emit(
                        "keyboard_step_runs",
                        a,
                        sibling=j + 1,
                        suffix_positions=suffix[:12],
                        step_cells=int(cells),
                    )
                    break


def windows(group, emit):
    for a in group:
        if a.x[0] != 0 or WINDOW.search(a.sheet + " " + a.label):
            continue
        tol = min(1e-9, 1e-10 * np.ptp(a.x))
        matches = {}
        for b in group:
            if b is a or b.x[0] != 0 or WINDOW.search(b.label):
                continue
            for k in range(1, min(32, len(a.x) // 10) + 1):
                if np.max(abs(b.x[:-k] - (a.x[k:] - a.x[k]))) < tol:
                    matches.setdefault(k, b)
                    break
        for k, h in combinations(sorted(matches), 2):
            # Later window also has to reproduce the earlier window's unseen tail.
            b, c = matches[k], matches[h]
            if np.max(abs(c.x[: k - h] - (b.x[h - k :] - b.x[h - k]))) < tol:
                emit("rezeroed_windows", a, lags=[k, h], siblings=[b.ref, c.ref])
                break


def excluded(label):
    return bool(
        sdf.SUMMARY.search(label)
        or v8.AXIS.search(label)
        or EXCLUDE.search(label)
        or v8.Paper.disclosed(label)
    )


def means(a, matrix, labels, usage, emit):
    i = a.index - 1
    l = a.start - 1
    for width in range(3, 6):
        block = matrix[i : i + width, l : l + len(a.x)]
        if len(block) < width:
            break
        names = [labels.get(j, "") for j in range(i, i + width)]
        if any(map(excluded, names)):
            break
        labeled = all(
            sdf.REP.search(name) or re.fullmatch(r"#?\d+", name) for name in names
        )
        included = usage.get((a.orientation, i, i + width - 1), set())
        if not labeled and len(included) < 8:
            continue
        valid = np.isfinite(block).all(axis=0)
        if valid.sum() < 8:
            continue
        target = block[-1]
        q = v8._precision(target[valid])
        spread = np.ptp(block[:-1], axis=0)
        ok = (
            valid
            & (spread > 1e-9)
            & (abs(target - block[:-1].mean(0)) <= 0.5 * q + 1e-10)
        )
        if not labeled:
            ok &= np.array([l + t in included for t in range(len(target))])
        for left, right in runs(ok):
            if right - left >= 8:
                emit(
                    "replicate_equals_mean",
                    a,
                    width=width,
                    positions=[int(l + left + 1), int(l + right)],
                    q=q,
                    labels=names,
                    downstream=len(included),
                )
                break


def formulas_into(matrix, formulas):
    """openpyxl translates shared formulas on read. Resolve uncached local averages."""
    usage = defaultdict(set)
    for (j, _), items in formulas.items():
        if j > 64:
            continue
        for r, expr in items:
            if r > len(matrix):
                continue
            match = re.fullmatch(
                r"=\s*(AVERAGE|STDEV(?:\.S)?|SUM)\s*\(\s*([A-Z]{1,3}\d{1,4}:[A-Z]{1,3}\d{1,4})\s*\)",
                expr.upper().replace("$", ""),
            )
            if not match:
                continue
            c, t, d, u = range_boundaries(match[2])
            if not (1 <= c <= d <= matrix.shape[1] and 1 <= t <= u <= len(matrix)):
                continue
            if t == u and 1 <= d - c <= 4:
                usage["column", c - 1, d - 1].add(t - 1)
            elif c == d and 1 <= u - t <= 4:
                usage["row", t - 1, u - 1].add(c - 1)
            else:
                continue
            if match[1] == "AVERAGE" and np.isnan(matrix[r - 1, j - 1]):
                matrix[r - 1, j - 1] = matrix[t - 1 : u, c - 1 : d].mean()
    return usage


def aligned(a, b):
    if (
        not a.ids
        or not b.ids
        or len(set(a.ids)) != len(a.ids)
        or len(set(b.ids)) != len(b.ids)
    ):
        return
    lookup = {key: i for i, key in enumerate(b.ids)}
    pairs = [(i, lookup[key]) for i, key in enumerate(a.ids) if key in lookup]
    if len(pairs) >= 4:
        return np.array(pairs).T


def pooled(segments, emit):
    pools = defaultdict(list)
    siblings = defaultdict(list)
    previous = defaultdict(list)
    for a in segments:
        siblings[a.sheet, a.start, len(a.x)].append(a)
    for b in segments:
        for a in previous[b.index][-80:]:
            if a.sheet == b.sheet:
                continue
            joined = aligned(a, b)
            if joined is not None:
                i, j = joined
                key = "unique_ids"
            else:
                if len(a.x) != len(b.x):
                    continue
                left = siblings[a.sheet, a.start, len(a.x)]
                right = siblings[b.sheet, b.start, len(b.x)]
                witness = next(
                    (
                        (u, v)
                        for u in left
                        if u is not a
                        for v in right
                        if v is not b
                        and u.index == v.index
                        and np.array_equal(u.x, v.x)
                    ),
                    None,
                )
                if not witness:
                    continue
                key = [s.ref for s in witness]
                i = j = np.arange(len(a.x))
            delta = b.x[j] - a.x[i]
            # ID joins can legitimately permute the second sheet.
            cuts = np.flatnonzero((np.diff(i) != 1) | (abs(np.diff(delta)) > 1e-9)) + 1
            for block in np.split(np.arange(len(i)), cuts):
                if len(block) < 4:
                    continue
                d = delta[block[0]]
                if abs(d) < 1e-9 or np.max(abs(delta[block] - d)) > 1e-9:
                    continue
                pool = pools[a.sheet, b.sheet, a.index, b.index, round(float(d), 9)]
                rows_a = set(i[block] + a.start)
                rows_b = set(j[block] + b.start)
                if any(rows_a & u or rows_b & v for u, v, _ in pool):
                    continue
                pool.append(
                    (
                        rows_a,
                        rows_b,
                        {
                            "a": a.ref,
                            "b": b.ref,
                            "key": key,
                            "rows_a": (i[block] + a.start).tolist(),
                            "rows_b": (j[block] + b.start).tolist(),
                        },
                    )
                )
        previous[b.index].append(b)
    for (*_, delta), blocks in pools.items():
        n = sum(len(u) for u, _, _ in blocks)
        if len(blocks) >= 2 and n >= 20:
            emit(
                "keyed_offset_pool",
                None,
                delta=delta,
                n=n,
                blocks=[item for _, _, item in blocks[:10]],
            )


def seed_hints(paths):
    hints = []
    remaining = 8 << 20
    for path in paths:
        if path.stat().st_size > remaining:
            continue
        raw = path.read_bytes()
        remaining -= len(raw)
        text = re.sub(r"<[^>]*>", " ", raw.decode(errors="replace"))
        for token in re.findall(
            r"\b(?:set\.seed|seed|random_state|default_rng)\s*(?:(?:was\s+)?(?:set\s+)?(?:to|of|is)\s+|[=:(]\s*)?(\d{1,10})\b",
            text,
            re.IGNORECASE,
        ):
            seed = int(token)
            if seed < 2**32 and seed not in hints:
                hints.append(seed)
            if len(hints) == 16:
                return hints
    return hints


def replay(y, z, q, floor=None):
    """Intersect all lower/upper intercept constraints, including one-sided floors."""
    slack = 1e-13 * max(1.0, float(np.max(abs(y))))
    tol = q / 2 + slack
    good = np.ones(len(y), bool) if floor is None else y > floor
    if good.sum() < 6 or np.ptp(y[good]) <= q:
        return
    lo, hi = -np.inf, np.inf
    for i in np.flatnonzero(good):
        dz = z[i] - z
        dy = y[i] - y - 2 * tol
        if np.any((dz == 0) & (dy > 0)):
            return
        slopes = dy[dz != 0] / dz[dz != 0]
        signs = dz[dz != 0] > 0
        lo = max(lo, slopes[signs].max(initial=-np.inf))
        hi = min(hi, slopes[~signs].min(initial=np.inf))
        if lo > hi:
            return
    if not math.isfinite(lo + hi):
        return
    slope = float((lo + hi) / 2)
    intercepts = y - slope * z
    loc = float((max(intercepts[good]) + min(intercepts)) / 2)
    pred = loc + slope * z
    if floor is not None:
        pred = np.maximum(pred, floor)
    if np.max(abs(pred - y)) <= tol + slack:
        return {"loc": loc, "scale": slope, "q": q, "floor": floor, "n": len(y)}


def ols(target, predictors, z):
    if not 1 <= len(predictors) <= 5 or len(target.x) < 24:
        return
    columns = []
    for p in predictors:
        match = aligned(target, p)
        if match is None or len(match[0]) != len(target.x):
            return
        columns.append(p.x[match[1]])
    X = np.column_stack([*columns, z, np.ones(len(z))])
    split = 2 * len(z) // 3
    y = target.x
    beta, _, rank, _ = np.linalg.lstsq(X[:split], y[:split], rcond=None)
    if rank < X.shape[1] or abs(beta[-2]) < target.q:
        return
    for coef in [*(beta.round(k) for k in range(7)), beta]:
        if coef[-2] and np.max(abs(X @ coef - y)) <= target.q / 2 + 1e-9:
            return {
                "coefficients": coef.tolist(),
                "predictors": [p.ref for p in predictors],
                "held_out": len(y) - split,
                "n": len(y),
            }


def peaks(a, z):
    """Screen nonoverlapping local starts, then verify the longest feasible prefix."""
    x = a.x
    if len(x) < 8:
        return
    w = min(16, len(x))
    windows_x = sliding_window_view(x, w)
    centered = windows_x - windows_x.mean(axis=1, keepdims=True)
    u = z[:w] - z[:w].mean()
    corr = abs(centered @ u) / np.maximum(
        1e-30, np.linalg.norm(centered, axis=1) * np.linalg.norm(u)
    )
    end = 0
    for start in np.flatnonzero(corr >= 0.945)[:32]:
        if start < end:
            continue
        y = x[start:]
        floor = float(y.min()) if (y == y.min()).sum() >= 2 else None
        # A high-correlation lead may have a single transcription exception.
        # Nominate one coordinate on the prefix, then verify every retained row.
        outlier = None
        if len(y) >= 40 and not replay(y[:w], z[:w], a.q, floor):
            good = np.ones(w, bool) if floor is None else y[:w] > floor
            if good.sum() < 6:
                continue
            slope, loc = np.polyfit(z[:w][good], y[:w][good], 1)
            pred = slope * z[:w] + loc
            if floor is not None:
                pred = np.maximum(pred, floor)
            outlier = int(np.argmax(abs(pred - y[:w])))
        left, right = w - 1, len(y) + 1
        best = None
        while right - left > 1:
            n = (right + left) // 2
            observed, draws = y[:n], z[:n]
            if outlier is not None:
                observed, draws = (
                    np.delete(observed, outlier),
                    np.delete(draws, outlier),
                )
            fit = replay(observed, draws, a.q, floor)
            if fit:
                left, best = n, fit
            else:
                right = n
        if best and (outlier is None or left >= 40):
            end = int(start) + left
            if best["floor"] is not None and (y[:left] == best["floor"]).sum() < 2:
                best = replay(y[:left], z[:left], a.q)
                if not best:
                    continue
            if outlier is not None:
                best.update(n=left, outlier_rows=[a.start + int(start) + outlier])
            yield dict(best, offset=int(start))


def enrich(segments, legacy, hints, emit):
    leads = {
        (h["method"], h["seed"])
        for h in legacy
        if h["rule"]
        in {
            "seeded_stream",
            "seeded_stream_affine",
            "chained_short_group_prng",
            "order_invariant_prng",
        }
        and "seed" in h
    }
    # Revisit only seeded columns to recover additional independent seed peaks.
    seeded_columns = {
        tuple(h["column"][:2])
        for h in legacy
        if "column" in h and h["rule"] in {"seeded_stream", "seeded_stream_affine"}
    }
    for a in segments:
        if (a.sheet, get_column_letter(a.index)) not in seeded_columns or len(a.x) < 32:
            continue
        meta, bank = sdf.affine_prng_bank()
        windows_x = sliding_window_view(a.x, bank.shape[1])
        for start in range(0, len(windows_x), 128):
            w = windows_x[start : start + 128]
            u = w - w.mean(axis=1, keepdims=True)
            u /= np.maximum(1e-30, np.linalg.norm(u, axis=1, keepdims=True))
            r = abs(u.astype(np.float32) @ bank.T)
            for idx in np.unique(r.argmax(axis=1)[r.max(axis=1) >= 0.945]):
                leads.add(meta[idx])
    streams = list(
        dict.fromkeys(
            [*sorted(leads), *((m, s) for s in hints for m in sdf.PRNG_METHODS)]
        )
    )
    if not streams or not segments:
        return
    trials = max(1, len(streams) * sum(len(a.x) for a in segments))
    for method, seed in streams[:160]:
        z = sdf._prng_stream(method, seed, sum(len(a.x) for a in segments))
        cursor = 0
        anchor = None
        for a in segments:
            n = len(a.x)

            def report(
                mode,
                fit,
                rule="seeded_stream_affine",
                *,
                a=a,
                method=method,
                seed=seed,
                **extra,
            ):
                emit(
                    rule,
                    a,
                    method=method,
                    seed=seed,
                    match_mode=mode,
                    seed_disclosed=seed in hints,
                    **fit,
                    **extra,
                )

            if cursor and a.sheet == anchor.sheet and cursor + n <= len(z):
                draws = z[cursor : cursor + n]
                fit = replay(a.x, draws, a.q)
                if fit and v8._bits(a.x, a.q, n) >= v8.MIN_BITS:
                    report("continuation", fit, draw_offset=cursor, anchor=anchor.ref)
                    cursor += n
                    continue
                if 10 <= n <= 15:
                    for drop in combinations(range(n), 2):
                        fit = replay(np.delete(a.x, drop), np.delete(draws, drop), a.q)
                        if fit and v8._bits(a.x, a.q, n - 2) >= v8.MIN_BITS + math.log2(
                            math.comb(n, 2)
                        ):
                            report(
                                "two_deletions",
                                fit,
                                "chained_short_group_prng",
                                draw_offset=cursor,
                                anchor=anchor.ref,
                                outlier_rows=[a.start + t for t in drop],
                                T_local=trials * math.comb(n, 2),
                            )
                            break
            cursor = 0
            for fit in peaks(a, z):
                local_trials = trials * (fit["n"] if "outlier_rows" in fit else 1)
                if v8._bits(
                    a.x, a.q, fit["n"] - len(fit.get("outlier_rows", []))
                ) < v8.MIN_BITS + math.log2(local_trials):
                    continue
                report(
                    "floor" if fit["floor"] is not None else "peak",
                    fit,
                    T_local=local_trials,
                )
                cursor = fit["n"]
                anchor = a
            if a.ids and n >= 24 and (method, seed) in leads:
                candidates = defaultdict(list)
                for p in segments:
                    if p.sheet != a.sheet and p.ids and len(p.x) >= n:
                        candidates[p.sheet].append(p)
                for group in list(candidates.values())[:5]:
                    if fit := ols(a, group[:5], z[:n]):
                        report("ols_residual", fit)


class Paper(v8.Paper):
    def __init__(self, hints=()):
        super().__init__()
        self.hints = hints
        self.shadow = defaultdict(list)
        self.drops = Counter()
        self.begin("")

    def begin(self, asset):
        self.asset = asset
        self.segments = []
        self.remaining = 900
        self.trace_left = 40000

    def emit(self, rule, a, **evidence):
        if len(self.shadow[rule]) >= 16:
            self.drops[rule] += 1
            return
        module = (
            "source_data_v9"
            if rule in V9_RULES
            else "source_data_v8"
            if rule in v8.V8_RULES
            else "source_data_v6"
        )
        self.shadow[rule].append(
            dict(
                rule=rule,
                module=module,
                asset=self.asset,
                score=0.98,
                **({"a": a.ref} if a else {}),
                **evidence,
            )
        )

    def sheet(self, asset, sheet, data, labels, formulas, *, ids, master, seeded, xlsx):
        super().sheet(
            asset,
            sheet,
            data,
            labels,
            formulas,
            ids=ids,
            master=master,
            seeded=seeded,
            xlsx=xlsx,
        )
        if not self.remaining:
            self.drops["sheets"] += 1
            return
        matrix = np.full((4000, 64), np.nan)
        height = width = 0
        headers = {}
        for key, col in data.items():
            j, _ = key
            if j > 64:
                continue
            headers[j - 1] = labels.get(key, "")
            width = max(width, j)
            for r, value in col.items():
                if r <= 4000:
                    matrix[r - 1, j - 1] = value
                    height = max(height, r)
        for (j, _), entries in formulas.items():
            if j <= 64 and entries:
                width = max(width, j)
                height = max(
                    height, max((r for r, _ in entries if r <= 4000), default=0)
                )
        usage = formulas_into(matrix, formulas)
        matrix = matrix[:height, :width]
        budget = min(80, self.remaining)
        for orientation, values, names in (
            ("column", matrix.T, headers),
            ("row", matrix, {r - 1: v for r, v in ids.items()}),
        ):
            groups = defaultdict(list)
            by_length = defaultdict(list)
            for i, x in enumerate(values):
                if not budget:
                    self.drops["segments"] += 1
                    break
                label = names.get(i, "")
                if excluded(label):
                    continue
                for l, r in runs(np.isfinite(x)):
                    # Short columns can contribute only to a keyed multi-block pool.
                    if r - l < (5 if orientation == "column" else 8):
                        continue
                    y = x[l:r]
                    if sdf._is_monotonic(y) or np.unique(y).size < 4:
                        continue
                    if not budget:
                        self.drops["segments"] += 1
                        break
                    budget -= 1
                    self.remaining -= 1
                    keys = ()
                    if orientation == "column":
                        keys = tuple(ids.get(t) for t in range(l + 1, r + 1))
                        if not all(keys) or len(set(keys)) != len(keys):
                            keys = ()
                    a = Segment(
                        sheet,
                        orientation,
                        i + 1,
                        int(l) + 1,
                        label,
                        y.copy(),
                        v8._precision(y),
                        keys,
                    )
                    if len(y) < 8:
                        if len(y) <= self.trace_left:
                            self.segments.append(a)
                            self.trace_left -= len(y)
                        continue
                    single(a, values, names, self.emit)
                    means(a, values, names, usage, self.emit)
                    group = groups[l, r]
                    for other in by_length[len(y)]:
                        if other.start == a.start or other.index == a.index:
                            compare(other, a, self.emit)
                    group.append(a)
                    by_length[len(y)].append(a)
                    if orientation == "column" and len(y) > self.trace_left:
                        self.drops["traces"] += 1
                    elif orientation == "column":
                        self.segments.append(a)
                        self.trace_left -= len(y)
            for group in groups.values():
                if len(group) >= 3:
                    windows(group, self.emit)

    def end(self, legacy):
        pooled(self.segments, self.emit)
        local = [h for h in self.hits if h.get("asset") == self.asset]
        enrich(
            [a for a in self.segments if len(a.x) >= 8],
            legacy + local,
            self.hints,
            self.emit,
        )

    def results(self):
        if self.drops:
            LOG.info("v9 cap drops %s", dict(self.drops))
        return [hit for group in self.shadow.values() for hit in group]


def scan_paper(paths, *, disclosed=(), xml=(), only=False):
    """Use the legacy parser once and add bounded sheet callbacks before reduction."""
    paper = Paper(seed_hints(xml))
    seen = set()
    hits = []
    for path in map(Path, paths):
        key = hashlib.sha256(path.read_bytes()).digest(), path.name in disclosed
        if key in seen:
            continue
        seen.add(key)
        paper.begin(path.name)
        legacy = sdf._scan_book(path, paper, key[1])
        paper.end(legacy)
        hits.extend(legacy)
    hits.extend(paper.finish())
    shadow = paper.results()
    if only:
        return shadow
    return shadow + hits


def scan(path):
    return scan_paper([path], only=True)
