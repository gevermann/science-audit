"""Read-only supplement screening. Matches are review leads, never findings.

Dependencies: numpy, python-calamine, xlrd (BIFF formula audit), lxml.
Use scan_paper with all paths for ONE paper, and optionally its JATS.
"""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import math
import re
import stat
import struct
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

import numpy as np
import xlrd
from lxml import etree
from python_calamine import CalamineWorkbook

FORMATS = {".xls", ".xlsx", ".ods", ".txt", ".zip", ".csv", ".tsv"}
BIFF = (b"\x09\x00", b"\x09\x02", b"\x09\x04", b"\x09\x08")
MIB = 1024**2
MAX_CELLS = 12_000_000


def norm(v):
    return " ".join(re.sub(r"[_-]+", " ", str(v).casefold()).split())


def number(v):
    try:
        x = float(v)
        if math.isfinite(x):
            return x or 0.0
    except (TypeError, ValueError, OverflowError):
        pass
    return math.nan


def checked(z, limit):
    infos = z.infolist()
    if len(infos) > 4096 or sum(i.file_size for i in infos) > limit:
        raise ValueError("zip budget")
    names = set()
    for i in infos:
        p = PurePosixPath(i.filename)
        if (
            p.is_absolute()
            or ".." in p.parts
            or re.search(r"[:\\]", i.filename)
            or stat.S_ISLNK(i.external_attr >> 16)
            or i.flag_bits & 1
            or str(p) in names
            or i.file_size > max(1024**2, 250 * i.compress_size)
        ):
            raise ValueError("unsafe zip member")
        names.add(str(p))
    return sorted(infos, key=lambda i: i.filename)


def documents(name, data):
    if data.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if (
                "xl/workbook.xml" in z.namelist()
                or "content.xml" in z.namelist()
                and "mimetype" in z.namelist()
            ):
                checked(z, 1024 * MIB)
            else:
                for i in checked(z, 384 * MIB):
                    if (
                        Path(i.filename).suffix.lower() in FORMATS - {".zip"}
                        and not i.is_dir()
                        and "__MACOSX" not in PurePosixPath(i.filename).parts
                        and not PurePosixPath(i.filename).name.startswith("._")
                    ):
                        if i.file_size > 128 * MIB:
                            raise ValueError("zip member size")
                        yield name + "!" + i.filename, z.read(i)
                return
    yield name, data


def has_formulas(data):
    if data.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return any(
                re.search(rb"<(?:\w+:)?f[ />]|table:formula=", z.read(n))
                for n in z.namelist()
                if n.startswith("xl/worksheets/") or n == "content.xml"
            )
    if data.startswith(b"\xd0\xcf") or data[:2] in BIFF:
        from xlrd.compdoc import CompDoc

        b = data
        if data.startswith(b"\xd0\xcf"):
            c = CompDoc(data, logfile=io.StringIO())
            b = c.get_named_stream("Workbook") or c.get_named_stream("Book")
        if not b:
            return True
        j = 0
        while j + 4 <= len(b):
            k, n = struct.unpack_from("<HH", b, j)
            if k in (6, 0x206, 0x406):
                return True
            j += n + 4
    return False


def sparse_workbook(data, stats):
    """Stream sparse OOXML sheets whose declared range is unsafe to materialize."""
    from openpyxl import load_workbook

    book = load_workbook(
        io.BytesIO(data), read_only=True, data_only=True, keep_links=False
    )
    try:
        for ws in book.worksheets:
            ws.reset_dimensions()
            rows = []
            cells = 0
            for row in ws.iter_rows(values_only=True):
                end = len(row)
                while end and row[end - 1] is None:
                    end -= 1
                cells += end
                if cells > 2 * MAX_CELLS:
                    stats["cell_limit"] += 1
                    break
                rows.append(["" if v is None else v for v in row[:end]] if end else ())
            else:
                while rows and not rows[-1]:
                    rows.pop()
                if len(rows) > 1:
                    stats["tables"] += 1
                    yield ws.title, (0, 0), rows
    finally:
        book.close()


