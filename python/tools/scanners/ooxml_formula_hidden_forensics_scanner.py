"""Direct OOXML audit. Run extract then scan, or use scan_book(path).
Only review leads are returned. Never run Excel, macros or external references.
"""

import gzip
import hashlib
import json
import math
import posixpath
import re
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from zipfile import ZipFile

from lxml import etree as ET
from openpyxl.formula.translate import Translator, TranslatorError
from openpyxl.utils import column_index_from_string as number
from openpyxl.utils import get_column_letter as letter

OUT = Path("data/sweeps/ooxml_formula_w9")
CACHE = OUT / "extracted"
TRUE = ("true", "1")


def xml(z, path):
    return ET.fromstring(
        z.read(path), ET.XMLParser(resolve_entities=False, no_network=True)
    )


def elements(z, path, *tags):
    with z.open(path) as stream:
        for _, e in ET.iterparse(
            stream,
            events=("end",),
            tag=tuple("{*}" + t for t in tags),
            resolve_entities=False,
            no_network=True,
        ):
            yield e
            e.clear()
            p = e.getparent()
            while e.getprevious() is not None:
                del p[0]


def rich(e):
    return "".join(t.text or "" for t in e.iter() if t.tag.endswith("}t"))


def extract(path):
    """One metadata record per worksheet, then sparse rows. Preserve lexical v."""
    with ZipFile(path) as z:
        wb = xml(z, "xl/workbook.xml")
        rel = {
            e.get("Id"): posixpath.normpath(
                posixpath.join("xl", e.get("Target"))
            ).lstrip("/")
            for e in xml(z, "xl/_rels/workbook.xml.rels")
            if e.get("Type", "").endswith("/worksheet")
        }
        strings = (
            [rich(e) for e in elements(z, "xl/sharedStrings.xml", "si")]
            if "xl/sharedStrings.xml" in z.namelist()
            else []
        )
        for sheet in wb.findall(".//{*}sheet"):
            rid = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
            if rid not in rel:
                continue
            yield {
                "name": sheet.get("name"),
                "state": sheet.get("state", "visible"),
                "member": rel[rid],
            }
            for row in elements(z, rel[rid], "col", "row"):
                hidden = row.get("hidden") in TRUE
                if row.tag.endswith("}col"):
                    if hidden:
                        yield [0, int(row.get("min")), int(row.get("max"))]
                    continue
                cells = []
                for c in row:
                    if not c.tag.endswith("}c") or not len(c):
                        continue
                    addr = c.get("r")
                    t = c.get("t", "n")
                    v = f = None
                    for e in c:
                        if e.tag.endswith("}v"):
                            v = e.text
                        elif e.tag.endswith("}f"):
                            f = [e.text or "", e.get("si"), e.get("t")]
                    if t == "inlineStr":
                        v = rich(c)
                    elif t == "s" and v is not None:
                        v = strings[int(v)]
                    if v is not None or f is not None:
                        cells.append([addr, t, v, f])
                if cells or hidden:
                    yield [int(row.get("r")), hidden, cells]


def unpack(item):
    digest, path = item
    target = CACHE / (digest + ".gz")
    if target.exists():
        return
    try:
        with gzip.open(target.with_suffix(".tmp"), "wt", compresslevel=1) as out:
            for record in extract(path):
                out.write(json.dumps(record, separators=(",", ":")) + "\n")
        target.with_suffix(".tmp").replace(target)
    except Exception as e:  # noqa: BLE001 - record independent file failures
        return [path, repr(e)]


def inventory():
    books = defaultdict(list)
    for sub in ["papers", "sweeps", "corpus_cache"]:
        for path in sorted((Path("data") / sub).rglob("*.[xX][lL][sS][xX]")):
            if path.is_file():
                with path.open("rb") as f:
                    books[hashlib.file_digest(f, "sha256").hexdigest()].append(
                        str(path)
                    )
    return books


def save(name, obj):
    (OUT / name).write_text(
        json.dumps(obj, indent=1, ensure_ascii=False, allow_nan=False)
    )


