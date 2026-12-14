"""Wave 16. Reproducible screens for numeric correspondences, never adjudications."""

import hashlib
import json
import math
import posixpath
import re
import sys
import time
from array import array
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import numpy as np
from lxml import etree as ET
from openpyxl.utils import column_index_from_string as number
from openpyxl.utils import get_column_letter as letter
from scipy.optimize import least_squares
from scipy.signal import find_peaks
from scipy.spatial import cKDTree

OUT = Path("data/sweeps/displaced_peak_synthetic_w16")
CACHE = OUT / "cells"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=1)
    )


def inventory():
    # These aliases are identified by the deposit's JATS, conversion log and source manifest.
    aliases = {
        "legacy.xlsx": "PMC4915678",
        "pmed.1001589.s001.xlsx": "PMC3897359",
        **{f"41420_2021_468_MOESM{i}_ESM.xlsx": "PMC8052337" for i in (5, 7)},
    }
    found = {}
    for base in ("data/papers", "data/sweeps"):
        for p in sorted(Path(base).rglob("*.[Xx][Ll][Ss][Xx]")):
            if not p.is_file():
                continue
            m = re.search(r"PMC\d+", str(p), re.IGNORECASE)
            pid = m[0].upper() if m else aliases.get(p.name, "unknown")
            digest = sha(p.read_bytes())
            rec = found.setdefault(
                (pid, digest),
                {"pid": pid, "sha": digest, "paths": [], "size": p.stat().st_size},
            )
            rec["paths"].append(str(p))
    # Earlier deep-audit mirrors appended the two-digit supplement number.
    # Collapse only when both the parent PMCID and the SHA match.
    for (pid, digest), record in list(found.items()):
        if len(pid) == 13 and (pid[:-2], digest) in found:
            found[pid[:-2], digest]["paths"].extend(record["paths"])
            del found[pid, digest]
    return sorted(found.values(), key=lambda b: (-b["size"], b["pid"], b["sha"]))


def xml(raw):
    return ET.fromstring(
        raw, parser=ET.XMLParser(resolve_entities=False, no_network=True)
    )


def elements(z, part, tag):
    with z.open(part) as f:
        for _, el in ET.iterparse(
            f, tag="{*}" + tag, events=("end",), resolve_entities=False, no_network=True
        ):
            yield el
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]


def worksheets(path):
    with ZipFile(path) as z:
        strings = (
            [
                "".join(t.text or "" for t in el.iter("{*}t"))
                for el in elements(z, "xl/sharedStrings.xml", "si")
            ]
            if "xl/sharedStrings.xml" in z.namelist()
            else []
        )
        links = {
            r.get("Id"): posixpath.normpath(
                posixpath.join("xl", r.get("Target"))
            ).lstrip("/")
            for r in xml(z.read("xl/_rels/workbook.xml.rels"))
        }
        for sheet in xml(z.read("xl/workbook.xml")).findall("{*}sheets/{*}sheet"):
            part = links[next(v for k, v in sheet.items() if k.endswith("}id"))]
            if "worksheets/" not in part:
                continue
            rows, cols, vals = array("I"), array("H"), array("d")
            labels = []
            formulas = 0
            for row in elements(z, part, "row"):
                ri = int(row.get("r", "0"))
                ci = 0
                for cell in row:
                    if not cell.tag.endswith("}c"):
                        continue
                    ref = cell.get("r")
                    ci = number(ref.rstrip("0123456789")) if ref else ci + 1
                    if not len(cell):
                        continue
                    kind = cell.get("t", "n")
                    if cell[0].tag.endswith("}f") or (
                        len(cell) > 1 and cell.find("{*}f") is not None
                    ):
                        formulas += 1
                        continue
                    v = cell[0].text
                    if kind == "n" and v and cell[0].tag.endswith("}v"):
                        try:
                            x = float(v)
                        except ValueError:
                            continue
                        if math.isfinite(x):
                            rows.append(ri)
                            cols.append(ci)
                            vals.append(x)
                    elif (ri <= 250 or ci <= 5) and len(labels) < 25000:
                        if kind == "s" and v:
                            v = strings[int(v)]
                        elif kind == "inlineStr":
                            v = "".join(t.text or "" for t in cell.iter("{*}t"))
                        elif kind != "str":
                            continue
                        if v and v.strip():
                            labels.append((ri, ci, v.strip()[:200]))
            yield (
                sheet.get("name"),
                labels,
                formulas,
                np.asarray(rows),
                np.asarray(cols),
                np.asarray(vals),
            )


