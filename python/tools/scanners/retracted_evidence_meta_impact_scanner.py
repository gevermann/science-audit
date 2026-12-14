"""Offline JATS screen and inverse-variance sensitivity analysis.

Run as a module. 'extract' uses the frozen manifest and index, 'verify' fetches
NCBI records, and 'scan' replays locally. No automatic database writes.
"""

import csv
import gzip
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import NormalDist

from lxml import etree as ET

if __package__:
    from . import accession_ethics_retraction_scanner as prior
else:
    import accession_ethics_retraction_scanner as prior

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/sweeps/retracted_meta_impact_w12"
KNOWN = {"PMC6475231", "PMC7366719", "PMC10763721", "PMC7223433", "PMC8851038"}
GUIDE = r"\bguidelines?\b|consensus (?:statement|recommendations?)|clinical recommendations?|practice parameters?"
REVIEW = (
    r"meta[ ‐‑–-]?analys[ie]s|systematic (?:literature )?review|network meta-analysis"
)
EXCLUDE = r"\bprotocol\b|\b(?:mice|rats|murine|preclinical|in vitro)\b|^(?:retraction|correction|comment|reply|erratum)\b"
text = prior.text


def save(name, obj):
    (OUT / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False))


def read(name):
    return json.loads((OUT / name).read_bytes())


def norm(s):
    return re.sub(r"[\W_]+", "", s.casefold())


def indexes():
    keys = defaultdict(set)
    links = defaultdict(list)
    notices = set()
    with gzip.open(prior.OUT / "crossref/watch.csv.gz", "rt") as f:
        for r in csv.DictReader(f):
            if r["RetractionNature"] != "Retraction":
                continue
            doi = r["OriginalPaperDOI"].strip().lower()
            pmid = r["OriginalPaperPubMedID"].strip()
            title = norm(r["Title"])
            original = pmid if re.fullmatch("[1-9][0-9]+", pmid) else doi
            if not original or (
                not original.isdigit() and not original.startswith("10.")
            ):
                continue
            if doi.startswith("10."):
                keys[doi].add(original)
            if len(title) >= 28:
                keys[title].add(original)
            keys[original].add(original)
            notice = r["RetractionDOI"].lower()
            notices.update((notice, r["RetractionPubMedID"]))
            links[original].append(
                {
                    "doi": notice,
                    "pmid": r["RetractionPubMedID"],
                    "date": r["RetractionDate"].split()[0],
                    "source": "Crossref Retraction Watch",
                }
            )
    for path in sorted((prior.OUT / "crossref").glob("page*.json.gz")):
        for row in prior.read(path)["items"]:
            for update in row.get("update-to", []):
                if update["type"] != "retraction":
                    continue
                doi = update["DOI"].lower()
                notice = row["DOI"].lower()
                notices.add(notice)
                if doi == notice:
                    continue
                if not keys[doi]:
                    keys[doi].add(doi)
                for original in keys[doi]:
                    links[original].append(
                        {
                            "doi": notice,
                            "date": update["updated"]["date-time"][:10],
                            "source": update.get("source", "Crossref"),
                        }
                    )
    for pmid in read("retracted_pmids.json"):
        keys[pmid].add(pmid)
    return keys, links, notices


def date_of(tree):
    dates = []
    for p in tree.findall("./front/article-meta/pub-date"):
        if p.get("date-type", "pub") not in ("pub", "collection") or p.get(
            "pub-type"
        ) in ("pmc-release", "accepted"):
            continue
        parts = [text(p.find(k)) for k in ("year", "month", "day")]
        if not parts[0].isdigit():
            continue
        date = parts[0]
        for v in parts[1:]:
            if not v.isdigit():
                break
            date += "-" + v.zfill(2)
        dates.append(
            (
                p.get("pub-type") != "epub"
                and p.get("publication-format") != "electronic",
                len(date) != 10,
                date,
            )
        )
    return min(dates)[2] if dates else None


