"""Wave 24. Deterministic JATS checks. Review records never write to the database."""

import gzip
import json
import math
import re
import sys
import time
from collections import Counter
from concurrent import futures
from pathlib import Path

import requests
from lxml import etree
from scipy.special import chdtrc
from scipy.stats.contingency import odds_ratio

from tools.scanners.calibration_nomogram_subgroup_closure_scanner import (
    db_ids,
    norm,
    search,
)
from tools.scanners.statcheck_continuous_pooled_closure_scanner import (
    S3,
    fetch,
    grid,
    parse,
    plain,
    prior_ids,
    prose,
    sha,
    xml_bytes,
)

OUT = Path("data/sweeps/genetics_nri_effect_w24")
TOPICS = {
    "genetics": (
        30,
        '("case-control"[tiab] OR "cases and controls"[tiab]) AND (polymorphism[ti] OR polymorphisms[ti]) AND (genotype[tiab] OR genotypes[tiab])',
    ),
    "reclassification": (
        25,
        '("net reclassification improvement"[tiab] OR "net reclassification index"[tiab]) AND (risk[ti] OR prediction[ti])',
    ),
    "trial": (
        25,
        '("number needed to treat"[tiab] OR "absolute risk reduction"[tiab] OR NNT[tiab]) AND randomized controlled trial[pt]',
    ),
}


def save(name, data):
    (OUT / name).write_text(
        json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    )


def read(name):
    return json.loads((OUT / name).read_text())


def acquire():
    dest = OUT / "fresh"
    dest.mkdir(exist_ok=True, parents=True)
    if not (OUT / "prior.json").exists():
        save("prior.json", sorted(prior_ids() | db_ids()))
    known = set(read("prior.json")) | db_ids()
    selected = [json.loads(f.read_text()) for f in sorted(dest.glob("*/metadata.json"))]
    for f in OUT.glob("*/PMC*/metadata.json"):
        m = json.loads(f.read_text())
        known.update((m["pmcid"], m["doi"]))
    for topic, (quota, query) in TOPICS.items():
        if sum(m["topic"] == topic for m in selected) >= quota:
            continue
        if topic == "trial" and (OUT / "excluded").exists():
            query = '"number needed to treat"[tiab] AND randomized controlled trial[pt] AND (randomized[ti] OR randomised[ti])'
        for m in search(query, known):
            pmc, doi = m["pmcid"], m["doi"]
            if known.intersection([pmc, doi]) or re.search(
                r"meta.analysis|protocol|guideline|systematic review",
                m["title"],
                re.IGNORECASE,
            ):
                continue
            v = pmc + ".1"
            url = S3 + v + "/" + v + ".xml"
            try:
                b = fetch(url).content
                root = parse(b)
                ids = {
                    x.get("pub-id-type"): plain(x).lower()
                    for x in root.findall("front/article-meta/article-id")
                }
                if (
                    root.get("article-type") != "research-article"
                    or root.find("body") is None
                    or ids.get("doi") != doi
                    or ids.get("pmid") != m["pmid"]
                ):
                    continue
                body = plain(root.find("body")).lower()
                if not re.search(
                    {
                        "genetics": r"hardy|\bhwep?\b",
                        "reclassification": r"reclassif|\bnri\b",
                        "trial": r"number[s]? needed to treat|absolute risk reduction|\bnnt\b",
                    }[topic],
                    body,
                ):
                    continue
                time.sleep(0.65)
                cr = fetch("https://api.crossref.org/works/" + doi).json()["message"]
                if (
                    cr["DOI"].lower() != doi
                    or cr["is-referenced-by-count"] < 40
                    or cr.get("update-to")
                ):
                    continue
            except (requests.RequestException, etree.Error, ValueError, KeyError) as e:
                print(pmc, str(e)[:180], flush=True)
                continue
            m.update(
                topic=topic,
                url=url,
                sha256=sha(b),
                citations=cr["is-referenced-by-count"],
                indexed=cr["indexed"]["date-time"],
            )
            (dest / pmc).mkdir(exist_ok=True)
            (dest / pmc / (v + ".xml")).write_bytes(b)
            save("fresh/" + pmc + "/metadata.json", m)
            known.update([pmc, doi])
            selected.append(m)
            print(len(selected), pmc, m["citations"], flush=True)
            if sum(x["topic"] == topic for x in selected) >= quota:
                break
    save("discovery.json", sorted(selected, key=lambda m: m["pmcid"]))


def article(root):
    for x in root.iter():
        if isinstance(x.tag, str) and x.tag.startswith("{"):
            x.tag = x.tag.split("}")[-1]
    ids = {
        x.get("pub-id-type"): plain(x)
        for x in root.findall("front/article-meta/article-id")
    }
    pid = ids.get("pmc") or ids.get("pmcid") or ids.get("pmcaid", "")
    if pid.isdigit():
        pid = "PMC" + pid
    tree = root.getroottree()
    tables = []
    for t in root.iter("table"):
        wrap = next(t.iterancestors("table-wrap"), t)
        ctx = " ".join(
            plain(wrap.find(tag)) for tag in ("label", "caption", "table-wrap-foot")
        )
        rows, h = grid(t)
        tables.append(
            {"path": tree.getpath(t), "ctx": ctx, "rows": rows, "head": h or 1}
        )
    paras = []
    logistic = False
    for p in root.iter("p"):
        if next(p.iterancestors("table-wrap", "ref-list", "fig"), None) is None:
            raw = "".join(prose(p))
            s = norm(re.sub(r"\baRR\b", "adjusted risk ratio", raw))
            logistic |= "logistic regression" in s
            if re.search(
                r"\bnnt|\bnnh|number[s]? needed|reclassif|\bnri|hardy|\bhwe", s
            ):
                paras.append((tree.getpath(p), s))
    return {
        "logistic": logistic,
        "pid": pid or ids.get("doi") or ids.get("pmid"),
        "doi": ids.get("doi", "").lower(),
        "paras": paras,
        "total": len(tables),
        "tables": tables,
    }