def prepare():
    CACHE.mkdir(exist_ok=True, parents=True)
    books = inventory()
    save("books.json", books)
    tasks = sorted(
        ((k, v[0]) for k, v in books.items()), key=lambda a: -Path(a[1]).stat().st_size
    )
    with ProcessPoolExecutor(6) as pool:
        errors = [e for e in pool.map(unpack, tasks) if e]
    save("errors.json", errors)
    print(len(books), errors)


CELL = r"\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6}"
NUM = r"(?:\d+\.?\d*|\.\d+)(?:E[+-]?\d+)?"
AGG = {
    "SUM": math.fsum,
    "MEDIAN": statistics.median,
    "AVERAGE": statistics.fmean,
    "STDEV": statistics.stdev,
    "STDEV.S": statistics.stdev,
    "STDEV.P": statistics.pstdev,
    "MIN": min,
    "MAX": max,
    "COUNT": len,
}
TOKEN = re.compile(r"\s*(" + CELL + "|" + NUM + r"|[A-Z_.]+|[-+*/^(),:])")
COORD = re.compile(r"([A-Z]+)(\d+)")


def xy(addr):
    match = COORD.fullmatch(addr)
    if not match:
        raise ValueError("Unsupported reference")
    c, r = match.groups()
    return number(c), int(r)


def ref(c, r):
    return letter(c) + str(r)


def evaluate(formula, values):
    """Closed grammar. Abstain on missing, text or error inputs, names and links."""
    s = formula.strip().lstrip("=").upper().replace("_XLFN.", "").replace("$", "")
    if len(s) > 512:
        raise ValueError
    tokens = []
    i = 0
    while i < len(s):
        m = TOKEN.match(s, i)
        if not m:
            raise ValueError
        tokens.append(m[1])
        i = m.end()
    tokens.append(None)
    i = 0
    inputs = {}

    def take():
        nonlocal i
        t = tokens[i]
        i += 1
        return t

    def need(t):
        if take() != t:
            raise ValueError

    def read(addr):
        inputs[addr] = values[addr]
        return float(values[addr])

    def expr(level=0):
        t = take()
        if t == "(":
            x = expr()
            need(")")
        elif t in ("+", "-"):
            x = expr(4) * (-1 if t == "-" else 1)
        elif t in AGG:
            need("(")
            args = []
            while True:
                if tokens[i + 1] == ":":
                    c, r = xy(take())
                    need(":")
                    d, b = xy(take())
                    if d < c or b < r or (b - r + 1) * (d - c + 1) > 10000:
                        raise ValueError
                    args.extend(
                        read(ref(j, k))
                        for k in range(r, b + 1)
                        for j in range(c, d + 1)
                    )
                else:
                    args.append(expr())
                if tokens[i] != ",":
                    break
                take()
            need(")")
            x = AGG[t](args)
        elif t and COORD.fullmatch(t):
            x = read(t)
        else:
            x = float(t)
        while (
            priority := {"+": 1, "-": 1, "*": 2, "/": 2, "^": 3}.get(tokens[i], 0)
        ) > level:
            op = take()
            y = expr(priority)
            if op == "+":
                x += y
            elif op == "-":
                x -= y
            elif op == "*":
                x *= y
            elif op == "/":
                x /= y
            else:
                x = math.pow(x, y)
        return x

    result = expr()
    if tokens[i] or not math.isfinite(result):
        raise ValueError
    return result, inputs


def material(v, x):
    y = float(v)
    # Even an integer literal may reflect rounding to a whole unit.
    precision = len(v.lower().split("e")[0].partition(".")[2])
    step = 10.0 ** min(300, int(v.lower().partition("e")[2] or 0) - precision)
    return abs(x - y) > max(1e-9, 0.02 * max(abs(x), abs(y)), 0.500001 * step)


def translate(f, a, b):
    try:
        return Translator("=" + f, origin=a).translate_formula(b)[1:]
    except (TranslatorError, ValueError, IndexError, TypeError):
        return None