def match(ref, index):
    keys, links, notices = index
    title = text(ref.find(".//article-title"))
    ids = [
        text(x).lower().strip()
        for x in ref.findall(".//pub-id")
        if x.get("pub-id-type") in ("pmid", "doi")
    ]
    if (
        any(v and v in notices for v in ids)
        and not any(v.isdigit() and v in keys for v in ids)
    ) or re.match(
        r"^(?:notice of )?retraction\b|^withdrawal notice", title, re.IGNORECASE
    ):
        return
    ids.extend(re.findall(r"10\.\d{4,9}/[^\s]+", text(ref).lower()) if not ids else [])
    matches = set().union(*(keys.get(v, set()) for v in ids + [norm(title)]))
    if not matches:
        return
    pmids = {k for k in matches | set(ids) if k.isdigit() and int(k)}
    return {
        "rid": ref.get("id"),
        "title": title,
        "ids": ids,
        "pmids": sorted(pmids),
        "sources": [s for k in sorted(matches) for s in links.get(k, [])],
        "reference": text(ref)[:600],
    }


def extract():
    start = time.monotonic()
    inv = read("discovery/restored-inventory.json")
    fresh = read("fresh.json") if (OUT / "fresh.json").exists() else {}
    assert not inv.keys() & fresh.keys()
    inv.update(
        {pid: str((OUT / f"xml/{pid}.xml.gz").relative_to(ROOT)) for pid in fresh}
    )
    index = indexes()
    records = {}
    failures = {}
    for pid, path in inv.items():
        try:
            tree = prior.parse(prior.raw_xml(path))
        except (OSError, ET.XMLSyntaxError) as e:
            failures[pid] = str(e)
            continue
        meta = tree.find("./front/article-meta")
        if meta is None or not any(
            text(x).removeprefix("PMC") == pid[3:]
            for x in meta.findall("article-id")
            if x.get("pub-id-type") in ("pmc", "pmcid", "pmcaid")
        ):
            failures[pid] = "ID mismatch"
            continue
        title = text(meta.find("title-group/article-title"))
        abstract = text(meta.find("abstract"))
        guide = bool(re.search(GUIDE, title, re.IGNORECASE))
        if (
            not guide
            and not re.search(REVIEW, title, re.IGNORECASE)
            and not re.search(
                r"\b(?:we (?:conducted|performed|undertook)|this|our|in (?:this|a)) (?:a )?(?:systematic (?:literature )?review|meta[ ‐‑–-]?analysis)\b",
                abstract,
                re.IGNORECASE,
            )
        ):
            continue
        if re.search(EXCLUDE, title, re.IGNORECASE) or tree.get("article-type") in (
            "retraction",
            "correction",
        ):
            continue
        refs = tree.findall("./back//ref-list/ref")
        records[pid] = {
            "title": title,
            "guide": guide,
            "date": date_of(tree),
            "path": path,
            "doi": text(meta.find("article-id[@pub-id-type='doi']")),
            "pmid": text(meta.find("article-id[@pub-id-type='pmid']")),
            "refs": len(refs),
            "matches": [m for r in refs if (m := match(r, index))],
        }
    save("screen.json", records)
    stats = {
        "total": len(inv),
        "fresh": len(fresh),
        "eligible": len(records),
        "eligible_fresh": len(fresh.keys() & records.keys()),
        "refs": sum(r["refs"] for r in records.values()),
        "matches": sum(len(r["matches"]) for r in records.values()),
        "failures": failures,
        "seconds": time.monotonic() - start,
    }
    save("extract.json", stats)
    print(str(stats)[:700])