def files():
    return sorted(
        f
        for f in Path("data").rglob("*")
        if OUT not in f.parents
        and f.name.lower().endswith(
            (".xml", ".nxml", ".jats", ".xml.gz", ".nxml.gz", ".jats.gz")
        )
    )


def extract(path):
    b = xml_bytes(Path(path))
    root = parse(b)
    info = {"path": path, "sha": sha(b), "tag": root.tag}
    roots = (
        [root]
        if root.tag.split("}")[-1] == "article"
        else root.findall(".//{*}article")
    )
    return info, [article(x) for x in roots]


def index(fresh=False, replay=False):
    name = "fresh" if fresh else "cache"
    inventory = name + "_files.json"
    if not replay:
        paths = sorted((OUT / "fresh").glob("*/*.xml")) if fresh else files()
        save(inventory, [str(p) for p in paths])
    seen = set()
    meta = []

    dest = OUT / (name + ("_replay" if replay else "") + ".jsonl.gz")
    with (
        futures.ProcessPoolExecutor(5) as pool,
        gzip.open(dest, "wt", compresslevel=1) as out,
    ):
        for info, articles in pool.map(extract, read(inventory), chunksize=8):
            meta.append(info)
            if info["sha"] in seen:
                continue
            seen.add(info["sha"])
            for a in articles:
                a["source"] = info["path"]
                a["pid"] = a["pid"] or info["sha"]
                out.write(json.dumps(a, ensure_ascii=False) + "\n")
    if replay:
        assert meta == read(name + "_manifest.json")
        with (
            gzip.open(dest, "rb") as actual,
            gzip.open(OUT / (name + ".jsonl.gz"), "rb") as original,
        ):
            for chunk in iter(lambda: original.read(1024 * 1024), b""):
                assert actual.read(len(chunk)) == chunk
            assert not actual.read(1)
    else:
        save(name + "_manifest.json", meta)


def docs(name):

    with gzip.open(OUT / (name + ".jsonl.gz"), "rt") as f:
        for line in f:
            yield json.loads(line)


NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
SIGNED = rf"[+-]?{NUM}"
ADJUST = r"\badjust|\baor\b|\bairr\b|\barr\s*\(adjusted|multivari|logistic|regression|standardis|standardiz|weighted|matched pairs|propensity|stratified|model.based|imput|poisson|cox model"
CRUDE = r"\b(?:crude|unadjusted|univariate|univariable)\b"
HWE = r"\bhwep?\b|p[_ -]?hwe|hardy.{0,6}weinberg"


def column(headers, pattern):
    hits = [i for i, z in enumerate(headers) if re.search(pattern, z)]
    return hits[0] if len(hits) == 1 else None


def interval(s):
    v = float(s)
    err = 0.5 * 10 ** (-len(s.partition(".")[2]))
    return v - err, v + err


def contains(s, value):
    l, h = interval(s)
    return l - 1e-10 <= value <= h + 1e-10


def count(s):
    m = re.fullmatch(
        rf"(\d{{1,9}})(?:\s*\(\s*{NUM}\s*%?\s*\))?",
        s.replace(",", "") if re.search(r"^\d{1,3}(?:,\d{3})+(?:$|\s|\()", s) else s,
    )
    if m:
        return int(m[1])


