"""Wave 21. Published tissue labels and repeated table text, for manual review."""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote

import requests
from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "sweeps/corpus_oligo_cellline_w21"
BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
NAME = "corpus_oligo_cellline_w21"


def now():
    return datetime.now(UTC).isoformat()


def digest(data):
    return sha256(data).hexdigest()


def save(path, obj):
    p = OUT / path
    p.parent.mkdir(exist_ok=True, parents=True)
    p.write_text(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n")


def read(path):
    return json.loads((OUT / path).read_bytes())


def parse(raw):
    return etree.fromstring(
        raw, etree.XMLParser(resolve_entities=False, no_network=True)
    )


def logged(c):
    keys = set()
    for table, col in [
        ("papers", "id"),
        ("papers", "pmcid"),
        ("scanner_hits", "paper_id"),
        ("mission_queue", "pmcid"),
    ]:
        for pid, doi in c.execute(f"SELECT {col},doi FROM {table}"):
            keys.update(
                [
                    str(pid).upper(),
                    (doi or "").lower().strip().removeprefix("https://doi.org/"),
                ]
            )
    return keys - {"", "NONE"}


def excluded():
    with sqlite3.connect(f"file:{ROOT}/audit.db?mode=ro", uri=True) as c:
        return logged(c)


def get(url, params=None, interval=0.44):
    for i in range(4):
        time.sleep(interval if not i else 2**i)
        try:
            r = requests.get(
                url,
                params=params,
                timeout=30,
                headers={"User-Agent": "PublicationAudit/1.0"},
            )
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.content
        except requests.RequestException:
            if i == 3:
                raise


def ncbi(key, api, **kwargs):
    dest = f"discovery/{key}.json"
    if not (OUT / dest).exists():
        raw = get(BASE + api + ".fcgi", dict(retmode="json", **kwargs))
        result = json.loads(raw)
        if "error" in result:
            raise ValueError(result["error"])
        save(
            dest, {"timestamp": now(), "api": api, "params": kwargs, "response": result}
        )
    return read(dest)["response"]


def crossref(doi):
    key = f"crossref/{digest(doi.lower().encode())}.json"
    if not (OUT / key).exists():
        url = "https://api.crossref.org/works/" + quote(doi, safe="/")
        raw = get(url, interval=0.52)
        m = json.loads(raw)["message"] if raw else {}
        if m and m["DOI"].lower() != doi.lower():
            raise ValueError(doi)
        save(
            key,
            {
                "url": url,
                "timestamp": now(),
                "sha256": digest(raw or b""),
                "metadata": {
                    k: m.get(k)
                    for k in [
                        "DOI",
                        "title",
                        "is-referenced-by-count",
                        "update-to",
                        "updated-by",
                        "relation",
                        "assertion",
                    ]
                },
            },
        )
    return read(key)


def source(pid, ext="xml", version=1):
    key = f"{pid}.{version}"
    return f"https://pmc-oa-opendata.s3.amazonaws.com/{key}/{key}.{ext}"


def table_paper(x):
    pid = x["pmcid"]
    try:
        raw = get(source(pid), interval=0.1)
        if not raw:
            return None
        root = parse(raw)
        if (
            root.get("article-type") != "research-article"
            or root.find("body") is None
            or root.xpath(
                './/related-article[contains(@related-article-type,"retract")]'
            )
        ):
            return None
        if x["doi"] not in [
            v.lower()
            for v in root.xpath(
                'front/article-meta/article-id[@pub-id-type="doi"]/text()'
            )
        ]:
            return None
        if pid not in [
            "PMC" + v.removeprefix("PMC")
            for v in root.xpath(
                'front/article-meta/article-id[starts-with(@pub-id-type,"pmc")]/text()'
            )
        ]:
            return None
        for t in root.iter("table-wrap"):
            text = " ".join(t.itertext())
            if re.search(r"primer|siRNA|shRNA", text, re.IGNORECASE) and re.search(
                r"[ACGTU]{17}", re.sub(r"\s", "", text), re.IGNORECASE
            ):
                return dict(
                    x,
                    sha256=digest(raw),
                    url=source(pid),
                    table=t.get("id"),
                    table_xpath=t.getroottree().getpath(t),
                ), raw
    except (requests.RequestException, etree.XMLSyntaxError) as e:
        print(pid, str(e), flush=True)
    return None


def discover(extend=None):
    if not (OUT / "prior.json").exists():
        save(
            "prior.json",
            sorted(
                excluded()
                | {
                    s
                    for p in DATA.rglob("*")
                    if OUT not in p.parents
                    for s in re.findall(r"PMC\d+", p.name.upper())
                }
            ),
        )
    prior = set(read("prior.json"))
    terms = [
        "cancer[ti] OR carcinoma[ti] OR tumor[ti] OR metastasis[ti]",
        "liver[ti] OR hepatocellular[ti] OR hepatic[ti]",
        "Alzheimer*[ti] OR Parkinson*[ti] OR neurodegenerat*[ti]",
        '"stem cells"[ti] OR "stem cell"[ti]',
    ]
    groups = ["oncology", "liver", "neuro", "stem"]
    ranked = {}
    for j, term in enumerate(terms):
        if extend is not None and j != extend:
            continue
        query = f'("primer sequences"[Caption] OR "siRNA sequence"[Caption] OR "shRNA"[Caption] OR "primers"[Caption]) AND (xenograft OR apoptosis OR metastasis OR Alzheimer OR hepatocellular) AND ({term}) AND open access[filter] AND 2010:2020[dp]'
        ids = ncbi(f"search{j}", "esearch", db="pmc", term=query, retmax=3500)[
            "esearchresult"
        ]["idlist"]
        ids = [i for i in ids if "PMC" + i not in prior]
        print(j, len(ids), flush=True)
        if extend is not None:
            ids = ids[400:][::-1][:240]
        prefix = "extra" if extend is not None else ""
        for n in range(0, min(400, len(ids)), 80):
            rows = ncbi(
                f"{prefix}sum{j}_{n}",
                "esummary",
                db="pmc",
                id=",".join(ids[n : n + 80]),
            )["result"]
            lookup = {}
            for k in rows["uids"]:
                a = {v["idtype"]: v["value"] for v in rows[k].get("articleids", [])}
                if a.get("pmid") and a.get("doi") and a["doi"].lower() not in prior:
                    lookup[a["pmid"]] = {
                        "pmcid": "PMC" + k,
                        "pmid": a["pmid"],
                        "doi": a["doi"].lower(),
                        "field": groups[j],
                        "title": rows[k]["title"],
                    }
            if not lookup:
                continue
            links = ncbi(
                f"{prefix}link{j}_{n}",
                "elink",
                dbfrom="pubmed",
                db="pubmed",
                id=list(lookup),
                linkname="pubmed_pubmed_citedin",
            )
            for row in links["linksets"]:
                cnt = sum(len(z["links"]) for z in row.get("linksetdbs", []))
                if cnt >= 35:
                    x = lookup[str(row["ids"][0])]
                    ranked[x["pmcid"]] = dict(x, citedin=cnt)
    pool = sorted(ranked.values(), key=lambda x: (-x["citedin"], x["pmcid"]))
    save(f"extra{extend}_ranked.json" if extend is not None else "ranked.json", pool)
    print(len(pool), "ranked", flush=True)
    found = read("fresh.json") if (OUT / "fresh.json").exists() else []
    if len(found) >= 60:
        return
    with ThreadPoolExecutor(4) as executor:
        for idx in range(0, len(pool), 16):
            for result in executor.map(table_paper, pool[idx : idx + 16]):
                if not result:
                    continue
                x, raw = result
                if any(y["doi"] == x["doi"] for y in found):
                    continue
                count = crossref(x["doi"])["metadata"]["is-referenced-by-count"]
                if (count or 0) < 80:
                    continue
                (OUT / "fresh").mkdir(exist_ok=True)
                (OUT / "fresh" / f"{x['pmcid']}.xml.gz").write_bytes(
                    gzip.compress(raw, mtime=0)
                )
                found.append(dict(x, citations=count))
                save("fresh.json", found)
                print(len(found), x["pmcid"], count, flush=True)
                if len(found) == 60:
                    return


def raw_xml(rel):
    p = DATA / rel
    data = p.read_bytes()
    return gzip.decompress(data) if p.suffix == ".gz" else data


def identify(rel):
    try:
        raw = raw_xml(rel)
        if not re.search(rb"<article[\s>]", raw[:6000]):
            return "non-article XML", None
        root = parse(raw)
        if root.tag != "article" or root.find("body") is None:
            return "no JATS article body", None
        ids = {
            z.get("pub-id-type"): z.text or ""
            for z in root.findall("front/article-meta/article-id")
        }
        pid = ids.get("pmcid") or ids.get("pmc") or ids.get("pmcaid") or ""
        if pid.isdigit():
            pid = "PMC" + pid
        doi = ids.get("doi", "").strip().lower()
        ident = pid or doi or ids.get("pmid") or digest(raw)
        m = re.search(r"PMC\d+\.(\d+)\.xml", rel)
        return "article", {
            "id": ident,
            "pmcid": pid,
            "pmid": ids.get("pmid", ""),
            "doi": doi,
            "version": int(m[1]) if m else 0,
            "xml": rel,
            "sha256": digest(raw),
            "size": len(raw),
            "kind": root.get("article-type", ""),
        }
    except (OSError, EOFError, etree.XMLSyntaxError) as e:
        return type(e).__name__, None


def inventory():
    files = sorted(
        str(p.relative_to(DATA))
        for p in DATA.rglob("*")
        if OUT not in p.parents
        and re.search(r"\.n?xml(?:\.gz)?$", p.name, re.IGNORECASE)
        and p.is_file()
    )
    start = time.perf_counter()
    counts = Counter()
    papers = {}
    others = {}
    with ProcessPoolExecutor(5) as pool:
        for f, (status, item) in zip(files, pool.map(identify, files, chunksize=32)):
            counts[status] += 1
            if not item:
                others[f] = status
                continue
            key = item["id"]
            if key not in papers or (item["version"], item["size"]) > (
                papers[key]["version"],
                papers[key]["size"],
            ):
                papers[key] = item
    save("inventory.json", papers)
    save(
        "inventory_meta.json",
        {
            "files": len(files),
            "counts": counts,
            "unique": len(papers),
            "others": others,
            "seconds": time.perf_counter() - start,
            "finished": now(),
        },
    )
    print(
        len(files),
        counts,
        len(papers),
        Counter(x["kind"] for x in papers.values()).most_common(10),
    )


DASH = str.maketrans("‐‑‒–—−﹣－", "--------")
TISSUES = {
    r"gastric|stomach|GC": "SGC-7901 BGC-823 MGC-803",
    r"liver|hepatocytes?|hepatoma|hepatic|hepatocellular|HCC": "SMMC-7721 BEL-7402 BEL-7404 L-02 Chang_Liver QGY-7701 QGY-7703",
    r"nasopharyngeal|nasopharynx|NPC": "CNE-1 CNE-2 HONE-1",
    r"salivary|adenoid cystic": "ACC-2 ACC-3",
    r"oral|mouth|nasopharyngeal|epidermoid": "KB KB-3-1",
    r"laryngeal|larynx": "HEp-2",
    r"amnion|amniotic": "WISH",
    r"breast|mammary": "MDA-MB-435 MDA-MB-435S NCI-ADR-RES",
    r"ovary|ovarian": "SW626",
    r"esophageal|oesophageal|ESCC": "Eca-109 EC9706",
    r"bladder|urothelial": "BIU-87",
    r"intestinal|intestine|jejunum": "Intestine_407",
}
TISSUE = {
    k.replace("_", " "): re.compile(r"\b(?:" + t + r")\b", re.IGNORECASE)
    for t, groups in TISSUES.items()
    for k in groups.split()
}
CAVEAT = re.compile(
    r"\b(?:misidentifi\w*|cross[ -]?contamin\w*|ICLAC|Cellosaurus|(?:line|cell) contamination|contaminated (?:cell|with)|STR(?:s)?|short tandem repeats?|authenticated|authentication|HeLa derivative|hybrid of HeLa|M14 derivative)\b",
    re.IGNORECASE,
)
OTHER = re.compile(
    r"\b(?:Hep[ -]?G2|Huh[ -]?7|Hep[ -]?3B|PLC/PRF/5|HCCLM3|MHCC[ -]?97[ -]?[HL]?|HepaRG|THLE-?[23]|AGS|MKN[ -]?(?:28|45|74)|NCI-N87|KATO[ -]?III|MDA-MB-231|MCF[ -]?7|BT[ -]?474|T[ -]?47D|SKOV[ -]?3|OVCAR[ -]?\d|A2780|C666-1|HK1|TE[ -]?[0-9]+|HGC[ -]?27|SNU[ -]?[0-9]+|FHCC[ -]?98|KYSE[ -]?\d+|T-?24|5637|primary (?:human )?hepatocytes|patient-derived organoids)\b",
    re.IGNORECASE,
)
FUNCTION = re.compile(
    r"\b(?:xenografts?|proliferation|apoptosis|invasion|viability|cytotoxicity|migration|transfect\w*|knockdown|tumou?r growth|oxidative stress|cell death|cell injury|uptake|lipid accumulation)\b",
    re.IGNORECASE,
)
CELL = re.compile(r"\b(?:cell[s]?|line[s]?|hepatocytes?)\b", re.IGNORECASE)


def registry():
    import sys

    sys.path.insert(0, str(DATA / "reference/lib"))
    import ahocorasick

    records = {}
    names = defaultdict(set)
    for s in (OUT / "cellosaurus.txt").read_text().split("\n//\n"):
        if "CC   Problematic cell line:" not in s:
            continue
        lines = s.splitlines()
        name = next(x[5:] for x in lines if x.startswith("ID   "))
        ac = next(x[5:] for x in lines if x.startswith("AC   "))
        records[name] = {
            "ac": ac,
            "notes": [
                x[5:] for x in lines if x.startswith(("CC   Problematic", "HI   "))
            ],
        }
        aliases = [name, ac] + [
            v for x in lines if x.startswith("SY   ") for v in x[5:].split("; ")
        ]
        for v in aliases:
            if v:
                names[v.translate(DASH).upper()].add(name)
    auto = ahocorasick.Automaton()
    for v, ids in names.items():
        auto.add_word(v, (v, sorted(ids)))
    auto.make_automaton()
    return records, auto


def init():
    global records, auto
    records, auto = registry()


ASCII_UPPER = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def mentions(text):
    for end, (word, ids) in auto.iter(text.translate(ASCII_UPPER)):
        a = end + 1 - len(word)
        b = end + 1
        if (a and (text[a - 1].isalnum() or text[a - 1] == "-")) or (
            b < len(text) and (text[b].isalnum() or text[b] == "-")
        ):
            continue
        if (
            (len(word) < 3 or word.isalpha() or word.isnumeric())
            and not (word == "WISH" and text[a:b] == word)
            and not (
                text[a:b] == word
                and re.match(r" (?:cells?|lines?)\b", text[b:], re.IGNORECASE)
            )
        ):
            continue
        yield a, b, ids


def label_witnesses(block):
    results = []
    for sent in re.split(r"(?<=[.?!])\s+", block):
        text = sent.translate(DASH)
        if not CELL.search(text) or re.search(
            r"\b(?:not|never|excluded|previously|originally|HeLa|melanoma|colonic|colorectal|M14|Uppsala)\b",
            text,
            re.IGNORECASE,
        ):
            continue
        for a, b, ids in mentions(text):
            relevant = [k for k in ids if k in TISSUE]
            if len(relevant) != 1:
                continue
            k = relevant[0]
            if TISSUE[k].search(text[max(0, a - 140) : b + 140]):
                results.append(
                    {
                        "line": k,
                        "ac": records[k]["ac"],
                        "quote": sent[max(0, a - 175) : b + 175],
                    }
                )
    return results


def text_of(el):
    return " ".join("".join(el.itertext()).split())


def cell_screen(body):
    full = " ".join(body.itertext()).translate(DASH)
    names = sorted({name for _, _, ids in mentions(full) for name in ids})
    if not names:
        return {}, []
    flags = sorted({m.group(0) for m in CAVEAT.finditer(full)})
    backup = sorted({m.group(0) for m in OTHER.finditer(full)})
    witnesses = []
    if set(names).intersection(TISSUE):
        for el in body.iter("p", "tr"):
            if any(a.tag in ("p", "tr", "ref-list") for a in el.iterancestors()):
                continue
            block = text_of(el) if el.tag == "p" else " ".join(map(text_of, el))
            for w in label_witnesses(block):
                witnesses.append(dict(w, xpath=el.getroottree().getpath(el)))
    return {
        "mentions": names,
        "caveats": flags,
        "backup_terms": backup,
        "function": bool(FUNCTION.search(full)),
        "witnesses": witnesses,
    }, [records[k]["ac"] for k in names]


def sole_candidate(info):
    return bool(
        info.get("witnesses")
        and info["function"]
        and not info["caveats"]
        and not info["backup_terms"]
    )


def duplicate_text(body):
    """Detect verbatim printed duplicates. No biological target inference."""
    hits = []
    for table in body.iter("table-wrap"):
        caption = " ".join(text_of(e) for e in table.iter("caption", "thead"))
        if not re.search(r"primer|siRNA|shRNA|sgRNA", caption, re.IGNORECASE):
            continue
        groups = defaultdict(list)
        for row in table.iter("tr"):
            cells = [text_of(c) for c in row if c.tag in ("td", "th")]
            if len(cells) < 2 or not cells[0] or len(cells[0]) > 45:
                continue
            label = cells[0].translate(DASH)
            if re.search(r"[ACGTU]{10}", label, re.IGNORECASE):
                continue
            for col, cell in enumerate(cells[1:], 1):
                printed = re.sub(r"""[\s'′’‘\-35]""", "", cell.translate(DASH)).upper()
                if re.fullmatch("[ACGTU]{18,40}", printed):
                    groups[digest(printed.encode())].append(
                        {
                            "label": label,
                            "col": col,
                            "xpath": row.getroottree().getpath(row),
                        }
                    )
        for key, locs in groups.items():
            if len({(v["label"].casefold(), v["col"]) for v in locs}) > 1:
                hits.append({"print_sha256": key, "locations": locs})
    return hits


def scan_one(p):
    raw = raw_xml(p["xml"])
    if digest(raw) != p["sha256"]:
        raise ValueError(p["xml"])
    root = parse(raw)
    body = root.find("body")
    info, acs = cell_screen(body)
    duplicates = duplicate_text(body)
    status = "eligible"
    if p["kind"] != "research-article":
        status = "other type"
    elif root.xpath('.//related-article[contains(@related-article-type,"retract")]'):
        status = "retraction link"
    meta = root.find("front/article-meta")
    title = meta.find("title-group/article-title")
    return {
        "id": p["id"],
        "status": status,
        "title": text_of(title) if title is not None else "",
        "journal": root.findtext(
            "front/journal-meta/journal-title-group/journal-title"
        ),
        "year": meta.findtext("pub-date/year"),
        "cell": info,
        "acs": acs,
        "duplicates": duplicates,
    }


def run(group, replay=False):
    if group == "cached":
        papers = read("inventory.json")
    else:
        papers = {
            x["pmcid"]: identify(
                str((OUT / "fresh" / (x["pmcid"] + ".xml.gz")).relative_to(DATA))
            )[1]
            for x in read("fresh.json")
        }
        assert not papers.keys() & read("inventory.json").keys()
        if not replay:
            save("fresh_inventory.json", papers)
    start = now()
    t = time.perf_counter()
    init()
    with ProcessPoolExecutor(5) as pool:
        result = {r["id"]: r for r in pool.map(scan_one, papers.values(), chunksize=12)}
    seconds = time.perf_counter() - t
    path = group + "_screen.json"
    if replay:
        assert result == read(path)
        save(
            group + "_replay.json",
            {
                "match": True,
                "sha256": digest((OUT / path).read_bytes()),
                "seconds": seconds,
                "papers": len(result),
            },
        )
        return
    save(path, result)
    counts = {
        "papers": len(result),
        "registry": len(records),
        "seconds": seconds,
        "started": start,
        "finished": now(),
        "status": Counter(x["status"] for x in result.values()),
        "mentions": sum(bool(x["acs"]) for x in result.values()),
        "labels": sum(bool(x["cell"].get("witnesses")) for x in result.values()),
        "sole_screen": sum(sole_candidate(x["cell"]) for x in result.values()),
        "duplicates": sum(bool(x["duplicates"]) for x in result.values()),
    }
    save(group + "_metrics.json", counts)
    print(counts, flush=True)


def eligible(group, prior):
    inv = read("inventory.json" if group == "cached" else "fresh_inventory.json")
    for key, x in read(group + "_screen.json").items():
        p = inv[key]
        if (
            x["status"] == "eligible"
            and key not in prior
            and p["doi"]
            and p["doi"] not in prior
        ):
            yield p | x


def rank(group):
    prior = excluded()
    rows = [
        p
        for p in eligible(group, prior)
        if sole_candidate(p["cell"]) or p["duplicates"]
    ]
    rows.sort(key=lambda x: (not sole_candidate(x["cell"]), x["id"]))
    save(group + "_pool.json", rows)
    print(len(rows), flush=True)
    ranked = []
    for p in rows:
        try:
            meta = crossref(p["doi"])["metadata"]
            p["citations"] = meta["is-referenced-by-count"]
            p["updates"] = meta["update-to"] or meta["updated-by"] or []
        except requests.RequestException as e:
            p["citations"] = None
            p["error"] = str(e)
        ranked.append(p)
        print(
            p["id"],
            p["citations"],
            p["cell"].get("mentions", []),
            len(p["duplicates"]),
            p["title"][:75],
            flush=True,
        )
        save(
            group + "_ranked.json",
            sorted(
                ranked,
                key=lambda y: (not sole_candidate(y["cell"]), -(y["citations"] or 0)),
            ),
        )


def notices(group):
    papers = read(group + "_pool.json")
    lookup = {p["pmid"]: p for p in papers if p["pmid"]}
    checks = {}
    for i in range(0, len(lookup), 60):
        ids = list(lookup)[i : i + 60]
        raw = get(
            BASE + "efetch.fcgi",
            {"db": "pubmed", "retmode": "xml", "id": ",".join(ids)},
        )
        path = f"{group}_pubmed_{i}.xml"
        (OUT / path).write_bytes(raw)
        for row in parse(raw).iter("PubmedArticle"):
            pmid = row.findtext("MedlineCitation/PMID")
            p = lookup[pmid]
            dois = row.xpath('.//ArticleId[@IdType="doi"]/text()')
            notes = [
                {
                    "type": n.get("RefType"),
                    "pmid": n.findtext("PMID"),
                    "source": n.findtext("RefSource"),
                }
                for n in row.iter("CommentsCorrections")
                if n.get("RefType") not in ["Cites", "CommentIn", "CommentOn"]
            ]
            checks[p["id"]] = {
                "doi_match": p["doi"] in [v.lower() for v in dois],
                "pmid": pmid,
                "path": path,
                "sha256": digest(raw),
                "types": row.xpath(".//PublicationType/text()"),
                "notices": notes,
                "at": now(),
            }
    save(group + "_notices.json", checks)
    print(len(checks), [(k, v["notices"]) for k, v in checks.items() if v["notices"]])


def pdf(pid, version=1):
    path = OUT / "pdf" / (pid + ".pdf")
    if not path.exists():
        path.parent.mkdir(exist_ok=True)
        url = source(pid, "pdf", version or 1)
        raw = get(url, interval=0.2)
        if not raw or not raw.startswith(b"%PDF"):
            print("unavailable", pid, flush=True)
            return
        path.write_bytes(raw)
    import pymupdf

    with pymupdf.open(path) as f:
        pages = [" ".join(page.get_text().split()) for page in f]
    save(
        "pdf/" + pid + ".json",
        {
            "pages": pages,
            "sha256": digest(path.read_bytes()),
            "url": source(pid, "pdf", version or 1),
        },
    )
    print(pid, len(pages), flush=True)


def check_updates(p):
    out = f"updates/{p['id']}.json"
    if not (OUT / out).exists():
        url = "https://api.crossref.org/works"
        params = {"filter": "updates:" + p["doi"], "rows": 10}
        raw = get(url, params, interval=0.65)
        m = json.loads(raw)["message"]
        save(
            out,
            {
                "url": url,
                "params": params,
                "at": now(),
                "sha256": digest(raw),
                "count": m["total-results"],
                "items": [
                    {k: x.get(k) for k in ("DOI", "title", "update-to")}
                    for x in m["items"]
                ],
            },
        )
    return read(out)


# Explicitly scoped to the indicated experimental arm. Pages count from the PDF cover.
CELL_REVIEWS = {
    "PMC4039162": (
        13,
        "sec[4]/sec[1]/p",
        "Three gastric cancer cell lines (SGC7901, BGC823, MGC803)",
        ["SGC-7901", "BGC-823", "MGC-803"],
        "The gastric cancer proliferation experiments use SGC-7901 and BGC-823. The xenograft uses SGC-7901 (Fig. 8). GES-1 is a normal comparator. MGC-803 appears in expression profiling and has a separate possible-hybrid annotation.",
    ),
    "PMC5930724": (
        6,
        "sec[3]/sec[4]/p/fig/caption/p",
        "growth of transplanted BGC-823 GC cell in nude mice",
        ["BGC-823"],
        "The gastric cancer xenograft is attributed to BGC-823. No second xenograft line was found. The in vitro captions also contain the spelling MGC-823, so this review is confined to the xenograft.",
    ),
    "PMC8180146": (
        2,
        "sec[2]/sec[1]/p",
        "Human GC cell lines SGC-7901 and BGC-823",
        ["SGC-7901", "BGC-823"],
        "The gastric cancer stemness assays use SGC-7901 and BGC-823 (PDF pp. 2 and 5). GES-1 is a mucosal comparator. HEK293T is not an independent gastric cancer model.",
    ),
    "PMC3716801": (
        2,
        "sec[2]/sec[1]/p[2]",
        "The human gastric cancer cell lines SGC-7901, BGC-823",
        ["SGC-7901", "BGC-823"],
        "The gastric cancer experiments use BGC-823 for proliferation and both named lines for the reporter comparison (PDF pp. 3 and 5). GES-1 is a normal comparator.",
    ),
    "PMC2739520": (
        2,
        "sec[2]/sec[1]/p",
        "Gastric cancer cell SGC7901 was donated",
        ["SGC-7901"],
        "The gastric cancer cell experiment in Figure 5 uses SGC7901. GES-1 is a comparator. Patient tissue measurements are separate.",
    ),
    "PMC2628930": (
        2,
        "sec[2]/sec[1]/p",
        "Drug-sensitive human gastric cancer cell SGC7901",
        ["SGC-7901", "SGC7901/VCR"],
        "The gastric cancer resistance comparison uses SGC7901 and its VCR derivative. The two arms share the same parental lineage.",
    ),
    "PMC4905493": (
        2,
        "sec[2]/sec[2]/p[1]",
        "Hep-2 cells, a well-established LSCC cell line",
        ["HEp-2"],
        "The laryngeal squamous cell carcinoma functional experiments use Hep-2. The paper also reports tissue measurements and mentions HEK293T. Neither supplies another laryngeal tumor line.",
    ),
}
TABLE_REVIEWS = {
    "PMC7196084": (
        6,
        "Table 2 repeats one forward entry under Runx2, PCNA and ADAMTS5. The methods describe cartilage from knee replacement patients (PDF p. 2) and chondrocyte RNA (p. 4). The rabbit experiment is separate.",
    ),
    "PMC7687771": (
        3,
        "Table 1 repeats the circSOD2 and SOCS3 promoter entries across differently labelled forward rows and across two reverse rows. The article describes the human liver cell panel on PDF p. 2 and promoter analyses on pp. 6 and 15.",
    ),
    "PMC7576297": (
        14,
        "Table 2 explicitly labels human β-actin and human LRP1. Both printed primer columns coincide across those two rows.",
    ),
    "PMC6586626": (
        7,
        "Table 2 labels both siFGFR1 and siPHGDH #2 as Homo sapiens. Their printed sense entries coincide.",
    ),
    "PMC7237658": (
        12,
        "Table 2 specifies human mRNAs. The printed MAPT forward and reverse entries coincide.",
    ),
}


def compact(text):
    import unicodedata

    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).lower())