SKIP = re.compile(
    r"simulat|model|bootstrap|randomi[sz]|monte[ _-]*carlo|chart[ _-]*helper|lookup|scratch|power analysis|template",
    re.IGNORECASE,
)
DERIVED = re.compile(
    r"%|Δ|δ|\b(?:mean|average|sd|sem|se|std\w*|norm\w*|fold\w*|ratio\w*|relative|delta|dd?c[tq]|log\w*|auc|fit\w*|calibrat\w*|correct\w*|shift\w*|baseline\w*|unit\w*|conver\w*|time\w*|wavelength|percent\w*|display|scaled?|offset|subtracted|adjusted|background|change|index|control ratio)\b",
    re.IGNORECASE,
)
RAW = re.compile(
    r"\b(?:raw|measurements?|traces?|intensity|fluorescence|absorbance|replicates?|reps?\s*\d+|observations?|readouts?|signals?|viability|tumou?r volume|responses?|experimental)\b",
    re.IGNORECASE,
)
ARM = re.compile(
    r"\b(?:control|ctrl|vehicle|placebo|treated|untreated|treatments?|drug|dose|tissue|group|arm|condition|day|week|wt|ko|mutant|liver|heart|brain|kidney|lung|tumou?r|sham|saline|pbs|dmso)\b|\d+\s*(?:h|min|hr|µM|(?-i:nM)|mg)\b",
    re.IGNORECASE,
)
REP = re.compile(
    r"^(?:(?:biological|technical|bio|tech)\s*)?r(?:ep(?:licate)?)?\s*[._#-]?\s*([1-9]\d?)$",
    re.IGNORECASE,
)
RNG = re.compile(r"\bRAND(?:BETWEEN|ARRAY)?\s*\(", re.IGNORECASE)
LINK = re.compile(
    r"(?:(?P<sheet>'(?:[^']|'')+'|[\w.]+)!)?(?P<cell>"
    + CELL
    + r")(?:(?P<op>[*+/-])(?P<num>[+-]?"
    + NUM
    + "))?",
    re.IGNORECASE,
)


class Sheet:
    def __init__(self, meta):
        self.meta = meta
        self.labels = {}
        self.values = {}
        self.formulas = {}
        self.hidden_rows = set()
        self.hidden_cols = set()
        self.shared = {}
        self.errors = set()

    def add(self, row):
        r, h, cells = row
        if not r:
            self.hidden_cols.update(range(h, min(cells, 16384) + 1))
            return
        if h:
            self.hidden_rows.add(r)
        for a, t, v, f in cells:
            if f is not None:
                self.formulas[a] = f
                if f[1] and f[0]:
                    self.shared[f[1]] = (a, f[0])
            if v is None:
                continue
            if t == "n":
                self.values[a] = v
            elif t in ("s", "inlineStr", "str") and not f:
                self.labels[a] = v.strip()
            elif t == "e":
                self.errors.add(a)

    def formula(self, a):
        f, si, kind = self.formulas[a]
        if f:
            return f.lstrip("=")
        if kind == "shared" and si in self.shared:
            src, master = self.shared[si]
            return translate(master, src, a)
        return None

    def header(self, c, r):
        return next(
            (
                self.labels[ref(c, j)]
                for j in range(r - 1, max(0, r - 40), -1)
                if ref(c, j) in self.labels
            ),
            "",
        )

    def hidden(self, a):
        c, r = xy(a)
        return (
            r in self.hidden_rows
            or c in self.hidden_cols
            or self.meta["state"] != "visible"
        )


def read_sheets(records):
    sheet = None
    for rec in records:
        if isinstance(rec, dict):
            if sheet is not None:
                yield sheet
            sheet = Sheet(rec)
        else:
            sheet.add(rec)
    if sheet is not None:
        yield sheet


INVERSE = re.compile(r"\bT(?:INV|\.INV\.2T)\s*\(", re.IGNORECASE)


