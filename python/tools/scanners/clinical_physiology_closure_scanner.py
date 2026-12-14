"""Clinical table consistency screens. Run as a module after preparing the snapshot.

Candidates require source review for measurement method, patient set and visit.
No database writes. Cohort ratios are tested via covariance, never ratios of means.
"""

import gzip
import json
import math
import re
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parents[2] / "data/sweeps/clinical_physiology_w7"
EPS = 1e-9
NUM = r"\d+(?:\.\d+)?"


@dataclass(frozen=True)
class Interval:
    lo: float
    hi: float

    def __add__(self, x):
        return Interval(self.lo + x.lo, self.hi + x.hi)

    def __sub__(self, x):
        return Interval(self.lo - x.hi, self.hi - x.lo)

    def scale(self, k):
        return Interval(self.lo * k, self.hi * k)

    def ratio(self, x):
        # Positive inputs only.
        return Interval(self.lo / x.hi, self.hi / x.lo)

    def widen(self, d):
        return Interval(self.lo - d, self.hi + d)

    def excludes(self, x):
        return self.lo > x.hi + EPS or self.hi < x.lo - EPS

    def pair(self):
        return [round(self.lo, 9), round(self.hi, 9)]


def exact(x):
    return Interval(x, x)


def displayed(s):
    return exact(float(s)).widen(0.5 * 10 ** -len(s.partition(".")[2]))


@lru_cache(50000)
def norm(s):
    return " ".join(
        unicodedata.normalize("NFKC", s)
        .lower()
        .translate(str.maketrans("−–‐·μ", "---.u"))
        .split()
    )


@lru_cache(50000)
def response_key(label):
    s = norm(label)
    if re.search(r"weeks?|months?|≥|>=|duration|confirmed only|unconfirmed", s):
        return
    if re.fullmatch(
        r"(?:cbr|clinical benefit rate)\s*\(?cr\s*[+/]\s*pr\s*[+/]\s*sd\)?", s
    ):
        return "cbr"
    for k, p in [
        ("yp", r"ypT0\s*/\s*(?:ypt)?is\s*[, +/]*\s*ypN0"),
        ("pcr", r"pcr|pathologi(?:c|cal) complete response"),
        ("residual", r"residual invasive disease|residual invasive cancer"),
        ("cr", "cr|complete response|complete remission"),
        ("pr", "pr|partial response|partial remission"),
        ("sd", "sd|stable disease"),
        ("pd", "pd|progressive disease|disease progression"),
        ("ne", "ne|not evaluable|nonevaluable|not assessable"),
        ("orr", "orr|(?:objective|overall) response rate"),
        ("dcr", "dcr|disease control rate"),
    ]:
        if re.fullmatch(
            "(?:"
            + p
            + r")(?:\s*\((?:cr|pr|pd|sd|ne|pcr|orr|dcr|cr[+/]pr(?:[+/]sd)?)\))?(?:[, :]*(?:n|no\.|%|\(%\)|\(?95% ci\)?|\[95% ci\]))*",
            s,
            re.IGNORECASE,
        ):
            return k


def response_value(label, cell):
    s = norm(cell)
    if m := re.fullmatch(r"(\d+)\s*\((" + NUM + r")%?\)(?:[, ]+.*)?", s):
        return int(m[1]), displayed(m[2])
    if m := re.fullmatch("(" + NUM + r")%?(?:\s*\([^)]*(?:[-–,]| to )[^)]*\))?", s):
        if "%" in s or (
            "%" in label and not re.search(r"\bn\s*\(%", label, re.IGNORECASE)
        ):
            return None, displayed(m[1])
        if m[1].isdigit():
            return int(m[1]), None
    return None, None


def denominator(header):
    n = set(re.findall(r"\bn\s*=\s*([1-9]\d*)\b", header, re.IGNORECASE))
    return int(n.pop()) if len(n) == 1 else None