def extract(b):
    stem = CACHE / b["sha"]
    dest = stem.with_suffix(".json")
    if dest.exists():
        return None
    try:
        meta = []
        arrays = {}
        p = Path(b["paths"][0])
        if sha(p.read_bytes()) != b["sha"]:
            raise ValueError("changed input")
        for i, (name, labels, f, r, c, v) in enumerate(worksheets(p)):
            meta.append((name, labels, f))
            for k, a in zip("rcv", (r, c, v)):
                arrays[str(i) + k] = a
        np.savez(stem.with_suffix(".npz"), **arrays)
        dest.write_text(json.dumps(meta, ensure_ascii=False))
    except (
        OSError,
        KeyError,
        ValueError,
        IndexError,
        BadZipFile,
        ET.XMLSyntaxError,
    ) as e:
        return (str(p), repr(e))


def prepare():
    CACHE.mkdir(parents=True, exist_ok=True)
    start = time.time()
    books = inventory()
    save(OUT / "inventory.json", books)
    todo = list(
        {
            b["sha"]: b for b in books if not (CACHE / (b["sha"] + ".json")).exists()
        }.values()
    )
    print("books", len(books), "new", len(todo), flush=True)
    from concurrent.futures import as_completed

    with ProcessPoolExecutor(5) as pool:
        for i, job in enumerate(as_completed([pool.submit(extract, b) for b in todo])):
            if error := job.result():
                print(error, flush=True)
            if i % 100 == 0:
                print(i, time.time() - start, flush=True)
    print("elapsed", time.time() - start)


BIO = re.compile(
    r"\b(?:body\s*(?:weight|mass)|weight|tumou?r|viability|proliferation|ELISA|fluorescence|animal|mice|mouse|xenograft|optical density|growth|replicates?|cell count|absorbance|bioluminescence|time course|cytokine)\b",
    re.IGNORECASE,
)
SIGNAL = re.compile(
    r"raman|spectrum|spectra|wavelength|wavenumber|intensity|xps|xrd|2θ|2theta|ftir|ft-ir|nmr|binding energy|chromatogr|uv.?vis|retention time|electrophysi|current\s*\(|transmittance|absorbance|voltage\s*\(",
    re.IGNORECASE,
)
AXIS = re.compile(
    r"^\s*(?:id|no\.?|age|date|timestamp|day[s]?|week[s]?|hours?|min|sec|index|time|sample id|animal id|patient id|wavelength|wavenumber|frequency|voltage|retention time|binding energy|energy|b\.?e\.? \(|mass/charge|m/z|dose|temperature|temp|conc\.?|concentration|dilution|distance|position|nm|x|ppm|2theta|2θ)\b|°[cf]|celsius|kelvin|dilution|concentration|calibrat|standard curve|ladder|\b(?:µm|μm|nmol|mg/ml|ng/ml|ug/ml|µg/ml|mol/l)\b",
    re.IGNORECASE,
)
DERIVED = re.compile(
    r"normaliz|normalis|relative |percent_of_|percent_change|background|blank|[△Δ]ct|qvalue|p\.adjust|richfactor|foldenrichment|log2|\b(?:lcl|ucl|lwr|upr|score|intden)\b|fold.change|%\s*(?:of|control)|calculated|converted|predicted|simulat|theoretic|\b(?:fit(?:ted)?|modelled|mean|median|average|sd|sem|error|s\.d\.|ratio|log2|p.value|fdr|reference|baseline)\b",
    re.IGNORECASE,
)
TIME = re.compile(
    r"^(?:time|days?|weeks?|hours?|minutes?|min|seconds?)\b", re.IGNORECASE
)