def check_inverse(s, inverse, count, emit):
    """Idea 4, same-sheet explicit literal references, fixed z scores.
    Require two complete constructions. Only human review can connect these
    cells to published observations. No inference from critical values alone.
    """
    if not (
        RAW.search(s.meta["name"]) or any(RAW.search(x) for x in s.labels.values())
    ):
        return
    formulas = {
        a: f.upper().replace("$", "").replace(" ", "").removeprefix("_XLFN.")
        for a in s.formulas
        if (f := s.formula(a))
    }
    edges = defaultdict(list)
    if len(formulas) > 100000:
        return
    for a, f in formulas.items():
        for b in set(re.findall(CELL, f)):
            edges[b].append(a)
    if sum(map(len, edges.values())) > 100000:
        return
    v = s.values

    def literal(a):
        return a in v and a not in s.formulas

    def agrees(a, x):
        return a in v and math.isclose(float(v[a]), x, rel_tol=1e-8, abs_tol=1e-10)

    groups = {}
    for t in inverse:
        m = re.fullmatch(r"T(?:INV|\.INV\.2T)\((" + CELL + r"),(\d+)\)", formulas[t])
        if not m or not literal(m[1]):
            continue
        root = m[1]
        p = float(v[root])
        n = int(m[2]) + 1
        if not (0 < p < 1 and 4 <= n <= 10000):
            continue
        from scipy.stats import t as student

        critical = float(student.isf(p / 2, n - 1))
        if not agrees(t, critical):
            continue
        for sd in edges[t]:
            pattern = (
                r"ABS\((" + CELL + ")-(" + CELL + r")\)\*SQRT\(" + str(n) + r"\)/" + t
            )
            match = re.fullmatch(pattern, formulas[sd])
            if not match or not all(literal(a) and a != root for a in match.groups()):
                continue
            mean, null = match.groups()
            center, base = float(v[mean]), float(v[null])
            numerator = abs(center - base) * math.sqrt(n)
            if not numerator or not agrees(sd, numerator / critical):
                continue
            z = {}
            for a in edges[sd]:
                m = re.fullmatch(mean + r"\+" + sd + r"\*(" + CELL + ")", formulas[a])
                if m and literal(m[1]) and m[1] != root:
                    z[a] = float(v[m[1]])
            if (
                len(z) != n
                or abs(math.fsum(z.values())) > 1e-8
                or abs(math.fsum(x * x for x in z.values()) - (n - 1)) > 1e-8
            ):
                continue
            count["inverse_constructions"] += 1
            trials = []
            for target in (p, p / 2):
                spread = numerator / float(student.isf(target / 2, n - 1))
                raw = {a: center + spread * x for a, x in z.items()}
                if target == p and not all(agrees(a, x) for a, x in raw.items()):
                    break
                if target != p and sum(not agrees(a, x) for a, x in raw.items()) < 2:
                    break
                stdev = statistics.stdev(raw.values())
                if not stdev:
                    break
                forward = float(
                    2
                    * student.sf(
                        abs(statistics.fmean(raw.values()) - base)
                        * math.sqrt(n)
                        / stdev,
                        n - 1,
                    )
                )
                if not math.isclose(forward, target, rel_tol=1e-8):
                    break
                trials.append(
                    {"target": target, "spread": spread, "raw": raw, "forward": forward}
                )
            if len(trials) == 2:
                groups[mean] = {
                    "p_cell": root,
                    "mean": mean,
                    "null": null,
                    "z": z,
                    "trials": trials,
                    "cells": {
                        a: {"f": s.formulas.get(a), "v": v[a]}
                        for a in [root, mean, null, t, sd, *z]
                    },
                }
    if len(groups) >= 2:
        emit("F1", "inverse", groups=list(groups.values()))


def cached_result(s, f):
    # Entire column references aggregate only stored numbers. Exclude errors.
    match = re.fullmatch(r"(?i)([A-Z.]+)\(\$?([A-Z]{1,3}):\$?\2\)", f)
    if match:
        name, c = match.groups()
        fn = AGG[name.upper()]
        idx = number(c.upper())
        if name.upper() != "COUNT" and any(xy(a)[0] == idx for a in s.errors):
            raise ValueError
        inputs = {a: v for a, v in s.values.items() if xy(a)[0] == idx}
        return fn(list(map(float, inputs.values()))), inputs
    return evaluate(f, s.values)