def verify():
    records = read("screen.json")
    ids = {p for rec in records.values() for m in rec["matches"] for p in m["pmids"]}
    ids.update(
        rec["pmid"] for rec in records.values() if rec["matches"] and rec["pmid"]
    )

    def fetch(ids, kind):
        ids = sorted(ids)
        summaries = {}
        for i in range(0, len(ids), 100):
            args = {"db": "pubmed", "id": ",".join(ids[i : i + 100])}
            rows = prior.get(
                prior.EUTILS + "esummary.fcgi", **args, retmode="json"
            ).json()["result"]
            summaries.update(
                {k: rows[k] for k in rows["uids"] if "error" not in rows[k]}
            )
            raw = prior.get(prior.EUTILS + "efetch.fcgi", **args, retmode="xml").content
            prior.parse(raw)
            (OUT / f"pm/{kind}{i}.xml.gz").write_bytes(gzip.compress(raw))
        save(f"pm/{kind}.json", summaries)
        return summaries

    docs = fetch(ids, "original")
    notices = {
        str(r["pmid"])
        for rec in docs.values()
        for r in rec.get("references", [])
        if r["reftype"] == "Retraction in" and r.get("pmid")
    }
    print(len(ids), len(docs), len(notices))
    fetch(notices, "notice")


RATIOS = {"RR", "OR", "HR"}
METRICS = RATIOS | {"MD", "SMD"}
Z = NormalDist().inv_cdf(0.975)


@dataclass(frozen=True)
class Study:
    key: str
    estimate: float
    variance: float

    def __post_init__(self):
        if (
            not self.key
            or not math.isfinite(self.estimate)
            or not 0 < self.variance < math.inf
        ):
            raise ValueError("Invalid study")


def binary(key, metric, e1, n1, e2, n2, *, correction=0.5):
    if (
        metric not in {"OR", "RR"}
        or not (0 <= e1 <= n1 and 0 <= e2 <= n2 and min(n1, n2) > 0)
        or any(int(x) != x for x in (e1, n1, e2, n2))
    ):
        raise ValueError("Invalid counts")
    if e1 + e2 in (0, n1 + n2):
        raise ValueError("Non-informative comparison")
    a, b, c, d = e1, n1 - e1, e2, n2 - e2
    if min(a, b, c, d) == 0:
        if correction == "reciprocal":
            # Retain randomized denominators, as in PMC8050319 Figure 2A.
            if min(b - 1 / n2, d - 1 / n1) <= 0:
                raise ValueError("Invalid reciprocal correction")
            a, b, c, d = a + 1 / n2, b - 1 / n2, c + 1 / n1, d - 1 / n1
        else:
            a, b, c, d = (v + correction for v in (a, b, c, d))
    if metric == "OR":
        return Study(key, math.log(a * d / b / c), 1 / a + 1 / b + 1 / c + 1 / d)
    return Study(
        key,
        math.log((a / (a + b)) / (c / (c + d))),
        1 / a - 1 / (a + b) + 1 / c - 1 / (c + d),
    )


def continuous(key, metric, m1, s1, n1, m2, s2, n2):
    if (
        metric not in {"MD", "SMD"}
        or min(s1, s2) < 0
        or min(n1, n2) < 2
        or int(n1) != n1
        or int(n2) != n2
    ):
        raise ValueError("Invalid continuous arms")
    if metric == "MD":
        return Study(key, m1 - m2, s1**2 / n1 + s2**2 / n2)
    df = n1 + n2 - 2
    sd = math.sqrt(((n1 - 1) * s1**2 + (n2 - 1) * s2**2) / df)
    if not sd:
        raise ValueError("Zero pooled SD")
    g = (m1 - m2) / sd * (1 - 3 / (4 * df - 1))
    return Study(key, g, 1 / n1 + 1 / n2 + g * g / (2 * (n1 + n2)))


def interval(key, metric, x, lo, hi):
    if metric not in METRICS or not lo < x < hi:
        raise ValueError("Invalid interval")
    if metric in RATIOS:
        x, lo, hi = map(math.log, (x, lo, hi))
    return Study(key, x, ((hi - lo) / (2 * Z)) ** 2)