def responses(rows, header, note, stats):
    """One arm. Repeated endpoint labels make the block ambiguous."""
    n = denominator(header)
    fields = {}
    non_cr_non_pd = False
    for index, (label, value) in enumerate(rows):
        text = norm(label)
        # Hematologic endpoints can incorporate additional response classes.
        if re.match(
            r"(?:vgpr|scr|very good partial response|unconfirmed complete response|minor response|minimal response)\b",
            text,
        ):
            return []
        if re.match(
            r"non[ -]?cr/non[ -]?pd|non[ -]?complete response(?: and |/)non[ -]?progressive disease",
            text,
        ):
            non_cr_non_pd = True
        if (
            text
            in (
                "number of patients analyzed",
                "number of patients analysed",
                "evaluable patients, n",
            )
            and value.isdigit()
        ):
            n = int(value) or None
        k = response_key(label)
        if k in ("orr", "dcr") and not value.strip():
            children = rows[index + 1 : index + 3]
            if {norm(key) for key, v in children} == {"yes", "no"}:
                value = next(v for key, v in children if norm(key) == "yes")
                label += " / Yes"
        if k:
            if k in fields:
                return []
            fields[k] = (label, value)
    if not ({"cr", "pr"} <= fields.keys() or "pcr" in fields):
        return []
    counts, pcts = {}, {}
    for k, (label, value) in fields.items():
        c, p = response_value(label, value)
        if c is not None:
            counts[k] = c
        if p is not None:
            pcts[k] = p
    out = []

    def compare(rule, keys, got, want, upper=False):
        stats[rule] += 1
        bad = got.lo > want.hi + EPS if upper else got.excludes(want)
        if bad:
            out.append(
                {
                    "rule": rule,
                    "observed": got.pair(),
                    "allowed": want.pair(),
                    "n": n,
                    "cells": {k: fields[k] for k in keys},
                }
            )

    parts = ["cr", "pr", "sd", "pd", "ne"]
    # A complete smaller response partition may use a different evaluable N.
    if n and all(k in counts for k in parts):
        subtotal = sum(counts[k] for k in parts)
        if 0 < subtotal < n and all(
            not pcts[k].excludes(exact(100 * counts[k] / subtotal))
            for k in parts
            if k in pcts
        ):
            n = None
    for end, keys in [
        ("orr", ["cr", "pr"]),
        ("dcr", ["cr", "pr", "sd"]),
        ("cbr", ["cr", "pr", "sd"]),
    ]:
        if end not in fields or (non_cr_non_pd and end != "orr"):
            continue
        if all(k in counts for k in keys):
            total = sum(counts[k] for k in keys)
            if end in counts:
                compare(
                    "L1_" + end + "_count",
                    keys + [end],
                    exact(counts[end]),
                    exact(total),
                )
            if end in pcts and n:
                compare(
                    "L1_" + end + "_percent",
                    keys + [end],
                    pcts[end],
                    exact(100 * total / n),
                )
        if end in pcts and all(k in pcts for k in keys):
            compare(
                "L1_" + end + "_sum",
                keys + [end],
                pcts[end],
                sum((pcts[k] for k in keys), exact(0)),
            )
    for data, suffix in [(counts, "count"), (pcts, "percent")]:
        keys = [k for k in parts if k in data]
        if len(keys) < 4 or not {"cr", "pr", "sd", "pd"} <= set(keys):
            continue
        if data is counts:
            if n:
                compare(
                    "L1_partition_" + suffix,
                    keys,
                    exact(sum(data[k] for k in keys)),
                    exact(n),
                    True,
                )
        else:
            compare(
                "L1_partition_" + suffix,
                keys,
                sum((data[k] for k in keys), exact(0)),
                exact(100),
                True,
            )
    if n and {"cr", "pr"} <= fields.keys():
        for k in parts:
            if k in counts and k in pcts:
                compare("L1_category_percent", [k], pcts[k], exact(100 * counts[k] / n))
    if "pcr" in fields:
        context = norm(note + " " + fields["pcr"][0])
        if re.search(
            r"(?:pcr|pathologic(?:al)? complete response).{0,65}ypt0\s*/\s*(?:ypt)?is[ ,+/]*(?:and )?ypn0\b",
            context,
        ):
            if "yp" in counts:
                if "pcr" in counts:
                    compare(
                        "L1_pcr",
                        ["pcr", "yp"],
                        exact(counts["pcr"]),
                        exact(counts["yp"]),
                    )
                if n and "pcr" in pcts:
                    compare(
                        "L1_pcr_percent",
                        ["pcr", "yp"],
                        pcts["pcr"],
                        exact(100 * counts["yp"] / n),
                    )
            if n and {"pcr", "residual"} <= counts.keys():
                compare(
                    "L1_residual",
                    ["pcr", "residual"],
                    exact(counts["pcr"] + counts["residual"]),
                    exact(n),
                    True,
                )
    return out