def check_formulas(s, count, emit):
    patterns = defaultdict(dict)
    inverse = []
    first_labels = {}
    for a, label in s.labels.items():
        first_labels.setdefault(xy(a)[0], label)
    name = s.meta["name"]
    v = s.values
    for a, raw in s.formulas.items():
        f = s.formula(a)
        if not f:
            count["unresolved"] += 1
            continue
        c, r = xy(a)
        if INVERSE.search(f):
            count["inverse"] += 1
            inverse.append(a)
        if not SKIP.search(name):
            rng = RNG.search(re.sub(r'"[^"]*"', "", f))
            link = LINK.fullmatch(re.sub(r"\s*([*/+-])\s*", r"\1", f.strip()))
            if rng or link:
                label = s.header(c, r) or (first_labels.get(c, "") if rng else "")
                context = name + " " + label
                # Multi-row headers, unit basis and row-specific transformations.
                upper = " ".join(
                    s.labels.get(ref(c, j), "") for j in range(max(1, r - 40), r)
                )
                rowtitle = " ".join(
                    s.labels.get(ref(j, r), "") for j in range(1, min(c, 6))
                )
                # In stacked tables a normalization label can span a block.
                block_label = next(
                    (
                        s.labels[ref(1, i)]
                        for i in range(r, max(0, r - 12), -1)
                        if ref(1, i) in s.labels
                    ),
                    "",
                )
                derived = (
                    re.fullmatch(
                        r"(?:(?:primary|patient|participant|subject|sample|study)\s*)?(?:id|identifier)",
                        label,
                        re.IGNORECASE,
                    )
                    or DERIVED.search(upper)
                    or DERIVED.search(s.labels.get(ref(c, 1), ""))
                    or re.search(
                        r"\b(?:norm\w*|fold\w*|dd?ct|ratio|calibrat\w*|shifted|baseline\w*)\b",
                        block_label,
                        re.IGNORECASE,
                    )
                    or re.search(
                        r"\b(?:blank|treatment week|for \d+\s*mg)\b",
                        label,
                        re.IGNORECASE,
                    )
                    or re.search(r"\b(?:dilut\w*|norm\w*)\b", rowtitle, re.IGNORECASE)
                )
                if (
                    not derived
                    and not DERIVED.search(context)
                    and not SKIP.search(label)
                    and (
                        RAW.search(context)
                        or ARM.search(label)
                        or (
                            rng
                            and (
                                re.search(r"fig|data|assay", name, re.IGNORECASE)
                                or any(
                                    RAW.search(v) or ARM.search(v)
                                    for v in s.labels.values()
                                )
                            )
                        )
                    )
                ):
                    kind = None
                    if rng:
                        kind = "rng"
                    elif link:
                        src = link["cell"].replace("$", "").upper()
                        sc, sr = xy(src)
                        source = s.header(sc, sr) if not link["sheet"] else ""
                        if (
                            link["op"]
                            and float(link["num"]) != (1 if link["op"] in "*/" else 0)
                            and not DERIVED.search(source)
                        ):
                            if link["sheet"] or (src in v and sc != c and sr == r):
                                kind = "scale_or_offset"
                        elif not link["op"] and (
                            link["sheet"]
                            or (
                                sr == r
                                and sc != c
                                and src in v
                                and source
                                and label
                                and source != label
                                and ARM.search(source)
                                and ARM.search(label)
                            )
                        ):
                            kind = "copy"
                    if kind:
                        emit(
                            "F1",
                            kind,
                            cell=a,
                            header=label,
                            f=raw,
                            v=v.get(a),
                            expanded=f,
                        )
        if raw[2] in ("array", "dataTable"):
            continue
        if a in v:
            try:
                result, inputs = cached_result(s, f)
            except (
                KeyError,
                ValueError,
                ArithmeticError,
                IndexError,
                TypeError,
                RecursionError,
            ):
                pass
            else:
                count["evaluated"] += 1
                if a not in inputs and material(v[a], result):
                    emit(
                        "F3",
                        "cache",
                        cell=a,
                        f=raw,
                        v=v[a],
                        expanded=f,
                        expected=result,
                        inputs=inputs,
                    )
        if re.fullmatch(r"[A-Za-z0-9_.$(),: +*/^-]+", f) and re.search(
            CELL, f, re.IGNORECASE
        ):
            # Only a single interior break bracketed by a contiguous translated run.
            patterns[c][r] = f
    if inverse and not SKIP.search(name):
        check_inverse(s, inverse, count, emit)
    for c, col in patterns.items():
        if len(col) < 5:
            continue
        for r in col:
            a = ref(c, r + 1)
            if a not in v or a in s.formulas or r + 2 not in col:
                continue
            src = ref(c, r)
            f = translate(col[r], src, a)
            if not f:
                continue
            try:
                result, inputs = evaluate(f, v)
            except (
                KeyError,
                ValueError,
                ArithmeticError,
                IndexError,
                TypeError,
                RecursionError,
            ):
                continue
            if not inputs or any(xy(i)[1] != r + 1 for i in inputs) or a in inputs:
                continue
            peers = []
            for i, step in [(r, -1), (r + 2, 1)]:
                while i in col and abs(i - r - 1) <= 6:
                    b = ref(c, i)
                    if translate(col[i], b, a) != f:
                        break
                    peers.append(b)
                    i += step
            if len(peers) >= 5 and ref(c, r + 2) in peers:
                count["breaks"] += 1
                # Multiple-comparison adjustments are probabilities capped at one.
                header = s.header(c, r + 1)
                if (
                    result > 1
                    and float(v[a]) == 1
                    and re.search(
                        r"(?:bonfer+r?oni|adjusted)\b.*\bp[ -]?value",
                        header,
                        re.IGNORECASE,
                    )
                ):
                    continue
                if material(v[a], result):
                    emit(
                        "F3",
                        "override",
                        cell=a,
                        f=None,
                        v=v[a],
                        expected=result,
                        inferred=f,
                        peers={b: s.formulas[b] for b in peers},
                        inputs=inputs,
                    )