def pool(studies, metric, model):
    if not studies or metric not in METRICS or model not in ("fixed", "DL"):
        raise ValueError("Missing pool or unsupported model")

    def weighted(tau):
        weights = [1 / (r.variance + tau) for r in studies]
        total = sum(weights)
        return (
            sum(w * r.estimate for w, r in zip(weights, studies)) / total,
            total,
            weights,
        )

    mean, total, w = weighted(0)
    q = sum(ww * (r.estimate - mean) ** 2 for ww, r in zip(w, studies))
    tau = 0
    if model == "DL" and len(studies) > 1:
        tau = max(0, (q - len(studies) + 1) / (total - sum(v * v for v in w) / total))
        mean, total, w = weighted(tau)
    se = math.sqrt(1 / total)
    scale = math.exp if metric in RATIOS else float
    return {
        "k": len(studies),
        "estimate": scale(mean),
        "low": scale(mean - Z * se),
        "high": scale(mean + Z * se),
        "p": math.erfc(abs(mean) / se / math.sqrt(2)),
        "tau2": tau,
        "q": q,
        "se": se,
    }


def sensitivity(studies, metric, removed, published=None):
    """Comparison is on the printed scale. A shift from zero has no percent."""
    keys = {r.key for r in studies}
    if len(keys) != len(studies) or not removed or not set(removed) < keys:
        raise ValueError("Missing, duplicate or no retained studies")
    kept = [r for r in studies if r.key not in removed]
    result = {}
    for model in ("fixed", "DL"):
        full = pool(studies, metric, model)
        after = pool(kept, metric, model)
        a, b = full["estimate"], after["estimate"]
        null = int(metric in RATIOS)
        pct = 100 * abs(b - a) / abs(a) if a else None
        agreement = None
        if published:
            agreement = all(
                abs(full[k] - float(v))
                <= 0.5 * 10 ** (-len(str(v).partition(".")[2])) + 1e-12
                for k, v in published.items()
            )
        result[model] = {
            "full": full,
            "after": after,
            "agrees": agreement,
            "significance_flip": (full["p"] < 0.05) != (after["p"] < 0.05),
            "direction_flip": (a - null) * (b - null) < 0,
            "shift_pct": pct,
            "material": pct is not None and pct >= 15 - 1e-10,
        }
    return result


NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
CI = rf"\s*[\[(]?\s*({NUM})\s*(?:,|;|to|–|-)\s*({NUM})\s*[\])]?[ ]*"


def metrics_in(s):
    return set(re.findall(r"\b(?:SMD|MD|OR|RR|HR)\b", s)) | {
        k
        for k, v in {
            "SMD": "standardi[sz]ed mean difference",
            "OR": "odds ratio",
            "RR": "risk ratio|relative risk",
            "HR": "hazard ratio",
            "MD": "(?<!standardized )(?<!standardised )mean difference",
        }.items()
        if re.search(v, s, re.IGNORECASE)
    }


def decode(cells, headers, metric):
    """Decode a single comparison or abstain. Never silently drop a partial row."""
    pairs = [re.fullmatch(r"(\d+)\s*/\s*(\d+)", v) for v in cells]
    counts = [int(x) for m in pairs if m for x in m.groups()]
    if len(counts) == 4:
        return binary("_", metric, *counts)
    if (
        len(cells) == 4
        and all(v.isdigit() for v in cells)
        and re.search("event|e1", headers[0], re.IGNORECASE)
    ):
        return binary("_", metric, *map(int, cells))
    means = [
        (i, m)
        for i, v in enumerate(cells)
        if (
            m := re.fullmatch(
                rf"({NUM})\s*±\s*({NUM})(?:[,; ]+\s*(?:n\s*=\s*)?(\d+))?",
                v,
                re.IGNORECASE,
            )
        )
    ]
    if len(means) == 2:
        ns = [int(v) for v in cells if v.isdigit()]
        arms = []
        for j, (_, m) in enumerate(means):
            arms.extend([float(m[1]), float(m[2]), int(m[3]) if m[3] else ns[j]])
        return continuous("_", metric, *arms)
    if (
        metric in ("MD", "SMD")
        and len(cells) == 6
        and re.search("mean", headers[0], re.IGNORECASE)
        and re.search("sd", headers[1], re.IGNORECASE)
    ):
        return continuous("_", metric, *map(float, cells))
    for i, v in enumerate(cells):
        combined = re.fullmatch(rf"({NUM})\s*" + CI, v)
        if combined:
            return interval("_", metric, *map(float, combined.groups()))
        ci = re.fullmatch(CI, v)
        if ci and i:
            return interval("_", metric, float(cells[i - 1]), *map(float, ci.groups()))
    if len(cells) == 3 and "95" in " ".join(headers):
        return interval("_", metric, *map(float, cells))
    raise ValueError("Ambiguous input")


