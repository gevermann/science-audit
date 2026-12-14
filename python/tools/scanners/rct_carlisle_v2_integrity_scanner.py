"""Wave 20 parallel RCT table screens. No automatic promotion to the audit DB."""

import argparse
import gzip
import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from pathlib import Path

import numpy as np
from lxml import etree as ET
from scipy.special import fdtr, fdtrc, ndtr, ndtri
from scipy.stats import hypergeom

OUT = Path("data/sweeps/rct_carlisle_v2_w20")
DRAWS = 16384


def plain(e):
    if e is None:
        return ""
    return " ".join("".join(e.itertext()).replace("−", "-").replace(" ", " ").split())


def sha(b):
    return hashlib.sha256(b).hexdigest()


def save(name, x):
    (OUT / name).write_text(
        json.dumps(x, indent=2, sort_keys=True, allow_nan=False) + "\n"
    )


def grid(table):
    """Logical 1-based coordinates after expanding JATS spans, retaining source rows."""
    cells = {}
    head = 0
    rows = table.findall(".//tr")
    for i, row in enumerate(rows):
        col = 0
        if row.getparent().tag == "thead" or (
            i == head and all(x.tag == "th" for x in row)
        ):
            head = i + 1
        for x in row:
            if x.tag not in ("th", "td"):
                continue
            while (i, col) in cells:
                col += 1
            try:
                h, w = int(x.get("rowspan", "1")), int(x.get("colspan", "1"))
            except ValueError:
                return [], 0
            if not (1 <= w <= 128 and 1 <= h <= len(rows) and col + w <= 256):
                return [], 0
            value = plain(x) if w == 1 or i < head or col == 0 else ""
            for y in range(i, i + h):
                for z in range(col, col + w):
                    if (y, z) in cells:
                        return [], 0
                    cells[y, z] = value if i < head or (y == i and z == col) else ""
            col += w
    size = max((z + 1 for _, z in cells), default=0)
    if any((i, z) not in cells for i in range(head) for z in range(size)):
        return [], 0
    return [
        [cells.get((i, z), "") for z in range(size)] for i in range(len(rows))
    ], head


ALLOC = r"\b(?:random(?:ly|i[sz]ed) (?:(?:in|a|an|equal|ratio|were|then|either|centrally|electronically|1:1|1:1:1) ){0,5}(?:to|into|allocated|assigned|divided|distributed into|split into|grouped into)\b|random (?:allocation|assignment|sequence)|randomi[sz]ation (?:was|sequence|list|schedule|procedure|scheme|code)|random number (?:table|generator))"