def verified():
    import pymupdf

    init()
    inv = read("inventory.json") | read("fresh_inventory.json")
    checks = read("cached_notices.json") | read("fresh_notices.json")
    results = []
    for pid in CELL_REVIEWS.keys() | TABLE_REVIEWS.keys():
        p = inv[pid]
        item = scan_one(p)
        check = checks[pid]
        assert (
            item["status"] == "eligible" and check["doi_match"] and not check["notices"]
        )
        assert not any("retract" in t.lower() for t in check["types"])
        assert digest((OUT / check["path"]).read_bytes()) == check["sha256"]
        cr = crossref(p["doi"])
        update = check_updates(p)
        assert (
            update["count"] == 0
            and not cr["metadata"]["update-to"]
            and not cr["metadata"]["updated-by"]
        )
        count = cr["metadata"]["is-referenced-by-count"]
        assert cr["metadata"]["DOI"].lower() == p["doi"] and count is not None
        root = parse(raw_xml(p["xml"]))
        pdf_meta = read("pdf/" + pid + ".json")
        file = OUT / "pdf" / (pid + ".pdf")
        assert pdf_meta["sha256"] == digest(file.read_bytes())
        with pymupdf.open(file) as f:
            pages = [" ".join(page.get_text().split()) for page in f]
        assert pages == pdf_meta["pages"]
        assert compact(item["title"])[:60] in compact(pages[0])
        evidence = dict(
            p,
            pmc_url=f"https://pmc.ncbi.nlm.nih.gov/articles/{pid}/",
            pdf_url=pdf_meta["url"],
            pdf_sha256=pdf_meta["sha256"],
            crossref=cr,
            crossref_updates=update,
            pubmed=check,
            citations=count,
        )
        if pid in CELL_REVIEWS:
            page, xpath, witness, names, note = CELL_REVIEWS[pid]
            assert sole_candidate(item["cell"])
            path = "/article/body/" + xpath
            assert (
                witness in text_of(root.xpath(path)[0]) and witness in pages[page - 1]
            )
            evidence.update(
                page=page,
                xpath=path,
                quote=witness,
                registry={
                    n: dict(
                        records[n],
                        url="https://www.cellosaurus.org/" + records[n]["ac"],
                    )
                    for n in names
                },
                review=note,
            )
            kind = "N2_published_tissue_attribution"
            summary = (
                note
                + " Cellosaurus records HeLa ancestry for the named functional model(s). No independent disease-matched line was identified for this arm in the main article. Stock identity and effects on results are unknown."
            )
        else:
            page, note = TABLE_REVIEWS[pid]
            table_text = pages[page - 1]
            assert item["duplicates"]
            for entry in item["duplicates"]:
                seen = []
                for loc in entry["locations"]:
                    row = root.xpath(loc["xpath"])[0]
                    cell = text_of(row[loc["col"]])
                    printed = re.sub(
                        r"""[\s'′’‘\-35]""", "", cell.translate(DASH)
                    ).upper()
                    assert digest(printed.encode()) == entry["print_sha256"]
                    assert compact(loc["label"]) in compact(table_text)
                    seen.append(printed)
                assert len(set(seen)) == 1 and re.sub(
                    r"[\s\-‐‑]", "", table_text.upper()
                ).count(seen[0]) >= len(seen)
            evidence.update(page=page, duplicates=item["duplicates"], review=note)
            kind = "N1b_repeated_printed_table_text"
            summary = (
                note
                + " This is a transcription observation only. Targeting, experimental materials and effects on results are unknown."
            )
        results.append(
            {
                "pmid": p["pmid"],
                "pmcid": pid,
                "doi": p["doi"],
                "title": item["title"],
                "journal": item["journal"],
                "year": int(item["year"]),
                "citations": count,
                "kind": kind,
                "summary": summary,
                "evidence": evidence,
            }
        )
    return sorted(results, key=lambda x: (-x["citations"], x["pmcid"]))