def sheets(data, stats):
    if data[:2] in BIFF:
        with xlrd.open_workbook(file_contents=data, logfile=io.StringIO()) as book:
            for sheet in book.sheets():
                if sheet.nrows * sheet.ncols > MAX_CELLS:
                    raise ValueError("BIFF cell limit")
                stats["tables"] += 1
                yield (
                    sheet.name,
                    (0, 0),
                    [sheet.row_values(i) for i in range(sheet.nrows)],
                )
        return
    if data.startswith((b"PK", b"\xd0\xcf")):
        if data.startswith(b"PK"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                checked(z, 1024 * MIB)
                # Reject sparse giant rectangles before a dense native allocation.
                for n in z.namelist():
                    if not n.startswith("xl/worksheets/sheet") or not n.endswith(
                        ".xml"
                    ):
                        continue
                    with z.open(n) as f:
                        dim = re.search(
                            rb'<dimension ref="(?:[A-Z]+[0-9]+:)?([A-Z]+)([0-9]+)"',
                            f.read(2048),
                        )
                    if dim:
                        width = 0
                        for b in dim[1]:
                            width = width * 26 + b - 64
                        if width * int(dim[2]) > 30_000_000:
                            yield from sparse_workbook(data, stats)
                            return
        with CalamineWorkbook.from_filelike(io.BytesIO(data)) as book:
            for i, name in enumerate(book.sheet_names):
                s = book.get_sheet_by_index(i)
                if s.height < 2 or s.width < 2:
                    continue
                stats["tables"] += 1
                if s.height < 3:
                    continue
                if s.height * s.width > 2 * MAX_CELLS:
                    stats["cell_limit"] += 1
                    continue
                yield name, s.start, s.to_python()
        return
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        txt = data.decode("utf16")
    elif b"\0" in data[:500]:
        raise ValueError("binary")
    else:
        try:
            txt = data.decode("utf-8-sig")
        except UnicodeError:
            txt = data.decode("cp1252", errors="replace")
    preview = txt[:65536].splitlines()[:80]
    if len(preview) < 2:
        return

    def score(d):
        counts = Counter(r.count(d) for r in preview)
        return max((v for k, v in counts.items() if k), default=0)

    sep = max("\t,;| ", key=score)
    if score(sep) < min(3, len(preview)):
        return
    rows = []
    cells = 0
    for r in csv.reader(
        io.StringIO(txt, newline=""), delimiter=sep, skipinitialspace=True
    ):
        cells += len(r)
        if cells > MAX_CELLS:
            raise ValueError("text cell limit")
        rows.append(r)
    if len(rows) >= 2 and sum(len(r) > 1 for r in rows) >= 2:
        stats["tables"] += 1
        yield "", (0, 0), rows


SUBJECT = re.compile(
    r"(?:(?:patient|participant|individual|subject|study|animal|rat|mouse|donor|child|case)\s*(?:id|code|no\.?|number|#)?|id|subjid|usubjid|patid)"
)
ARM = re.compile(
    r"(?:arm|group|cohort|treatment|allocation|treat|intervention|condition)(?: group| arm)?"
)
GROUP = re.compile(
    r"(?:arm|group|cohort|treatment|sample|replicate|condition|concentration|dose|file)(?: id| name| \(.+\))?"
)
EVENT = re.compile(
    r"\b(?:mass(?:es)?|kda|contrasts?|intensity|fluorescence|fit errors?|diffusion|amplitude|peaks?|areas?|height|width|duration|velocity|speed|displacement|fsc|ssc|cd\d+|fl\d+|apc|pe|fitc|signal|force|current|voltage|response|measurement|channel|biomarker|spike|events?|particle|tracks?|frames?|indices|counts?)\b"
)
SAMPLE = re.compile(
    r"\b(?:lfq|tmt|itraq|rep(?:licate)?|sample|specimen|patient|subject|control|ctrl|case|treated|treatment|vehicle|placebo|drug|dose|group|liver|kidney|brain|heart|tumou?r|plasma|serum|wt|ko|mutant|tissue|condition|donor|assay|intensity|abundance|qpcr|rna|rat|mouse|bio|gsm|srr)\s*[a-z]?\d*\b|^(?:1[23]\d[nc]?|[a-z]{1,3}\d{1,3})$"
)
META = re.compile(
    r"\b(?:id|index|time|grid|wave|potential|distance from|fraction|energy loss|binding energy|wavenumber|frequency|angle|position|bin|radius|temperature|sample no|rt|m/z|mz|retention|wavelength|axis|coords?|coordinates?|positions?|frame|scan|date|charge|length|mass to charge|weighting|start|end|ppm|rank|annotation|probe|accession|gene|description|visit|batch|plate|well|age group|sex|gender|day|month|year|score|scale|grade|stage|survey|item|likert|ordinal|question|code|status|indicator|flag|class|category|type|sequence|chromosome|ratio|log\d*|fold|change|imputed|derived|calculated|corrected|adjusted|total|average|mean|median|sum|stdev|sd|sem|cv|p value|fdr|zscore|reference|pool|standard|ladder|calibration|blank|qc|percentile|percent|frequency)\b|normali[sz]|\bnorm|\b(?:x|y|z)\b|^q\d+$"
)
EXCLUDE = re.compile(
    r"calibrat|ladder|standard curve|normaliz|normalis|summary|simulation|synthetic|averaged|fold change|z score"
)


def continuous(x, minimum=20):
    v = x[np.isfinite(x) & (x != 0)]
    if len(v) < minimum or len(np.unique(v)) < max(minimum // 2, len(v) * 0.6):
        return False
    if np.count_nonzero(abs(v - v.round(2)) > 1e-9) < len(v) * 0.5:
        return False
    ordered = np.sort(np.unique(v))
    steps = np.diff(ordered)
    if np.allclose(steps, steps[0], atol=1e-13, rtol=1e-8):
        return False
    return not (
        ordered[0] > 0
        and np.allclose(
            ordered[1:] / ordered[:-1], ordered[1] / ordered[0], rtol=1e-08, atol=0
        )
    )


def cell(row, j):
    return row[j] if j < len(row) else ""


def published(path):
    """Only explicit, single-level, two-or-more arm JATS tables with n headers."""
    if not path:
        return []
    root = etree.parse(
        str(path), etree.XMLParser(resolve_entities=False, no_network=True)
    )
    result = []
    for t in root.xpath("//table-wrap"):
        rows = [
            [
                " ".join("".join(c.itertext()).casefold().split())
                for c in r.xpath("./th|./td")
            ]
            for r in t.xpath("./table//tr")
        ]
        if not rows or len(rows[0]) < 3:
            continue
        labels = [re.fullmatch(r"(.+?)\s*\(n\s*=\s*(\d+)\)", h) for h in rows[0][1:]]
        if not all(labels):
            continue
        arms = {}
        for j, m in enumerate(labels, 1):
            claims = [("", "n", m[2])]
            for row in rows[1:]:
                if len(row) != len(labels) + 1:
                    continue
                var, _, kind = row[0].partition(", ")
                var = norm(var)
                if kind in ("mean (sd)", "mean ± sd"):
                    a = re.fullmatch(
                        r"(-?\d+(?:\.\d+)?)\s*(?:±\s*|\()(\d+(?:\.\d+)?)\)?", row[j]
                    )
                    if a:
                        claims.extend([(var, "mean", a[1]), (var, "sd", a[2])])
                elif kind in ("events", "n (%)") and (
                    a := re.fullmatch(r"(\d+)(?:\s*\([0-9.%]+\))?", row[j])
                ):
                    claims.append((var, "events", a[1]))
            arms[condition_name(m[1])] = claims
        if len(arms) == len(labels):
            result.append((t.get("id"), arms))
    return result


def ipd(header, body, ids, arm, location, claims):
    if header[ids] == "id" and not re.search(
        r"\b(?:clinical|patient|subject|participant|animal|mouse|rat|age|bmi|weight|glucose|biomarker|insulin|creatinine|hba1c|serum|treatment|placebo|intervention|arm|cohort)\b",
        " ".join(header),
    ):
        return
    labels = [condition_name(cell(r, arm)) for r in body]
    subjects = [str(cell(r, ids)).strip().casefold() for r in body]
    groups = set(labels)
    if "" in groups or "" in subjects or len(groups) < 2 or len(groups) > 32:
        return
    if len(set(subjects)) != len(subjects):
        return
    for table, arms in claims:
        if groups != set(arms):
            continue
        for group, items in arms.items():
            subset = [r for r, g in zip(body, labels) if g == group]
            for name, metric, value in items:
                actual = len(subset)
                if metric != "n":
                    if header.count(name) != 1:
                        continue
                    j = header.index(name)
                    x = np.array([number(cell(r, j)) for r in subset])
                    if not np.isfinite(x).all() or len(x) < 2:
                        continue
                    if metric == "events" and not set(x) <= {0, 1}:
                        continue
                    actual = {
                        "mean": x.mean,
                        "sd": lambda x=x: x.std(ddof=1),
                        "events": x.sum,
                    }[metric]()
                tol = (
                    0
                    if metric in ("events", "n")
                    else 0.5 * 10 ** -len(value.partition(".")[2])
                )
                if abs(actual - float(value)) > tol + 1e-10:
                    yield dict(
                        kind="M3-summary",
                        **location,
                        table=table,
                        group=group,
                        variable=name,
                        metric=metric,
                        printed=value,
                        actual=float(actual),
                    )
    cols = []
    for j, h in enumerate(header):
        if j in (ids, arm) or not h or META.search(h) or header.count(h) > 1:
            continue
        x = np.array([number(cell(r, j)) for r in body])
        if continuous(x, 6) and not any(np.array_equal(x, y) for _, y in cols):
            cols.append((h, x))
    if len(cols) < 4:
        return
    # Index rare, equal observations. A disagreement on an additional endpoint
    # must not mask a four-variable match. Do not emit subject identifiers.
    pairs = defaultdict(list)
    for h, x in cols:
        by_value = defaultdict(list)
        for i, v in enumerate(x):
            if v and math.isfinite(v):
                by_value[v].append(i)
        for ix in by_value.values():
            if len(ix) > 8:
                continue
            for k, i in itertools.combinations(ix, 2):
                if labels[k] != labels[i]:
                    pairs[k, i].append(h)
    for (k, i), fields in pairs.items():
        if len(fields) >= 4:
            yield dict(
                kind="M3",
                **location,
                rows=[location["header"] + 1 + r for r in (k, i)],
                arms=[labels[k], labels[i]],
                fields=fields,
            )


def matrices(header, body, location, offset, stats):
    buckets = defaultdict(list)
    for j, h in enumerate(header):
        if (
            not SAMPLE.search(h)
            or META.search(h)
            or ";" in h
            or header.count(h) != 1
            or META.search(norm(cell(body[0], j)))
        ):
            continue
        x = np.array([number(cell(r, j)) for r in body])
        keep = np.isfinite(x)
        if keep.mean() < 0.8 or not continuous(x):
            continue
        stats["sample_columns"] += 1
        v = x[keep]
        z = (v - v[0]) / np.ptp(v)
        key = (np.packbits(keep).tobytes(), tuple(np.round(abs(z[:12]), 6)))
        for old, k, y in buckets[key]:
            lo, hi = v.argmin(), v.argmax()
            a = (y[hi] - y[lo]) / (v[hi] - v[lo])
            b = y[lo] - a * v[lo]
            residual = float(np.max(abs(a * v + b - y)))
            if h == old + ".1" or old == h + ".1":
                continue
            if a != 0 and residual < 1e-10 and residual < np.ptp(y) * 1e-8:
                yield dict(
                    kind="M2",
                    **location,
                    n=len(v),
                    samples=[h, old],
                    columns=[j + offset + 1, k + offset + 1],
                    exact=bool(np.array_equal(v, y)),
                    slope=float(a),
                    intercept=float(b),
                    residual=residual,
                )
        buckets[key].append((h, j, v))


def condition_name(value):
    # A numeric group label is the same in BIFF (float) and delimited text.
    v = number(value)
    if math.isfinite(v):
        return str(v)
    return re.sub(r"\s*:\s*", ":", norm(value))


def spectra(header, body, above, location, offset, stats):
    """M2. Wavenumbers align intensity columns but never count as measurements."""
    by_signal = defaultdict(list)
    for j in range(len(header) - 1):
        if header[j : j + 2] != ["#wave", "#intensity"]:
            continue
        label = condition_name(cell(above, j))
        if not label or EXCLUDE.search(label):
            continue
        pairs = np.array(
            [(number(cell(r, j)), number(cell(r, j + 1))) for r in body], dtype="<f8"
        )
        pairs = pairs[~np.isnan(pairs).all(axis=1)]
        if (
            len(pairs) < 20
            or not np.isfinite(pairs).all()
            or not continuous(pairs[:, 1])
        ):
            continue
        stats["spectral_columns"] += 1
        key = hashlib.sha256(pairs[:, 1].tobytes()).hexdigest()
        for other, k, values in by_signal[key]:
            if other != label and np.array_equal(pairs, values):
                yield dict(
                    kind="M2",
                    **location,
                    samples=[other, label],
                    columns=[k + offset + 2, j + offset + 2],
                    n=len(pairs),
                    exact=True,
                    slope=1.0,
                    intercept=0.0,
                    residual=0.0,
                    intensity_sha256=key,
                )
        by_signal[key].append((label, j, pairs))


def streams(header, body, above, location, offset, stats):
    starts = []
    seen = set()
    for j, h in enumerate(header):
        if not h:
            seen.clear()
            continue
        if not seen or h in seen:
            starts.append(j)
            seen = set()
        seen.add(h)
    for start, end in zip(starts, starts[1:] + [len(header)]):
        fields = [
            j
            for j in range(start, end)
            if header[j]
            and not META.search(header[j])
            and not GROUP.fullmatch(header[j])
        ]
        if len(fields) < 2 or not any(EVENT.search(header[j]) for j in fields):
            continue
        condition = next(
            (j for j in range(start, end) if GROUP.fullmatch(header[j])), None
        )
        label = condition_name(cell(above, start))
        if not label:
            label = norm(location["sheet"])
            if not label or re.fullmatch(r"sheet\s*\d*|data|raw", label):
                label = norm(Path(location["file"]).stem)
        parts = defaultdict(list)
        for row in body:
            g = condition_name(cell(row, condition)) if condition is not None else label
            if g:
                parts[g].append(row)
        for g, rows in parts.items():
            if (
                len(rows) < 20
                or EXCLUDE.search(g)
                or re.fullmatch(r"all (?:supplementary )?figures|supplfig\d+[a-z]?", g)
                or len(parts) > 1000
                or re.fullmatch(
                    r"(?:(?:si|suppl(?:ementary)?\.?|extended data) )?(?:fig(?:ure)?\.?|panel|table) *s?\d+[a-z ,.()]*",
                    g,
                )
                or re.search(
                    r"\b(?:shared control|untreated|blank|standard curve)\b", g
                )
            ):
                continue
            channels = []
            for j in fields:
                x = np.array([number(cell(r, j)) for r in rows])
                if continuous(x):
                    channels.append((header[j], x))
            if len(channels) < 2 or not any(EVENT.search(n) for n, _ in channels):
                continue
            a = np.column_stack([x for _, x in channels]).astype("<f8")
            a = a[(np.isfinite(a) & (a != 0)).sum(axis=1) >= 2]
            a[~np.isfinite(a)] = -np.inf
            if len(a) < 20 or len(np.unique(a, axis=0)) < 0.8 * len(a):
                continue
            stats["streams"] += 1
            h = hashlib.sha256(a).hexdigest()
            sorted_hash = hashlib.sha256(a[np.lexsort(a.T)]).hexdigest()
            yield dict(
                **location,
                condition=g,
                first_column=start + offset + 1,
                n=len(a),
                fields=[n for n, _ in channels],
                ordered=h,
                sorted=sorted_hash,
            )


def inspect_sheet(file, sheet, origin, rows, claims, stats):
    # A combination of semantic headers is required before reading numeric columns.
    if EXCLUDE.search(norm(sheet)):
        return
    candidates = []
    for i, row in enumerate(rows[:64]):
        strings = [v for v in row if isinstance(v, str) and v]
        if (
            len(strings) < 2
            or sum(math.isfinite(number(v)) for v in row[:16]) >= 2
            and not any(SUBJECT.fullmatch(norm(v)) for v in strings[:3])
        ):
            continue
        if not any(re.search("[a-zA-Z]", v) for v in strings[:12]):
            continue
        header = list(map(norm, row))
        ids = next((j for j, v in enumerate(header) if SUBJECT.fullmatch(v)), None)
        arm = next((j for j, v in enumerate(header) if ARM.fullmatch(v)), None)
        event = any(EVENT.search(h) for h in header)
        matrix = sum(bool(SAMPLE.search(h)) for h in header) >= 2
        if event or matrix or (ids is not None and arm is not None):
            candidates.append((i, header, ids, arm, event, matrix))
    for i, header, ids, arm, event, matrix in candidates:
        if any(
            EXCLUDE.search(norm(v))
            for r in rows[max(0, i - 2) : i]
            for v in r
            if isinstance(v, str) and v
        ):
            continue
        body = list(
            itertools.takewhile(lambda r: any(v != "" for v in r), rows[i + 1 :])
        )
        loc = {"file": file, "sheet": sheet, "header": i + 1 + origin[0]}
        if ids is not None and arm is not None and body:
            stats["ipd_headers"] += 1
            yield from ipd(header, body, ids, arm, loc, claims)
        if len(body) < 20:
            continue
        if matrix:
            yield from matrices(header, body, loc, origin[1], stats)
        if event:
            if "#wave" in header and i:
                yield from spectra(header, body, rows[i - 1], loc, origin[1], stats)
            yield from streams(
                header, body, rows[i - 1] if i else [], loc, origin[1], stats
            )


def scan_paper(paths, jats=None):
    claims = published(jats)
    stats = Counter()
    errors = []
    hits = []
    streams_seen = defaultdict(list)
    for path in sorted(map(Path, paths)):
        try:
            if (
                path.stat().st_size
                > (384 if path.suffix.lower() == ".xlsx" else 256) * MIB
            ):
                raise ValueError("size")
            for file, data in documents(str(path), path.read_bytes()):
                try:
                    matches = []
                    for sheet, origin, rows in sheets(data, stats):
                        stats["sheets"] += 1
                        if len(rows) >= 21:
                            stats["high_rows"] += 1
                        matches.extend(
                            inspect_sheet(file, sheet, origin, rows, claims, stats)
                        )
                    if matches and has_formulas(data):
                        stats["formula_exclusions"] += len(matches)
                        continue
                    for x in matches:
                        if "kind" in x:
                            hits.append(x)
                            continue
                        key = (tuple(x["fields"]), x["sorted"])
                        for y in streams_seen[key]:
                            if x["condition"] != y["condition"]:
                                hits.append(
                                    {
                                        "kind": "M1",
                                        "left": y,
                                        "right": x,
                                        "ordered": x["ordered"] == y["ordered"],
                                        "n": x["n"],
                                    }
                                )
                        streams_seen[key].append(x)
                except Exception as e:  # noqa: BLE001 - isolate malformed documents in a batch
                    errors.append([file, str(e)])
        except Exception as e:  # noqa: BLE001 - isolate malformed documents in a batch
            errors.append([str(path), str(e)])
    return {"stats": dict(stats), "hits": hits, "errors": errors}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--jats")
    opts = parser.parse_args()
    print(json.dumps(scan_paper(opts.files, opts.jats), indent=2, allow_nan=False))