def digest(a):
    return sha(np.ascontiguousarray(a, dtype="<f8").tobytes())


def corr(a, b):
    x = a - a.mean()
    y = b - b.mean()
    den = np.linalg.norm(x) * np.linalg.norm(y)
    return float(np.clip(x @ y / den, -1, 1)) if den else 0.0


def decimals(x, n):
    return (
        np.count_nonzero(np.abs(x - np.rint(x)) > 1e-10) >= n and len(np.unique(x)) >= n
    )


def conversion(k):
    return k <= 0 or any(
        math.isclose(k, t, rel_tol=1e-6, abs_tol=1e-13)
        for t in (
            *[10.0**j for j in range(-9, 10)],
            *[2.0**j for j in range(-10, 11)],
            60,
            1 / 60,
            3600,
            1 / 3600,
            5,
            0.2,
            1.8,
            1 / 1.8,
        )
    )


@dataclass
class Series:
    sheet: str
    header: str
    col: int
    row: int
    y: np.ndarray
    x: np.ndarray | None = None

    def ref(self, start=0, end=None):
        end = len(self.y) if end is None else end
        a = letter(self.col)
        return {
            "sheet": self.sheet,
            "header": self.header,
            "cells": f"{a}{self.row + start}:{a}{self.row + end - 1}",
            "sha256": digest(self.y[start:end]),
        }


def empirical(y):
    if len(y) < 12 or np.ptp(y) < 1e-10:
        return False
    d = np.diff(y)
    if np.all(d >= 0) or np.all(d <= 0):
        if np.std(d) <= 0.01 * abs(np.mean(d)):
            return False
        if np.all(y > 0):
            logstep = np.diff(np.log(y))
            if np.std(logstep) <= 0.025 * abs(np.mean(logstep)):
                return False
    return np.count_nonzero(y != np.rint(y)) >= 6 and len(np.unique(y)) >= 12


def fingerprint(y):
    # Sign canonicalization lets the index also retrieve inverted affine copies.
    z = (y - y[0]) / np.ptp(y)
    if z[np.argmax(abs(z))] < 0:
        z = -z
    return sha(np.rint(z * 1e7).astype("<i4").tobytes())


def affine(x, y):
    if len(x) != len(y) or not np.ptp(x) or not np.ptp(y):
        return
    lo, hi = np.argmin(x), np.argmax(x)
    a = (y[hi] - y[lo]) / (x[hi] - x[lo])
    b = y[lo] - a * x[lo]
    error = np.max(np.abs(y - (a * x + b)))
    # One outlier cannot certify matches among tiny remaining values.
    precision = 32 * np.finfo(float).eps * (np.abs(a * x) + abs(b) + np.abs(y))
    if np.any(np.abs(y - (a * x + b)) > precision + 1e-9 * np.abs(y)):
        return
    if error <= 1e-9 * np.ptp(y) and abs(corr(x, y)) >= 0.999999999:
        return {
            "gain": float(a),
            "offset": float(b),
            "max_abs": float(error),
            "n": len(y),
            "r": corr(x, y),
            "exact": bool(np.array_equal(x, y)),
        }


