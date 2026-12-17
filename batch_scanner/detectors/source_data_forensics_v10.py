"""High-precision v10 workbook checks. All coordinates are one-based and inclusive.

v10 reads each workbook once more through a small bounded loader (formula text and
cached values side by side) instead of extending the legacy per-sheet callbacks.
Every rule shares the same false-positive filters: low-denominator grids,
block-local summary/axis headers, evenly or log-spaced axes, percent baselines and
power-of-ten unit conversions.
"""

import hashlib
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import cached_property
from itertools import combinations, islice
from pathlib import Path

import numpy as np
from openpyxl.utils import column_index_from_string, range_boundaries
from openpyxl.worksheet.formula import ArrayFormula
from scipy.stats import binom

from . import source_data_forensics as sdf
from . import source_data_forensics_v8 as v8
from . import source_data_forensics_v9 as v9

MODULE = "source_data_v10"
V10_RULES = {
    "cross_panel_sd_scaling",
    "formula_breakpoint_splice",
    "fractional_tail_null_scored",
    "block_reorder_or_lag_shift",
    "any_position_midpoint_and_sd_mean",
    "piecewise_scaled_curve",
    "prism_duplicate_fit_stats",
}
LOG = logging.getLogger(__name__)

MAX_SHEETS = 64
MAX_ROWS = 4000
MAX_COLS = 128
PAPER_CELLS = 400_000
BOOK_CELLS = 150_000
MAX_COLUMNS = 800
MIN_RUN = 6
EMIT_CAP = 16
TAIL_PAIRS = 4000
CURVE_PAIRS = 20_000

# ---------------------------------------------------------------------------
# Shared precision and false-positive filters
# ---------------------------------------------------------------------------

DENOMINATORS = (1, 2, 3, 4, 5, 6, 8, 9, 10, 12, 16, 20, 24, 32, 64)
PERCENT_DENOMINATORS = (3, 6, 8, 12)
HEADER = re.compile(
    r"(?:^|[^a-z0-9])(?:mean|means|basemean|average|avg|ave|sd|s\.d\.?|sem|s\.e\.m\.?|stdev|std|st\.?\s*dev|"
    r"median|total|sum|normali[sz]ed|norm|fold|log2?foldchange|padj|p_?val(?:_?adj)?|pct\.?\d*|"
    r"baseline|background|bg|nobg|offset|wavelength|"
    r"time|temp|temperature|mass|m/z|2\s*-?\s*theta|2θ|ppm|bin|bins|coordinates?|position|"
    r"pixels?|age|years?|conc|conc\.|concentration|dose|molar|log\w*|date|days?|hours?|hr|"
    r"min|minutes?|sec|seconds?|timestamp|index|id|x|y|jitter\w*|x-?axis|y-?axis)(?=$|[^a-z])",
    re.IGNORECASE,
)
DERIVED = re.compile(
    r"%|(?:^|[^a-z])(?:norm\w*|fold|ratio|relative|rel\.|percent|pct|delta|diff\w*|"
    r"change|corrected|subtracted|scaled)(?=$|[^a-z])",
    re.IGNORECASE,
)
SD_LABEL = re.compile(
    r"±|\+/-|(?:^|[^a-z])(?:sd|s\.d\.?|stdev\w*|std\.?(?:\s*dev\.?)?|st\.?\s*dev\.?|sem|s\.e\.m\.?|"
    r"se|s\.e\.?|error|err)(?=$|[^a-z])",
    re.IGNORECASE,
)
MEAN_LABEL = re.compile(r"(?:^|[^a-z])(?:mean|means|average|avg|ave)(?=$|[^a-z])", re.IGNORECASE)
PRISM_LABEL = re.compile(
    r"^\s*(?:best[- ]?fit values?|bottom|top|log\s*ic50|log\s*ec50|ic50|ec50|hill\s*slope|"
    r"r\s*square[d]?|r\^?2|r²|sum of squares|sy\.x|span|log\s*ic50\s*std\.?\s*error|"
    r"std\.?\s*error|95% (?:ci|confidence intervals?)|goodness of fit|degrees of freedom|"
    r"absolute sum of squares|k|half[- ]life|tau|plateau|y0|ki|kd|bmax|vmax|km)\b",
    re.IGNORECASE,
)


def is_low_denom_grid(values, tol=1e-4, share=0.8):
    """True when most values sit on k/d (or 100*k/d percent) for a small d."""
    x = np.asarray(values, float)
    x = x[np.isfinite(x)]
    if not len(x):
        return False
    on = np.zeros(len(x), bool)
    for d in DENOMINATORS:
        on |= abs(x - np.rint(x * d) / d) <= tol
    for d in PERCENT_DENOMINATORS:
        on |= abs(x - 100 * np.rint(x * d / 100) / d) <= tol
    return bool(on.mean() >= share)


def is_axis(values):
    """Strictly monotonic and evenly spaced or log-spaced."""
    x = np.asarray(values, float)
    x = x[np.isfinite(x)]
    if len(x) < 4:
        return False
    d = np.diff(x)
    if not (np.all(d > 0) or np.all(d < 0)):
        return False
    step = abs(d).mean()
    if np.ptp(d) <= max(1e-9, 1e-3 * step):
        return True
    if np.all(x > 0) or np.all(x < 0):
        g = np.diff(np.log(abs(x)))
        if np.ptp(g) <= max(1e-9, 1e-3 * abs(g).mean()):
            return True
    return False


def is_summary_or_axis_header(label, values=None):
    return bool(HEADER.search(label or "")) or (values is not None and is_axis(values))