def row_refs(row):
    ids = {
        i
        for x in row.findall('.//xref[@ref-type="bibr"]')
        for i in x.get("rid", "").split()
    }
    return ids


def analyze_table(table, removed):
    """Require a single outcome block and a reference in each removed row."""
    rows = table.findall(".//tr")
    header = [
        tr
        for tr in rows
        if tr.find("th") is not None
        or next(tr.iterancestors("thead"), None) is not None
    ]
    if not header:
        return
    heads = [text(c) for c in header[0]][1:]
    label = (
        text(table.find("caption"))
        + " "
        + " ".join(text(c) for tr in header for c in tr)
    )
    measures = metrics_in(label)
    if len(measures) != 1 or re.search(
        r"subgroup|adjusted and unadjusted|90%|99%", label, re.IGNORECASE
    ):
        return
    metric = measures.pop()
    studies = []
    drop = set()
    published = None
    for row in rows:
        if row in header:
            continue
        cells = [text(c).replace("−", "-") for c in row]
        if not cells:
            return
        key = cells.pop(0)
        if re.match(r"^(total|overall|pooled)\b", key, re.IGNORECASE):
            if published is not None:
                return
            vals = " ".join(v for v in cells if v and "%" not in v)
            m = re.fullmatch(rf"({NUM})\s*" + CI, vals)
            if m:
                published = dict(zip(("estimate", "low", "high"), m.groups()))
            elif re.fullmatch(NUM, vals):
                published = {"estimate": vals}
            else:
                return
            continue
        if published is not None:
            return
        try:
            study = decode(cells, heads, metric)
        except (ValueError, IndexError, ZeroDivisionError):
            return
        refs = row_refs(row)
        if refs & removed:
            if len(refs) > 1:
                return
            drop.add(key)
        studies.append(Study(key, study.estimate, study.variance))
    if drop and len(drop) == len(studies):
        return {
            "table": table.get("id"),
            "metric": metric,
            "removed": sorted(drop),
            "published": published,
            "models": {
                model: {"full": pool(studies, metric, model), "after": None}
                for model in ("fixed", "DL")
            },
            "reason": "No retained studies",
        }
    if drop and len({v.key for v in studies}) == len(studies):
        return {
            "table": table.get("id"),
            "metric": metric,
            "removed": sorted(drop),
            "published": published,
            "models": sensitivity(studies, metric, drop, published),
        }


def article_doi(record):
    return next(
        (
            r["value"].lower()
            for r in record.get("articleids", [])
            if r["idtype"] == "doi"
        ),
        "",
    )


