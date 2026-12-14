"""Clinical table closure. Offline screening never promotes a review to a finding."""

import json
import math
import re
import sqlite3
import sys
import time
from collections import Counter
from concurrent import futures
from fractions import Fraction as F
from pathlib import Path

import requests
from lxml import etree
from scipy.special import chdtrc, ndtri

from tools.scanners.statcheck_continuous_pooled_closure_scanner import (
    S3,
    eutils,
    fetch,
    files,
    grid,
    parse,
    plain,
    prior_ids,
    prose,
    sha,
    xml_bytes,
)

OUT = Path("data/sweeps/calibration_nomogram_subgroup_w23")
TOPICS = {
    "calibration": '(calibration[tiab] OR "Brier score"[tiab] OR Hosmer[tiab]) AND ("risk prediction"[tiab] OR "prediction model"[tiab] OR "risk score"[tiab])',
    "nomogram": "nomogram[ti] AND (prediction[tiab] OR predicting[tiab] OR prognosis[tiab])",
    "subgroup": '("subgroup analysis"[tiab] OR "subgroup analyses"[tiab] OR "p for interaction"[tiab]) AND randomized controlled trial[pt]',
    "score": '("risk score"[ti] OR "scoring system"[ti]) AND (logistic[tiab] OR cox[tiab])',
}


def save(name, data):
    (OUT / name).write_text(
        json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    )


def read(name):
    return json.loads((OUT / name).read_text())


def db_ids():
    ids = set()
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        for q in (
            "select id,pmcid,doi from papers",
            "select paper_id,doi from scanner_hits",
            "select pmcid,doi from mission_queue",
        ):
            for row in db.execute(q):
                for v in filter(None, row):
                    ids.update(re.findall(r"PMC\d+", v.upper()))
                    ids.add(
                        re.sub("^https?://(dx[.])?doi[.]org/", "", v.strip().lower())
                    )
    return ids


def search(query, known):
    term = f'({query}) AND "pubmed pmc"[sb] AND 2005:2022[dp] NOT (review[pt] OR retracted publication[pt] OR meta-analysis[pt])'
    ids = eutils("esearch", term=term, retmax=1000, sort="relevance")["esearchresult"][
        "idlist"
    ]
    print(term, len(ids), flush=True)
    for start in range(0, len(ids), 100):
        batch = ids[start : start + 100]
        data = eutils("esummary", id=",".join(batch))["result"]
        records = {}
        for uid in batch:
            m = data[uid]
            a = {d["idtype"]: d["value"] for d in m.get("articleids", [])}
            pmc = a.get("pmc")
            doi = a.get("doi", "").lower()
            if (
                not pmc
                or not doi
                or known.intersection([pmc, doi, uid])
                or re.search("Retract|Erratum|Protocol", str(m.get("pubtype")))
            ):
                continue
            records[uid] = {
                "pmcid": pmc,
                "pmid": uid,
                "doi": doi,
                "title": m["title"],
                "journal": m["source"],
                "year": m["pubdate"][:4],
                "query": term,
            }
        for i in range(0, len(records), 25):
            links = eutils(
                "elink",
                dbfrom="pubmed",
                linkname="pubmed_pubmed_citedin",
                id=list(records)[i : i + 25],
            )
            for link in links["linksets"]:
                records[link["ids"][0]]["citedin"] = sum(
                    len(x["links"]) for x in link.get("linksetdbs", [])
                )
        yield from sorted(
            (m for m in records.values() if m.get("citedin", 0) >= 20),
            key=lambda m: -m["citedin"],
        )


# Title/abstract review excludes a veterinary model and observational analyses
# misclassified by the RCT publication-type filter.
EXCLUDED = {"PMC5354005", "PMC2687527", "PMC4452341"}