UNITS = re.compile(
    r"(?<![a-z])(?:mmhg|kpa|mg/dl|mmol/l|meq/l|umol/l|ml/m2|ml|cm2|cm|10\^?9/l|10\^?3/ul|%)(?![a-z0-9/])"
)
ALIASES = {
    "sbp": "sbp|systolic (?:blood pressure|bp)",
    "dbp": "dbp|diastolic (?:blood pressure|bp)",
    "map": "map|mean arterial (?:blood )?pressure",
    "pp": "pp|pulse pressure",
    "edv": "(?:lv)?edv|(?:left ventricular |lv )?end[ -]diastolic volume",
    "esv": "(?:lv)?esv|(?:left ventricular |lv )?end[ -]systolic volume",
    "sv": "sv|stroke volume",
    "ef": "lvef|(?:left ventricular |lv )?ejection fraction",
    "lvotsv": "lvot (?:sv|stroke volume)",
    "ava": "ava|aortic valve area",
    "avvti": "(?:av|aortic) vti|vti av",
    "diam": "lvot diameter",
    "lvotvti": "lvot vti|vti lvot",
    "tc": "tc|total cholesterol",
    "hdl": "hdl(?:[ -]?c|[ -]cholesterol)?|high[ -]density lipoprotein cholesterol",
    "ldl": "ldl(?:[ -]?c|[ -]cholesterol)?|low[ -]density lipoprotein cholesterol",
    "nonhdl": "non[ -]?hdl(?:[ -]?c|[ -]cholesterol)?",
    "na": "sodium|na",
    "cl": "chloride|cl",
    "k": "potassium|k",
    "bicarb": "(?:actual )?(?:hco3|bicarbonate)",
    "ag": "anion gap|ag",
    "ph": "(?:arterial )?ph",
    "co2": "paco2|arterial pco2",
    "tb": "total bilirubin|tbil",
    "db": "direct bilirubin|dbil",
    "ib": "indirect bilirubin|ibil",
    "wbc": "wbc|white blood cells?(?: count)?",
    "neut": "(?:absolute )?neutrophils?(?: count)?|anc",
    "lymph": "(?:absolute )?lymphocytes?(?: count)?|alc",
    "mono": "monocytes?",
    "eos": "eosinophils?",
    "baso": "basophils?",
}
MATCH = re.compile("|".join(f"(?P<{k}>{v})" for k, v in ALIASES.items()))
EXCLUDE = re.compile(
    r"\b(?:median|iqr|interquartile|quartiles?|geometric|adjusted|change|difference|delta|range|percentile|missing|imputed)\b"
)
ID = re.compile(
    r"(?:patient|participant|subject|case|sample)(?:[ _-]?(?:id|number|no\.?|#))?|id"
)


@lru_cache(50000)
def field(label):
    if len(label) > 110:
        return
    s = norm(label)
    if EXCLUDE.search(s):
        return
    s = (
        re.sub(r"\s*/\s*", "/", s)
        .replace("mm hg", "mmhg")
        .replace("×", "")
        .replace("_", " ")
    )
    u = UNITS.findall(s)
    if len(u) > 1:
        return
    s = UNITS.sub("", s)
    s = re.sub(
        r"\b(?:mean\s*±\s*sd|calculated|serum|plasma|arterial blood gas)\b", "", s
    )
    s = re.sub(r"\s+", " ", s.strip(" ,():[]+-"))
    s = re.sub(r" \([a-z0-9-]+$", "", s)
    if m := MATCH.fullmatch(s):
        return m.lastgroup, u[0] if u else ""