def nontrivial(v):
    x = float(v)
    return math.isfinite(x) and x not in (0, 1, 100)


def hidden_data(s, count, emit):
    if not (s.hidden_rows or s.hidden_cols or s.meta["state"] != "visible"):
        return
    name = s.meta["name"]
    if SKIP.search(name) or DERIVED.search(name):
        return
    labels = list(s.labels.values())[:200]
    raw = RAW.search(name) or any(RAW.search(x) for x in labels)
    repeated = sum(bool(REP.fullmatch(x)) for x in labels) >= 3
    arms = any(ARM.search(x) for x in labels)
    if not (repeated or raw or arms):
        return
    hidden = {
        a: v
        for a, v in s.values.items()
        if a not in s.formulas and nontrivial(v) and s.hidden(a)
    }
    if len(hidden) < 8 or len(set(hidden.values())) < 4:
        return
    count["hidden_numeric_blocks"] += 1
    if s.meta["state"] != "visible":
        if (repeated and (arms or raw)) or (raw and arms and RAW.search(name)):
            emit(
                "F2",
                "worksheet",
                n=len(hidden),
                sample=dict(list(hidden.items())[:16]),
                labels=labels[:16],
            )
        return
    # For each hidden direction, compare the same measurement across adjacent
    # visible replicates. Do not interpret an ID column or data filter as a mean.
    for transpose in (False, True):
        masked = s.hidden_cols if transpose else s.hidden_rows
        if not masked:
            continue
        axes = defaultdict(list)
        for a in hidden:
            x, y = xy(a)
            if transpose:
                x, y = y, x
            if y in masked:
                axes[x].append(y)
        for x, ys in axes.items():

            def addr(i, x=x, transpose=transpose):
                return ref(i, x) if transpose else ref(x, i)

            lo, hi = min(ys), max(ys)
            if hi - lo > 200 or x > 16384 and not transpose:
                continue
            vis = {}
            for i, delta in ((lo - 1, -1), (hi + 1, 1)):
                while (
                    0 < i <= (16384 if transpose else 1048576)
                    and i not in masked
                    and len(vis) < 100
                ):
                    a = addr(i)
                    if a not in s.values or a in s.formulas or s.hidden(a):
                        break
                    vis[a] = s.values[a]
                    i += delta
            if len(vis) < 3:
                continue
            header = (
                s.header(x, lo)
                if not transpose
                else next(
                    (
                        s.labels[ref(j, x)]
                        for j in range(lo - 1, 0, -1)
                        if ref(j, x) in s.labels
                    ),
                    "",
                )
            )
            if DERIVED.search(header) or re.search(
                r"\b(?:id|no|number|index)\b", header, re.IGNORECASE
            ):
                continue
            if not (RAW.search(name + " " + header) or ARM.search(header) or repeated):
                continue
            omitted = {addr(i): hidden[addr(i)] for i in ys}
            vals = list(map(float, vis.values()))
            m = statistics.fmean(vals)
            full = statistics.fmean(vals + list(map(float, omitted.values())))
            if abs(full - m) <= max(0.02 * abs(m), 1e-9):
                continue
            # Require an explicit excluding mean or an extreme hidden replicate.
            summary = None
            for a in s.formulas:
                if s.hidden(a):
                    continue
                f = s.formula(a)
                if f and f.upper().startswith("AVERAGE("):
                    try:
                        z, inputs = evaluate(f, s.values)
                    except (
                        KeyError,
                        ValueError,
                        ArithmeticError,
                        IndexError,
                        TypeError,
                        RecursionError,
                    ):
                        continue
                    if set(inputs) == set(vis):
                        summary = {
                            "cell": a,
                            "f": s.formulas[a],
                            "v": s.values.get(a),
                            "expected": z,
                        }
                        break
            extreme = max(abs(float(t) - m) for t in omitted.values()) > max(
                5 * statistics.stdev(vals), abs(m) * 0.5
            )
            if summary or (
                extreme
                and (raw or repeated)
                and min(ys) > 1
                and max(ys) < max(xy(a)[int(not transpose)] for a in vis)
            ):
                emit(
                    "F2",
                    "columns" if transpose else "rows",
                    n=len(hidden),
                    header=header,
                    hidden=omitted,
                    visible=vis,
                    mean=m,
                    including_hidden=full,
                    summary=summary,
                )
                break