def hwe(genotypes):
    """Conditional distribution proportional to 2**het / (hom1! het! hom2!)."""
    import numpy as np
    from scipy.special import gammaln, logsumexp

    a, b, c = genotypes
    n = a + b + c
    k = 2 * min(a, c) + b
    if not k or k > 2_000_000:
        return
    p = (2 * a + b) / (2 * n)
    expected = (n * p * p, 2 * n * p * (1 - p), n * (1 - p) ** 2)
    ps = [
        float(
            chdtrc(
                1,
                sum(
                    max(0, abs(o - e) - corr) ** 2 / e
                    for o, e in zip(genotypes, expected)
                ),
            )
        )
        for corr in (0, 0.5)
    ]
    het = np.arange(k % 2, k + 1, 2)
    hom = (k - het) // 2
    logp = (
        het * math.log(2)
        - gammaln(het + 1)
        - gammaln(hom + 1)
        - gammaln(n - het - hom + 1)
    )
    exact = float(
        np.exp(logsumexp(logp[logp <= logp[b // 2] + 1e-8]) - logsumexp(logp))
    )
    return {"pearson": ps[0], "yates": ps[1], "exact": exact}


def test_hwe(g, s, emit, loc):
    m = re.fullmatch(rf"(?:p\s*)?([<>≤≥=]?)\s*({NUM})", norm(s))
    if not m or float(m[2]) > 1 or not (ps := hwe(g)):
        return
    op, val = m.groups()
    low, high = interval(val)
    if op in (">", "≥"):
        low, high = float(val), 1
    elif op in ("<", "≤"):
        low, high = 0, float(val)
    review = (max(ps.values()) < 0.001 and low >= 0.05) or (
        min(ps.values()) > 0.1 and high <= 0.001
    )
    emit("G1b", review, loc, printed=s, genotypes=g, computed=ps)


def measures(a, n, b, m, kind):
    if not (0 < a < n and 0 < b < m):
        return
    if kind == "or":
        ratio = a * (m - b) / (b * (n - a))
        variance = 1 / a + 1 / b + 1 / (n - a) + 1 / (m - b)
    else:
        ratio = a * m / (b * n)
        variance = 1 / a + 1 / b - 1 / n - 1 / m
    f = math.exp(1.95996398454 * math.sqrt(variance))
    return ratio, ratio / f, ratio * f


def triplet(s):
    m = re.fullmatch(
        rf"({NUM})\s*[(\[]\s*({NUM})\s*(?:-|,|to)\s*({NUM})\s*[])]", norm(s)
    )
    return m.groups() if m and 0 < float(m[2]) <= float(m[1]) <= float(m[3]) else None


def matches(q, x):
    return all(contains(s, v) for s, v in zip(q, x))


def estimate_ci(h, row, index):
    if "95" in h[index]:
        return triplet(row[index])
    ci = column(h, r"95\s*%?\s*(?:c\.?i|confidence interval)")
    if ci is not None and ci == index + 1:
        return triplet(row[index] + " (" + row[ci].strip("()[]") + ")")


def genetic_or(cells, q, emit, loc, model, other):
    if not q or not (w := measures(*cells, "or")):
        return
    a, n, b, m = cells
    exact = odds_ratio([[a, n - a], [b, m - b]])
    fisher = (float(exact.statistic), *map(float, exact.confidence_interval()))
    # Require substantial disagreement with both procedures and reciprocal coding.
    alternatives = [w, fisher]
    alternatives.extend((1 / x, 1 / u, 1 / l) for x, l, u in (w, fisher))

    if other:
        # A named model alone does not specify which homozygote is the reference.
        if not (wo := measures(*other, "or")):
            return
        e, n0, f, m0 = other
        test = odds_ratio([[e, n0 - e], [f, m0 - f]])
        fo = (float(test.statistic), *map(float, test.confidence_interval()))
        alternatives.extend([wo, fo])
        alternatives.extend((1 / x, 1 / u, 1 / l) for x, l, u in (wo, fo))

    def conflict(ix):
        return all(
            not contains(q[ix], x[ix]) and abs(math.log(float(q[ix]) / x[ix])) > 0.12
            for x in alternatives
        )

    review = conflict(0) or (conflict(1) and conflict(2))
    emit(
        "G1c", review, loc, printed=q, model=model, cells=cells, woolf=w, fisher=fisher
    )


def triples(labels):
    """Three adjacent biallelic genotype labels, preserving AA/Aa/aa case."""
    for i in range(len(labels) - 2):
        seq = [re.sub(r"[/ |]", "", z.strip()) for z in labels[i : i + 3]]
        if not all(re.fullmatch("[ACGTIDacgtid]{2}", x) for x in seq):
            continue
        homo = [(i + j, x[0]) for j, x in enumerate(seq) if x[0] == x[1]]
        if len(homo) != 2:
            continue
        (l, x), (r, y) = homo
        mid = 3 * (i + 1) - l - r
        if x != y and sorted(seq[mid - i]) == sorted([x, y]):
            yield (l, mid, r), x, y


def allele(g, z, side, emit, loc):
    k = 2 * g[2 * side] + g[1]
    total = 2 * sum(g)
    m = re.fullmatch(rf"(\d+)\s*(?:\(\s*({NUM})\s*%?\s*\))?", z)
    pct = re.fullmatch(rf"({NUM})\s*%", z)
    if not pct and "." in z:
        pct = re.fullmatch(rf"({NUM})", z)
    if not m and not pct:
        return
    p = m[2] if m else pct[1]
    mismatch = bool(m and int(m[1]) != k)
    # Fixed-width formatting may pad a one-decimal frequency with zeros.
    precision = p
    if p and "." in p:
        whole, frac = p.split(".")
        precision = whole + "." + (frac.rstrip("0") or "0")
    wrong_pct = bool(
        p
        and not contains(precision, 100 * k / total)
        and not ("%" not in z and contains(p, k / total))
    )
    emit(
        "G1a",
        mismatch or wrong_pct,
        loc,
        printed=z,
        genotypes=g,
        expected=k,
        denominator=total,
        count_conflict=mismatch,
        frequency_conflict=wrong_pct,
    )


def genetics(t, h, rows, ctx, emit):
    head = t["head"]
    if not rows or not h:
        return
    raw = t["rows"][:head]
    bottom = [x.strip() for x in raw[-1]]
    hp = column(h, HWE)
    for idx, x, y in triples(bottom):
        if any(len({r[i] for i in idx}) != 1 for r in raw[:-1]):
            continue
        group = " ".join(h[i] for i in idx)
        controls = bool(re.search("control|cohort", group)) or not re.search(
            "case|patient", group + " " + ctx
        )
        for r, row in enumerate(rows, head + 1):
            if list(triples(row)):
                # The next marker can redefine the alleles.
                break
            g = [count(row[i]) for i in idx]
            if None in g or not sum(g):
                continue
            loc = {"row": r, "genotype_cols": [i + 1 for i in idx]}
            if (
                (controls or any(norm(z) in ("control", "controls") for z in row))
                and not any(norm(z) in ("case", "cases", "patients") for z in row)
                and hp is not None
                and "case" not in h[hp]
            ):
                test_hwe(g, row[hp], emit, dict(loc, col=hp + 1))
            for side, label in enumerate((x, y)):
                cols = [
                    i
                    for i, z in enumerate(bottom)
                    if z in (label, label + " allele", "Allele " + label)
                    and not (
                        ("control" in group and "case" in h[i])
                        or ("case" in group and "control" in h[i])
                    )
                ]
                if len(cols) == 1 and (
                    len(list(triples(bottom))) == 1
                    or re.search("control|case", h[cols[0]])
                ):
                    j = cols[0]
                    allele(g, row[j], side, emit, dict(loc, col=j + 1))
    case = column(h, r"\b(?:cases?|patients?)\b")
    ctrl = column(h, r"\b(?:controls?|cohort)\b")
    effect = column(h, r"\bor\b|odds ratio")
    if effect is not None and not (
        re.search(r"\b(?:crude|unadjusted)\b", ctx) and not re.search(ADJUST, ctx)
    ):
        effect = None
    for j in range(min(3, len(h))):
        labels = [z[j].strip() for z in rows]
        for idx, x, y in triples(labels):
            first, last = min(idx), max(idx)
            # Stop before the next genotype block. Alleles must have their own labels.
            end = min(len(rows), last + 9)
            for k in range(last + 1, end):
                if re.fullmatch(r"(?i)(?:rs\d+|[acgtid][/ ]?[acgtid])", labels[k]):
                    end = k
                    break
            groups = {}
            for col in (case, ctrl):
                if (
                    col is None
                    or col == j
                    or re.search(r"frequency|freq\.|allele", h[col])
                ):
                    continue
                g = [count(rows[i][col]) for i in idx]
                if None in g or not sum(g):
                    continue
                groups[col] = g
                loc = {"genotype_rows": [head + 1 + i for i in idx], "col": col + 1}
                if col == ctrl:
                    while first and not any(rows[first - 1]):
                        first -= 1
                    if first and len(set(rows[first - 1])) == 1:
                        pm = re.search(
                            rf"\bhwe\s*=\s*({NUM})\)", norm(labels[first - 1])
                        )
                        if pm:
                            test_hwe(g, pm[1], emit, dict(loc, row=head + first))
                    if hp is not None and "case" not in h[hp]:
                        vals = [
                            (i, rows[i][hp])
                            for i in idx
                            if rows[i][hp] not in ("", "-", "–")
                        ]
                        if len({v for i, v in vals}) == 1:
                            test_hwe(
                                g,
                                vals[0][1],
                                emit,
                                dict(loc, row=vals[0][0] + head + 1, p_col=hp + 1),
                            )
                    for k in range(last + 1, end):
                        if re.search(HWE, norm(labels[k])):
                            test_hwe(g, rows[k][col], emit, dict(loc, row=k + head + 1))
                for side, label in enumerate((x, y)):
                    ids = [
                        k
                        for k in range(last + 1, end)
                        if labels[k] in (label, label + " allele", "Allele " + label)
                    ]
                    if len(ids) == 1:
                        k = ids[0]
                        allele(g, rows[k][col], side, emit, dict(loc, row=k + head + 1))
            if effect is None or len(groups) != 2:
                continue
            for k in range(last + 1, end):
                label = labels[k]
                if label in (
                    x,
                    y,
                    x + " allele",
                    y + " allele",
                    "Allele " + x,
                    "Allele " + y,
                ) or re.fullmatch("(?i)allelic(?: model)?", label):
                    model = "allelic"
                elif re.fullmatch("(?i)(dominant|recessive)(?: model)?", label):
                    model = norm(label).split()[0]
                else:
                    continue
                cells = []
                other = []
                for c in (case, ctrl):
                    a, b, d = groups[c]
                    if model != "allelic":
                        other.extend((a + b if model == "dominant" else a, a + b + d))
                    cells.extend(
                        {
                            "allelic": (2 * d + b, 2 * (a + b + d)),
                            "dominant": (b + d, a + b + d),
                            "recessive": (d, a + b + d),
                        }[model]
                    )
                genetic_or(
                    cells,
                    estimate_ci(h, rows[k], effect),
                    emit,
                    {
                        "row": k + head + 1,
                        "col": effect + 1,
                        "genotype_rows": [i + head + 1 for i in idx],
                    },
                    model,
                    other,
                )


NRI_BAD = r"category[ -]?(?:free|less)|continuous (?:net reclassif|nri)|censor|kaplan|\bkm\b|ipcw|time.dependent|survival|weighted|competing risk|bootstrap.corrected"
STRATUM = r"(?:non[- ]?events?|no events?|without events?|events?|with events?|cases?|non[- ]?cases?)"
NRI = rf"(?:(?P<pre>{STRATUM}|overall|total)[ _-]+)?(?:nri|net reclassification (?:improvement|index))(?:[ _(.-]*(?P<post>{STRATUM}|overall|total)\)?)?"


def stratum(s):
    if not s or s in ["overall", "total"]:
        return "total"
    return "nonevent" if s.startswith(("no", "without")) else "event"


def reclassification(t, h, rows, ctx, emit, prose_context):
    ctx = re.sub(r"(all|cases|controls)(?=model [12]\b)", r"\1 ", ctx)
    if (
        re.search(NRI_BAD + r"|continuous", ctx)
        or not rows
        or any(
            re.search(NRI_BAD, s) and re.search(r"\bnri\b|reclassif", s)
            for _, s in prose_context
        )
    ):
        return
    if not (
        re.search(r"\b(?:old|original|base|baseline|reference|model 1)\b", ctx)
        and re.search(r"\b(?:new|updated|extended|augmented|model 2)\b", ctx)
    ):
        return
    if re.search(r"\b(?:new|updated|extended|model 2)\b", h[0]) and not re.search(
        r"\b(?:old|original|base|baseline|model 1)\b", h[0]
    ):
        return
    bottom = list(map(norm, t["rows"][t["head"] - 1]))
    blocks = {}
    totals = {}
    group_ns = {}
    current = None
    reports = []
    for i, row in enumerate(rows, t["head"] + 1):
        row = list(map(norm, row))
        label = row[0]
        if re.fullmatch(r"(cases|controls)\s*model 1", label):
            label = "events" if label.startswith("cases") else "nonevents"
        m = re.fullmatch(
            rf"(?:participants |patients )?({STRATUM})(?:\s*\(n\s*=\s*(\d+)\))?:?",
            label,
        )
        if m:
            current = stratum(m[1])
            if m[2]:
                group_ns[current] = int(m[2])
            if current not in blocks:
                blocks[current] = []
            elif len(set(filter(None, row))) == 1:
                return
        report = re.fullmatch(NRI + r"(?:\s*\(%\))?", label)
        if report:
            vals = list(dict.fromkeys(z for z in row[1:] if z))
            if len(vals) == 1 and (v := re.fullmatch(rf"({SIGNED})\s*%?", vals[0])):
                reports.append((stratum(report["pre"] or report["post"]), v[1], i))
            continue
        if not current:
            continue
        start = 1 if m else 0
        if start >= len(row):
            continue
        category = row[start]
        if category == "total":
            totals[current] = row
            continue
        if len(row) > 1 and row[1] == "n" and not start:
            start = 1
        if category and category.replace(" ", "") in [
            z.replace(" ", "") for z in bottom[start + 1 :]
        ]:
            category = category.replace(" ", "")
            blocks[current].append((i, start, category, row))
    if set(blocks) != {"event", "nonevent"}:
        return
    result = {}
    labels = None
    for group, block in blocks.items():
        k = len(block)
        if k < 2 or len({v[1] for v in block}) != 1:
            return
        start = block[0][1] + 1
        cats = [v[2] for v in block]
        if (
            cats != [z.replace(" ", "") for z in bottom[start : start + k]]
            or len(set(cats)) != k
            or (labels and labels != cats)
        ):
            return
        if len(bottom) > start + k and bottom[start + k] not in (
            "",
            "total",
            "n",
            "sum",
        ):
            return
        if (
            cats[0].startswith("high")
            or cats[-1].startswith("low")
            or cats[0].startswith((">", "≥"))
        ):
            return
        labels = cats
        matrix = [[count(z) for z in row[start : start + k]] for _, _, _, row in block]
        if any(None in r for r in matrix):
            return
        if (
            len(bottom) > start + k
            and "total" in bottom[start + k]
            and any(
                count(rec[-1][start + k]) != sum(r) for rec, r in zip(block, matrix)
            )
        ):
            return
        n = sum(map(sum, matrix))
        if not n or group_ns.get(group, n) != n:
            return
        if group in totals and [
            count(z) for z in totals[group][start : start + k]
        ] != list(map(sum, zip(*matrix))):
            return
        up = sum(sum(r[j + 1 :]) for j, r in enumerate(matrix))
        down = sum(sum(r[:j]) for j, r in enumerate(matrix))
        result[group] = {
            "n": n,
            "up": up,
            "down": down,
            "rows": [z[0] for z in block],
            "nri": (up - down) / n * (1 if group == "event" else -1),
        }
    # Link a prose estimate only to the cited table and exact category count.
    label = re.match(r"table \d+\b", norm(t["ctx"]))
    if label:
        for path, s in prose_context:
            if re.findall(r"\btable \d+\b", s) != [label[0]]:
                continue
            for marker in re.finditer(
                rf"\bnri using (?:these |the )?(two|three|four|five|\d+) risk categories (?:is|was) ({SIGNED})%",
                s,
            ):
                size = {"two": 2, "three": 3, "four": 4, "five": 5}.get(
                    marker[1], marker[1]
                )
                if int(size) == len(labels):
                    reports.append(("total", marker[2], path))
    for m in re.finditer(
        rf"\b{NRI}\s*(?:=|:|was|of)\s*({SIGNED})(?![\d.])", norm(t["ctx"])
    ):
        reports.append((stratum(m["pre"] or m["post"]), m[3], "caption/foot"))
    for group, v, i in reports:
        val = (
            sum(x["nri"] for x in result.values())
            if group == "total"
            else result[group]["nri"]
        )
        emit(
            "G2",
            not any(contains(v, val * s) for s in (1, 100)),
            {"row": i},
            component=group,
            printed=v,
            computed=val,
            groups=result,
            categories=labels,
        )


def verify(pid, source):
    import pymupdf

    dest = OUT / "verification"
    dest.mkdir(exist_ok=True)
    b = xml_bytes(Path(source))
    root = parse(b)
    ids = {
        x.get("pub-id-type"): plain(x)
        for x in root.findall("front/article-meta/article-id")
    }
    meta = {
        "xml": source,
        "sha256": sha(b),
        "ids": ids,
        "title": plain(root.find(".//article-title")),
        "journal": plain(root.find(".//journal-title")),
        "year": plain(root.find(".//pub-date/year")),
    }
    for ext, url in [
        ("pdf", f"{S3}{pid}.1/{pid}.1.pdf"),
        (
            "pubmed.xml",
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id="
            + ids["pmid"]
            + "&retmode=xml",
        ),
        ("crossref.json", "https://api.crossref.org/works/" + ids["doi"]),
    ]:
        f = dest / (pid + "." + ext)
        if not f.exists():
            time.sleep(0.65)
            try:
                f.write_bytes(fetch(url).content)
            except requests.HTTPError as exc:
                if ext != "pdf":
                    raise
                meta["missing_pdf"] = str(exc)
                continue
        meta[ext] = {"url": url, "sha256": sha(f.read_bytes())}
    pub = parse((dest / (pid + ".pubmed.xml")).read_bytes())
    assert plain(pub.find(".//MedlineCitation/PMID")) == ids["pmid"]
    meta["related"] = [
        (x.get("RefType"), plain(x)) for x in pub.findall(".//CommentsCorrections")
    ]
    meta["pubtypes"] = [plain(x) for x in pub.findall(".//PublicationType")]
    meta["xml_related"] = [dict(x.attrib) for x in root.findall(".//related-article")]
    cr = read("verification/" + pid + ".crossref.json")["message"]
    assert cr["DOI"].lower() == ids["doi"].lower()
    meta["citations"] = cr["is-referenced-by-count"]
    meta["updates"] = {
        k: v for k, v in cr.items() if k in ("update-to", "updated-by", "relation")
    }
    if "missing_pdf" in meta:
        save("verification/" + pid + ".json", meta)
        return
    with pymupdf.open(dest / (pid + ".pdf")) as pdf:
        (dest / (pid + ".txt")).write_text(
            "\n".join(
                f"PAGE {i}\n" + p.get_text(sort=True) for i, p in enumerate(pdf, 1)
            )
        )
    save("verification/" + pid + ".json", meta)


def analyze(doc):
    checks = []

    def emit(rule, review, loc, **evidence):
        checks.append(
            dict(
                rule=rule, review=bool(review), where=dict(path=path, **loc), **evidence
            )
        )

    for t in doc["tables"]:
        path = t["path"]
        if len(t["rows"]) <= t["head"]:
            continue
        h = [
            " ".join(dict.fromkeys(norm(z) for z in col if z))
            for col in zip(*t["rows"][: t["head"]])
        ]
        rows = t["rows"][t["head"] :]
        ctx = norm(t["ctx"]) + " " + " ".join(h)
        if re.search(r"geno|allele|polymorph|snp|case|control|hwe|hardy", ctx):
            genetics(
                t, h, rows, ctx + (" logistic" if doc.get("logistic") else ""), emit
            )
        if re.search(r"reclassif|\bnri|\bold model|\bmodel 1\b", ctx):
            reclassification(t, h, rows, ctx, emit, doc["paras"])
        if re.search(r"\brr\b|risk ratio|relative risk|odds ratio|\bor\b", ctx):
            swaps(t, h, rows, ctx, emit)
        if re.search(NNT, ctx) or any(r and re.search(NNT, norm(r[0])) for r in rows):
            nnt_table(t, h, rows, ctx, emit)
        if re.search(PY_UNIT, ctx):
            rates(t, h, rows, ctx, emit)
    for path, s in doc["paras"]:
        if re.search(NNT, s):
            nnt_prose(s, emit)
    return checks


def screen(names=("cache", "fresh"), replay=False):
    results = {}
    for name in names:
        checks = []
        seen = set()
        ids = set()
        papers = {}
        total = versions = 0
        for a in docs(name + ("_replay" if replay else "")):
            pid = a["pid"]
            ids.add(pid)
            versions += 1
            total += a["total"]
            papers[pid] = max(papers.get(pid, 0), a["total"])
            for item in analyze(a):
                key = (pid, json.dumps(item, sort_keys=True))
                if key in seen:
                    continue
                seen.add(key)
                checks.append(dict(item, pid=pid, doi=a["doi"], source=a["source"]))
        results[name] = {
            "papers": len(ids),
            "versions": versions,
            "tables": total,
            "tables_max_per_paper": sum(papers.values()),
            "checks": dict(Counter(x["rule"] for x in checks)),
            "checked_papers": len({x["pid"] for x in checks}),
            "reviews": [x for x in checks if x["review"]],
        }
        print(json.dumps(results[name], ensure_ascii=False)[:2500], flush=True)
        if replay:
            assert json.loads(json.dumps(checks)) == read(name + "_checks.json")
        else:
            save(name + "_checks.json", checks)
    if replay:
        assert json.loads(json.dumps(results)) == read("screen.json")
    else:
        save("screen.json", results)
    return results


ARR = r"\barr\b|absolute risk (?:reduction|difference|increase)|\brisk difference\b"
NNT = r"\b(?:nnt[bh]?|nnh)\b|numbers? needed to (?:treat|harm)"
ARM1 = (
    r"\b(?:intervention|experimental|treated|treatment|active|exposed|arm 1|group 1)\b"
)
ARM0 = r"\b(?:control|placebo|unexposed|comparator|arm 0|group 0)\b"
RISK_BAD = (
    ADJUST
    + r"|kaplan|censor|hazard|per (?:\d+ )?(?:patient|person)|time.to.event|survival|meta.analysis|pooled"
)


def event_cells(h, r):
    cells = []
    for pat in (ARM1, ARM0):
        cols = [j for j, z in enumerate(h) if re.search(pat, z)]
        if not cols:
            return
        if len(cols) == 1:
            j = cols[0]
            pair = re.fullmatch(r"(\d+)\s*/\s*(\d+)(?:\s*\([^)]*\))?", r[j])
            den = re.search(r"\bn\s*=\s*(\d+)\b", h[j])
            if pair:
                cells.extend(map(int, pair.groups()))
            elif den and count(r[j]) is not None:
                cells.extend([count(r[j]), int(den[1])])
            else:
                return
        else:
            event = [j for j in cols if re.search(r"events?|cases?|deaths?", h[j])]
            den = [
                j
                for j in cols
                if re.search(r"total|\bn\b|participants", h[j]) and j not in event
            ]
            if len(event) != 1 or len(den) != 1:
                return
            cells.extend([count(r[event[0]]), count(r[den[0]])])
    if (
        None not in cells
        and 0 <= cells[0] <= cells[1]
        and 0 <= cells[2] <= cells[3]
        and min(cells[1::2])
    ):
        return cells


def swaps(t, h, rows, ctx, emit):
    if re.search(
        ADJUST
        + r"|rate ratio|relative rate|hazard|pooled|mantel|random.effects|fixed.effects",
        ctx,
    ):
        return
    j = column(h, r"\b(?:rr|or)\b|risk ratio|relative risk|odds ratio")
    if (
        j is None
        or re.search(r"\bor\b|odds ratio", h[j])
        and re.search(r"\brr\b|relative risk|risk ratio", h[j])
    ):
        return
    label = "or" if re.search(r"\bor\b|odds ratio", h[j]) else "rr"
    tested = {}
    for i, row in enumerate(rows, t["head"] + 1):
        cells = event_cells(h, row)
        q = estimate_ci(h, row, j)
        if not cells or not q or not (odds := measures(*cells, "or")):
            continue
        risk = measures(*cells, "rr")
        if abs(odds[0] / risk[0] - 1) < 0.15:
            continue
        calc = {"rr": risk, "or": odds}
        fits = [kind for kind, x in (("rr", risk), ("or", odds)) if matches(q, x)]
        tested[i] = {
            "printed": q,
            "cells": cells,
            "label": label,
            "fit": fits[0] if len(fits) == 1 else None,
            "computed": calc,
        }
    for i, v in tested.items():
        support = [
            j
            for j in (i - 1, i + 1)
            if j in tested and tested[j]["fit"] and tested[j]["fit"] == v["fit"]
        ]
        emit(
            "G3a",
            v["fit"] and v["fit"] != label and (support or re.search(CRUDE, ctx)),
            {"row": i, "col": j + 1},
            neighbors=support,
            **v,
        )


def point(z):
    return re.fullmatch(rf"({SIGNED})\s*(%?)(?:\s*[\[(].*[])]|\s+to .*)?", norm(z))


def risk_bounds(s, header):
    if not (m := point(s)):
        return
    l, u = interval(m[1])
    if m[2] or "%" in header.replace("95%", "") or abs(float(m[1])) > 1:
        return l / 100, u / 100
    return l, u


def reciprocal(bounds, nnt, emit, loc, source):
    if not bounds or not (m := point(nnt)) or m[2]:
        return
    l, u = bounds
    a, b = min(abs(l), abs(u)), max(abs(l), abs(u))
    if l <= 0 <= u or a > 1 or float(m[1]) <= 0:
        return
    lo, hi = 1 / min(1, b), 1 / a
    value = float(m[1])
    valid = (
        math.floor(lo + 1e-10) <= value <= math.ceil(hi - 1e-10)
        if value.is_integer()
        else interval(m[1])[0] <= hi + 1e-9 and interval(m[1])[1] >= lo - 1e-9
    )
    emit(
        "G3b",
        not valid,
        loc,
        printed=nnt,
        risk_input=source,
        arr=bounds,
        reciprocal=(lo, hi),
    )


def nnt_table(t, h, rows, ctx, emit):
    if re.search(r"\baRR\b", str(t["rows"][: t["head"]])) or re.search(
        RISK_BAD + r"|per \d|/\s*1000", ctx
    ):
        return
    j = column(h, NNT)
    if j is None:
        labels = [norm(r[0]) for r in rows]
        a, b = column(labels, ARR), column(labels, NNT)
        if a is not None and b is not None:
            for c in range(1, len(h)):
                reciprocal(
                    risk_bounds(rows[a][c], labels[a]),
                    rows[b][c],
                    emit,
                    {
                        "row": b + t["head"] + 1,
                        "col": c + 1,
                        "arr_row": a + t["head"] + 1,
                    },
                    rows[a][c],
                )
        return
    a = column(h, ARR)
    relative = column(h, r"\brrr\b|relative risk reduction")
    baseline = column(h, ARM0 + r"|baseline risk")
    for i, row in enumerate(rows, t["head"] + 1):
        loc = {"row": i, "col": j + 1}
        if a is not None:
            reciprocal(
                risk_bounds(row[a], h[a]),
                row[j],
                emit,
                dict(loc, arr_col=a + 1),
                row[a],
            )
        elif relative is not None and baseline is not None and relative != baseline:
            rb = risk_bounds(row[relative], h[relative])
            base = risk_bounds(row[baseline], h[baseline])
            if rb and base and min(*rb, *base) > 0:
                reciprocal(
                    (rb[0] * base[0], rb[1] * base[1]),
                    row[j],
                    emit,
                    loc,
                    [row[relative], row[baseline]],
                )
        elif cells := event_cells(h, row):
            x, n, y, m = cells
            d = y / m - x / n
            reciprocal((d, d), row[j], emit, loc, cells)
        else:
            x, y = column(h, ARM1), column(h, ARM0)
            if (
                x is not None
                and y is not None
                and all("risk" in h[z] or "%" in row[z] for z in (x, y))
            ):
                v, w = risk_bounds(row[x], h[x]), risk_bounds(row[y], h[y])
                if v and w:
                    reciprocal(
                        (w[0] - v[1], w[1] - v[0]), row[j], emit, loc, [row[x], row[y]]
                    )


def nnt_prose(s, emit):
    for sentence in re.split(r"(?<=[.!?])\s+", s):
        if not re.search(NNT, sentence) or re.search(RISK_BAD, sentence):
            continue

        def values(label, sentence=sentence):
            return re.findall(
                rf"(?:{label})(?:\s*\((?:arr|nnt|nnh)\))?\s*(?:=|:|,|was|is|of|was estimated to be)?\s*({SIGNED}(?:\s*%)?)(?![\d./]|\s*(?:-|to)\s*\d)",
                sentence.rstrip("."),
            )

        a, n = values(ARR), values(NNT)
        if len(a) == len(n) == 1 and ("%" in a[0] or abs(float(a[0])) < 1):
            reciprocal(risk_bounds(a[0], ""), n[0], emit, {"sentence": sentence}, a[0])
        elif not a and len(n) == 1:
            pairs = re.findall(rf"({NUM}%) (?:vs\.?|versus) ({NUM}%)", sentence)
            if (
                len(pairs) == 1
                and len(re.findall(rf"{NUM}%", sentence.replace("95%", ""))) == 2
            ):
                x, y = pairs[0]
                v, w = risk_bounds(x, ""), risk_bounds(y, "")
                reciprocal(
                    (w[0] - v[1], w[1] - v[0]),
                    n[0],
                    emit,
                    {"sentence": sentence},
                    [x, y],
                )


PY_UNIT = r"(?:person|patient|people)[ -]?(?:years?|yrs?)\b|\bpys?\b"
RATE = r"\bir\b|incidence(?: rate)?\b|event rate|mortality rate"
RATIO = r"\birr\b|(?:incidence )?rate ratio"


def scale(s):
    values = {
        int(re.sub("[, ]", "", w))
        for w in re.findall(rf"\b(1(?:[ ,]?0){{0,6}})\s*(?:{PY_UNIT})", s)
    }
    return values.pop() if len(values) == 1 else None


def rates(t, h, rows, ctx, emit):
    if re.search(ADJUST, ctx):
        return
    ratio = column(h, RATIO)
    rate = column([z if not re.search(RATIO, z) else "" for z in h], RATE)
    if rate is None and ratio is None:
        return
    den = column(
        [z if j not in (rate, ratio) else "" for j, z in enumerate(h)], PY_UNIT
    )
    num = column(
        [z if j not in (rate, ratio, den) else "" for j, z in enumerate(h)],
        r"\b(?:events?|cases|deaths|episodes)\b",
    )
    if den is None or num is None:
        return
    unit = scale(h[den]) or 1
    factor = (scale(h[rate]) or scale(norm(t["ctx"]))) if rate is not None else None
    if (
        rate is not None
        and not factor
        and re.search(rf"(?:/|per )\s*(?:{PY_UNIT})", h[rate])
    ):
        factor = 1
    measured = {}
    for i, row in enumerate(rows, t["head"] + 1):
        e = count(row[num])
        py = re.sub(r"(?<=\d)[, ](?=\d{3}\b)", "", row[den])
        if e is None or not re.fullmatch(NUM, py):
            continue
        l, u = interval(py)
        if l <= 0:
            continue
        bounds = (e / (u * unit), e / (l * unit))
        loc = {"row": i, "events_col": num + 1, "py_col": den + 1}
        if factor and (q := point(row[rate])) and not q[2]:
            lo, hi = interval(q[1])
            a, b = [v * factor for v in bounds]
            emit(
                "G3c.IR",
                lo > b + 1e-9 or hi < a - 1e-9,
                dict(loc, col=rate + 1),
                events=e,
                person_years=py,
                unit=unit,
                scale=factor,
                printed=q[1],
                computed=(a, b),
            )
        if ratio is not None and e and re.search(CRUDE, ctx):
            measured[i] = (row[ratio], bounds, loc, e, py)
    refs = [
        i
        for i, (z, *_) in measured.items()
        if re.fullmatch(r"(?:1(?:\.0+)?\s*)?\(?(?:ref(?:erence)?\.?)\)?", norm(z))
    ]
    if len(refs) == 1:
        ref = refs[0]
        l, u = measured[ref][1]
        for i, (v, (a, b), loc, e, py) in measured.items():
            if i != ref and (q := point(v)) and not q[2]:
                lo, hi = interval(q[1])
                emit(
                    "G3c.IRR",
                    lo > b / l + 1e-9 or hi < a / u - 1e-9,
                    dict(loc, col=ratio + 1, ref_row=ref),
                    events=e,
                    person_years=py,
                    reference=measured[ref][3:],
                    printed=q[1],
                    computed=(a / u, b / l),
                )


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "acquire":
        acquire()
    elif action == "verify":
        verify(*args)
    elif action in ("scan", "replay"):
        start = time.time()
        replay = action == "replay"
        for fresh in (False, True):
            index(fresh, replay)
        screen(replay=replay)
        save(action + "_timing.json", {"start": start, "elapsed": time.time() - start})
    else:
        raise SystemExit("acquire | scan | replay | verify PMC... SOURCE")