def design(title, abstract, body):
    intro = (title + " " + abstract).lower()
    report = intro + " " + body.lower()
    excluded = []
    if re.search(r"\bobservational\b", title, re.IGNORECASE):
        excluded.append("observational")
    if re.search(
        r"\b(?:protocol (?:for|of)|study protocol|systematic review|meta-analysis|observational (?:study|analysis|cohort)|retrospective|case[- ]control|non[- ]?randomi[sz]ed|secondary analysis|post[- ]?hoc|subgroup analysis|pooled analysis|cohort study|single[- ]arm|trial protocol|in mice|in rats|study design of|randomi[sz]ed experimental trial|randomi[sz]ed educational trial|preclinical|experimental animals|stepped wedge|secondary study|secondary analyses|prespecified analysis|exploratory analysis|prospective cohort|cross[- ]sectional study|mendelian randomi[sz]ation|stepped[- ]wedge trial)\b",
        intro,
    ):
        excluded.append("nonprimary_or_nonparallel")
    if re.search(
        r"\b(?:cross[- ]?over (?:trial|design|study|random)|(?:randomi[sz]ed|period|way|blind|a) cross[- ]?over|cluster[- ]random|randomi[sz]ed (?:by cluster|cluster)|stepped[- ]wedge|split[- ]mouth|within[- ]subject design|single[- ]arm (?:trial|study)|propensity[- ]score|case[- ]control study|(?:weeks|hospitals|schools|clinics|practices|wards) were (?:randomly )?(?:assigned|allocated|randomi[sz]ed)|non[- ]?randomi[sz]ed (?:study|trial))",
        report,
    ):
        excluded.append("incompatible_design")
    if re.search(
        r"\b(?:cross[- ]?over|single[- ]arm|matched[- ]pair|within[- ]patient|split[- ]body|cluster[- ]randomi[sz]ed|non[- ]?randomi[sz]ed)\b",
        intro,
    ) or re.search(
        r"\b(?:rodents|mice|rats|pigs|swine|rabbits|dogs|animals|samples|specimens|teeth|cell lines) (?:were )?(?:then )?random",
        report,
    ):
        excluded.append("nonparallel_or_nonhuman")
    if not re.search(ALLOC, report):
        excluded.append("allocation_unclear")
    if not re.search(
        r"\b(?:groups|arms|placebo|control group|parallel|versus|vs\.? |1\s*:\s*1)\b",
        report,
    ):
        excluded.append("arms_unclear")
    if not re.search(
        r"\b(?:patients?|participants?|volunteers?|subjects?|children|adults|women|men|infants|adolescents|individuals|people|neonates|newborns)\b",
        report,
    ):
        excluded.append("human_unclear")
    guards = []
    for name, pat in [
        (
            "stratification",
            r"\bstrata\b|stratified by (?:age|sex|gender|weight|bmi|blood pressure|site)|stratif(?:ied|ication|ying).{0,65}(?:random|allocat|assign|block)|(?:random|allocat|assign).{0,100}stratif|(?:patients|participants|subjects|women|children) were (?:first )?stratified",
        ),
        (
            "minimization",
            r"minimi[sz]ation|minimi[sz]ing imbalance|covariate[- ]adaptive|dynamic allocation",
        ),
        (
            "matching",
            r"\bmatched (?:groups?|design|subjects|patients|participants)|matched[- ]pair|pair[- ]match|(?:age|sex|gender|score|frequency)[- ,/]+matched|matched (?:on|by|for|according|with respect)|matching (?:on|by|for)|matched random|matching (?:algorithm|procedure)",
        ),
    ]:
        m = re.search(pat, report)
        if m:
            guards.append([name, report[max(0, m.start() - 50) : m.end() + 95]])
    return excluded, guards


def extract(root):
    if root.tag.startswith("{"):
        for node in root.iter():
            if isinstance(node.tag, str):
                node.tag = ET.QName(node).localname
    ids = {
        x.get("pub-id-type"): plain(x)
        for x in root.findall("front/article-meta/article-id")
    }
    pmc = ids.get("pmc") or ids.get("pmcid") or ids.get("pmcaid", "")
    if pmc.isdigit():
        pmc = "PMC" + pmc
    title = plain(root.find("front/article-meta/title-group/article-title"))
    abstract = plain(root.find("front/article-meta/abstract"))
    sections = root.findall("body/sec")
    methods = [
        x
        for x in sections
        if re.search(
            r"method|study design|trial design|patients and|materials|randomi[sz]|participant|intervention",
            plain(x.find("title")) + " " + x.get("sec-type", ""),
            re.IGNORECASE,
        )
    ]
    body = " ".join(
        plain(x)
        for sec in (methods or root.findall("body"))
        for x in sec.findall(".//p")
        if not any(a.tag == "table-wrap" for a in x.iterancestors())
    )
    d = {
        "pmcid": pmc,
        "doi": ids.get("doi", "").lower(),
        "pmid": ids.get("pmid", ""),
        "title": title,
    }
    if not re.search(
        "random(?:ly|i[sz]| (?:allocat|assign|sequence|number))",
        title + " " + abstract + " " + body,
        re.IGNORECASE,
    ):
        return d
    excluded, guards = design(title, abstract, body)
    if root.get("article-type", "research-article") not in (
        "research-article",
        "brief-report",
        "clinical-trial",
        "letter",
        "article",
    ):
        excluded.append("article_type")
    d.update(
        excluded=excluded,
        guards=guards,
        trial_language=bool(
            re.search(
                r"randomi[sz]ed.{0,100}(?:trial|study)|" + ALLOC,
                title + " " + abstract,
                re.IGNORECASE,
            )
        ),
    )
    if not d["trial_language"] and not re.search(
        r"(?:patients|subjects|participants|children|women|adults|infants|volunteers) (?:were )?(?:then )?"
        + ALLOC,
        body,
        re.IGNORECASE,
    ):
        excluded.append("trial_unclear")
    if excluded:
        return d
    if re.search(
        r"mean.{0,16}(?:standard error|\bsem\b|±\s*se\b)", body, re.IGNORECASE
    ):
        guards.append(["SE_not_SD", "Methods describe mean and standard error"])
    tables = []
    for i, w in enumerate(root.findall(".//table-wrap"), 1):
        for j, t in enumerate(w.findall(".//table"), 1):
            rows, h = grid(t)
            tables.append(
                {
                    "index": [i, j],
                    "label": plain(w.find("label")),
                    "caption": plain(w.find("caption")),
                    "foot": plain(w.find("table-wrap-foot")),
                    "rows": rows,
                    "head": h,
                }
            )
    d.update(
        tables=tables,
        allocation=re.search(ALLOC, (title + " " + abstract + " " + body).lower())[0],
    )
    return d