def precise(v):
    x = float(v)
    return (
        nontrivial(v)
        and not x.is_integer()
        and len(v.lower().split("e")[0].replace(".", "").lstrip("+-0").rstrip("0")) >= 3
    )


def vectors(s, count, emit):
    """Use complete contiguous vectors, never a sliding triple within a trace."""
    name = s.meta["name"]
    if DERIVED.search(name) or SKIP.search(name) or s.meta["state"] != "visible":
        return
    explicit = RAW.search(name)
    starts = [
        a
        for a, label in s.labels.items()
        if REP.fullmatch(label) and REP.fullmatch(label)[1] == "1"
    ]
    if not (explicit or starts):
        return
    for trans in (False, True):

        def addr(x, y, trans=trans):
            return ref(y, x) if trans else ref(x, y)

        def coords(a, trans=trans):
            return xy(a)[::-1] if trans else xy(a)

        blocks = []
        for a in starts:
            c, r = coords(a)
            n = 1
            while c + n <= (1048576 if trans else 16384):
                match = REP.fullmatch(s.labels.get(addr(c + n, r), ""))
                if not match or int(match[1]) != n + 1:
                    break
                n += 1
            if n >= 3 and c > 1:
                blocks.append((c, r, n))
        if explicit and not blocks:
            for a, label in s.labels.items():
                x, y = coords(a)
                if not ARM.search(label) or DERIVED.search(label):
                    continue
                if (
                    y > 1
                    and ARM.search(s.labels.get(addr(x, y - 1), ""))
                    and addr(x + 1, y - 1) in s.values
                ):
                    continue
                if addr(x, y + 1) in s.labels and addr(x + 1, y) in s.values:
                    blocks.append((x + 1, y - 1, 0))
        for c, r, n in blocks:
            seen = defaultdict(list)
            y = r + 1
            while y <= (16384 if trans else 1048576) and (
                label := s.labels.get(addr(c - 1, y))
            ):
                y += 1
                if DERIVED.search(label) or SKIP.search(label):
                    continue
                if not (
                    ARM.search(label) or ARM.search(s.labels.get(addr(c - 1, r), ""))
                    if r
                    else ARM.search(label)
                ):
                    continue
                cells = {}
                for j in range(n or 101):
                    a = addr(c + j, y - 1)
                    if (
                        a not in s.values
                        or a in s.formulas
                        or s.hidden(a)
                        or not precise(s.values[a])
                    ):
                        break
                    cells[a] = s.values[a]
                if n and len(cells) != n:
                    continue
                if not n and (
                    len(cells) > 100 or addr(c + len(cells), y - 1) in s.values
                ):
                    continue
                values = list(map(float, cells.values()))
                if len(values) < 3 or len(set(values)) < 3:
                    continue
                count["vectors"] += 1
                key = math.floor(values[0] * 1e6)
                for k in (key - 1, key, key + 1):
                    for old, oldvals, oldcells in seen[k]:
                        if (
                            old.casefold() != label.casefold()
                            and len(values) == len(oldvals)
                            and all(abs(x - z) < 1e-6 for x, z in zip(values, oldvals))
                        ):
                            emit(
                                "F4",
                                "vector",
                                first=old,
                                second=label,
                                left=oldcells,
                                right=cells,
                            )
                seen[key].append((label, values, cells))