@dataclass
class Measurement:
    value: Interval
    sd: float | None
    unit: str
    label: str
    cell: str


def measure(label, cell, individual, context):
    f = field(label)
    if not f:
        return
    k, u = f
    s = norm(cell)
    if not u and s.endswith("%"):
        u = "%"
    if not u and k != "ph":
        return
    m = re.fullmatch(f"({NUM})%?(?:\\s*±\\s*({NUM})%?)?", s)
    if not m:
        return
    if individual and m[2]:
        return
    if (
        not individual
        and not m[2]
        and not re.search(r"\bmeans?\b(?! arterial| blood pressure)", context)
    ):
        return
    sd = (
        displayed(m[2]).hi
        if m[2]
        and re.search(r"\b(?:sd|standard deviation)\b", context)
        and not re.search(r"\b(?:se|sem|standard error)\b", context)
        else None
    )
    return k, Measurement(displayed(m[1]), sd, u.replace("^", ""), label, cell)


def physiology(rows, header, note, stats, *, individual=False):
    context = norm(header + " " + note)
    if re.fullmatch(r"(?:p|p[ -]?value|sd|se|sem|n|or|hr)[*†‡]?", norm(header)):
        return []
    if EXCLUDE.search(context) or re.search(
        r"\bp[ -]?value|95% ci|\b(?:or|hr)\s*\(", norm(header)
    ):
        return []
    values = {}
    dup = set()
    for label, cell in rows:
        if item := measure(label, cell, individual, context):
            k, v = item
            if k in values:
                dup.add(k)
            values[k] = v
    for k in dup:
        values.pop(k)
    if len(values) < 2:
        return []
    a = {k: v.value for k, v in values.items()}
    out = []

    def same(keys, *units):
        return (
            all(k in values for k in keys)
            and len({values[k].unit for k in keys}) == 1
            and values[keys[0]].unit in units
        )

    def test(rule, target, keys, expected, *, lower=False, upper=False):
        observed = a[target]
        stats[rule] += 1
        if lower:
            bad = observed.hi + EPS < expected.lo
        elif upper:
            bad = observed.lo > expected.hi + EPS
        else:
            bad = observed.excludes(expected)
        if bad:
            out.append(
                {
                    "rule": rule,
                    "individual": individual,
                    "observed": observed.pair(),
                    "allowed": expected.pair(),
                    "cells": {
                        k: [values[k].label, values[k].cell] for k in [target, *keys]
                    },
                }
            )

    if same(["sbp", "dbp"], "mmhg"):
        if same(["pp"], "mmhg"):
            test("L2_pp", "pp", ["sbp", "dbp"], a["sbp"] - a["dbp"])
        if same(["map"], "mmhg"):
            calculated = "calculated" in norm(values["map"].label) or re.search(
                r"\bmap (?:was )?calculated .{0,40}(?:third|/3|/ 3)", context
            )
            test(
                "L2_map",
                "map",
                ["sbp", "dbp"],
                (a["sbp"] + a["dbp"].scale(2))
                .scale(1 / 3)
                .widen(0 if calculated else 6),
            )
    if same(["edv", "esv"], "ml", "ml/m2") and a["edv"].lo > 0 and a["esv"].lo >= 0:
        if same(["sv", "edv"], "ml", "ml/m2") and "doppler-derived sv" not in context:
            test("L2_sv", "sv", ["edv", "esv"], a["edv"] - a["esv"])
        if same(["ef"], "%"):
            implied = exact(100) - a["esv"].ratio(a["edv"]).scale(100)
            if individual:
                test("L2_ef", "ef", ["edv", "esv"], implied)
            elif values["edv"].sd is not None and values["ef"].sd is not None:
                # E[EDV * EF%] = 100(E[EDV]-E[ESV]). Sample SD products
                # upper-bound population covariance even without n.
                margin = values["edv"].sd * values["ef"].sd / a["edv"].lo
                test("L2_ef_mean", "ef", ["edv", "esv"], implied.widen(max(10, margin)))
    if same(["ava"], "cm2") and same(["avvti"], "cm") and a["avvti"].lo > 0:
        flow = "lvotsv" if "lvotsv" in a else "sv"
        if same([flow], "ml") and a[flow].lo > 0:
            implied = a[flow].ratio(a["avvti"])
            if individual:
                test("L2_ava", "ava", [flow, "avvti"], implied)
            elif values["avvti"].sd is not None and values["ava"].sd is not None:
                margin = values["avvti"].sd * values["ava"].sd / a["avvti"].lo
                test("L2_ava_mean", "ava", [flow, "avvti"], implied.widen(margin))
        if (
            individual
            and same(["diam", "lvotvti"], "cm")
            and min(a["diam"].lo, a["lvotvti"].lo) > 0
        ):
            q = a["lvotvti"].ratio(a["avvti"])
            area = Interval(q.lo * a["diam"].lo ** 2, q.hi * a["diam"].hi ** 2).scale(
                math.pi / 4
            )
            test("L2_ava_diameter", "ava", ["diam", "lvotvti", "avvti"], area)
    for k in ["nonhdl", "ldl"]:
        if same(["tc", "hdl", k], "mg/dl", "mmol/l"):
            test("L3_" + k, k, ["tc", "hdl"], a["tc"] - a["hdl"], upper=k == "ldl")
    if same(["tb", "db", "ib"], "mg/dl", "umol/l"):
        test("L3_bilirubin", "tb", ["db", "ib"], a["db"] + a["ib"])
    if same(["wbc", "neut", "lymph"], "109/l", "103/ul"):
        test("L3_wbc", "wbc", ["neut", "lymph"], a["neut"] + a["lymph"], lower=True)
    diff = [k for k in ("neut", "lymph", "mono", "eos", "baso") if same([k], "%")]
    if len(diff) > 1:
        test(
            "L3_diff",
            diff[0],
            diff[1:],
            exact(100) - sum((a[k] for k in diff[1:]), exact(0)),
            upper=True,
        )
    if same(["ag", "na", "cl", "bicarb"], "mmol/l", "meq/l") and not re.search(
        "albumin.correct|corrected anion|adjusted gap", context
    ):
        keys = ["na", "cl", "bicarb"]
        expected = a["na"] - a["cl"] - a["bicarb"]
        if same(["k", "ag"], "mmol/l", "meq/l"):
            # Accept either convention, including ties at interval edges.
            keys.append("k")
            if expected.excludes(a["ag"]):
                expected = expected + a["k"]
        elif a["ag"].lo > expected.hi and not re.search(
            r"without potassium|exclud(?:es|ing) potassium", context
        ):
            expected = None
        if expected is not None:
            test("L3_ag", "ag", keys, expected)
    if (
        individual
        and same(["ph"], "")
        and same(["co2"], "mmhg")
        and same(["bicarb"], "mmol/l", "meq/l")
        and min(a["co2"].lo, a["bicarb"].lo) > 0
    ):
        q = a["bicarb"].ratio(a["co2"])
        # Allow the two common solubility constants and a small analyzer margin.
        possible = Interval(
            6.1 + math.log10(q.lo / 0.0301), 6.1 + math.log10(q.hi / 0.0300)
        )
        test("L4_abg", "ph", ["bicarb", "co2"], possible.widen(0.01))
    return out