def read(path):
    try:
        b = Path(path).read_bytes()
        if b.startswith(b"\x1f\x8b"):
            b = gzip.decompress(b)
        key = sha(b)
        root = ET.fromstring(b, ET.XMLParser(resolve_entities=False, no_network=True))
        docs = (
            [root] if ET.QName(root).localname == "article" else root.findall("article")
        )
        return {"path": path, "sha256": key, "root": root.tag}, [
            extract(d) for d in docs
        ]
    except (OSError, EOFError, ET.Error, ValueError) as e:
        return {"path": path, "error": str(e)[:150]}, []


def prepare(name, paths):
    inventory = []
    with (
        gzip.open(OUT / (name + ".jsonl.gz"), "wt", compresslevel=2) as out,
        ProcessPoolExecutor(5) as pool,
    ):
        for entry, docs in pool.map(read, paths, chunksize=16):
            entry["ids"] = [[d["pmcid"], d["doi"]] for d in docs]
            inventory.append(entry)
            for d in docs:
                d.update(path=entry["path"], sha256=entry["sha256"])
                out.write(json.dumps(d) + "\n")
    save(name + "_inventory.json", inventory)


CLUSTERS = {
    "size": r"height|weight|bmi|body mass|bsa|body surface area|waist|hip circumference",
    "pressure": r"sbp|dbp|mbp|map|pp|(?:systolic|diastolic|arterial|pulse|blood) pressure|systolic|diastolic|bp",
    "cholesterol": r"tc|ldl|hdl|non[- ]?hdl|cholesterol|ldlc|hdlc",
    "blood": r"hb|hgb|hct|rbc|hemoglobin|haemoglobin|h[ae]+matocrit|red blood cells?",
    "renal": r"cr|creatinine|egfr|gfr|scr|glomerular filtration rate",
    "hepatic": r"ast|alt|aspartate aminotransferase|alanine aminotransferase|sgot|sgpt",
    "bilirubin": r"bilirubin|tbil|dbil|bil[ -]?[td]",
    "glycemia": r"hba1c|a1c|fbg|fbs|fpg|glucose|glycated h[ae]+moglobin|blood sugar|diabetes|diabetic",
    "sex": r"sex|gender|males?|females?|women|men",
    "age": r"age|aged",
    "smoking": r"smok\w*|tobacco",
    "race": r"race|ethnic\w*|white|black|asian|hispanic",
    "hypertension": r"hypertens\w*|htn",
}


def cluster(label):
    s = label.lower()
    for key, pattern in CLUSTERS.items():
        if re.search(r"\b(?:" + pattern + r")\b", s):
            return key
    return re.sub(r"\W+", " ", s.split("(")[0]).strip()


NUM = r"-?\d+(?:\.\d+)?"
PAIR = re.compile(rf"({NUM})\s*(±|\+/-|\()\s*({NUM})\s*(%?)\s*(\)?)")
SD = r"\bsd\b|standard deviation|mean\s*[±(]\s*sd|mean std"


def unit(s):
    return 10.0 ** -len(s.partition(".")[2])


def pair(s):
    m = PAIR.fullmatch(s.strip(" *†‡#\x60"))
    if not m:
        return None
    a, op, b, pct, close = m.groups()
    if (op == "(") != bool(close):
        return None
    if op != "(":
        return None if pct else ("mean", a, b)
    return ("count" if pct else "unknown", a, b)