def verified(m, pm, notices, cross):
    if len(m["pmids"]) != 1:
        return
    uid = m["pmids"][0]
    orig = pm.get(uid, {})
    types = orig.get("pubtype", [])
    if "Retracted Publication" not in types or "Retraction Notice" in types:
        return
    doi = article_doi(orig)
    if (
        uid not in m["ids"]
        and (not doi or doi not in m["ids"])
        and norm(m["title"]) != norm(orig["title"])
    ):
        return
    if any(x.startswith("10.") and doi and x != doi for x in m["ids"]):
        return
    for link in orig.get("references", []):
        if link["reftype"] != "Retraction in":
            continue
        nid = str(link["pmid"])
        n = notices.get(nid, {})
        reciprocal = "Retraction Notice" in n.get("pubtype", []) and any(
            str(a["pmid"]) == uid and a["reftype"] == "Retraction of"
            for a in n["references"]
        )
        notice_doi = article_doi(n)
        if not reciprocal:
            if nid:
                continue
            notice_doi = next(
                (
                    s["doi"].lower()
                    for s in m["sources"]
                    if any(
                        u["type"] == "retraction" and u["DOI"].lower() == doi
                        for u in cross.get(s["doi"].lower(), {}).get("update-to", [])
                    )
                ),
                "",
            )
            if not notice_doi:
                continue
        if re.search(
            "republication|replaced|duplicate publication",
            n.get("title", ""),
            re.IGNORECASE,
        ):
            continue
        rec = cross.get(notice_doi, {})
        online = rec.get("published-online", {}).get("date-parts", [[]])[0]
        source = None
        date = None
        if re.fullmatch(r"\d{4} \w{3} \d{1,2}", n.get("epubdate", "")):
            date = datetime.strptime(n["epubdate"], "%Y %b %d").date().isoformat()
            source = "PubMed electronic"
        elif len(online) == 3:
            date = datetime(*online).date().isoformat()
            source = "Crossref online"
        else:
            for s in m["sources"]:
                if (nid and s.get("pmid") == nid) or (
                    notice_doi and s["doi"].lower() == notice_doi
                ):
                    date = s["date"]
                    if "/" in date:
                        date = datetime.strptime(date, "%m/%d/%Y").date().isoformat()
                    source = s["source"]
                    break
        return {
            "pmid": uid,
            "notice": nid,
            "notice_doi": notice_doi,
            "date": date,
            "date_source": source,
            "trial": any(
                "Clinical Trial" in v or "Controlled Trial" in v for v in types
            ),
            "title": orig["title"],
        }


def chronology(citing, notice):
    if not citing or not notice:
        return "unknown"
    if notice[: len(citing)] == citing:
        return "same day" if len(citing) == 10 else "uncertain"
    return "predates" if notice < citing else "postdates"


def evidence(tree, rid, guide=False):
    if not rid:
        return "mention_only", []
    refs = tree.findall(".//ref-list/ref")
    pos = {r.get("id"): i + 1 for i, r in enumerate(refs)}
    hits = []
    for el in tree.findall('.//xref[@ref-type="bibr"]'):
        if rid in el.get("rid", "").split() or (
            (nxt := el.getnext()) is not None
            and nxt.tag == "xref"
            and re.fullmatch(r"\s*[-–—]\s*", el.tail or "")
            and pos.get(el.get("rid"), math.inf)
            < pos.get(rid, 0)
            < pos.get(nxt.get("rid"), 0)
        ):
            hits.append(el)
    # Some PMC tables print a numeric citation without an xref.
    if rid in pos:
        for tr in tree.findall(".//table-wrap//tr"):
            if (
                len(tr)
                and not row_refs(tr)
                and re.search(
                    r"\[[\d, ]*(?<!\d)" + str(pos[rid]) + r"(?!\d)[\d, ]*\]",
                    text(tr[0]),
                )
            ):
                hits.append(tr[0])
    evidence_rows = []
    for hit in hits:
        el = next(
            (
                a
                for a in hit.iterancestors()
                if a.tag in ("tr", "p", "caption", "list-item")
            ),
            None,
        )
        if el is None:
            continue
        context = text(el)
        titles = " / ".join(
            text(a.find("caption" if a.tag in ("table-wrap", "fig") else "title"))
            for a in el.iterancestors()
            if a.tag in ("sec", "table-wrap", "fig")
        )
        quote = (titles + " | " + context).strip()
        if re.search(
            r"\bretract\w*|\bwithdrawn|expression of concern|superseded|republished",
            quote,
            re.IGNORECASE,
        ):
            return "retraction_aware", [quote[:1200]]
        if re.search(
            r"\b(?:not included|did not include|not pooled|not eligible|removed from|excluded from the pool|not further analy[sz]ed)\b",
            context,
            re.IGNORECASE,
        ):
            return "retraction_aware", [quote[:1000]]
        if re.search(
            r"\b(?:excluded|not included|not pooled|omitted|discarded|ineligible|exclusion(?! criteria))\b",
            quote,
            re.IGNORECASE,
        ):
            if el.tag == "tr" or not re.search(r"\bincluded\b", quote, re.IGNORECASE):
                return "retraction_aware", [quote[:1000]]
            continue
        if el.tag in ("tr", "caption") and re.search(
            r"characteristics|included|forest plot|pooled|controlled trials|randomi[sz]ed|meta.analysis|95%|results|risk ratio|odds ratio|study|trials|effect size|summary of the studies",
            quote,
            re.IGNORECASE,
        ):
            evidence_rows.append(("quantitative_pooled_inclusion", quote[:850]))
        elif guide and re.search(
            r"recommendation|evidence (?:summary|grade|profile)|grade of evidence|we (?:recommend|suggest)",
            titles + " " + context[:120],
            re.IGNORECASE,
        ):
            evidence_rows.append(("recommendation_cited", quote[:850]))
        elif not re.search(
            r"background|discussion|introduction", titles, re.IGNORECASE
        ) and re.search(
            r"(?:trials|studies|RCTs|papers).{0,130}(?:included|incorporated|pooled)|(?:included|pooled) .{0,70}(?:trials|studies|RCTs)|included in (?:the )?(?:quantitative synthesis|meta.analysis)",
            context[:550],
            re.IGNORECASE,
        ):
            evidence_rows.append(("quantitative_pooled_inclusion", quote[:850]))
    if not evidence_rows:
        return "mention_only", list(prior.contexts(tree, rid))[:1]
    return evidence_rows[0][0], list(dict.fromkeys(x[1] for x in evidence_rows))