def patient_headers(headers):
    return any(ID.fullmatch(norm(h)) for h in headers)


def table_scan(t, stats, methods=""):
    h, r, note = t["h"], t["r"], t["note"]
    if re.search(
        r"stroke volume.{0,80}(?:multiplying|doppler|velocity.time integral|lvot)",
        methods,
        re.IGNORECASE,
    ):
        note += " Doppler-derived SV"
    if not h or not r:
        return
    if patient_headers(h):
        for i, row in enumerate(r, 1):
            for hit in physiology(zip(h, row), "", note, stats, individual=True):
                yield dict(hit, body_row=i)
    for j, header in enumerate(h[1:], 1):
        if re.search(r"\bp[ -]?value|95% ci|hazard ratio|odds ratio", norm(header)):
            continue
        rows = [(row[0], row[j]) for row in r if len(row) > j]
        for hit in responses(rows, header, note, stats) + physiology(
            rows, header, note, stats
        ):
            yield dict(hit, column=j + 1, header=header)
    if not patient_headers(h) and sum(bool(field(x)) for x in h) >= 2:
        for i, row in enumerate(r, 1):
            if row:
                for hit in physiology(zip(h, row), row[0], note, stats):
                    yield dict(hit, body_row=i)


def workbook_scan(book, stats):
    path = BASE / "numeric" / (book["pid"] + "-" + book["sha"])
    labels = json.loads(gzip.decompress(path.with_suffix(".json.gz").read_bytes()))
    stats["sheets"] += len(labels)
    with np.load(path.with_suffix(".npz"), allow_pickle=False) as z:
        for idx, (sheet, strings) in enumerate(labels.items()):
            # Only materialize numeric rows beneath a patient identifier and
            # at least two recognized headers. Never export subject IDs.
            ids = {i for i, j, s in strings if len(s) < 35 and ID.fullmatch(norm(s))}
            if not ids:
                continue
            headings = defaultdict(dict)
            for i, j, s in strings:
                if i in ids:
                    headings[i][j] = s
            for i, h in headings.items():
                labs = {j: s for j, s in h.items() if field(s)}
                if len(labs) < 2:
                    continue
                stats["workbook_headers"] += 1
                end = min((x for x in ids if x > i), default=1048577)
                rows = defaultdict(dict)
                ri, ci, v = [z[str(idx) + key] for key in ("rows", "cols", "values")]
                valid = (ri > i) & (ri < end) & np.isin(ci, list(labs))
                for r, c, x in zip(ri[valid], ci[valid], v[valid]):
                    rows[int(r)][int(c)] = str(int(x)) if x.is_integer() else str(x)
                for r, c, s in strings:
                    if i < r < end and c in labs:
                        rows[r][c] = s
                for r, row in rows.items():
                    for hit in physiology(
                        [(labs[c], v) for c, v in row.items()],
                        "",
                        sheet,
                        stats,
                        individual=True,
                    ):
                        yield dict(
                            hit, sheet=sheet, row=r, header_row=i, columns=list(labs)
                        )