def geometric(s):
    y = s.y
    if len(y) < 6 or not np.all(y > 0) or not decimals(y, 6):
        return
    # Reject orders-of-magnitude discontinuities before computing a finite CV.
    if np.ptp(np.diff(np.log(y))) > 0.01:
        return
    ratios = y[1:] / y[:-1]
    k = float(np.mean(ratios))
    cv = float(np.std(ratios) / k)
    if (
        cv >= 1e-5
        or conversion(k)
        or any(math.isclose(k, q, rel_tol=1e-5) for q in (3, 1 / 3))
        or abs(k - 1) < 1e-4
    ):
        return
    dt = np.diff(s.x) if s.x is not None else None
    return {
        "kind": "D2c",
        "source": s.ref(),
        "n": len(y),
        "ratio": k,
        "cv": cv,
        "max_abs": float(np.max(abs(y[1:] - k * y[:-1]))),
        "times": s.x.tolist() if dt is not None else None,
        "unequal_time": bool(dt is not None and np.ptp(dt) > 1e-8 and np.all(dt > 0)),
    }


def relation(x, y):
    """Find whole contiguous runs, including one discordant pair in a >=95% block.
    Report residuals on matched cells only and enumerate every exception."""
    if len(x) < 10:
        return
    for mode in ("D2a", "D2b"):
        z = (
            y - x
            if mode == "D2a"
            else np.divide(y, x, out=np.full(len(x), np.nan), where=x != 0)
        )
        # Each valid run needs a repeated transform. Test its maximal support in original order.
        if not np.isfinite(z).any():
            continue
        for t, count in Counter(np.round(z[np.isfinite(z)], 6)).most_common(3):
            if count < 5:
                continue
            k = float(np.median(z[np.abs(z - t) < 1.1e-6]))
            if mode == "D2a":
                if (
                    abs(k) < 1e-6
                    or min(abs(abs(k) - a) for a in (273.15, 32, 459.67)) < 1e-6
                ):
                    continue
                a, b = 1.0, k
            else:
                if conversion(k):
                    continue
                a, b = k, 0.0
            err = y - (a * x + b)
            ok = abs(err) <= 1e-6
            if ok.sum() < 10:
                continue
            if ok.mean() >= 0.95:
                l, h = 0, len(x)
            else:
                edges = np.flatnonzero(np.diff(np.r_[False, ok, False]))
                l, h = max(zip(edges[::2], edges[1::2]), key=lambda t: t[1] - t[0])
            sel = ok.copy()
            sel[:l] = False
            sel[h:] = False
            u, v = x[sel], y[sel]
            if (
                len(u) < 10
                or not decimals(u, 6)
                or not decimals(v, 6)
                or min(np.ptp(u), np.ptp(v)) < 1e-4
                or np.ptp(np.diff(u)) < 1e-7
            ):
                continue
            if corr(u, v) < 0.99999999:
                continue
            return (
                {
                    "kind": mode,
                    "gain": a,
                    "offset": b,
                    "r": corr(u, v),
                    "n": len(u),
                    "paired": int(h - l),
                    "max_abs": float(max(abs(err[sel]))),
                    "source_sha256": digest(u),
                    "target_sha256": digest(v),
                    "exceptions": [
                        (int(i), float(err[i])) for i in range(l, h) if not ok[i]
                    ],
                },
                int(l),
                int(h),
            )


def peaks(s):
    y = s.y
    if len(y) < 15 or np.ptp(y) < 1e-8:
        return
    where, props = find_peaks(
        y,
        prominence=max(0.08 * np.ptp(y), 3 * np.median(abs(np.diff(y)))),
        width=3,
        plateau_size=(1, 1),
    )
    for i, w in zip(where, props["widths"]):
        radius = max(7, math.ceil(1.3 * w))
        if i < radius or i + radius >= len(y):
            continue
        u = y[i - radius : i + radius + 1]
        if (
            len(np.unique(u)) < 0.85 * len(u)
            or np.any(np.diff(u[radius - 2 : radius + 3]) == 0)
            or np.max(u) != u[radius]
        ):
            continue
        z = u - np.linspace(u[0], u[-1], len(u))
        if np.max(abs(z - z[::-1])) < 0.025 * np.ptp(u):
            continue
        d1 = np.diff(z)
        d2 = np.diff(d1)
        if len(np.unique(np.round(d2 / np.ptp(u), 6))) < 10:
            continue
        yield int(i), np.r_[d1 / np.linalg.norm(d1), d2 / np.linalg.norm(d2)]