def is_baseline_or_unit_shift(a, b):
    """Percent-of-control vs percent-change, 100 - x, or a power-of-ten conversion."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    if len(a) < 3:
        return False
    for target in (b - a, a + b):
        if np.max(abs(abs(target) - 100)) <= 1e-6 and np.ptp(target) <= 1e-6:
            return True
    nz = (a != 0) & (b != 0)
    if nz.sum() >= 3:
        r = b[nz] / a[nz]
        k = float(np.median(r))
        if k > 0 and np.max(abs(r - k)) <= 1e-6 * k:
            e = math.log10(k)
            if abs(e - round(e)) < 1e-9 and round(e) != 0:
                return True
    return False


def decimals(value):
    s = repr(float(value))
    if "e" in s or "E" in s:
        try:
            return max(0, -Decimal(s).as_tuple().exponent)
        except InvalidOperation:
            return 0
    if "." not in s:
        return 0
    frac = s.split(".", 1)[1]
    return 0 if frac == "0" else len(frac)


def decimals_array(x):
    """Vectorized `decimals`: fewest places d with x * 10**d integral to float precision."""
    x = np.asarray(x, float)
    out = np.full(x.shape, 17, dtype=np.int64)
    pending = np.isfinite(x)
    out[~pending] = 0
    ax = abs(x)
    for d in range(17):
        if not pending.any():
            break
        scaled = ax * 10.0**d
        ok = pending & (abs(scaled - np.rint(scaled)) <= scaled * 4.5e-16 + 1e-300)
        out[ok] = d
        pending &= ~ok
    return out


def significant(value):
    try:
        digits = Decimal(repr(float(value))).normalize().as_tuple().digits
    except InvalidOperation:
        return 0
    return len(digits)


def runs(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def date_serials(x):
    return bool(np.mean((x >= 30000) & (x <= 60000)) >= 0.8)


# ---------------------------------------------------------------------------
# Bounded workbook loader with a tiny evaluator for uncached simple formulas
# ---------------------------------------------------------------------------

_TOKEN = re.compile(
    r"\s*(?:(?P<num>(?:\d+\.?\d*|\.\d+)(?:E[+-]?\d+)?)"
    r"|(?P<rng>[A-Z]{1,3}\d{1,7}:[A-Z]{1,3}\d{1,7})"
    r"|(?P<ref>[A-Z]{1,3}\d{1,7})(?![A-Z0-9(!_])"
    r"|(?P<fn>[A-Z][A-Z0-9.]*)\s*\("
    r"|(?P<op>[-+*/^(),]))"
)
CELL = re.compile(r"([A-Z]{1,3})(\d{1,7})")


def _stdev(v, pop=False):
    if len(v) < 2:
        return None
    return float(np.std(v, ddof=0 if pop else 1))


FUNCTIONS = {
    "AVERAGE": lambda v: float(np.mean(v)) if v else None,
    "SUM": lambda v: float(np.sum(v)),
    "MEDIAN": lambda v: float(np.median(v)) if v else None,
    "MIN": lambda v: float(np.min(v)) if v else None,
    "MAX": lambda v: float(np.max(v)) if v else None,
    "COUNT": lambda v: float(len(v)),
    "STDEV": _stdev,
    "STDEV.S": _stdev,
    "STDEVA": _stdev,
    "STDEV.P": lambda v: _stdev(v, True),
    "STDEVP": lambda v: _stdev(v, True),
    "SQRT": lambda v: math.sqrt(v[0]) if len(v) == 1 and v[0] >= 0 else None,
    "ABS": lambda v: abs(v[0]) if len(v) == 1 else None,
    "LN": lambda v: math.log(v[0]) if len(v) == 1 and v[0] > 0 else None,
    "LOG10": lambda v: math.log10(v[0]) if len(v) == 1 and v[0] > 0 else None,
    "EXP": lambda v: math.exp(v[0]) if len(v) == 1 and v[0] < 700 else None,
}


def normalize_formula(expr):
    return expr.upper().replace("$", "").replace(" ", "")


class _Unsupported(Exception):
    pass


class Evaluator:
    def __init__(self, sheet):
        self.sheet = sheet
        self.memo = {}

    def cell(self, r, c, depth):
        s = self.sheet
        if not (1 <= r <= s.values.shape[0] and 1 <= c <= s.values.shape[1]):
            return None
        v = s.values[r - 1, c - 1]
        if np.isfinite(v):
            return float(v)
        if (r, c) in s.formulas and depth < 8:
            return self.value(r, c, depth + 1)
        return None

    def value(self, r, c, depth=0):
        key = r, c
        if key not in self.memo:
            self.memo[key] = None
            try:
                self.memo[key] = self.parse(self.sheet.formulas[key], depth)
            except (_Unsupported, ZeroDivisionError, OverflowError, ValueError, KeyError):
                self.memo[key] = None
        return self.memo[key]

    def parse(self, expr, depth):
        text = normalize_formula(expr).lstrip("=")
        tokens, pos = [], 0
        while pos < len(text):
            m = _TOKEN.match(text, pos)
            if not m or m.end() == pos:
                raise _Unsupported
            tokens.append((m.lastgroup, m[m.lastgroup]))
            pos = m.end()
        self.tokens, self.i, self.depth = tokens, 0, depth
        out = self.expr()
        if self.i != len(tokens) or out is None or isinstance(out, list):
            raise _Unsupported
        return out

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def expr(self):
        left = self.term()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = self.take()[1]
            right = self.term()
            left = left + right if op == "+" else left - right
        return left

    def term(self):
        left = self.factor()
        while self.peek() in (("op", "*"), ("op", "/")):
            op = self.take()[1]
            right = self.factor()
            left = left * right if op == "*" else left / right
        return left

    def factor(self):
        if self.peek() == ("op", "-"):
            self.take()
            return -self.factor()
        if self.peek() == ("op", "+"):
            self.take()
            return self.factor()
        base = self.atom()
        if self.peek() == ("op", "^"):
            self.take()
            return base ** self.factor()
        return base

    def scalar(self, v):
        if v is None or isinstance(v, list):
            raise _Unsupported
        return v

    def atom(self):
        kind, text = self.take()
        if kind == "num":
            return float(text)
        if kind == "ref":
            col, row = CELL.fullmatch(text).groups()
            return self.scalar(self.cell(int(row), column_index_from_string(col), self.depth))
        if kind == "fn":
            name = text
            if name not in FUNCTIONS:
                raise _Unsupported
            args = []
            if self.peek() != ("op", ")"):
                while True:
                    args.extend(self.argument())
                    if self.peek() == ("op", ","):
                        self.take()
                        continue
                    break
            if self.take() != ("op", ")"):
                raise _Unsupported
            return self.scalar(FUNCTIONS[name](args))
        if (kind, text) == ("op", "("):
            out = self.expr()
            if self.take() != ("op", ")"):
                raise _Unsupported
            return out
        raise _Unsupported

    def argument(self):
        kind, text = self.peek()
        if kind == "rng":
            self.take()
            c0, r0, c1, r1 = range_boundaries(text)
            if (r1 - r0 + 1) * (c1 - c0 + 1) > 4096:
                raise _Unsupported
            vals = []
            for r in range(r0, r1 + 1):
                for c in range(c0, c1 + 1):
                    v = self.cell(r, c, self.depth)
                    if v is not None:
                        vals.append(v)
            return vals
        return [self.scalar(self.expr())]


@dataclass(eq=False)
class Sheet:
    asset: str
    name: str
    values: np.ndarray
    text: dict
    formulas: dict

    def header_lines(self, row, col):
        """Text in the 1-3 rows above a numeric block, nearest first."""
        lines = []
        for r in range(row - 1, max(0, row - 4), -1):
            if np.isfinite(self.values[r - 1, col - 1]):
                break
            t = self.text.get((r, col))
            if t:
                lines.append(t)
        return tuple(lines)


@dataclass(eq=False)
class Column:
    sheet: Sheet
    index: int
    start: int
    x: np.ndarray
    headers: tuple

    @property
    def end(self):
        return self.start + len(self.x) - 1

    @property
    def label(self):
        return " | ".join(self.headers)

    @property
    def ref(self):
        return [self.sheet.name, "column", self.index, self.start, self.end, self.label]

    @cached_property
    def dec(self):
        return decimals_array(self.x)

    @cached_property
    def t1(self):
        t = np.round(np.mod(self.x, 1.0), 9)
        t[t >= 1] = 0
        return t

    @cached_property
    def t01(self):
        t = np.round(np.mod(self.x * 10, 1.0), 8)
        t[t >= 1] = 0
        return t

    @cached_property
    def formula_rows(self):
        f = self.sheet.formulas
        return np.array([(r, self.index) in f for r in range(self.start, self.end + 1)])

    @cached_property
    def eligible(self):
        """Raw measurement series: no summary/axis header, grid, axis or dates."""
        x = self.x
        return bool(
            not is_summary_or_axis_header(self.label, x)
            and not is_low_denom_grid(x)
            and not date_serials(x)
            and np.unique(x).size >= 0.8 * len(x)
            and not self.formula_rows.mean() > 0.5
        )


def load(path, asset, budget):
    """Yield Sheet objects; `budget` is a one-item list of remaining paper cells."""
    book_left = BOOK_CELLS
    for name, rows, cached in islice(sdf.sheets(path), MAX_SHEETS):
        if budget[0] <= 0 or book_left <= 0:
            return
        values = np.full((MAX_ROWS, MAX_COLS), np.nan)
        text, formulas = {}, {}
        # The cached-value sheet is parsed lazily: only rows holding formulas
        # advance it, so formula-free sheets are read once.
        cached_rows = iter(cached) if cached is not None else None
        last_cached, saved = 0, ()
        height = width = 0
        start = budget[0]
        for r, raw in enumerate(islice(rows, MAX_ROWS), 1):
            if budget[0] <= 0 or book_left - (start - budget[0]) <= 0:
                break
            for c, v in enumerate(raw[:MAX_COLS], 1):
                if v is None:
                    continue
                budget[0] -= 1
                if isinstance(v, ArrayFormula):
                    v = v.text or ""
                if isinstance(v, str) and v.startswith("="):
                    formulas[r, c] = v
                    if cached_rows is not None and r != last_cached:
                        saved = next(islice(cached_rows, r - last_cached - 1, None), ())
                        last_cached = r
                    v = saved[c - 1] if c - 1 < len(saved) else None
                    if v is None:
                        height, width = max(height, r), max(width, c)
                        continue
                if isinstance(v, bool):
                    continue
                if isinstance(v, (int, float)):
                    num = float(v)
                elif isinstance(v, str):
                    s = v.strip()
                    try:
                        num = float(s) if cached is None or re.fullmatch(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s) else None
                    except ValueError:
                        num = None
                    if num is None:
                        if s and not s.startswith("#"):
                            text[r, c] = s[:100].replace("_", " ")
                        continue
                else:
                    continue
                if math.isfinite(num) and abs(num) <= 1e100:
                    values[r - 1, c - 1] = num
                    height, width = max(height, r), max(width, c)
                elif isinstance(v, str):
                    text[r, c] = str(v)[:100]
        book_left -= start - budget[0]
        sheet = Sheet(asset, name, values[: max(height, 1), : max(width, 1)].copy(), text, formulas)
        if formulas:
            ev = Evaluator(sheet)
            filled = {}
            for (r, c) in formulas:
                if r <= sheet.values.shape[0] and c <= sheet.values.shape[1] and not np.isfinite(sheet.values[r - 1, c - 1]):
                    v = ev.value(r, c)
                    if v is not None and math.isfinite(v):
                        filled[r, c] = v
            for (r, c), v in filled.items():
                sheet.values[r - 1, c - 1] = v
        yield sheet


def columns_of(sheet):
    out = []
    for c in range(1, sheet.values.shape[1] + 1):
        col = sheet.values[:, c - 1]
        for l, r in runs(np.isfinite(col)):
            if r - l >= MIN_RUN:
                out.append(Column(sheet, c, int(l) + 1, col[l:r].copy(), sheet.header_lines(int(l) + 1, c)))
    return out


# ---------------------------------------------------------------------------
# Rule 1: cross_panel_sd_scaling
# ---------------------------------------------------------------------------


@dataclass(eq=False)
class ErrorColumn:
    sd: Column
    mean: np.ndarray
    mean_index: int


def error_columns(columns):
    by_pos = defaultdict(list)
    for col in columns:
        by_pos[col.sheet, col.index].append(col)

    def overlapping(sheet, index, col):
        for other in by_pos.get((sheet, index), ()):
            if other.start <= col.start and other.end >= col.end:
                return other
        return None

    out = []
    for col in columns:
        if len(col.x) < 8:
            continue
        mean = None
        sd_label = bool(SD_LABEL.search(col.label))
        for k in (1, 2, 3):
            left = overlapping(col.sheet, col.index - k, col)
            if left is not None and MEAN_LABEL.search(left.label):
                mean = left
                break
        if mean is None and not sd_label:
            continue
        if mean is not None and not (sd_label or not col.label):
            continue
        if mean is None:
            mean = overlapping(col.sheet, col.index - 1, col)
            if mean is None or SD_LABEL.search(mean.label):
                continue
        if np.any(col.x < 0):
            continue
        m = col.sheet.values[col.start - 1 : col.end, mean.index - 1]
        out.append(ErrorColumn(col, m, mean.index))
    return out[:120]


def _ratio_fit(r, tol=1e-4):
    k = float(np.median(r))
    if k == 0:
        return k, np.zeros(len(r), bool)
    return k, abs(r - k) <= tol * abs(k)


def cross_panel_sd_scaling(errors, emit):
    for e in errors:
        s, m = e.sd.x, e.mean
        nz = np.isfinite(m) & (m != 0) & (s > 0)
        if nz.sum() < 10 or is_low_denom_grid(s[nz]):
            continue
        c = s[nz] / abs(m[nz])
        k, ok = _ratio_fit(c)
        mm = m[nz][ok]
        if (
            ok.sum() >= 10
            and ok.mean() >= 0.85
            and 0.01 <= k <= 0.5
            and np.unique(mm).size >= 0.8 * ok.sum()
            and np.ptp(mm) > 0
            and not is_low_denom_grid(mm)
        ):
            rows = e.sd.start + np.flatnonzero(nz)[ok]
            live = [
                e.sd.sheet.formulas[r, e.sd.index]
                for r in rows
                if (r, e.sd.index) in e.sd.sheet.formulas
            ]
            emit(
                "cross_panel_sd_scaling",
                e.sd,
                mode="fixed_fraction_sd",
                mean_column=e.mean_index,
                fraction=k,
                n=int(ok.sum()),
                max_rel_residual=float(np.max(abs(c[ok] - k)) / k),
                live_formulas=len(live),
                formula_example=live[0] if live else None,
                rows=[int(rows[0]), int(rows[-1])],
            )
    for a, b in combinations(errors, 2):
        if a.sd.sheet is b.sd.sheet and (a.mean_index == b.mean_index or a.sd.index == b.sd.index):
            continue
        n = min(len(a.sd.x), len(b.sd.x))
        sa, sb, ma, mb = a.sd.x[:n], b.sd.x[:n], a.mean[:n], b.mean[:n]
        pos = (sa > 0) & (sb > 0)
        if pos.sum() < 8:
            continue
        if np.unique(sa[pos]).size < 0.8 * pos.sum() or is_low_denom_grid(sa[pos]) or is_low_denom_grid(sb[pos]):
            continue
        r = sb[pos] / sa[pos]
        k, ok = _ratio_fit(r)
        fm = np.isfinite(ma) & np.isfinite(mb)
        if fm.sum() < 8 or np.mean(ma[fm] == mb[fm]) >= 0.5:
            continue  # shared control, or SD vs SEM/CI of the same means
        if ok.sum() >= 10 and ok.mean() >= 0.85:
            both = pos & fm & (ma != 0)
            idx = np.flatnonzero(pos)[ok]
            # Normalization or unit conversion scales means and SDs together.
            explained = both.sum() >= 3 and np.mean(abs(mb[both] / ma[both] - k) <= 1e-4 * k) >= 0.85
            if abs(k - 1) < 1e-9 and np.ptp((mb - ma)[fm]) <= 1e-9:
                explained = True  # a pure translation leaves SDs unchanged
            if not explained and not is_baseline_or_unit_shift(ma[fm], mb[fm]):
                emit(
                    "cross_panel_sd_scaling",
                    a.sd,
                    b=b.sd.ref,
                    b_asset=b.sd.sheet.asset,
                    mode="constant_sd_ratio",
                    k=k,
                    n=int(ok.sum()),
                    aligned=int(pos.sum()),
                    max_rel_residual=float(np.max(abs(r[ok] - k)) / abs(k)),
                    mean_columns=[a.mean_index, b.mean_index],
                    rows_a=[int(a.sd.start + idx[0]), int(a.sd.start + idx[-1])],
                    rows_b=[int(b.sd.start + idx[0]), int(b.sd.start + idx[-1])],
                )
                continue
        for p, q in ((a, b), (b, a)):
            sp, sq, mq = p.sd.x[:n], q.sd.x[:n], q.mean[:n]
            zero = np.isfinite(mq) & (mq == 0) & (sq > 0) & (sp > 0)
            if zero.sum() < 3 or is_low_denom_grid(sq[zero]):
                continue
            rz = sq[zero] / sp[zero]
            kz, okz = _ratio_fit(rz)
            if okz.sum() >= 3 and okz.mean() >= 0.85 and np.unique(sq[zero]).size >= 3:
                rows = q.sd.start + np.flatnonzero(zero)[okz]
                emit(
                    "cross_panel_sd_scaling",
                    q.sd,
                    b=p.sd.ref,
                    b_asset=p.sd.sheet.asset,
                    mode="nonzero_sd_at_zero_mean",
                    k=kz,
                    n=int(okz.sum()),
                    zero_mean_rows=[int(r) for r in rows[:12]],
                    mean_column=q.mean_index,
                )
                break


# ---------------------------------------------------------------------------
# Rule 2: formula_breakpoint_splice
# ---------------------------------------------------------------------------

FIRST_REF = re.compile(r"(?<![A-Z0-9!])([A-Z]{1,3})(\d{1,7})(?![0-9(])")


def _constant_runs(keys, minimum):
    out = []
    start = 0
    for i in range(1, len(keys) + 1):
        if i == len(keys) or keys[i] != keys[start]:
            if i - start >= minimum and keys[start] is not None:
                out.append((start, i, keys[start]))
            start = i
    return out


def _window_matches(values, columns, exclude, previous=None, minimum=10):
    """Find >= minimum consecutive exact/constant-offset matches that begin at values[0].

    A match that also extends to the row before the breakpoint is an ordinary
    copy of the whole column, not a splice, and is ignored.
    """
    v = np.asarray(values, float)
    if len(v) < minimum or not np.all(np.isfinite(v[:minimum])):
        return None
    probe = np.diff(v[:minimum])
    if np.ptp(probe) <= 1e-9 * max(1.0, abs(v).max()) or is_low_denom_grid(v[:minimum]):
        return None
    tol = 1e-9 * max(1.0, float(abs(v[:minimum]).max()))
    for col in columns:
        if (col.sheet, col.index) in exclude or len(col.x) < minimum:
            continue
        d = np.diff(col.x)
        windows = np.lib.stride_tricks.sliding_window_view(d, minimum - 1)
        hit = np.flatnonzero(np.all(abs(windows - probe) <= 4 * tol + 1e-12, axis=1))
        for i in hit:
            offset = float(col.x[i] - v[0])
            n = 0
            while n < len(v) and i + n < len(col.x) and abs(col.x[i + n] - v[n] - offset) <= 4 * tol + 1e-12:
                n += 1
            if n < minimum:
                continue
            if (
                previous is not None
                and i > 0
                and abs(col.x[i - 1] - previous - offset) <= 4 * tol + 1e-12
            ):
                continue
            return col, int(i), n, offset
    return None


def formula_breakpoint_splice(sheet, columns, emit):
    by_col = defaultdict(list)
    for (r, c), f in sheet.formulas.items():
        by_col[c].append((r, normalize_formula(f)))
    for c, items in by_col.items():
        if len(items) < 10:
            continue
        items.sort()
        for block in np.split(np.arange(len(items)), np.flatnonzero(np.diff([r for r, _ in items]) != 1) + 1):
            if len(block) < 10:
                continue
            rows = [items[i][0] for i in block]
            exprs = [items[i][1] for i in block]
            refd = ["#REF!" in e for e in exprs]
            keys = []
            for r, e in zip(rows, exprs):
                m = FIRST_REF.search(e.lstrip("="))
                keys.append(None if not m or "#REF!" in e else (column_index_from_string(m[1]), int(m[2]) - r))
            found = None
            b = next((i for i, flag in enumerate(refd) if flag), None)
            if b is not None and b >= 5 and np.mean(refd[b:]) >= 0.8 and len(refd) - b >= 5 and not any(refd[:b]):
                prev = keys[b - 1]
                found = ("ref_error", b, prev, None)
            else:
                segs = _constant_runs(keys, 5)
                for (s0, e0, k0), (s1, e1, k1) in zip(segs, segs[1:]):
                    if e0 == s1 and k0[0] == k1[0] and k0[1] != k1[1]:
                        found = ("row_jump", s1, k0, k1)
                        break
            if not found:
                continue
            mode, b, before, after = found
            R = rows[b]
            candidates = []
            if after is not None:
                ref_col, off = after
                candidates.append((ref_col, R + off, "referenced_after"))
            if before is not None:
                candidates.append((before[0], R, "referenced_at_breakpoint"))
            candidates += [(c - 1, R, "adjacent_left"), (c + 1, R, "adjacent_right")]
            referenced = {k[0] for k in (before, after) if k is not None}
            exclude_base = {(sheet, c)} | {(sheet, cc) for cc in referenced}
            label = " | ".join(sheet.header_lines(rows[0], c))
            for ref_col, start, why in candidates:
                if not (1 <= ref_col <= sheet.values.shape[1]) or start < 1:
                    continue
                if ref_col == c and why.startswith("adjacent"):
                    continue
                col = sheet.values[start - 1 :, ref_col - 1]
                stop = np.flatnonzero(~np.isfinite(col))
                vals = col[: stop[0]] if len(stop) else col
                if len(vals) < 10:
                    continue
                if is_low_denom_grid(vals) or is_axis(vals):
                    continue
                exclude = exclude_base | {(sheet, ref_col)}
                before_value = sheet.values[start - 2, ref_col - 1] if start >= 2 else np.nan
                match = _window_matches(
                    vals, columns, exclude, before_value if np.isfinite(before_value) else None
                )
                if match:
                    other, i, n, offset = match
                    emit(
                        "formula_breakpoint_splice",
                        None,
                        a=[sheet.name, "column", c, rows[0], rows[-1], label],
                        mode=mode,
                        breakpoint_row=int(R),
                        formula_before=exprs[b - 1],
                        formula_after=exprs[b],
                        source=[sheet.name, "column", int(ref_col), int(start), int(start + n - 1), why],
                        b=[other.sheet.name, "column", other.index, other.start + i, other.start + i + n - 1, other.label],
                        b_asset=other.sheet.asset,
                        n=n,
                        offset=offset,
                    )
                    break


# ---------------------------------------------------------------------------
# Tail candidate pairs (rules 3 and 4)
# ---------------------------------------------------------------------------


def _pair_counts(keys, owners, n):
    """Count, for every column pair, how many keys both columns hold (groups of 2..32)."""
    if not len(keys):
        return {}
    order = np.argsort(keys, kind="stable")
    keys, owners = keys[order], owners[order]
    edges = np.flatnonzero(np.diff(keys)) + 1
    starts = np.r_[0, edges]
    size = np.diff(np.r_[starts, len(keys)])
    codes = []
    for s in range(2, 33):
        first = starts[size == s]
        if not len(first):
            continue
        members = owners[first[:, None] + np.arange(s)]
        i, j = np.triu_indices(s, 1)
        lo, hi = np.minimum(members[:, i], members[:, j]), np.maximum(members[:, i], members[:, j])
        keep = lo != hi
        codes.append((lo * n + hi)[keep])
    if not codes:
        return {}
    code, count = np.unique(np.concatenate(codes), return_counts=True)
    return dict(zip(code.tolist(), count.tolist()))


def tail_candidates(columns, minimum=5):
    """Vectorized hash joins on high-precision tails.

    Aligned rules (null-scored tails, lag shifts) need tails shared at the same
    row or the same index, so key on (mod-0.1 tail, position). Block reorders
    need most whole-number tails shared anywhere, so key on the mod-1 tail.
    Returns (aligned_pairs, multiset_pairs).
    """
    n = len(columns)
    by_row, by_index, multi = ([], []), ([], []), ([], [])
    for i, col in enumerate(columns):
        keep = np.flatnonzero((col.dec >= 3) & (col.t01 != 0))
        t01 = np.rint(col.t01[keep] * 1e8).astype(np.int64)
        for store, key in ((by_row, (t01 << 13) | (keep + col.start)), (by_index, (t01 << 13) | keep)):
            store[0].append(key)
            store[1].append(np.full(len(key), i))
        t1 = np.unique(np.rint(col.t1[keep] * 1e9).astype(np.int64))
        multi[0].append(t1)
        multi[1].append(np.full(len(t1), i))
    if not n:
        return [], []

    def counts(store):
        return _pair_counts(np.concatenate(store[0]), np.concatenate(store[1]), n)

    aligned = Counter(counts(by_row))
    for code, c in counts(by_index).items():
        aligned[code] = max(aligned[code], c)
    pairs_a = [divmod(code, n) for code, c in aligned.most_common(TAIL_PAIRS) if c >= minimum]
    pairs_m = [
        divmod(code, n)
        for code, c in sorted(counts(multi).items(), key=lambda t: -t[1])
        if c >= max(minimum, 0.8 * min(len(columns[code // n].x), len(columns[code % n].x)))
    ][:TAIL_PAIRS]
    return (
        [(columns[i], columns[j]) for i, j in pairs_a],
        [(columns[i], columns[j]) for i, j in pairs_m],
    )


def alignments(a, b):
    out = []
    if a.sheet is b.sheet:
        lo, hi = max(a.start, b.start), min(a.end, b.end)
        if hi - lo + 1 >= MIN_RUN:
            out.append(("row", np.arange(lo - a.start, hi - a.start + 1), np.arange(lo - b.start, hi - b.start + 1)))
    if a.sheet is not b.sheet or a.start != b.start:
        n = min(len(a.x), len(b.x))
        out.append(("index", np.arange(n), np.arange(n)))
    return out


class Background:
    """Sheet-local tail collision rate among high-precision values."""

    def __init__(self):
        self.cache = {}

    def rate(self, sheet, columns, attr):
        """Collisions between values on different rows; same-row pairs are the test."""
        key = id(sheet), attr
        if key not in self.cache:
            tails, cells, rows = Counter(), Counter(), Counter()
            for col in columns:
                if col.sheet is sheet:
                    keep = np.flatnonzero(col.dec >= 4)
                    t = getattr(col, attr)[keep].tolist()
                    r = (keep + col.start).tolist()
                    tails.update(t)
                    cells.update(zip(t, r))
                    rows.update(r)
            n = sum(tails.values())
            same = sum(v * v for v in tails.values()) - sum(v * v for v in cells.values())
            total = n * n - sum(v * v for v in rows.values())
            self.cache[key] = same / total if total > 0 else 0.0
        return self.cache[key]


def fractional_tail_null_scored(a, b, columns, background, emit):
    for kind, ia, ib in alignments(a, b):
        x, y = a.x[ia], b.x[ib]
        hp = (a.dec[ia] >= 4) & (b.dec[ib] >= 4)
        n = int(hp.sum())
        if n < 6:
            continue
        for attr, unit in (("t1", 1.0), ("t01", 0.1)):
            tx, ty = getattr(a, attr)[ia], getattr(b, attr)[ib]
            same = hp & (tx == ty)
            matched = same & (x != y)
            if matched.sum() < 6:
                continue
            offsets = np.rint((y - x)[matched] / unit) * unit
            distinct = np.unique(np.round(offsets[offsets != 0], 9))
            if len(distinct) < 3:
                continue
            cx, cy = Counter(tx[hp].tolist()), Counter(ty[hp].tolist())
            # Non-aligned pairs between the two series plus the sheet-local rate.
            shared = sum(v * cy[t] for t, v in cx.items()) - int(same.sum())
            pair_rate = shared / max(1, n * n - n)
            p_null = max(
                pair_rate,
                background.rate(a.sheet, columns, attr),
                background.rate(b.sheet, columns, attr),
            )
            p_value = float(binom.sf(int(matched.sum()) - 1, n, max(p_null, 1e-3)))
            if p_value >= 1e-8:
                continue
            rest = hp & ~same & (x != 0) & (y != 0)
            tenfold = int(np.sum(rest & ((abs(y - 10 * x) <= 1e-9 * abs(y)) | (abs(x - 10 * y) <= 1e-9 * abs(x)))))
            rows = np.flatnonzero(matched)
            emit(
                "fractional_tail_null_scored",
                a,
                b=b.ref,
                b_asset=b.sheet.asset,
                alignment=kind,
                modulus=unit,
                n=n,
                matched=int(matched.sum()),
                distinct_offsets=len(distinct),
                offsets=[float(o) for o in offsets[:12]],
                p_null=p_null,
                p_value=p_value,
                zero_sum_offsets=bool(abs(offsets.sum()) <= 1e-9),
                tenfold_decimal_shift=bool(tenfold),
                tenfold_pairs=tenfold,
                rows_a=[int(a.start + ia[rows[0]]), int(a.start + ia[rows[-1]])],
                rows_b=[int(b.start + ib[rows[0]]), int(b.start + ib[rows[-1]])],
            )
            return True
    return False


# ---------------------------------------------------------------------------
# Rule 4: block_reorder_or_lag_shift
# ---------------------------------------------------------------------------


def _unique_tails(col, mask):
    t = col.t1[mask]
    return len(t) and np.unique(t).size >= 0.9 * len(t)


def block_reorder(a, b, emit):
    n = min(len(a.x), len(b.x))
    if n < 10:
        return False
    x, y = a.x[:n], b.x[:n]
    hp = (a.dec[:n] >= 3) & (b.dec[:n] >= 3)
    if hp.mean() < 0.9 or not _unique_tails(a, slice(0, n)) or not _unique_tails(b, slice(0, n)):
        return False
    if v9.sdf._is_monotonic(x) or v9.sdf._is_monotonic(y):
        return False  # sorted copies
    ta, tb = a.t1[:n], b.t1[:n]
    if np.mean(ta == tb) >= 0.35:
        return False
    where = {t: i for i, t in enumerate(ta.tolist())}
    perm = np.array([where.get(t, -1) for t in tb.tolist()])
    mapped = perm >= 0
    if mapped.mean() < 0.8:
        return False
    # Contiguous blocks of size >= 4 that keep their internal order.
    cont = np.r_[False, (perm[1:] == perm[:-1] + 1) & mapped[1:] & mapped[:-1]]
    blocks = []
    start = 0
    for i in range(1, n + 1):
        if i == n or not cont[i]:
            if mapped[start] and i - start >= 4:
                blocks.append((start, i, int(perm[start] - start)))
            start = i
    covered = sum(e - s for s, e, _ in blocks)
    if covered < 0.8 * n or len({shift for *_, shift in blocks}) < 2:
        return False
    off = np.rint(y[mapped] - x[perm[mapped]])
    nonzero = off != 0
    same_sheet = a.sheet is b.sheet and a.label and b.label and a.label != b.label
    if not (nonzero.mean() >= 0.5 and np.unique(off[nonzero]).size >= 2) and not same_sheet:
        return False
    emit(
        "block_reorder_or_lag_shift",
        a,
        b=b.ref,
        b_asset=b.sheet.asset,
        mode="block_reorder",
        n=n,
        aligned_match_rate=float(np.mean(ta == tb)),
        multiset_match_rate=float(mapped.mean()),
        blocks=[[int(s + b.start), int(e - 1 + b.start), int(shift)] for s, e, shift in blocks[:12]],
        offset_kind="whole_number" if nonzero.any() else "exact",
        offsets=[int(o) for o in off[:12]],
    )
    return True


def lag_shift(a, b, emit):
    for kind, ia, ib in alignments(a, b):
        n = len(ia)
        if n < 11:
            continue
        hpa, hpb = a.dec >= 3, b.dec >= 3
        ta, tb = a.t1, b.t1
        eq0 = (ta[ia] == tb[ib]) & hpa[ia] & hpb[ib]
        for l0, e0 in runs(eq0):
            if e0 - l0 < 5:
                continue
            for L in (1, -1, 2, -2, 3, -3, 4, -4, 5, -5):
                ja = ia + L
                ok = (ja >= 0) & (ja < len(a.x))
                eqL = np.zeros(n, bool)
                eqL[ok] = (ta[ja[ok]] == tb[ib[ok]]) & hpa[ja[ok]] & hpb[ib[ok]]
                for l1, e1 in runs(eqL):
                    if e1 - l1 < 6 or not (e0 - 1 <= l1 <= e0 + 1):
                        continue
                    seg_a = np.r_[ia[l0:e0], ja[l1:e1]]
                    seg_b = np.r_[ib[l0:e0], ib[l1:e1]]
                    if np.unique(ta[seg_a]).size < 0.9 * len(seg_a):
                        continue
                    off = np.rint(b.x[seg_b] - a.x[seg_a])
                    distinct = np.unique(off[off != 0])
                    if len(distinct) < 3:
                        continue
                    emit(
                        "block_reorder_or_lag_shift",
                        a,
                        b=b.ref,
                        b_asset=b.sheet.asset,
                        mode="lag_shift",
                        alignment=kind,
                        lag=int(L),
                        lag0_rows_b=[int(b.start + ib[l0]), int(b.start + ib[e0 - 1])],
                        lagged_rows_b=[int(b.start + ib[l1]), int(b.start + ib[e1 - 1])],
                        n=int(len(seg_b)),
                        distinct_offsets=len(distinct),
                        offsets=[int(o) for o in off[:12]],
                    )
                    return True
    return False


# ---------------------------------------------------------------------------
# Rule 5: any_position_midpoint_and_sd_mean
# ---------------------------------------------------------------------------

STDEV_RX = re.compile(r"^=(STDEV(?:\.S|\.P)?|STDEVA|STDEVP)\(([A-Z]{1,3}\d+:[A-Z]{1,3}\d+)\)$")
AVERAGE_RX = re.compile(r"^=AVERAGE\(([A-Z]{1,3}\d+:[A-Z]{1,3}\d+)\)$")


def _cells(rng):
    c0, r0, c1, r1 = range_boundaries(rng)
    return {(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)}


def stdev_includes_mean(sheet, emit):
    norm = {k: normalize_formula(f) for k, f in sheet.formulas.items()}
    rows = []
    for (r, c), f in norm.items():
        m = STDEV_RX.match(f)
        if not m:
            continue
        cells = _cells(m[2])
        if len(cells) > 64:
            continue
        for cell in cells:
            avg = AVERAGE_RX.match(norm.get(cell, ""))
            if avg and (inner := _cells(avg[1])) and inner < cells and cell not in inner and len(inner) >= 2:
                rows.append((r, c, sheet.formulas[r, c], sheet.formulas[cell]))
                break
    if len(rows) >= 4:
        rows.sort()
        r, c, f, g = rows[0]
        emit(
            "any_position_midpoint_and_sd_mean",
            None,
            a=[sheet.name, "column", c, rows[0][0], rows[-1][0], " | ".join(sheet.header_lines(r, c))],
            mode="stdev_includes_own_mean",
            n=len(rows),
            stdev_formula=f,
            average_formula=g,
            rows=[int(t[0]) for t in rows[:12]],
        )


MIDPOINT_HEADER = re.compile(
    r"(?:^|[^a-z])(?:mid\w*|cent(?:er|re)\w*|edges?|lower|upper|bounds?|range|start|end|geomean|gmean)(?=$|[^a-z])",
    re.IGNORECASE,
)


def _block_label_ok(sheet, cols, first):
    for c in cols:
        label = " | ".join(sheet.header_lines(first, c))
        if is_summary_or_axis_header(label) or sdf.INTERVAL.search(label) or MIDPOINT_HEADER.search(label):
            return False
    return True


def midpoint_blocks(sheet, emit):
    V = sheet.values
    used = set()
    H, W = V.shape
    for c0 in range(W):
        if c0 in used:
            continue
        for w in range(3, 7):
            if c0 + w > W:
                break
            block = V[:, c0 : c0 + w]
            full = np.isfinite(block).all(axis=1)
            for l, r in runs(full):
                if r - l < 6:
                    continue
                cols = list(range(c0 + 1, c0 + w + 1))
                B = block[l:r]
                # Vectorized screen with the loosest admissible tolerance (3 decimals).
                others = (B.sum(axis=1, keepdims=True) - B) / (w - 1)
                loose = abs(B - others) <= np.maximum(5e-4, 1e-5 * abs(others))
                with np.errstate(divide="ignore", invalid="ignore"):
                    logs = np.log(np.where(B > 0, B, np.nan))
                    geo = np.exp((np.nansum(logs, axis=1, keepdims=True) - logs) / (w - 1))
                loose |= abs(B - geo) <= np.maximum(5e-4, 1e-5 * abs(geo))
                if loose.any(axis=1).sum() < max(6, 0.8 * len(B)):
                    continue
                if not _block_label_ok(sheet, cols, int(l) + 1):
                    continue
                if is_low_denom_grid(B.ravel()) or any(is_axis(B[:, j]) for j in range(w)):
                    continue
                dec = decimals_array(B)
                hp = (dec >= 3).all(axis=1) & (abs(B) > 0).all(axis=1)
                if hp.sum() < 6:
                    continue
                hits = []
                for t in np.flatnonzero(hp):
                    row = B[t]
                    for j in range(w):
                        others = np.delete(row, j)
                        tol_abs = 0.5 * 10.0 ** (-dec[t, j]) + 1e-12
                        if np.ptp(others) <= 20 * tol_abs:
                            continue
                        am = others.mean()
                        kinds = []
                        if abs(row[j] - am) <= max(tol_abs, 1e-5 * abs(am)):
                            kinds.append("arithmetic")
                        if np.all(others > 0):
                            gm = math.exp(np.log(others).mean())
                            if abs(row[j] - gm) <= max(tol_abs, 1e-5 * gm):
                                kinds.append("geometric")
                        if kinds and (int(l + t + 1), c0 + j + 1) not in sheet.formulas:
                            hits.append((int(l + t + 1), j, kinds))
                            break
                rows_hit = {h[0] for h in hits}
                if len(rows_hit) >= 6 and len(rows_hit) >= 0.8 * hp.sum():
                    downstream = 0
                    lo, hi = int(l) + 1, int(r)
                    for (fr, fc), f in sheet.formulas.items():
                        for m in re.finditer(r"([A-Z]{1,3}\d+:[A-Z]{1,3}\d+)", normalize_formula(f)):
                            cc0, rr0, cc1, rr1 = range_boundaries(m[1])
                            if cc0 <= c0 + w and cc1 >= c0 + 1 and rr0 <= hi and rr1 >= lo:
                                downstream += 1
                                break
                    kinds = Counter(k for h in hits for k in h[2])
                    emit(
                        "any_position_midpoint_and_sd_mean",
                        None,
                        a=[sheet.name, "block", c0 + 1, lo, hi, " | ".join(" / ".join(sheet.header_lines(lo, c)) for c in cols)],
                        mode="any_position_midpoint",
                        width=w,
                        n=int(hp.sum()),
                        matched=len(rows_hit),
                        positions=sorted(Counter(int(h[1]) + 1 for h in hits).items()),
                        kinds=dict(kinds),
                        downstream=downstream,
                        rows=[h[0] for h in hits[:12]],
                    )
                    used.update(range(c0, c0 + w))
                    break
            if c0 in used:
                break


# ---------------------------------------------------------------------------
# Rule 6: piecewise_scaled_curve
# ---------------------------------------------------------------------------


def piecewise_scaled_curve(columns, emit):
    groups = defaultdict(list)
    for col in columns:
        if (
            len(col.x) >= 20
            and np.all(col.x != 0)
            and col.eligible
            and not DERIVED.search(col.label)
            and np.mean(col.dec >= 3) >= 0.8
        ):
            groups[len(col.x)].append(col)
    budget = CURVE_PAIRS
    for n, group in groups.items():
        if len(group) < 2:
            continue
        X = np.array([c.x for c in group])
        for i, a in enumerate(group):
            if budget <= 0:
                return
            rest = X[i + 1 :]
            budget -= len(rest)
            R = rest / a.x
            jump = abs(np.diff(R, axis=1)) > 1e-4 * np.maximum(abs(R[:, 1:]), abs(R[:, :-1]))
            nb = jump.sum(axis=1)
            for j in np.flatnonzero((nb >= 1) & (nb <= 2)):
                k = np.median(R[j])
                if np.max(abs(R[j] - k)) <= 1e-2 * abs(k):
                    continue  # one global scale already explains the pair
                b = group[i + 1 + j]
                if a.sheet is b.sheet and a.start != b.start:
                    continue
                if b.formula_rows.any() or a.formula_rows.any():
                    continue
                cuts = np.flatnonzero(jump[j]) + 1
                segments = np.split(np.arange(n), cuts)
                if min(map(len, segments)) < 6:
                    continue
                r = R[j]
                ks = []
                for seg in segments:
                    ks.append(float(np.median(r[seg])))
                    if np.max(abs(r[seg] - ks[-1])) >= 1e-4 * abs(ks[-1]):
                        break
                else:
                    if all(abs(p - q) / max(abs(p), abs(q)) >= 0.02 for p, q in zip(ks, ks[1:])):
                        emit(
                            "piecewise_scaled_curve",
                            a,
                            b=b.ref,
                            b_asset=b.sheet.asset,
                            n=n,
                            scales=ks,
                            breakpoints_b=[int(b.start + c) for c in cuts],
                            segment_lengths=[len(s) for s in segments],
                            global_max_rel_err=float(np.max(abs(R[j] - k)) / abs(k)),
                        )


# ---------------------------------------------------------------------------
# Rule 7: prism_duplicate_fit_stats
# ---------------------------------------------------------------------------


def prism_duplicate_fit_stats(sheet, columns, emit):
    labels = defaultdict(list)
    for (r, c), t in sheet.text.items():
        if PRISM_LABEL.match(t):
            labels[c].append(r)
    for c0, rows in labels.items():
        rows = sorted(r for r in rows if 1 <= r <= sheet.values.shape[0])
        if len(rows) < 4:
            continue
        first = rows[0]
        right = [c for c in range(c0 + 1, min(c0 + 21, sheet.values.shape[1] + 1))]
        vals = {c: np.array([sheet.values[r - 1, c - 1] for r in rows]) for c in right}

        def name(c):
            for r in range(first - 1, max(0, first - 8), -1):
                t = sheet.text.get((r, c))
                if t and not PRISM_LABEL.match(t):
                    return t
            return ""

        for p, q in combinations(right, 2):
            u, v = vals[p], vals[q]
            same = np.isfinite(u) & (u == v)
            idx = [
                i
                for i in np.flatnonzero(same)
                if u[i] not in (0.0, 1.0) and u[i] != round(u[i]) and significant(u[i]) >= 4
            ]
            if len(idx) < 8:
                continue
            na, nb = name(p), name(q)
            if not na or not nb or na.casefold() == nb.casefold():
                continue
            raw = {}
            for col in columns:
                if col.sheet is sheet and col.index in (p, q) and col.start <= rows[-1] and col.end >= first:
                    continue
                for nm in (na, nb):
                    if nm.casefold() in (h.casefold() for h in col.headers):
                        raw.setdefault(nm, col)
            if len(raw) < 2:
                continue
            xa, xb = raw[na].x, raw[nb].x
            m = min(len(xa), len(xb))
            if np.array_equal(xa[:m], xb[:m]):
                continue
            emit(
                "prism_duplicate_fit_stats",
                None,
                a=[sheet.name, "column", p, first, rows[-1], na],
                b=[sheet.name, "column", q, first, rows[-1], nb],
                b_asset=sheet.asset,
                n=len(idx),
                parameters=[sheet.text[rows[i], c0] for i in idx[:16]],
                values=[float(u[i]) for i in idx[:16]],
                raw_a=raw[na].ref,
                raw_b=raw[nb].ref,
                raw_differs=True,
            )


# ---------------------------------------------------------------------------
# Paper driver
# ---------------------------------------------------------------------------


class Paper:
    def __init__(self):
        self.sheets = []
        self.columns = []
        self.hits = defaultdict(list)
        self.keys = set()
        self.drops = Counter()
        self.budget = [PAPER_CELLS]
        self.current = ""

    def add(self, path, asset):
        for sheet in load(path, asset, self.budget):
            if v8.Paper.disclosed(sheet.name):
                continue
            self.sheets.append(sheet)
            cols = columns_of(sheet)
            room = MAX_COLUMNS - len(self.columns)
            if len(cols) > room:
                self.drops["columns"] += len(cols) - room
                cols = cols[: max(room, 0)]
            self.columns.extend(cols)

    def emit(self, rule, segment, **evidence):
        ref = evidence.pop("a", None) or (segment.ref if segment is not None else None)
        asset = segment.sheet.asset if segment is not None else self.current
        key = rule, asset, json_key(ref), json_key(evidence.get("b"))
        if key in self.keys:
            return
        self.keys.add(key)
        if len(self.hits[rule]) >= EMIT_CAP:
            self.drops[rule] += 1
            return
        self.hits[rule].append(dict(rule=rule, module=MODULE, asset=asset, score=0.98, a=ref, **evidence))

    def run(self):
        emit = self.emit
        for sheet in self.sheets:
            self.current = sheet.asset
            if sheet.formulas:
                formula_breakpoint_splice(sheet, self.columns, emit)
                stdev_includes_mean(sheet, emit)
            midpoint_blocks(sheet, emit)
            prism_duplicate_fit_stats(sheet, self.columns, emit)
        self.current = ""
        cross_panel_sd_scaling(error_columns(self.columns), emit)
        eligible = [c for c in self.columns if c.eligible]
        background = Background()
        aligned, multiset = tail_candidates(eligible)
        for a, b in aligned:
            fractional_tail_null_scored(a, b, eligible, background, emit)
            lag_shift(a, b, emit)
        for a, b in multiset:
            block_reorder(a, b, emit)
        piecewise_scaled_curve(self.columns, emit)
        if self.drops:
            LOG.info("v10 cap drops %s", dict(self.drops))
        return [jsonable(h) for group in self.hits.values() for h in group]


def json_key(value):
    return repr(value)


def jsonable(value):
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def scan_paper(paths, *, disclosed=(), xml=(), only=False):
    """Run the v10 rules over every workbook of a paper; add v9 unless `only`."""
    paths = [Path(p) for p in paths]
    xml = tuple(map(Path, xml))
    paper = Paper()
    seen = set()
    for path in paths:
        if path.name in disclosed:
            continue  # disclosed simulations are out of scope for v10
        try:
            digest = hashlib.sha256(path.read_bytes()).digest()
        except OSError:
            continue
        if digest in seen:
            continue
        seen.add(digest)
        try:
            paper.add(path, path.name)
        except Exception as exc:  # malformed workbooks must not abort the paper
            LOG.warning("v10 skipped %s: %s", path.name, exc)
    hits = paper.run()
    if only:
        return hits
    return hits + v9.scan_paper(paths, disclosed=disclosed, xml=xml, only=False)


def scan(path):
    return scan_paper([path], only=True)