def analyze(records):
    hits = []
    count = Counter()
    for s in read_sheets(records):
        count.update(
            sheets=1,
            formulas=len(s.formulas),
            hidden_sheets=int(s.meta["state"] != "visible"),
            hidden_rows=len(s.hidden_rows),
            hidden_cols=len(s.hidden_cols),
            numeric=len(s.values),
        )

        def emit(rule, kind, meta=s.meta, **evidence):
            hits.append(dict(rule=rule, kind=kind, **meta, **evidence))

        if s.formulas:
            check_formulas(s, count, emit)
        hidden_data(s, count, emit)
        vectors(s, count, emit)
    return {"counts": count, "hits": hits}


def scan_book(path):
    return analyze(extract(path))["hits"]


def scan_one(k):
    try:
        with gzip.open(CACHE / (k + ".gz"), "rt") as f:
            result = analyze(map(json.loads, f))
        return k, result
    except Exception as e:  # noqa: BLE001 - record independent file failures
        import traceback

        return k, {"error": repr(e), "trace": traceback.format_exc()}


def scan():
    from datetime import UTC, datetime

    start = datetime.now(UTC).isoformat()
    tic = time.perf_counter()
    books = json.loads((OUT / "books.json").read_text())
    results = {}
    with ProcessPoolExecutor(6) as pool, (OUT / "progress.jsonl").open("w") as log:
        for k, res in pool.map(
            scan_one,
            sorted(
                books,
                key=lambda k: (
                    -(CACHE / (k + ".gz")).stat().st_size
                    if (CACHE / (k + ".gz")).exists()
                    else 0
                ),
            ),
        ):
            results[k] = res
            print(json.dumps([k, res]), file=log, flush=True)
    counts = Counter()
    hits = []
    for k, res in results.items():
        counts.update(res.get("counts", {}))
        hits.extend(dict(sha256=k, **h) for h in res.get("hits", []))
    save("hits.json", hits)
    metrics = {
        "start": start,
        "seconds": time.perf_counter() - tic,
        "books": len(books),
        "counts": counts,
        "hits": Counter(h["kind"] for h in hits),
        "errors": {k: r for k, r in results.items() if "error" in r},
    }
    save("metrics.json", metrics)
    print(metrics)


if __name__ == "__main__":
    import sys

    {"extract": prepare, "scan": scan}[sys.argv[1]]()