def analytic(y):
    # Non-integer centers and a sloping baseline are allowed in the nuisance model.
    t = np.linspace(-1, 1, len(y))
    u = (y - y.min()) / np.ptp(y)
    for gauss in (True, False):

        def residual(p, gauss=gauss):
            a, b, c, m, w = p
            q = ((t - m) / w) ** 2
            return a + b * t + c * (np.exp(-q) if gauss else 1 / (1 + q)) - u

        fit = least_squares(residual, [0, 0, 1, 0, 0.35], max_nfev=100)
        if np.max(abs(fit.fun)) < 0.001:
            return True
    return False


def displaced(traces):
    buckets = defaultdict(list)
    pairs = defaultdict(list)
    for j, s in enumerate(traces):
        for i, p in peaks(s):
            buckets[len(p)].append((j, i, p))
    for size, items in buckets.items():
        if len(items) < 2:
            continue
        radius = (size + 1) // 4
        tree = cKDTree([x[2] for x in items])
        for k, (j, i, p) in enumerate(items):
            near = tree.query_ball_point(p, 0.02)
            if len(near) > 20:
                continue  # repeated template, no unique correspondence
            for m in sorted(near):
                if m <= k:
                    continue
                jj, ii, q = items[m]
                if j == jj and abs(i - ii) <= 2 * radius:
                    continue
                s, t = traces[j], traces[jj]
                l, h = i - radius, i + radius + 1
                ll, hh = ii - radius, ii + radius + 1
                x = s.y[l:h]
                y = t.y[ll:hh]
                grid = s.x[l:h] if s.x is not None else np.arange(l, h)
                grid2 = t.x[ll:hh] if t.x is not None else np.arange(ll, hh)
                delta = grid2 - grid
                if np.ptp(delta) > 1e-7 * np.ptp(grid):
                    continue
                a = float((x - x.mean()) @ (y - y.mean()) / np.sum((x - x.mean()) ** 2))
                b = float(np.mean(y - a * x))
                err = float(np.max(abs(y - a * x - b)))
                r = corr(x, y)
                curv = corr(np.diff(x, 2), np.diff(y, 2))
                if (
                    a <= 0
                    or min(curv, r) < 0.9999
                    or err > 0.001 * np.ptp(y)
                    or analytic(x)
                    or analytic(y)
                ):
                    continue
                pairs[j, jj].append(
                    {
                        "source": s.ref(l, h),
                        "target": t.ref(ll, hh),
                        "gain": a,
                        "offset": b,
                        "dx": float(np.mean(delta)),
                        "grid_sha256": digest(grid),
                        "r": r,
                        "curvature_r": curv,
                        "profile_cosine": float(np.clip(p @ q / 2, -1, 1)),
                        "max_abs": err,
                        "n": len(x),
                        "centers": [i, ii],
                    }
                )
    for (j, jj), hits in pairs.items():
        hits.sort(key=lambda h: h["centers"])
        selected = []
        for hit in hits:
            # Within one trace a destination must not become another source.
            if j == jj and any(
                abs(a - b) < (hit["n"] + prev["n"]) // 2
                for prev in selected
                for a in hit["centers"]
                for b in prev["centers"]
            ):
                continue
            if all(
                min(np.subtract(hit["centers"], prev["centers"]))
                > (hit["n"] + prev["n"]) // 2
                for prev in selected
            ):
                selected.append(hit)
        independent = len(selected) >= 2 and np.ptp([h["dx"] for h in selected]) > 1e-8
        first, second = traces[j].header, traces[jj].header
        distinct = first != second and all(
            re.match(
                r"(?:sample|specimen|animal|patient)\s*[-_#]?\w+", x, re.IGNORECASE
            )
            for x in (first, second)
        )
        if independent or (
            distinct
            and len(hits) == 1
            and hits[0]["dx"] != 0
            and hits[0]["max_abs"] <= 1e-8
        ):
            yield {"kind": "D1", "peaks": selected}