def main():
    started = time.perf_counter()
    stats = Counter()
    hits = []
    records = json.loads(gzip.decompress((BASE / "xml.json.gz").read_bytes()))
    books = json.loads((BASE / "inventory.json").read_text())
    fresh = {x["pmcid"] for x in json.loads((BASE / "fresh.json").read_text())}
    xml = set()
    sources = defaultdict(Counter)
    for d in records:
        if d["kind"] not in ("article", "bundle"):
            continue
        xml.add(d["pid"])
        for t in d["tables"]:
            stats["tables"] += 1
            for hit in table_scan(
                t,
                sources["fresh" if d["pid"] in fresh else "cached"],
                " ".join(d.get("methods", [])),
            ):
                hits.append(dict(hit, pid=d["pid"], sha=d["sha"], table=t["name"]))
    headers = json.loads(gzip.decompress((BASE / "headers.json.gz").read_bytes()))
    for b in books:
        sheets = headers[b["pid"] + "-" + b["sha"]]
        if not any(
            sum(bool(field(label)) for i, j, label in row) >= 2
            for row in sheets.values()
        ):
            sources["xlsx"]["sheets"] += len(sheets)
            continue
        for hit in workbook_scan(b, sources["xlsx"]):
            hits.append(dict(hit, pid=b["pid"], sha=b["sha"]))
    bp = {b["pid"] for b in books}
    report = {
        "sources": sources,
        "stats": stats,
        "xml_papers": len(xml),
        "books": len(books),
        "book_papers": len(bp),
        "papers": len(xml | bp),
        "fresh": len(xml & fresh),
        "xml_paths": sum(len(r["paths"]) for r in records),
        "xlsx_paths": sum(len(b["paths"]) for b in books),
        "hits": Counter(h["rule"] for h in hits),
        "seconds": time.perf_counter() - started,
    }
    for name, value in [("hits", hits), ("stats", report)]:
        (BASE / (name + ".json")).write_text(
            json.dumps(value, indent=1, ensure_ascii=False)
        )
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