def acquire():
    dest = OUT / "fresh"
    dest.mkdir(exist_ok=True, parents=True)
    if not (OUT / "prior.json").exists():
        save("prior.json", sorted(prior_ids() | db_ids()))
    known = set(read("prior.json")) | db_ids()
    known.update(EXCLUDED)
    selected = [json.loads(f.read_text()) for f in sorted(dest.glob("*/metadata.json"))]
    for m in selected:
        known.update((m["pmcid"], m["doi"]))
    for topic, query in TOPICS.items():
        if sum(x["topic"] == topic for x in selected) >= 20:
            continue
        if any((OUT / "excluded").glob("*")):
            query += " AND " + (
                '("subgroup"[ti] OR "subgroups"[ti] OR "trial"[ti])'
                if topic == "subgroup"
                else "validation[tiab] AND patients[tiab]"
            )
        for m in search(query, known):
            pmc, doi = m["pmcid"], m["doi"]
            if known.intersection([pmc, doi]):
                continue
            v = pmc + ".1"
            url = S3 + v + "/" + v + ".xml"
            try:
                b = fetch(url).content
                root = parse(b)
                a = {
                    x.get("pub-id-type"): plain(x).lower()
                    for x in root.findall("front/article-meta/article-id")
                }
                if (
                    root.get("article-type") != "research-article"
                    or root.find("body") is None
                    or a.get("doi") != doi
                    or a.get("pmid") != m["pmid"]
                ):
                    continue
                time.sleep(0.65)
                cr = fetch("https://api.crossref.org/works/" + doi).json()["message"]
                if (
                    cr["DOI"].lower() != doi
                    or cr["is-referenced-by-count"] < 50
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
            if sum(x["topic"] == topic for x in selected) >= 20:
                break
    save("discovery.json", sorted(selected, key=lambda m: m["pmcid"]))


def norm(s):
    return " ".join(
        re.sub("[−–—‐‑]", "-", re.sub(r"(?<=\d)·(?=\d)", ".", s.lower()))
        .replace("\u200b", "")
        .split()
    )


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
    paras = []
    for p in root.iter("p", "disp-formula"):
        if next(p.iterancestors("td", "th", "ref-list"), None) is None and (
            p.tag == "p" or next(p.iterancestors("p"), None) is None
        ):
            s = norm("".join(prose(p)))
            if re.search(
                r"hosmer|brier|interaction|score\s*=|logit|nomogram|risk score|scoring system|point score|calibration|linear predictor|subgroup|inverse.variance|cochran.s q",
                s,
            ):
                paras.append((tree.getpath(p), s))
    tables = []
    total = 0
    for t in root.iter("table"):
        total += 1
        w = next(t.iterancestors("table-wrap"), t)
        ctx = norm(
            " ".join(plain(w.find(x)) for x in ("label", "caption", "table-wrap-foot"))
        )
        hint = ctx + " " + norm(" ".join(plain(x) for x in t.findall(".//tr")[:4]))
        if not re.search(
            r"hosmer|brier|calibrat|predict|expect|observed|decile|risk group|risk score|point|score|nomogram|regression|multivar|adjusted|odds ratio|hazard ratio|\b(?:or|hr|rr|md|β|b|exp)\b|coefficient|interaction|subgroup|stratif|overall|total|sex|gender|male|female|men|women|age group",
            hint,
        ):
            continue
        rows, h = grid(t)
        if not rows:
            continue
        h = h or 1
        headers = [
            " ".join(dict.fromkeys(norm(z) for z in col if z)) for col in zip(*rows[:h])
        ]
        tables.append(
            {
                "path": tree.getpath(t),
                "ctx": ctx,
                "h": headers,
                "head": h,
                "rows": [[norm(z) for z in row] for row in rows[h:]],
            }
        )
    return {
        "pid": pid or ids.get("doi") or ids.get("pmid"),
        "doi": ids.get("doi", "").lower(),
        "paras": paras,
        "total": total,
        "tables": tables,
    }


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
        paths = (
            sorted((OUT / "fresh").glob("*/*.xml"))
            if fresh
            else (p for p in files() if OUT not in p.parents)
        )
        save(inventory, [str(p) for p in paths])
    seen = set()
    meta = []
    import gzip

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
    else:
        save(name + "_manifest.json", meta)


def docs(name):
    import gzip

    with gzip.open(OUT / (name + ".jsonl.gz"), "rt") as f:
        for line in f:
            yield json.loads(line)


NUM = r"(?:\d{1,10}(?:\.\d{1,12})?|\.\d{1,12})"
SIGN = rf"[+-]?{NUM}"
PVAL = rf"([<>≤≥]?\s*{NUM})(?![\d%]|\.\d|\s*[×e]\s*-?\d)"
HL = r"\b(?:hosmer\s*(?:-|and|&| )\s*lemeshow|h-l)\b"
CHI = r"(?:χ|x|chi)[ -]?(?:\^?2|²|square[d]?)"
EXCLUDE = r"ipcw|censor|time.dependent|integrated brier|scaled brier|standardized brier|brier skill|bootstrapp|cross.validat|optimism.correct|imput|(?<!un)weighted|resampl|recalibrat|competing risk"


def rounded(s):
    x = F(s)
    r = F(1, 2 * 10 ** len(s.partition(".")[2]))
    return x - r, x + r


def p_bounds(s):
    s = s.replace(" ", "")
    if not re.fullmatch(PVAL, s):
        return
    x = s.lstrip("<>≤≥")
    if F(x) > 1:
        return
    if s[0] in "<≤":
        return 0, F(x)
    if s[0] in ">≥":
        return F(x), 1
    a, b = rounded(x)
    return max(0, a), min(1, b)


def disjoint(a, b):
    return a[0] > b[1] + 1e-12 or a[1] < b[0] - 1e-12


def column(h, pattern):
    cols = [i for i, s in enumerate(h) if re.fullmatch(pattern, s)]
    return cols[0] if len(cols) == 1 else None


def clip(x, l, h):
    return max(l, min(h, x))


def brier_bin(n, o, l, h, expected):
    """Sharp extrema of the SSE with a box and a rounded prediction sum."""
    a, b = expected
    if not (0 <= o <= n and 0 <= l <= h <= 1 and n * l <= a <= b <= n * h):
        raise ValueError("infeasible bin")
    d = n - o
    # Minimum pushes events toward h and controls toward l, equalizing within class.
    t = clip(o * h + d * l, a, b)
    e = min(o * h, t - d * l)
    lo = (F((o - e) ** 2, o) if o else 0) + (F((t - e) ** 2, d) if d else 0)

    # Maximum fills controls first. The convex sum has at most one interior risk.
    def square_sum(k, x):
        if h == l:
            return k * l * l
        q, r = divmod(x - k * l, h - l)
        return q * h * h + (k - q) * l * l + 2 * l * r + r * r

    t = clip(d * h + o * l, a, b)
    c = min(d * h, t - o * l)
    hi = square_sum(d, c) + square_sum(o, t - c) + o - 2 * (t - c)
    return lo, hi


def hl_bin(n, o, expected):
    def term(x):
        if x in (0, n):
            return 0 if o == x else math.inf
        return F(n * (o - x) ** 2, x * (n - x))

    a, b = expected
    return term(clip(o, a, b)), max(term(a), term(b))


def hl_p(stat, g):
    return [
        (
            float(chdtrc(df, max(0, float(stat[1])))),
            float(chdtrc(df, max(0, float(stat[0])))),
        )
        for df in (g - 2, g - 1, g)
        if df > 0
    ]


def bin_rows(t):
    h = t["h"]
    n = column(
        h,
        r"n|total(?: n)?|(?:number of |no\. of )?(?:patients|subjects|individuals|participants|cases)|sample size",
    )
    o = column(
        h,
        r"observed(?: (?:events?|cases|deaths(?: at 30 days)?|yes|1))?(?: \(?n\)?)?|events(?: \(n\))?|actual events",
    )
    e = column(
        h,
        r"expected(?: (?:events?|cases|deaths(?: at 30 days)?|yes|1))?(?: \(?n\)?)?|predicted (?:events|deaths(?: at 30 days)?)",
    )
    m = column(
        h,
        r"(?:mean|average) (?:\w+ )?(?:predicted |estimated )?(?:risk|probability(?: of death)?|prediction)(?: \(?%\)?)?",
    )
    k = column(
        h,
        r"(?:predicted )?(?:risk|probability)(?: (?:interval|range|group|category))?(?: \(?%\)?)?|range",
    )
    if n is None or o is None or e is m is k is None:
        return
    bins = []
    total = None
    for row in t["rows"]:
        row = [re.sub(r"^([.\d]+)\s*\([.\d]+%?\)$", r"\1", v) for v in row]
        if row[0] in ("total", "overall", "all"):
            total = row
            continue
        if not row[n].isdigit() or not row[o].isdigit():
            return
        size, obs = int(row[n]), int(row[o])
        if not 0 <= obs <= size or not size:
            return
        l, u = F(0), F(1)
        if k is not None:
            pair = re.fullmatch(rf"({NUM})\s*%?\s*(?:-|to)\s*({NUM})\s*%?", row[k])
            if not pair:
                return
            scale = 100 if "%" in row[k] + h[k] else 1
            l = max(l, rounded(pair[1])[0] / scale)
            u = min(u, rounded(pair[2])[1] / scale)
        a, b = size * l, size * u
        for col in (e, m):
            if col is None:
                continue
            token = row[col].rstrip("%").strip()
            if not re.fullmatch(NUM, token):
                return
            scale = (
                F(1) if col == e else F(size, 100 if "%" in h[col] + row[col] else 1)
            )
            x, y = rounded(token)
            a, b = max(a, x * scale), min(b, y * scale)
        if not 0 <= l <= u <= 1 or a > b:
            return
        bins.append((size, obs, l, u, (a, b)))
    if total and (
        total[n] != str(sum(x[0] for x in bins))
        or total[o] != str(sum(x[1] for x in bins))
    ):
        return
    if len(bins) >= 2:
        return bins


def calibration(doc, check):
    reports = []
    for path, s in doc["paras"]:
        for m in re.finditer(
            rf"\bbrier score\s*(?:was|of|is|=|:)\s*({NUM})(?![\d%]|\.\d)", s
        ):
            reports.append(("brier", path, s, m[1]))
            if not re.search(EXCLUDE, s):
                check(
                    "C1.range",
                    disjoint(rounded(m[1]), (0, 1)),
                    {"report": path, "token": m[1]},
                    [0, 1],
                )
        for m in re.finditer(
            rf"{HL}[^.;]{{0,95}}?{CHI}\s*(?:\((\d+)\))?\s*(?:=|:|of|was)?\s*({NUM})[ ,;()]+(?:(?:df|degrees of freedom)\s*=\s*(\d+)[ ,;]+)?(?:and (?:a )?)?p(?:[ -]?value)?\s*(?:[=:]|was)?\s*{PVAL}",
            s,
        ):
            df = int(m[1] or m[3] or 0)
            reports.append(("hl", path, s, (m[2], m[4])))
            direct_hl(m[2], m[4], df, path, check)
    groups = []
    for t in doc["tables"]:
        h = t["h"]
        ctx = t["ctx"] + " " + " ".join(h)
        if not re.search(r"brier|hosmer|calibrat|observed|expected|predicted", ctx):
            continue
        if re.search(HL, t["ctx"]):
            match = re.search(rf"{CHI}\s*=\s*({NUM})[,; ]+p\s*=?\s*{PVAL}", t["ctx"])
            if match and not any(
                r[0] == "hl" and r[3] == match.groups() for r in reports
            ):
                reports.append(("hl", t["path"], ctx, match.groups()))
                direct_hl(*match.groups(), 0, t["path"], check)
        for j, heading in enumerate(h):
            if re.search(HL, heading) and re.search("df, p", heading):
                for i, row in enumerate(t["rows"], t["head"] + 1):
                    trio = re.fullmatch(rf"({NUM}),\s*(\d+),\s*{PVAL}", row[j])
                    if trio:
                        direct_hl(trio[1], trio[3], int(trio[2]), t["path"], check, i)
        bs = column(h, r"(?:overall )?brier(?: score)?")
        stat = column(h, rf"(?:calibration )?(?:{HL} (?:test )?)?(?:{CHI}|statistic)")
        p = column(h, rf"(?:calibration )?(?:{HL} (?:test )?)?p(?:[ -]?value)?")
        if bs is not None and not re.search(EXCLUDE, ctx):
            for i, row in enumerate(t["rows"]):
                if re.fullmatch(SIGN, row[bs]):
                    check(
                        "C1.range",
                        disjoint(rounded(row[bs]), (0, 1)),
                        {
                            "table": t["path"],
                            "row": i + t["head"] + 1,
                            "token": row[bs],
                        },
                        [0, 1],
                    )
        if re.search(HL, ctx) and stat is not None and p is not None:
            dfcol = column(h, rf"(?:{HL} (?:test )?)?(?:df|degrees of freedom)")
            for i, row in enumerate(t["rows"], t["head"] + 1):
                if re.fullmatch(NUM, row[stat]) and p_bounds(row[p]):
                    df = (
                        int(row[dfcol])
                        if dfcol is not None and row[dfcol].isdigit()
                        else 0
                    )
                    direct_hl(row[stat], row[p], df, t["path"], check, i)
        if len(t["rows"]) == 1:
            row = t["rows"][0]
            if bs is not None and re.fullmatch(NUM, row[bs]):
                reports.append(("brier", t["path"], ctx, row[bs]))
            if (
                re.search(HL, ctx)
                and stat is not None
                and p is not None
                and re.fullmatch(NUM, row[stat])
                and p_bounds(row[p])
            ):
                reports.append(("hl", t["path"], ctx, (row[stat], row[p])))

        if re.search(r"calibrat|hosmer|decile|risk|predicted probability", ctx):
            bins = bin_rows(t)
            if bins:
                groups.append((t, bins))
    if len(groups) != 1:
        return
    if any(re.search(EXCLUDE, s) and "brier" in s for _, s in doc["paras"]):
        # Do not match an overall Brier summary to resampled predictions.
        reports = [r for r in reports if r[0] != "brier"]
    t, bins = groups[0]
    g = len(bins)
    N = sum(x[0] for x in bins)
    for kind, path, s, val in reports:
        if sum(r[0] == kind for r in reports) != 1 or re.search(
            EXCLUDE, s + " " + t["ctx"]
        ):
            continue
        location = {"table": t["path"], "report": path, "token": val, "n": N, "g": g}
        if kind == "brier":
            bounds = [sum(z) / N for z in zip(*(brier_bin(*x) for x in bins))]
            auc = re.findall(rf"\b(?:auc|auroc|c-index)\s*(?:was|of|=|:)\s*({NUM})", s)
            if (
                len(auc) == 1
                and F(auc[0]) <= 1
                and not re.search("survival|hazard|time.to", s)
            ):
                # Each discordant case-control pair costs at least 1/2 in SSE.
                events = sum(x[1] for x in bins)
                bounds[0] = max(
                    bounds[0],
                    (1 - rounded(auc[0])[1]) * min(events, N - events) / (2 * N),
                )
            check("C1.brier", disjoint(bounds, rounded(val)), location, bounds)
        elif g >= 3:
            bounds = [sum(z) for z in zip(*(hl_bin(n, o, e) for n, o, _, _, e in bins))]
            check("C1.hl", disjoint(bounds, rounded(val[0])), location, bounds)
            p = p_bounds(val[1])
            if p:
                tails = hl_p(bounds, g)
                check("C1.p", all(disjoint(x, p) for x in tails), location, tails)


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
            f.write_bytes(fetch(url).content)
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
    with pymupdf.open(dest / (pid + ".pdf")) as pdf:
        (dest / (pid + ".txt")).write_text(
            "\n".join(
                f"PAGE {i}\n" + p.get_text(sort=True) for i, p in enumerate(pdf, 1)
            )
        )
    save("verification/" + pid + ".json", meta)


def direct_hl(x, p, df, path, check, row=None):
    a, b = rounded(x)
    # Without stated df use monotonicity, allowing every positive integer.
    tail = [
        float(chdtrc(df or 1, float(b))),
        float(chdtrc(df, float(max(0, a)))) if df else 1,
    ]
    if p_bounds(p):
        check(
            "C1.stat_p",
            disjoint(tail, p_bounds(p)),
            {"report": path, "token": [x, p], "df": df or None, "row": row},
            tail,
        )


SCALE = r"(?<!un)standardi[sz]|rescal|per (?:\d|sd\b|unit)|z[- ]score|shrinkage|penali[sz]|lasso|normaliz|reverse cod|reference switch|scaled|per[- ]sd|transform|recalibrat"
BETA = r"(?:(?:regression|β|b|beta)[ -])?(?:coefficient|coef\.?|b|β|beta)(?: \((?:b|se|95% bias-corrected ci)\))?"
RATIO = r"(?:a?or|a?hr|odds ratio|hazard ratio|exp\([bβ]\))(?:[ ,(].*)?"
POINT = r"(?:(?:assigned|risk|integer|nomogram|total) )?(?:points?|score|point score|points assigned|point value|scorepointvalues)"
BINARY = r"\b(?:binary|dichotomous|yes/no|0/1|present|absent|yes|positive|negative|male|female)\b|[<>≤≥]"
CI95 = r"95\s*%\s*(?:ci|confidence interval)"
PAIR = rf"({SIGN})\s*(?:-|to|,|;)\s*({SIGN})"


def coefficient(row, b, r):
    beta = ratio = None
    if b is not None:
        m = re.fullmatch(rf"({SIGN})(?:\s*\((?:{NUM}|{PAIR})\))?", row[b])
        if m:
            beta = rounded(m[1])
    if r is not None:
        m = re.fullmatch(rf"({NUM})(?:\s*[(\[]{PAIR}[]\)])?", row[r])
        if m and rounded(m[1])[0] > 0:
            ratio = tuple(map(math.log, rounded(m[1])))
    return beta, ratio


def equations(paras):
    for path, s in paras:
        if re.search(SCALE, s):
            continue
        for eq in re.finditer(
            r"\b(?:risk score|score|linear predictor|logit(?:\(p\))?)\s*=\s*([^;。]+?)(?=\.\s|[;,]|\.$|$)",
            s,
        ):
            parts = re.split(
                r"(?=[+-])", eq[1].replace("(", "").replace(")", "").strip()
            )
            terms = {}
            for part in filter(None, parts):
                part = re.sub(r"^([+-])\s+", r"\1", part.strip())
                if re.fullmatch(SIGN, part):
                    continue
                m = re.fullmatch(rf"({SIGN})\s*[*×·]\s*([a-z][\w ]*)", part)
                if not m or m[2] in terms:
                    break
                terms[m[2]] = m[1]
            else:
                if len(terms) >= 2:
                    yield path, terms


def abs_range(pair):
    x, y = pair
    return (0 if x <= 0 <= y else min(abs(x), abs(y)), max(abs(x), abs(y)))


def risk(doc, check):
    eqs = list(equations(doc["paras"]))
    mentions = any(
        re.search(r"nomogram|risk score|scoring system|prediction score|point score", s)
        for _, s in doc["paras"]
    )
    scoring = []
    models = []
    for t in doc["tables"]:
        h = t["h"]
        if len(h) < 2:
            continue
        points = column(h, POINT)
        ctx = t["ctx"] + " " + " ".join(h)
        if points is not None and re.search("score|points|nomogram", ctx):
            scoring.append((t, points))
        if not re.search(
            r"multivar|logistic regression|cox regression|nomogram|final model|mortality prediction model",
            ctx,
        ) or re.search(
            r"univaria(?:te|ble) (?:logistic|cox|regression)\b(?!.*multivar)|meta.regression",
            ctx,
        ):
            continue
        selected = [
            re.sub(r"^(?:multivaria(?:te|ble)(?: analysis)?|final model\w?) ", "", s)
            for s in h
        ]
        b = column(selected, BETA)
        r = column(selected, RATIO)
        if (b is not None or r is not None) and not re.search(SCALE, ctx):
            models.append((t, b, r, points))
    for t, b, r, points in models:
        ctx = t["ctx"] + " " + " ".join(t["h"])
        if not (mentions or eqs or scoring or "nomogram" in ctx or "score" in ctx):
            continue
        rows = t["rows"]
        matched = {}
        for i, row in enumerate(rows, t["head"] + 1):
            if (
                re.search(SCALE, row[0])
                or not row[0]
                or row[0] in ("intercept", "constant", "reference")
            ):
                continue
            beta, ratio = coefficient(row, b, r)
            if (
                r is not None
                and re.fullmatch(r"1(?:\.0+)?(?: ?\(ref(?:erence)?\))?", row[r])
                and sum(z[0] == row[0] for z in rows) > 1
            ):
                # A rowspan can repeat the contrast coefficient on its reference row.
                continue
            if beta and ratio:
                gap = max(beta[0] - ratio[1], ratio[0] - beta[1])
                check(
                    "C2.exp",
                    gap > 0.10,
                    {"table": t["path"], "row": i, "cells": row},
                    ratio,
                )
            if beta or ratio:
                matched[i] = (row[0], beta or ratio)
        by_name = {v[0]: i for i, v in matched.items()}
        unique = len(by_name) == len(matched)
        if len(models) == 1 and len(eqs) == 1 and unique:
            path, terms = eqs[0]
            if terms.keys() == by_name.keys():
                scales = []
                for label, num in terms.items():
                    i = by_name[label]
                    v = matched[i][1]
                    w = rounded(num)
                    if not abs_range(v)[0] or not abs_range(w)[0]:
                        continue
                    check(
                        "C2.sign",
                        v[1] * w[1] < 0 and v[0] * w[0] < 0,
                        {
                            "table": t["path"],
                            "row": i,
                            "equation": path,
                            "label": label,
                            "weight": num,
                        },
                        v,
                    )
                    a, beta_max = abs_range(v)
                    x, y = abs_range(w)
                    scales.append((x / beta_max, y / a))
                if len(scales) > 1:
                    # Any common positive multiplier is valid. Flag only gross inversions.
                    check(
                        "C2.scale",
                        max(x for x, y in scales) > 1.5 * min(y for x, y in scales),
                        {"table": t["path"], "equation": path, "terms": terms},
                        scales,
                    )
        if points is not None:
            weights = {i: rows[i - t["head"] - 1][points] for i in matched}
            ref = t
        elif unique and len(models) == len(scoring) == 1:
            ref, col = scoring[0]
            if re.search(SCALE, ref["ctx"]):
                continue
            labels = {row[0]: row[col] for row in ref["rows"]}
            if labels.keys() != by_name.keys() or len(labels) != len(ref["rows"]):
                continue
            weights = {i: labels[key] for key, i in by_name.items()}
        else:
            continue
        binary = []
        for i, (label, v) in matched.items():
            if not (
                re.search(BINARY, label)
                or re.search("binary predictors|0/1|yes/no|dichotomous predictors", ctx)
            ) or not re.fullmatch(r"[+-]?\d+", weights[i]):
                continue
            if v[0] <= 0 <= v[1]:
                continue
            w = int(weights[i])
            # Negative coefficients can use a positive offset for the reference.
            if w * v[1] < 0:
                continue
            for j, z, u in binary:
                if v[0] * z[0] < 0:
                    continue
                x, y = abs_range(v)
                a, c = abs_range(z)
                check(
                    "C2.points",
                    (x > c and abs(w) < abs(u)) or (a > y and abs(u) < abs(w)),
                    {
                        "table": t["path"],
                        "points": ref["path"],
                        "rows": [j, i],
                        "weights": [u, w],
                    },
                    [z, v],
                )
            binary.append((i, v, w))


def delta2(x, y):
    lo, hi = abs_range((x[0] - y[1], x[1] - y[0]))
    return lo**2, hi**2


def pool_summary(ns, pairs):
    """Enclose arithmetic moments under either sample or population SD."""
    n = sum(ns)
    means, sds = zip(*pairs)
    means = list(map(rounded, means))
    sds = list(map(rounded, sds))
    mean = [sum(k * m[j] for k, m in zip(ns, means)) / n for j in (0, 1)]
    ss = []
    for j in (0, 1):
        within = sum((k - 1 + j) * max(0, s[j]) ** 2 for k, s in zip(ns, sds))
        between = (
            sum(
                ns[i] * ns[l] * delta2(means[i], means[l])[j]
                for i in range(len(ns))
                for l in range(i)
            )
            / n
        )
        ss.append(math.sqrt((within + between) / (n - j)))
    return mean, ss


def interaction(triples, log):
    """Bound IV Q using the pairwise identity, assuming independent Wald CIs."""
    theta = []
    variances = []
    for triple in triples:
        bounds = []
        for token in triple:
            x, y = rounded(token)
            if log and x <= 0:
                return
            bounds.append((math.log(x), math.log(y)) if log else (float(x), float(y)))
        (a, b), (l, L), (u, U) = bounds
        if u <= L or max(a, (l + u) / 2) > min(b, (L + U) / 2) + 1e-12:
            return
        theta.append((a, b))
        variances.append(
            (((u - L) / (2 * ndtri(0.975))) ** 2, ((U - l) / (2 * ndtri(0.975))) ** 2)
        )
    g = len(theta)
    q = []
    for j in (0, 1):
        if g == 2:
            q.append(delta2(*theta)[j] / sum(v[1 - j] for v in variances))
        else:
            w = [1 / v[1 - j] for v in variances]
            # Q=min_mu sum(w_i * residual_i^2) increases in every weight.
            q.append(
                sum(
                    w[i] * w[k] * delta2(theta[i], theta[k])[j]
                    for i in range(g)
                    for k in range(i)
                )
                / sum(w)
            )
    return [float(chdtrc(g - 1, x)) for x in reversed(q)]


def reversal(a, b):
    return (a[1] < 0.05 < b[0] and a[1] * 10 < b[0]) or (
        b[1] < 0.05 < a[0] and b[1] * 10 < a[0]
    )


ADJ = r"(?<!un)adjust|multivar|matched|weight|cluster|repeated|imput|stratified model|propensity|mantel|corrected|covariate|standardiz|censor|paired|missing|unknown|incomplete|per.protocol"
EFFECT = r"(?:unadjusted |crude |univariable analysis )?(or|hr|rr|rd|md|mean difference|risk difference|risk ratio|odds ratio|relative risk|hazard ratio)(?:[ (,].*)?"
SIZE = r"n|sample size|(?:number of |no\.? (?:of )?)?(?:patients|participants|subjects)"
OVERALL = r"overall|all(?: patients| participants)?|total(?: population)?|entire cohort"
EVENT = rf"(\d+)\s*/\s*(\d+)(?:\s*\({NUM}\s*%?\))?"
SUMMARY = rf"({SIGN})\s*(?:±\s*({NUM})|\(\s*({NUM})\s*\))"


def partitions(rows):
    for i, (_, row) in enumerate(rows[:-1]):

        def label(j):
            return re.sub(r"\s*(?:years?|yrs?|y)\b|\s+|^age", "", rows[j][1][0])

        a, b = label(i), label(i + 1)
        if {a, b} in (
            {"male", "female"},
            {"men", "women"},
            {"males", "females"},
            {"yes", "no"},
            {"present", "absent"},
        ):
            yield i, i + 2
            continue
        m = re.fullmatch(r"(<|≤|<=)(\d+)", a)
        if not m:
            continue
        end = int(m[2])
        closed = m[1] != "<"
        for j in range(i + 1, len(rows)):
            s = label(j)
            if (not closed and s in (f"≥{end}", f">={end}")) or (
                closed and s == f">{end}"
            ):
                yield i, j + 1
                break
            r = re.fullmatch(r"(\d+)-(\d+)", s)
            if not r or int(r[1]) != end + int(closed) or int(r[2]) < int(r[1]):
                break
            closed = True
            end = int(r[2])


def cells_for_counts(h, rows):
    arms = []
    for c in range(1, len(h)):
        vals = [re.fullmatch(EVENT, row[c]) for row in rows]
        if all(vals):
            arms.append((c, [(int(m[1]), int(m[2])) for m in vals]))
        elif (
            c >= 2
            and re.search("events|deaths", h[c])
            and re.search(rf"\b(?:{SIZE})$", h[c - 1])
        ):
            ev = [re.fullmatch(rf"(\d+)(?:\s*\({NUM}%?\))?", row[c]) for row in rows]
            if all(ev) and all(row[c - 1].isdigit() for row in rows):
                arms.append(
                    (c, [(int(m[1]), int(row[c - 1])) for m, row in zip(ev, rows)])
                )
    if len(arms) == 2 and all(0 <= x <= n and n > 0 for _, arm in arms for x, n in arm):
        return arms


def estimate(a, n, b, m, kind):
    if kind in ("rd", "risk difference"):
        return F(a, n) - F(b, m)
    if kind in ("or", "odds ratio"):
        return F(a * (m - b), b * (n - a)) if b and n > a else None
    if kind in ("rr", "risk ratio", "relative risk"):
        return F(a * m, b * n) if b else None


def overall(h, rows, col, kind, ctx, loc, check):
    arms = cells_for_counts(h, rows)
    if arms:
        sums = [
            (sum(x for x, _ in arm[1:]), sum(n for _, n in arm[1:])) for c, arm in arms
        ]
        printed = [arm[0] for c, arm in arms]
        check("C3.counts", sums != printed, dict(loc, printed=printed), sums)
        if (
            col is not None
            and sums == printed
            and re.search(r"\bunadjusted\b|\bcrude\b", ctx)
            and not re.search(ADJ, ctx)
        ):
            v = re.fullmatch(rf"({SIGN})(?:\s*\({PAIR}\))?", rows[0][col])
            if v and "%" not in h[col].split("(")[0]:
                possibilities = [estimate(*x, *y, kind) for x, y in [sums, sums[::-1]]]
                if None not in possibilities:
                    check(
                        "C3.effect",
                        all(disjoint((x, x), rounded(v[1])) for x in possibilities),
                        dict(loc, printed=v[1]),
                        possibilities,
                    )
    n = column(h, SIZE)
    if n is None or not all(row[n].isdigit() and int(row[n]) > 1 for row in rows):
        return
    total, *ns = [int(row[n]) for row in rows]
    check("C3.n", sum(ns) != total, dict(loc, printed=total), [sum(ns)])
    if sum(ns) != total or re.search(
        ADJ + r"|median|geometric|least.square|\bse\b|standard error", ctx
    ):
        return
    for j, s in enumerate(h):
        if "mean" not in s or not re.search(r"\bsd\b|standard deviation", s):
            continue
        values = [re.fullmatch(SUMMARY, row[j]) for row in rows]
        if all(values):
            total_pair, *pairs = [(m[1], m[2] or m[3]) for m in values]
            for name, reported, interval in zip(
                ["mean", "sd"], total_pair, pool_summary(ns, pairs)
            ):
                check(
                    "C3." + name,
                    disjoint(interval, rounded(reported)),
                    dict(loc, col=j + 1, printed=reported),
                    interval,
                )


def subgroup(t, methods, check):
    h = t["h"]
    ctx = t["ctx"] + " " + " ".join(h)
    if not re.search(
        r"subgroup|interaction|stratif|\bsex\b|gender|age group", ctx
    ) or re.search(
        r"meta.anal|heterogeneity i|no\.? (?:of )?(?:studies|trials)|pooled studies|missing|unknown|incomplete|multiple responses",
        ctx,
    ):
        return
    rows = [(i, row) for i, row in enumerate(t["rows"], t["head"] + 1) if any(row)]
    totals = [r for r in rows if re.fullmatch(OVERALL, r[1][0].rstrip("*†‡"))]
    # Use a uniquely identified univariable column when adjusted results appear beside it.
    col = column(h, EFFECT)
    kind = re.fullmatch(EFFECT, h[col])[1] if col is not None else None
    pcol = column(
        h,
        r"(?:univariable analysis )?(?:p(?:[ -]?value)?[ -]?(?:for )?interaction|(?:treatment by subgroup )?interaction[, -]*p(?:[ -]?value)?)\**",
    )
    ci = column(h, rf"\(?{CI95}\)?")
    for start, end in partitions(rows):
        group = rows[start:end]
        labels = [row[0] for _, row in group]
        if any(rows[j][1][0] in labels for j in (start - 1, end) if 0 <= j < len(rows)):
            continue
        loc = {"table": t["path"], "rows": [i for i, _ in group], "labels": labels}
        # A later block may concern only participants with a prior condition.
        subset = start and any(
            x in rows[start - 1][1][0] for x in ("§", "subset", "among ", "only ")
        )
        if (
            not subset
            and len(totals) == 1
            and not re.search(
                r"excluded|missing|unknown|not reported", str([r[0] for _, r in rows])
            )
        ):
            overall(
                h,
                [totals[0][1]] + [r for _, r in group],
                col,
                kind,
                ctx,
                dict(loc, overall=totals[0][0]),
                check,
            )
        if (
            col is None
            or pcol is None
            or not re.search(CI95, h[col] + " " + (h[ci] if ci is not None else ""))
        ):
            continue
        if re.search(
            ADJ
            + r"|likelihood.ratio|bootstrap|profile|permutation|interaction (?:term|parameter)|product term",
            methods + " " + ctx,
        ):
            continue
        data = [r for _, r in group]
        n = column(h, SIZE)
        if not cells_for_counts(h, data) and not (
            n is not None and all(row[n].isdigit() and int(row[n]) > 0 for row in data)
        ):
            continue
        pvals = {row[pcol] for row in data if p_bounds(row[pcol])}
        if start and re.match(r"^(?:gender|sex|age|[a-z ]+)$", rows[start - 1][1][0]):
            prev = rows[start - 1][1]
            if not prev[col] and p_bounds(prev[pcol]):
                pvals.add(prev[pcol])
        if len(pvals) != 1:
            continue
        triples = []
        for row in data:
            value = row[col]
            if ci is not None and re.fullmatch(SIGN, value):
                value += " (" + row[ci].strip("()[]") + ")"
            m = re.fullmatch(rf"({SIGN})\s*[(\[]{PAIR}[]\)]", value)
            if not m:
                break
            triples.append(m.groups())
        if len(triples) != len(data):
            continue
        tail = interaction(
            triples, kind not in ("mean difference", "md", "rd", "risk difference")
        )
        if tail:
            p = pvals.pop()
            check(
                "C3.interaction",
                reversal(tail, p_bounds(p)),
                dict(loc, printed=p, triples=triples),
                tail,
            )


def analyze(a):
    items = []

    def check(rule, failed, where, bounds):
        def numeric(x):
            if isinstance(x, (list, tuple)):
                return [numeric(y) for y in x]
            return float(x) if math.isfinite(x) else str(x)

        items.append(
            {
                "rule": rule,
                "review": bool(failed),
                "where": where,
                "bounds": numeric(bounds),
            }
        )

    calibration(a, check)
    risk(a, check)
    methods = " ".join(
        s
        for _, paragraph in a["paras"]
        if "interaction" in paragraph
        for s in re.split(r"(?<=\.) ", paragraph)
        if "interaction" in s
        and re.search("tested|model|test for|term|calculated|evaluated", s)
    )
    for t in a["tables"]:
        subgroup(t, methods, check)
    return items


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