def cached(b):
    stem = CACHE / b["sha"]
    with np.load(stem.with_suffix(".npz"), allow_pickle=False) as data:
        for i, (name, labels, f) in enumerate(
            json.loads(stem.with_suffix(".json").read_text())
        ):
            yield name, labels, f, *(data[str(i) + k] for k in "rcv")


def columns(rows, cols, values, minimum=6):
    order = np.argsort(cols, kind="stable")
    rows, cols, values = rows[order], cols[order], values[order]
    edges = np.r_[0, np.flatnonzero(np.diff(cols)) + 1, len(cols)]
    for i in np.flatnonzero(np.diff(edges) >= minimum):
        l, h = edges[i : i + 2]
        yield int(cols[l]), rows[l:h], values[l:h]


def blocks(name, labels, r, c, v, index):
    bycol = defaultdict(list)
    for ri, ci, label in labels:
        bycol[ci].append((ri, label))
    context = name + " " + " ".join(t for ri, ci, t in labels if ri <= 6 and ci <= 30)
    signal = bool(SIGNAL.search(context)) and not re.search(
        r"protein IDs|gene names|MS/MS count", context, re.IGNORECASE
    )
    bio = bool(BIO.search(context)) and not re.search(
        r"SMILES|relative survival|normaliz|normalis|wavelength|binding energy|concentration series|dilution series",
        context,
        re.IGNORECASE,
    )
    derived_rows = {
        ri
        for ri, ci, t in labels
        if ci <= 3 and re.search(r"normaliz|normalis|calibration", t, re.IGNORECASE)
    }
    groups = defaultdict(dict)
    axes = {}
    minimum = 1 if bio else 6
    for ci, rows, y in columns(r, c, v, minimum):
        first = int(rows[0])
        headers = [t for ri, t in bycol[ci] if ri < first and ri >= first - 5]
        header = headers[-1] if headers else ""
        if AXIS.search(header):
            if TIME.search(header) or signal:
                axes[ci] = (rows, y)
            continue
        if DERIVED.search(" ".join(headers)):
            continue
        gaps = np.flatnonzero(np.diff(rows) != 1) + 1
        if len(gaps) and len(y) >= 12 and empirical(y):
            index.append((fingerprint(y), name, ci, 0, len(y), header, digest(rows)))
        if not (signal or bio) and len(y) < 12:
            continue
        edges = np.r_[0, gaps, len(y)]
        for j in np.flatnonzero(np.diff(edges) >= minimum):
            l, h = edges[j : j + 2]
            start = int(rows[l])
            u = y[l:h]
            title = header
            if j:
                title = next(
                    (t for ri, t in reversed(bycol[ci]) if start - 4 <= ri < start),
                    header,
                )
                if AXIS.search(title) or DERIVED.search(title):
                    continue
            if len(u) >= 12 and empirical(u):
                index.append((fingerprint(u), name, ci, start, len(u), title, ""))
            if not (signal or bio):
                continue
            grid = None
            if axes:
                rr, xx = axes[max(axes)]
                k = np.searchsorted(rr, start)
                if (
                    k + len(u) <= len(rr)
                    and rr[k] == start
                    and rr[k + len(u) - 1] == start + len(u) - 1
                ):
                    grid = xx[k : k + len(u)]
            if any(start - k in derived_rows for k in range(1, 4)):
                continue
            s = Series(name, title, ci, start, u, grid)
            if (
                signal
                and len(u) >= 15
                and (
                    grid is None
                    or np.all(np.diff(grid) > 0)
                    or np.all(np.diff(grid) < 0)
                )
            ):
                yield "signal", s
            if bio and 6 <= len(u) <= 250 and title and not DERIVED.search(name):
                yield "bio", s
            if bio and not DERIVED.search(name) and len(u) <= 100:
                groups[start][ci] = s
    for cols in groups.values():
        group = []
        for ci, s in sorted(cols.items()):
            if group and (s.header or ci != group[-1].col + 1):
                if 2 <= len(group) <= 24 and group[0].header:
                    yield "block", group
                group = []
            group.append(s)
        if 2 <= len(group) <= 24 and group[0].header:
            yield "block", group