def classify(row, context, ns=None):
    if not row or None in row:
        return
    kinds = {x[0] for x in row}
    if re.search(
        r"standard error|\bsem\b|\bse\b|mean[s]?\s*[±(]\s*se\b", context, re.IGNORECASE
    ):
        return
    if kinds == {"mean"}:
        return "mean"
    if "mean" in kinds:
        return
    sd = re.search(SD, context, re.IGNORECASE)
    if re.search(r"%\s*\(n\)", context, re.IGNORECASE):
        return
    if not all(x[1].isdigit() for x in row):
        if kinds == {"unknown"} and sd:
            return "mean"
        return
    if "count" in kinds or "%" in context and not sd:
        return "count"
    if ns and all(
        abs(100 * int(x[1]) / n - float(x[2])) <= unit(x[2]) * 0.5 + 1e-10
        for x, n in zip(row, ns)
    ):
        return "count"


def binary(k, n, rng):
    """Conditional Pearson tail, half weight on ties given total events."""
    total = sum(k)
    size = sum(n)
    if len(n) == 2:
        x = k[0]
        mirror = 2 * total * n[0] - size * x
        lo, hi = sorted((size * x, mirror))
        rv = hypergeom(size, total, n[0])
        p = rv.cdf((lo - 1) // size) + rv.sf(hi // size)
        p += 0.5 * sum(rv.pmf(z // size) for z in {lo, hi} if z % size == 0)
        return float(p)
    sims = rng.multivariate_hypergeometric(n, total, size=DRAWS, method="marginals")

    def stat(x):
        return np.sum((x - np.array(n) * (total / size)) ** 2 / n, axis=-1)

    delta = stat(sims) - stat(k)
    return float(
        (0.5 + (delta > 1e-10).sum() + 0.5 * (abs(delta) <= 1e-10).sum()) / (DRAWS + 1)
    )


def continuous(row, n, rng):
    """Integrate equal-variance ANOVA and two-tailed F probabilities over print bins."""
    center = np.array([[float(a), float(b)] for _, a, b in row])
    widths = np.array([[unit(a), unit(b)] for _, a, b in row])
    sample = center + widths * rng.uniform(-0.5, 0.5, (DRAWS, len(n), 2))
    mean = sample[:, :, 0]
    var = sample[:, :, 1] ** 2
    ns = np.array(n)
    df1, df2 = len(n) - 1, sum(n) - len(n)
    grand = np.sum(mean * ns, axis=1) / sum(n)
    f = (
        np.sum(ns * (mean - grand[:, None]) ** 2, axis=1)
        * df2
        / (df1 * np.sum((ns - 1) * var, axis=1))
    )
    p = fdtrc(df1, df2, f)
    out = {"p": float(p.mean()), "mcse": float(p.std() / np.sqrt(DRAWS))}
    if len(n) == 2:
        d, e = n[0] - 1, n[1] - 1
        ratio = var[:, 0] / var[:, 1]
        fp = 2 * np.minimum(fdtr(d, e, ratio), fdtrc(d, e, ratio))
        out.update(
            F=float((center[0, 1] / center[1, 1]) ** 2),
            df=[d, e],
            p_F=float(fp.mean()),
            mcse_F=float(fp.std() / np.sqrt(DRAWS)),
        )
    return out


def combine(ps):
    z = float(
        ndtri(np.clip(ps, 1e-300, np.nextafter(1.0, 0.0))).sum() / np.sqrt(len(ps))
    )
    return {
        "k": len(ps),
        "z": z,
        "cdf": float(ndtr(z)),
        "upper": float(ndtr(-z)),
        "two_sided": float(2 * ndtr(-abs(z))),
    }


def header(t):
    rows = t["rows"]
    if not rows:
        return [], 0
    h = t["head"] or 1
    return [" ".join(dict.fromkeys(c)).strip() for c in zip(*rows[:h])], h


def arm_size(s):
    s = s.lower().replace(",", "")
    if re.search(
        r"overall|total|\bsum\b|\ball\b|entire|enrolled participants|missing values|pooled|combined|(?:change|difference) from",
        s,
    ):
        return
    if len(re.findall(r"n\s*[=:：]\s*\d+", s)) > 1:
        return
    m = re.search(r"n\s*[=:：]\s*(\d+)|\((\d+)\s*(?:patients|participants)?\)", s)
    if m and int(m[1] or m[2]) > 1:
        return int(m[1] or m[2])


def baseline(t):
    heads, h = header(t)
    if re.search(
        r"\b(?:cohorts|change|changes|quartiles?|tertiles?|response rates?|outcomes?|end of treatment|between baseline|after|response to|subgroups?|by (?:age|sex|gender)|complications?|adverse events?|efficacy|safety outcomes|at follow|by treatment response)\b",
        t["caption"],
        re.IGNORECASE,
    ):
        return
    cols = [i for i, s in enumerate(heads) if i and arm_size(s)]
    ns = [arm_size(heads[i]) for i in cols]
    if len(cols) < 2 or len({heads[i] for i in cols}) != len(cols):
        return
    # A p-value between arm sets usually separates distinct analyses.
    if any(
        re.fullmatch(r"p(?:[- ]?value)?[*.]?", head, re.IGNORECASE)
        for head in heads[cols[0] : cols[-1]]
    ):
        return
    if any(
        re.fullmatch(
            r"(?:treatment|randomi[sz]ation|intervention) (?:group|arm)",
            r[0],
            re.IGNORECASE,
        )
        for r in t["rows"][h : h + 2]
    ):
        return
    if len(ns) > 2 and (max(ns) >= 5 * min(ns) or any(sum(ns) - n == n for n in ns)):
        return
    if re.search(
        r"by type of death|fifths?|quintiles?|\bPK values|prevalence of|analytic sample",
        t["caption"],
        re.IGNORECASE,
    ):
        return
    if re.search(
        r"\b(?:men|women|cardiovascular events|surgery type|response|early|late|fifth|extension|ole|yr of age|validation|derivation)\b|[+-]\s*[(\/]|[≤≥<>]",
        " ".join(heads[i] for i in cols),
        re.IGNORECASE,
    ):
        return
    if (
        h > 1
        and len(cols) > 2
        and len({t["rows"][0][i] for i in cols}) in range(2, len(cols))
    ):
        return
    if re.search(
        r"\b(?:train|test|groups? with|patients with|without|validation|derivation|cohort|quartile|tertile|after|post|end of treatment|\d+ (?:weeks?|months?|years?)|healthy|non[- ]|part [ab]|week \d|month \d|follow[- ]?up|nonresponders?|survivors?|unmatched)\b",
        " ".join(heads[i] for i in cols),
        re.IGNORECASE,
    ):
        return
    report = {
        "arms": [heads[i] for i in cols],
        "n": ns,
        "rows": [],
        "pruned": [],
        "checks": [],
    }
    used = set()
    counts = set()
    section = ""
    context = " ".join([t["caption"], *heads, t["foot"]])
    if any(re.search(r"%\s*\(n\)", c, re.IGNORECASE) for r in t["rows"] for c in r):
        context += " % (n)"
    rng = np.random.default_rng(202620)
    pcols = [
        i
        for i, s in enumerate(heads)
        if re.fullmatch(r"p(?:[- ]?value)?[*.]?", s, re.IGNORECASE)
    ]
    group = None
    for j, cells in enumerate(t["rows"][h:], h + 1):
        label = " ".join(c for c in cells[: min(cols)] if not pair(c)).strip()
        if label and not any(cells[min(cols) :]):
            section = label
            group = j
            continue
        if not label or re.search(
            r"\b(?:median|iqr|total|change|difference|after|postoperative|extubation|maintenance|anesthesia time|operation time|duration of (?:anesthesia|surgery)|intraoperative|induced dose|dose|outcomes?|response|adverse|lost to follow|follow[- ]?up)\b",
            label,
            re.IGNORECASE,
        ):
            continue
        row = [pair(cells[i]) for i in cols]
        kind = classify(row, label + " " + section + " " + context, ns)
        if not kind:
            continue
        values = [cells[i] for i in cols]
        evidence = {"index": j, "label": label, "kind": kind, "values": values}
        bad = []
        if kind == "count":
            # A blank first stub below a spanning factor is another level,
            # not an independent binary variable.
            if (pcols and not any(cells[i] for i in pcols)) or (
                min(cols) > 1 and not cells[0] and cells[1]
            ):
                report["pruned"].append(j)
                continue
            k = [int(x[1]) for x in row]
            for i, ((_, a, b), n) in enumerate(zip(row, ns)):
                if int(a) > n or not 0 <= float(b) <= 100:
                    bad.append([i, "out_of_range"])
                elif abs(int(a) * 100 / n - float(b)) > unit(b) / 2 + 1e-10:
                    bad.append([i, "percent_incompatible_if_header_N"])
        else:
            for i, (_, a, b) in enumerate(row):
                if float(b) < 0:
                    bad.append([i, "negative_SD"])
                if re.search(
                    r"\b(?:age|height|weight|bmi|sbp|dbp|creatinine|glucose|bilirubin|cholesterol|triglycerides?)\b",
                    label,
                    re.IGNORECASE,
                ) and float(b) - unit(b) / 2 > np.sqrt(ns[i]) * (
                    float(a) + unit(a) / 2
                ):
                    bad.append([i, "SD_exceeds_nonnegative_bound"])
        if bad:
            report["checks"].append(dict(evidence, issues=bad))
            continue
        key = cluster(label)
        if kind == "count":
            if min(sum(k), sum(ns) - sum(k)) < 2:
                continue
            signature = min(tuple(k), tuple(n - v for n, v in zip(ns, k)))
            if (
                signature in counts
                or group is not None
                and re.search(
                    r"race|stage|classification|education|category|ethnic|grade|class|status|levels?|type|gender|sex|severity|region|location|country|site|cause|indication|procedure|employment|income",
                    section,
                    re.IGNORECASE,
                )
                and ("group", group) in used
            ):
                report["pruned"].append(j)
                continue
            counts.add(signature)
            used.add(("group", group))
        elif any(float(b) <= 0 for _, _, b in row):
            continue
        if not key or key in used or tuple(values) in used:
            report["pruned"].append(j)
            continue
        used.update((key, tuple(values)))
        report["rows"].append(dict(evidence, cluster=key, parsed=row))
    if len(report["rows"]) >= 6:
        for r in report["rows"]:
            row = r["parsed"]
            r.update(
                {"p": binary([int(x[1]) for x in row], ns, rng)}
                if r["kind"] == "count"
                else continuous(row, ns, rng)
            )
    for r in report["rows"]:
        del r["parsed"]
    for name, field in [("CS1", "p"), ("CS2", "p_F")]:
        ps = [r[field] for r in report["rows"] if field in r]
        if len(ps) >= 6:
            result = combine(ps)
            result["flag"] = (
                result["two_sided"] < 1e-4 if name == "CS1" else result["upper"] < 1e-4
            )
            report[name] = result
    return report


def duplicates(t):
    """Distinct printed decimal pairs. Require four different, noncomplementary observations."""
    heads, h = header(t)
    if not heads:
        return []
    matrix = t["rows"][h:]
    context = " ".join([t["caption"], *heads, t["foot"]])
    hits = []
    for orientation, lines, names, offset in [
        ("columns", list(zip(*matrix))[1:], heads[1:], 2),
        ("rows", [r[1:] for r in matrix], [r[0] for r in matrix], h + 1),
    ]:
        indexes = defaultdict(list)
        for i, line in enumerate(lines):
            for j, s in enumerate(line):
                if "." not in s:
                    continue
                item = pair(s)
                if not item:
                    continue
                col = i + 1 if orientation == "columns" else j + 1
                label = matrix[j if orientation == "columns" else i][0]
                kind = classify(
                    [item],
                    context + " " + label,
                    [arm_size(heads[col])] if arm_size(heads[col]) else None,
                )
                if re.search(r"median|interquartile", heads[col], re.IGNORECASE):
                    continue
                _, a, b = item
                if (
                    not kind
                    or float(a) == 0
                    or float(b) <= 0
                    or kind == "count"
                    and float(b) >= 100
                ):
                    continue
                indexes[j, kind, a, b].append(i)
        blocks = defaultdict(list)
        for (j, kind, a, b), indices in indexes.items():
            for u, v in combinations(indices, 2):
                if not names[u] or not names[v] or names[u] == names[v]:
                    continue
                block = blocks[u, v]
                if any(
                    (a, b) == (x, y)
                    or kind == k == "count"
                    and abs(float(b) + float(y) - 100) < 1e-8
                    for _, k, x, y in block
                ):
                    continue
                block.append(
                    [j + (h + 1 if orientation == "columns" else 2), kind, a, b]
                )
        for (u, v), block in blocks.items():
            block.sort()
            if any(
                re.search(
                    r"\b(?:total|overall|per protocol|itt|pp|pooled|included in analysis|within groups? comparison|between groups? comparison)\b",
                    s,
                    re.IGNORECASE,
                )
                for s in (names[u], names[v])
            ):
                continue
            if orientation == "columns" and (
                re.sub(r"\s+(?:all )?grades?.*$", "", names[u], flags=re.IGNORECASE)
                == re.sub(r"\s+(?:all )?grades?.*$", "", names[v], flags=re.IGNORECASE)
            ):
                continue
            if len(block) >= 4:
                local = any(
                    block[i + 3][0] - block[i][0] <= 7 for i in range(len(block) - 3)
                )
                if (
                    re.search(
                        r"adverse|\baes\b|teae|safety|toxicity|bleeding|complication",
                        t["caption"],
                        re.IGNORECASE,
                    )
                    and all(v[1] == "count" for v in block)
                    and not all(float(v[2]) >= 5 for v in block)
                ):
                    local = False
                hits.append(
                    {
                        "local": local,
                        "axis": orientation,
                        "positions": [u + offset, v + offset],
                        "labels": [names[u], names[v]],
                        "tuples": block,
                    }
                )
    return hits


def screen(d):
    if d.get("excluded") != []:
        return []
    results = []
    for t in d["tables"]:
        x = {
            "index": t["index"],
            "label": t["label"],
            "caption": t["caption"],
            "flags": [],
        }
        if not d["guards"] and (
            re.search(
                "baseline|demograph|initial characteristics|preoperative characteristics|characteristics of",
                t["caption"],
                re.IGNORECASE,
            )
            or t["index"][0] == 1
            and (
                not t["caption"]
                or re.search(
                    "pre[- ]intervention|pretreatment|before treatment",
                    t["caption"],
                    re.IGNORECASE,
                )
            )
        ):
            b = baseline(t)
            if b:
                x["baseline"] = b
                for name in ("CS1", "CS2"):
                    if b.get(name, {}).get("flag"):
                        x["flags"].append(name)
        dup = duplicates(t)
        if dup:
            x.update(CS3=dup)
            if any(item["local"] for item in dup):
                x["flags"].append("CS3")
        if dup or "baseline" in x:
            results.append(x)
    return results


def sweep(fresh=False, prefix=""):
    start = time.perf_counter()
    docs = {}
    for name in ["cache"] + (["fresh"] if fresh else []):
        with gzip.open(OUT / (prefix + name + ".jsonl.gz")) as f:
            for line in f:
                d = json.loads(line)
                key = d["pmcid"] or d["doi"] or d["sha256"]
                if key in docs and len(docs[key].get("tables", [])) >= len(
                    d.get("tables", [])
                ):
                    continue
                docs[key] = d
    results = []
    counters = Counter(unique=len(docs))
    eligible = []
    for key, d in sorted(docs.items()):
        if "excluded" not in d:
            continue
        counters["random_language"] += 1
        if d["trial_language"]:
            counters["intro_trial_language"] += 1

        if d["excluded"]:
            for tag in d["excluded"]:
                counters["exclude_" + tag] += 1
            continue
        counters["eligible"] += 1
        counters["fresh" if "/rct_carlisle_v2_w20/" in d["path"] else "cached"] += 1
        counters["guarded"] += bool(d["guards"])
        counters["tables"] += len(d["tables"])
        counters["usable_grids"] += sum(bool(t["rows"]) for t in d["tables"])
        eligible.append(d)
    with ProcessPoolExecutor(5) as pool:
        for d, s in zip(eligible, pool.map(screen, eligible, chunksize=8)):
            key = d["pmcid"]
            d.pop("tables")
            d["results"] = s
            results.append(d)
            for t in s:
                if "baseline" in t:
                    b = t["baseline"]
                    counters["known_n"] += 1
                    counters["checks"] += len(b["checks"])
                    for tag in ("CS1", "CS2"):
                        counters[tag] += tag in b
                for tag in t["flags"]:
                    counters[tag + "_flags"] += 1
                    print(key, tag, t["label"], d["title"][:100], flush=True)
    save(prefix + "results.json", results)
    save(prefix + "metrics.json", counters)
    print(counters, time.perf_counter() - start)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--tables-only", action="store_true")
    args = parser.parse_args()
    prefix = "replay_" if args.replay else ""
    started = time.time()
    if not args.tables_only:
        for name, path in [("cache", "cached.json"), ("fresh", "selected_paths.json")]:
            prepare(prefix + name, json.loads((OUT / path).read_text()))
    sweep(True, prefix)
    save(prefix + "timing.json", {"start": started, "end": time.time()})
    if args.replay:
        for name in [
            "metrics.json",
            "results.json",
            "cache_inventory.json",
            "fresh_inventory.json",
        ]:
            if (OUT / (prefix + name)).read_bytes() != (OUT / name).read_bytes():
                raise ValueError("Replay differs in " + name)


if __name__ == "__main__":
    main()