IDEAS = ROOT / "tools/ideation/reagent_15k_wave21_proposals.md"


def publish():
    if not __debug__:
        raise RuntimeError("Verification requires assertions enabled")
    from tests.test_corpus_oligo_cellline_reagent import benchmark

    reviews = verified()
    synthetic = benchmark()
    if synthetic["fp"] or synthetic["tp"] != synthetic["positive"]:
        raise ValueError(synthetic)
    fresh = read("fresh.json")
    inv = read("inventory.json")
    fresh_inv = read("fresh_inventory.json")
    assert len(fresh) == len(fresh_inv) == len({p["doi"] for p in fresh}) == 60
    assert not set(fresh_inv).intersection(read("prior.json"))
    assert not {p["doi"] for p in fresh}.intersection(p["doi"] for p in inv.values())
    for p in fresh:
        assert p["sha256"] == fresh_inv[p["pmcid"]]["sha256"]
        assert (
            p["citations"]
            == crossref(p["doi"])["metadata"]["is-referenced-by-count"]
            >= 80
        )
    groups = ["cached", "fresh"]
    for group in groups:
        rep = read(group + "_replay.json")
        assert rep["match"] and rep["sha256"] == digest(
            (OUT / (group + "_screen.json")).read_bytes()
        )
    prior = excluded()
    candidates = []
    for group in groups:
        for p in eligible(group, prior):
            if sole_candidate(p["cell"]) or p["duplicates"]:
                m = crossref(p["doi"])["metadata"]
                candidates.append(
                    {
                        "pmcid": p["id"],
                        "citations": m["is-referenced-by-count"],
                        "cell": sole_candidate(p["cell"]),
                        "duplicate": bool(p["duplicates"]),
                    }
                )
    candidates.sort(key=lambda x: (not x["cell"], -(x["citations"] or 0), x["pmcid"]))
    assert all(p["pmcid"] in {x["pmcid"] for x in candidates} for p in reviews)
    save("shortlist.json", candidates)
    save("reviewed.json", reviews)
    stats = [read(g + "_metrics.json") for g in groups]
    n = sum(x["papers"] for x in stats)
    sec = sum(x["seconds"] for x in stats)
    metrics = {
        "groups": stats,
        "synthetic": synthetic,
        "coverage": "N2 tissue-label triage and N1b printed duplicate text only. No transcript alignment.",
        "raw": len(candidates),
        "raw_n2": sum(p["cell"] for p in candidates),
        "raw_duplicate": sum(p["duplicate"] for p in candidates),
        "verified": Counter(p["kind"] for p in reviews),
        "papers_per_second": n / sec,
        "registry_sha256": digest((OUT / "cellosaurus.txt").read_bytes()),
        "fresh_fields": Counter(p["field"] for p in fresh),
        "fresh_citations": [
            min(x["citations"] for x in fresh),
            max(x["citations"] for x in fresh),
        ],
    }
    ideas = [
        block.strip().split("\n\n", 1) for block in IDEAS.read_text().split("\n## ")[1:]
    ]
    ts = now()

    def js(v):
        return json.dumps(v, sort_keys=True, ensure_ascii=False)

    with sqlite3.connect(ROOT / "audit.db", timeout=30) as c:
        c.execute("PRAGMA foreign_keys=ON")
        if c.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            raise RuntimeError("WAL required")
        c.execute("BEGIN IMMEDIATE")
        if c.execute(
            "SELECT 1 FROM sweep_runs WHERE scanner_name=?", (NAME,)
        ).fetchone():
            raise ValueError("Run already published")
        keys = logged(c)
        if any(p["pmcid"] in keys or p["doi"] in keys for p in reviews):
            raise ValueError("Newly logged paper")
        sid = c.execute(
            """INSERT INTO sweep_runs(scanner_name,corpus_description,papers_scanned,items_scanned,raw_hits,high_precision_hits,duration_sec,status,metrics_json,started_at,finished_at) VALUES(?,?,?,?,?,?,?,'completed',?,?,?)""",
            (
                NAME,
                metrics["coverage"],
                n,
                n,
                len(candidates),
                len(reviews),
                sec,
                js(metrics),
                stats[0]["started"],
                ts,
            ),
        ).lastrowid
        benchmarks = []
        for stage, total, seconds, raw, hits, note in [
            (
                "synthetic_N2",
                synthetic["positive"] + synthetic["negative"],
                synthetic["seconds"],
                synthetic["tp"] + synthetic["fp"],
                synthetic["tp"],
                js(synthetic),
            ),
            (
                "corpus",
                n,
                sec,
                len(candidates),
                len(reviews),
                "Screen time only. Raw hits are unlogged candidate papers. Verification covers published text only.",
            ),
        ]:
            benchmarks.append(
                c.execute(
                    """INSERT INTO detector_benchmarks(detector_name,stage,papers_evaluated,items_evaluated,total_seconds,ms_per_paper,raw_hits,verified_hits,hit_rate_pct,aux_dependencies_json,notes,recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        NAME,
                        stage,
                        total,
                        total,
                        seconds,
                        seconds * 1000 / total,
                        raw,
                        hits,
                        100 * raw / total,
                        js(["Cellosaurus 57.0", "pyahocorasick", "lxml"]),
                        note,
                        ts,
                    ),
                ).lastrowid
            )
        hit_ids = {}
        for p in reviews:
            hit_ids[p["pmcid"]] = c.execute(
                """INSERT INTO scanner_hits(sweep_id,scanner_name,detector_type,paper_id,doi,title,journal,year,score,summary,evidence_json,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,'new',?)""",
                (
                    sid,
                    NAME,
                    p["kind"],
                    p["pmcid"],
                    p["doi"],
                    p["title"],
                    p["journal"],
                    p["year"],
                    min(100, p["citations"] / 3),
                    p["summary"],
                    js(p["evidence"]),
                    ts,
                ),
            ).lastrowid
        queued = []
        for p in reviews[:5]:
            c.execute(
                """INSERT INTO mission_queue(pmcid,doi,title,journal,year,citations,focus_slug,priority_score,has_xml,has_pdf,source_reason,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,1,1,?,'queued',?,?)""",
                (
                    p["pmcid"],
                    p["doi"],
                    p["title"],
                    p["journal"],
                    p["year"],
                    p["citations"],
                    "published_reagent_attribution",
                    p["citations"],
                    NAME,
                    ts,
                    ts,
                ),
            )
            queued.append(p["pmcid"])
        proposal_ids = []
        for title, body in ideas:
            proposal_ids.append(
                c.execute(
                    """INSERT INTO detector_ideas(agent_name,domain,name,mechanism,status,expected_fp_risk,created_at) VALUES(?,?,?,?,'proposed','unmeasured',?)""",
                    (NAME, "biomedical publication audit", title, body, ts),
                ).lastrowid
            )
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        c.commit()
        integrity = c.execute("PRAGMA integrity_check").fetchall()
        fk = c.execute("PRAGMA foreign_key_check").fetchall()
        assert integrity == [("ok",)] and not fk
    hashes = {
        str(p.relative_to(ROOT)): digest(p.read_bytes())
        for p in [
            Path(__file__).resolve(),
            ROOT / "tests/test_corpus_oligo_cellline_reagent.py",
            IDEAS,
            OUT / "reviewed.json",
            OUT / "shortlist.json",
            OUT / "inventory.json",
            OUT / "fresh.json",
            OUT / "fresh_inventory.json",
        ]
    }
    receipt = {
        "sweep": sid,
        "benchmarks": benchmarks,
        "hits": hit_ids,
        "queue": queued,
        "ideas": proposal_ids,
        "metrics": metrics,
        "integrity": integrity,
        "foreign_key_violations": fk,
        "hashes": hashes,
        "replay": {g: read(g + "_replay.json") for g in groups},
        "published": ts,
    }
    save("receipt.json", receipt)
    print(js(receipt))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["inventory", "discover", "scan", "replay", "review", "publish"],
    )
    action = parser.parse_args().action
    if action == "inventory":
        inventory()
    elif action == "discover":
        for extra in [None, 0, 1, 3]:
            discover(extra)
            if len(read("fresh.json")) == 60:
                break
    elif action in {"scan", "replay"}:
        for group in ["cached", "fresh"]:
            run(group, action == "replay")
    elif action == "review":
        assert verified() == read("reviewed.json")
        print("Reviewed evidence matched.")
    else:
        publish()


if __name__ == "__main__":
    main()