def compare_groups(a, b):
    if len(a) != len(b) or any("(fold)" in g[0].header.lower() for g in (a, b)):
        return
    units = [
        re.findall(
            r"\b(?:[unmpµμ]?g|[unmpµμ]?-?mol(?:es)?|kg|lb|oz|[munµμ]?l)\b",
            g[0].header.lower(),
        )
        for g in (a, b)
    ]
    if all(units) and units[0] != units[1]:
        return
    # Align by replicate and row, retaining original cell addresses across attrition.
    pairs = []
    for j, (s, t) in enumerate(zip(a, b)):
        n = min(len(s.y), len(t.y))
        if s.x is not None and t.x is not None and not np.array_equal(s.x[:n], t.x[:n]):
            return
        pairs.extend((i, j, s.y[i], t.y[i]) for i in range(n))
    if len(pairs) < 10:
        return
    pairs.sort()
    x, y = np.asarray([p[2:] for p in pairs]).T
    hit = relation(x, y)
    if not hit:
        return
    info, l, h = hit
    if len(a) == 1 and info["n"] < 0.95 * len(pairs):
        return
    if info["kind"] == "D2b" and info["gain"] < 1:
        reverse = relation(y, x)
        if reverse and reverse[1:] == (l, h):
            info = reverse[0]
            a, b = b, a

    def ref(group):
        return {
            "sheet": group[0].sheet,
            "header": group[0].header,
            "cells": [
                letter(group[j].col) + str(group[j].row + i)
                for i, j, _, _ in pairs[l:h]
            ],
        }

    info["exceptions"] = [
        {"pair_index": i - l, "residual": e} for i, e in info["exceptions"]
    ]
    return dict(**info, source=ref(a), target=ref(b))


def scan(sheets):
    stats = Counter()
    index = []
    hits = []
    traces = []
    groups = defaultdict(list)
    for name, labels, f, r, c, v in sheets:
        stats.update(sheets=1, formulas=f, numeric=len(v))
        for kind, item in blocks(name, labels, r, c, v, index):
            stats[kind] += 1
            if kind == "signal":
                traces.append(item)
            elif kind == "bio":
                if hit := geometric(item):
                    hits.append(hit)
                if len(item.y) >= 10:
                    # Bucket on order, invariant under either positive transform.
                    groups[
                        ("vector", np.packbits(np.diff(item.y[:9]) > 0).tobytes())
                    ].append([item])
            else:
                groups[("arm", len(item))].append(item)
    for series in groups.values():
        if len(series) > 120:
            # Subdivide very large groups by normalized increments.
            buckets = defaultdict(list)
            for g in series:
                u = g[0].y[:10]
                if np.ptp(u) > 0:
                    buckets[fingerprint(u)].append(g)
            partitions = buckets.values()
        else:
            partitions = [series]
        for subset in partitions:
            for a, b in combinations(subset, 2):
                if (
                    len(a) == 1
                    and a[0].sheet == b[0].sheet
                    and a[0].header == b[0].header
                ):
                    continue
                if hit := compare_groups(a, b):
                    hits.append(hit)
    hits.extend(displaced(traces))
    stats["vectors"] = len(index)
    return {"stats": dict(stats), "index": index, "hits": hits}


RESULTS = OUT / "verified_scan"


def one(b):
    dest = RESULTS / (b["sha"] + ".json")
    if not dest.exists():
        result = scan(cached(b))
        dest.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return b["sha"]