ACTIVE = {"quantitative_pooled_inclusion", "recommendation_cited"}


HIGH_PRIORITY = re.compile(
    r"\b(?:ICU|sepsis|intensive care|critically ill|an[ae]+sthe\w*|surgery|surgical|perioperative|postoperative|cancer|oncolog\w*|carcinoma|cardia\w*|coronary|heart|depress\w*|psychiatr\w*|pain|Alzheimer\w*|neurolog\w*|dementia|stroke|infect\w*|COVID[- ]?19|tuberculosis)\b",
    re.IGNORECASE,
)


def scan():
    start = time.monotonic()
    pm, notices, cross = [
        read("pm/" + k + ".json") for k in ("original", "notice", "crossref")
    ]
    output = []
    counts = Counter()
    for pid, p in read("screen.json").items():
        if not p["matches"]:
            continue
        tree = prior.parse(prior.raw_xml(p["path"]))
        rows = []
        for m in p["matches"]:
            official = verified(m, pm, notices, cross)
            label, quotes = evidence(tree, m["rid"], p["guide"])
            eligible = bool(
                official and official["trial"] and pid not in KNOWN and label in ACTIVE
            )
            counts["matched"] += 1
            counts["verified_originals"] += bool(official)
            counts["trial_links"] += bool(official and official["trial"])
            counts["candidates"] += eligible
            rows.append(
                {
                    "rid": m["rid"],
                    "official": official,
                    "classification": label,
                    "quotes": [x[:1200] for x in quotes],
                    "candidate": eligible,
                    "chronology": chronology(p["date"], official["date"])
                    if official
                    else None,
                }
            )
        removed = {
            x["rid"] for x in rows if x["official"] and x["classification"] in ACTIVE
        }
        pools = [
            v
            for t in tree.findall(".//table-wrap")
            if removed and (v := analyze_table(t, removed))
        ]
        output.append(
            {
                "pid": pid,
                "date": p["date"],
                "known": pid in KNOWN,
                "priority_specialty": bool(HIGH_PRIORITY.search(p["title"])),
                "rows": rows,
                "pools": pools,
            }
        )
    output.sort(
        key=lambda p: (
            -int(any(r["candidate"] for r in p["rows"])),
            -int(p["priority_specialty"]),
            -sum(r["candidate"] for r in p["rows"]),
            p["pid"],
        )
    )
    save("audit.json", output)
    counts["candidate_papers"] = sum(
        any(r["candidate"] for r in p["rows"]) for p in output
    )
    stats = dict(counts, seconds=time.monotonic() - start)
    save("scan.json", stats)
    print(stats)


if __name__ == "__main__":
    {"extract": extract, "verify": verify, "scan": scan}[sys.argv[1]]()