def sweep(books):
    from concurrent.futures import as_completed

    RESULTS.mkdir(exist_ok=True)
    start = time.time()
    with ProcessPoolExecutor(4) as pool:
        jobs = {
            pool.submit(one, b): b
            for b in {b["sha"]: b for b in books}.values()
            if (CACHE / (b["sha"] + ".json")).exists()
        }
        for i, job in enumerate(as_completed(jobs)):
            try:
                job.result()
            except (
                OSError,
                KeyError,
                ValueError,
                IndexError,
                BadZipFile,
                ET.XMLSyntaxError,
            ) as e:
                print(jobs[job]["pid"], repr(e), flush=True)
            if i % 100 == 0:
                print(i, time.time() - start, flush=True)
    print("elapsed", time.time() - start)


def vector(b, record):
    _, sheet, col, start, n, header, row_hash = record
    stem = CACHE / b["sha"]
    meta = json.loads(stem.with_suffix(".json").read_text())
    idx = str(next(i for i, a in enumerate(meta) if a[0] == sheet))
    with np.load(stem.with_suffix(".npz"), allow_pickle=False) as data:
        r, c, v = (data[idx + k] for k in "rcv")
    mask = c == col
    if start:
        mask &= (r >= start) & (r < start + n)
    rows, y = r[mask], v[mask]
    if len(y) != n or row_hash and digest(rows) != row_hash:
        raise ValueError("index drift")
    ref = Series(sheet, header, col, start, y).ref()
    if not start:
        ref["cells"] = [letter(col) + str(i) for i in rows]
    return y, dict(**ref, pmcid=b["pid"], workbook=b["sha"])


def cross_paper(books, records):
    """Use hashes only for retrieval. Refit every retained pair against original numbers."""
    groups = defaultdict(list)
    for i, index in enumerate(records):
        for rec in index:
            groups[rec[0]].append((i, rec))
    for key, items in groups.items():
        if len({books[i]["pid"] for i, _ in items}) < 2:
            continue
        # One representative per paper per fingerprint, retaining multiplicity.
        reps = {}
        counts = Counter()
        for i, rec in items:
            pid = books[i]["pid"]
            if pid not in reps:
                reps[pid] = vector(books[i], rec)
            counts[pid] += 1
        for p, q in combinations(sorted(reps), 2):
            x, a = reps[p]
            y, b = reps[q]
            if any(
                re.search(r"(?:1/Å|spatial frequency)", ref["header"], re.IGNORECASE)
                for ref in (a, b)
                if isinstance(ref, dict)
            ):
                continue
            if fit := affine(x, y):
                yield dict(
                    kind="D3",
                    signature=key,
                    source=a,
                    target=b,
                    **fit,
                    occurrences=[counts[p], counts[q]],
                    turns=int(np.sum(np.diff(np.sign(np.diff(x))) != 0)),
                )


def collect(books):
    total = Counter()
    hits = []
    records = []
    missing = []
    for b in books:
        f = RESULTS / (b["sha"] + ".json")
        if not f.exists():
            missing.append(b["pid"])
            records.append([])
            continue
        data = json.loads(f.read_text())
        total.update(data["stats"])
        hits.extend(dict(pmcid=b["pid"], workbook=b["sha"], **h) for h in data["hits"])
        records.append(data["index"])
    save(OUT / "within.json", hits)
    save(
        OUT / "stats.json",
        {
            "total": total,
            "missing": missing,
            "within": Counter(h["kind"] for h in hits),
        },
    )
    print(total, len(missing), len(hits), flush=True)
    cross = list(cross_paper(books, records))
    save(OUT / "cross.json", cross)
    print("cross", len(cross), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        prepare()
    else:
        {"scan": sweep, "collect": collect}[sys.argv[1]](
            json.loads((OUT / "inventory.json").read_text())
        )
