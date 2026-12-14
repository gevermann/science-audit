"""Wave 29. Run with python -m tools.scanners.contagion_portfolio_hunter_v6 STAGE."""

import itertools
import json
import sqlite3
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np

from tools.scanners import contagion_portfolio_hunter_v5 as previous
from tools.scanners.contagion_portfolio_hunter import (
    digest,
    extract,
    get,
    parse,
    read,
    save,
    seed_xml,
    seniors,
)

ROOT = Path("data/sweeps/contagion_portfolio_v6_w29")
spec = spec_from_file_location("portfolio_v6_engine", previous.__file__)
engine = module_from_spec(spec)
spec.loader.exec_module(engine)
sys.modules[spec.name] = engine
h, v = engine.h, engine.v
engine.ROOT = h.ROOT = h.engine.ROOT = v.ROOT = ROOT
engine.BRIDGE = ROOT / "bridge"
fold, keys, now = engine.fold, engine.keys, engine.now
engine.POOL.update(
    {
        "PMC9314552": "lanzhou",
        "PMC8172219": "maebashi",
        "PMC5325366": "chengdu",
        "PMC9492683": "shanghai",
        "PMC1326228": "amsterdam",
        "PMC10480448": "guangzhou",
        "PMC12052842": "shanghai",
    }
)
v.CITIES = sorted(set(v.CITIES) | set(engine.POOL.values()))


def source(s):
    try:
        return seed_xml(s)
    except StopIteration:
        v.jats(s)
        return next((ROOT / "xml").glob(s + ".*.xml"))


engine.seed_xml = source


def history():
    waves, old = previous.history()
    r = read(previous.ROOT / "receipt.json")
    manifest = previous.ROOT / "manifest.json"
    assert digest(manifest) == r["manifest_sha256"]
    ids = {
        Path(k).parts[1]
        for k in read(manifest)
        if k.startswith("papers/") and k.endswith(".xml")
    }
    assert ids == set(r["seeds"]) and not ids.intersection(old)
    old.update({p: h.seed(p) for p in ids})
    assert len(old) == 125
    return waves + [sorted(ids)], old


def prepare():
    if (ROOT / "pool.json").exists():
        return
    save(ROOT / "start.json", now())
    waves, old = history()
    forbidden = set().union(*(keys(a) for a in old.values()))
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        highs = engine.confirmed(db)
    seeds = {}
    for s, findings in reversed(highs.items()):
        if s in old:
            continue
        a = extract(source(s).read_bytes(), v.CITIES)
        if keys(a) & forbidden or not any(x["full"] for x in seniors(a)):
            continue
        seeds[s] = {"article": a, "findings": findings, "city": engine.POOL.get(s, "")}
    save(
        ROOT / "pool.json",
        {
            "waves": waves,
            "prior": {p: seniors(x) for p, x in old.items()},
            "seeds": seeds,
            "confirmed": len(highs),
        },
    )
    print(len(seeds))


def pubmed(endpoint, **params):
    time.sleep(0.42)
    return get(v.EUTIL + endpoint + ".fcgi", dict(db="pubmed", **params))


def search(s, row):
    path = ROOT / "pubmed-search" / (s + ".json")
    if path.exists():
        return read(path)["ids"]
    terms = set()
    for x in seniors(row["article"]):
        if not x["full"]:
            continue
        for given in {
            fold(x["given"]),
            fold(x["given"]).replace(" ", ""),
            fold(x["given"]).split()[0],
        }:
            terms.add(f'"{x["family"]} {given}"[fau]')
        if x["orcid"]:
            terms.add(f"{x['orcid']}[auid]")
    query = "(" + " OR ".join(sorted(terms)) + ') AND "pubmed pmc"[filter]'
    if row["city"] and any(
        len(x["family"]) <= 5 and len(x["given"]) <= 7 for x in seniors(row["article"])
    ):
        query += f" AND {row['city']}[ad]"
    res = json.loads(pubmed("esearch", term=query, retmode="json", retmax=1200))[
        "esearchresult"
    ]
    save(path, {"query": query, "ids": res["idlist"], "count": res["count"]})
    print(s, row["city"], res["count"])
    return res["idlist"]


def discover():
    prepare()
    pool = read(ROOT / "pool.json")["seeds"]
    with ThreadPoolExecutor(1) as th:
        snap = th.submit(engine.seen)
        for s in sorted(pool, key=lambda s: -max(pool[s]["findings"])):
            search(s, pool[s])
        print("excluded", len(snap.result()["ids"]))


def records(s, row):
    path = ROOT / "summary" / (s + ".json")
    if path.exists():
        return read(path)
    ids = search(s, row)
    records = {}
    for i in range(0, len(ids), 145):
        cache = ROOT / "metadata" / s / f"{i}.xml"
        if not cache.exists():
            data = pubmed("efetch", id=",".join(ids[i : i + 145]), retmode="xml")
            parse(data)
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(data)
        for item in parse(cache.read_bytes()).iter("PubmedArticle"):
            idmap = {
                x.get("IdType"): x.text
                for x in item.findall("PubmedData/ArticleIdList/ArticleId")
            }
            if "pmc" not in idmap or "doi" not in idmap or "mid" in idmap:
                continue
            authors = []
            for x in item.iter("Author"):
                family = x.findtext("LastName", "")
                authors.append(
                    {
                        "name": family + " " + x.findtext("Initials", ""),
                        "family": family,
                        "given": x.findtext("ForeName", ""),
                        "aff": " ".join(a.text or "" for a in x.iter("Affiliation")),
                    }
                )
            records[idmap["pmc"]] = {
                "authors": authors,
                "articleids": [{"idtype": k, "value": t} for k, t in idmap.items()],
                "types": [a.text for a in item.iter("PublicationType")],
            }
    save(path, records)
    return records


def metadata():
    pool = read(ROOT / "pool.json")["seeds"]
    for path in sorted((ROOT / "pubmed-search").glob("*.json")):
        records(path.stem, pool[path.stem])


def compact(x):
    return fold(x).replace(" ", "")


def compatible(x, y):
    if x["name"] == "pr|klatser" and y.get("name") == "paulr|klatser":
        return True
    if compact(x["family"]) != compact(y["family"]):
        return False
    a, b = compact(x["given"]), compact(y["given"])
    return a == b or (
        len(a) >= 4
        and len(b) >= 4
        and fold(x["given"]).split()[0] == fold(y["given"]).split()[0]
        and (a.startswith(b) or b.startswith(a))
    )


def eligible_records(seed, records, excluded):
    return {
        p: r
        for p, r in records.items()
        if p not in excluded
        and not set(r["types"])
        & {
            "Review",
            "Editorial",
            "Comment",
            "Published Erratum",
            "Retracted Publication",
            "Letter",
        }
        and any(compatible(x, y) for x in seniors(seed) for y in r["authors"])
    }


# Spelling variants and affiliation witnesses from the seed bylines.
ORG = {
    "8172219": ["gunma university", "universitas padjadjaran"],
    "9314552": ["lanzhou university"],
    "10796936": ["minas gerais"],
    "10937713": ["ut southwestern", "simmons comprehensive cancer center"],
    "12216328": ["universite de montreal", "sainte justine"],
    "12537914": ["university of pittsburgh"],
    "1326228": ["royal tropical institute", "koninklijk instituut voor de tropen"],
    "3507842": ["rechts der isar"],
    "4056889": ["bellvitge"],
    "4152397": ["yale university"],
    "4527012": ["university of maryland"],
    "5491897": [
        "zurich",
        "universidade de sao paulo",
        "charite",
        "university of sao paulo",
    ],
    "5498914": ["concordia", "liverpool john moor"],
    "5590737": ["cambridge university hospital", "addenbrooke"],
    "5848309": ["witwatersrand", "national institute for communicable diseases"],
    "6573066": ["universite de montreal", "crchum", "university of montreal"],
    "7162891": ["yale university", "national center for ptsd"],
    "8531398": [
        "biomolecular chemistry",
        "chimica biomolecolare",
        "universite laval",
        "consiglio nazionale delle ricerche",
    ],
    "3465282": ["vanderbilt university"],
    "4672921": ["immunexpress"],
    "12700423": ["sahand university"],
    "13764880": ["universidad de guadalajara"],
    "2447554": ["ludwig maximilians", "grosshadern"],
    "3804627": ["de waag"],
    "9374753": ["tianjin key laboratory of low dimensional", "nankai university"],
}
original_links = engine.links


def links(s, a, b):
    if s == "PMC6175200" and "breast" in fold(b["title"]):
        for y in b["authors"]:
            aff = fold(str(y["aff"]))
            if (
                y["name"] == "feng|jin"
                and "first" in aff
                and "china medical university" in aff
            ):
                return [
                    {
                        "seed_author": seniors(a)[0],
                        "candidate_author": y,
                        "basis": "affiliation",
                        "institutions": [
                            "First Hospital of China Medical University, breast cancer"
                        ],
                        "coauthors": [],
                    }
                ]
    found = original_links(s, a, b)
    if found:
        return found
    for x, y in itertools.product(seniors(a), b["authors"]):
        if not compatible(x, y) or (
            x["orcid"] and y["orcid"] and x["orcid"] != y["orcid"]
        ):
            continue
        co = sorted((v.w.fullnames(a) & v.w.fullnames(b)) - {x["name"], y["name"]})

        def orgs(author):
            text = (
                fold(" ".join(f["raw"] for f in author["aff"]))
                .replace("yale school of medicine", "yale university")
                .replace("concorida", "concordia")
                .replace("univeristy", "university")
            )
            return {org for org in ORG.get(s[3:], []) if org in text}

        common = orgs(x) & orgs(y)
        if (
            common
            and (len(compact(x["family"])) >= 5 or s in {"PMC4864275", "PMC7069084"})
        ) or (len(co) >= 2 and x["name"] == y["name"]):
            return [
                {
                    "seed_author": x,
                    "candidate_author": y,
                    "basis": "affiliation" if common else "coauthors",
                    "coauthors": co,
                    "institutions": sorted(common),
                }
            ]
    return []


engine.links = links


def refresh():
    pool = read(ROOT / "pool.json")
    forbidden = set().union(*(keys({"authors": a}) for a in pool["prior"].values()))
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        highs = engine.confirmed(db)
    for s, findings in highs.items():
        if s in pool["prior"] or s in pool["seeds"]:
            continue
        a = extract(source(s).read_bytes(), v.CITIES)
        if keys(a) & forbidden or not any(x["full"] for x in seniors(a)):
            continue
        city = engine.POOL.get(s) or next(
            (
                t
                for x in seniors(a)
                for f in x["aff"]
                for t in f["city"]
                if t != "china"
            ),
            "",
        )
        print("additional", s, city)
        pool["seeds"][s] = {"article": a, "findings": findings, "city": city}
    pool["confirmed"] = len(highs)
    save(ROOT / "pool.json", pool)


def expand(only=None):
    refresh()
    pool = read(ROOT / "pool.json")["seeds"]
    excluded = set(engine.seen()["ids"])
    for s, row in sorted(pool.items(), key=lambda x: -max(x[1]["findings"])):
        if only and s not in only:
            continue
        dest = ROOT / "extension" / (s + ".json")
        if dest.exists():
            continue
        terms = set()
        for a in seniors(row["article"]):
            given = compact(a["given"])
            surname = a["family"]
            variants = {given, fold(a["given"])}
            if len(surname) <= 5:
                variants.update(
                    given[:i] + "-" + given[i:] for i in range(2, len(given) - 1)
                )
                terms.add(f'"{given} {surname}"[au]')
            else:
                variants.add(fold(a["given"]).split()[0])
            terms.update(f'"{surname} {z}"[au]' for z in variants)
        q = "(" + " OR ".join(sorted(terms)) + ") AND open access[filter]"
        if row["city"] and any(len(x["family"]) <= 5 for x in seniors(row["article"])):
            q += " AND (" + row["city"] + ")"
        page = ROOT / "pmc-search" / dest.name
        if not page.exists():
            res = engine.eutils("esearch", term=q, retmax=5000)["esearchresult"]
            save(page, {"query": q, "result": res})
        ids = [p for p in read(page)["result"]["idlist"] if "PMC" + p not in excluded]
        records = {}
        for i in range(0, min(400, len(ids)), 110):
            r = engine.eutils("esummary", id=",".join(ids[i : i + 110]))["result"]
            records.update({"PMC" + k: r[k] for k in r["uids"]})
        save(dest, records)
        print(s, len(ids), len(records))


def evaluate():
    pool = read(ROOT / "pool.json")["seeds"]
    snap = engine.seen()
    excluded = set(snap["ids"])
    known = set(snap["dois"])

    def one(s):
        row = pool[s]
        engine.POOL[s] = row["city"]
        a = row["article"]
        path = ROOT / "summary" / f"{s}.json"
        ext = ROOT / "extension" / path.name
        if not path.exists() and not ext.exists():
            return
        folder = (
            "combined"
            if ext.exists() and path.exists()
            else "pub-eval"
            if path.exists()
            else "pmc-eval"
        )
        if (ROOT / folder / path.name).exists():
            return
        rows = eligible_records(a, read(path), excluded) if path.exists() else {}
        extra = read(ext) if ext.exists() else {}
        rows = {p: r for p, r in (extra | rows).items() if p not in excluded}
        engine.assess(s, rows, a, known, folder)

    with ThreadPoolExecutor(12) as th:
        list(th.map(one, sorted(pool, key=lambda s: -max(pool[s]["findings"]))))


def roster():
    data = {}
    for folder in ("pub-eval", "pmc-eval", "combined", "targeted", "resolved"):
        for path in sorted((ROOT / folder).glob("*.json")):
            data.setdefault(path.stem, {}).update(
                {p: r for p, r in read(path).items() if isinstance(r, dict)}
            )
    for s, rows in data.items():
        if s == "PMC9374753":
            rows = {
                p: r
                for p, r in rows.items()
                if any(
                    t in fold(str(r["link"]["candidate_author"]["aff"]))
                    for t in (
                        "brain science",
                        "low dimensional materials",
                        "department of physics",
                        "neural engineering",
                    )
                )
            }
        if s == "PMC8006284":
            rows = {
                p: r
                for p, r in rows.items()
                if "gastroenterology" in fold(str(r["link"]["candidate_author"]["aff"]))
            }
        data[s] = dict(list(rows.items())[:12])
    return data


engine.roster = roster


def status():
    r = roster()
    print(
        len(r),
        sum(bool(v) for v in r.values()),
        sum(min(12, len(v)) for v in r.values()),
    )
    print({s: len(v) for s, v in r.items() if v})


def fetch(seeds):
    rows = engine.select(seeds)
    with ThreadPoolExecutor(14) as th:
        jobs = {}
        for s, r in rows.items():
            path = ROOT / "selected" / (s + ".json")
            if path.exists():
                assert read(path) == r
                continue
            jobs[s] = [th.submit(engine.assets, (s, p)) for p in r["accepted"]]
            jobs[s].append(th.submit(engine.assets, (s, s)))
        for s, tasks in jobs.items():
            for task in tasks:
                task.result()
            engine.seed_assets(s)
            save(ROOT / "selected" / (s + ".json"), rows[s])
            print("ready", s)
    engine.normalize_extensions()


def siblings():
    return [(s, p) for s, p in v.papers() if s != p]


def numeric():
    v.batch(engine.numeric, siblings(), 3)


# Narrow searches for common surnames, transliterations and institution changes.
FOCUS = {
    "6385235": '("Gongli" OR ("sixth people" AND Shanghai AND surgery))',
    "8006284": '("sixth people" AND Shanghai AND gastroenterology)',
    "9374753": '("low dimensional materials" OR "brain science and neural engineering")',
    "9845315": '(brigham OR "harvard medical" OR "prostate cancer")',
    "9314552": '(lanzhou AND ("digestive system" OR "second hospital"))',
    "4152397": '(yale OR "new haven")',
    "7162891": '(yale OR "west haven")',
    "8531398": '(laval OR pozzuoli OR "biomolecular chemistry")',
    "5491897": '(Zurich OR "Sao Paulo" OR Berlin)',
    "10796936": '("minas gerais")',
    "12700423": "(Sahand)",
    "13852242": "(Shandong AND colloid)",
    "9585024": "(shenzhen AND theranostics)",
    "7214160": '("xian" OR "xi an") AND (hepatobiliary OR pancreatic)',
    "6416269": '(("zhejiang university" OR "shanghai advanced research") AND (neurobiology OR ophthalmology))',
    "11283519": '("siteman" OR "st louis" OR "brca")',
    "10937713": '(vanderbilt OR southwestern OR "breast cancer")',
    "2821360": '(Liaoning OR jinzhou OR "chinese liberation army")',
    "6175200": '("china medical university" AND breast)',
    "13342003": "(nursing OR Istanbul)",
    "7069084": "(Xijing OR Tongji)",
    "4056889": "(bellvitge OR IDIBELL)",
    "12216328": "(montreal OR justine)",
    "7611962": "(hebrew OR Jerusalem)",
    "9166801": "(chicago OR illinois)",
    "8650300": "(shiraz OR cardiovascular)",
    "3507842": '("rechts der isar" OR munich)',
    "5590737": "(cambridge OR addenbrooke OR vascular)",
    "4672921": "(immunexpress OR sepsis)",
    "6573066": "(montreal OR crchum)",
    "1326228": '("royal tropical institute" OR "kit biomedical")',
    "3465282": '(vanderbilt AND (nutrition OR metabolism OR "clinical pharmacology"))',
    "6687390": '(boulder AND "molecular")',
    "6865000": "(jinzhou OR liaoning)",
    "5106768": "(subei OR yangzhou)",
    "10758601": "(guiqian OR guiyang OR cardiology)",
    "13764880": "(guadalajara)",
    "8967875": "(soochow AND radiation)",
    "4884997": "(xiangya OR wuhan)",
    "9380378": "(tongji AND anesthesiology)",
}


def focus():
    pool = read(ROOT / "pool.json")["seeds"]
    excluded = set(engine.seen()["ids"])
    for n, condition in FOCUS.items():
        s = "PMC" + n
        path = ROOT / "focus" / (s + ".json")
        if path.exists():
            continue
        terms = set()
        for a in seniors(pool[s]["article"]):
            g = fold(a["given"]).split()[0]
            for name in {g, fold(a["given"]), compact(a["given"])}:
                terms.add(f'"{fold(a["family"])} {name}"[au]')
        q = (
            "("
            + " OR ".join(sorted(terms))
            + ") AND "
            + condition
            + " AND open access[filter]"
        )
        res = engine.eutils("esearch", term=q, retmax=4500)["esearchresult"]
        ids = [p for p in res["idlist"] if "PMC" + p not in excluded]
        records = {}
        for i in range(0, min(220, len(ids)), 110):
            r = engine.eutils("esummary", id=",".join(ids[i : i + 110]))["result"]
            records.update({"PMC" + k: r[k] for k in r["uids"]})
        save(path, {"query": q, "records": records})
        print(s, len(ids))


raw_corroborate = h.engine.corroborate


def corroborate(row, cr):
    def fix(x):
        if "Ã" in x:
            try:
                return x.encode("latin1").decode()
            except UnicodeError:
                pass
        return x

    return raw_corroborate(
        row,
        dict(
            cr,
            author=[
                dict(
                    a,
                    family=fix(a.get("family") or ""),
                    given=fix(a.get("given") or ""),
                )
                for a in cr.get("author") or []
            ],
        ),
    )


h.engine.corroborate = corroborate
engine.ANCHORS += [
    "zhongshan hospital",
    "lanzhou university second hospital",
    "department of general surgery zhongshan hospital",
]
ORG["4864275"] = ["zhongshan hospital"]
ORG["7069084"] = ["tongji hospital"]
ORG["6865000"] = ["jinzhou medical university"]


def targeted():
    pool = read(ROOT / "pool.json")["seeds"]
    snap = engine.seen()
    excluded = set(snap["ids"])
    known = set(snap["dois"])

    def one(s):
        row = pool[s]
        engine.POOL[s] = row["city"]
        path = ROOT / "focus" / (s + ".json")
        records = read(path)["records"] if path.exists() else {}
        if s in {
            "PMC4864275",
            "PMC5491897",
            "PMC9314552",
            "PMC9374753",
            "PMC5325366",
            "PMC8006284",
            "PMC6385235",
            "PMC12700423",
        }:
            records = read(ROOT / "extension" / path.name) | records
            if s == "PMC5491897":
                records |= eligible_records(
                    row["article"], read(ROOT / "summary" / path.name), excluded
                )
            if s in {"PMC8006284", "PMC6385235", "PMC9374753", "PMC12700423"}:
                tested = read(ROOT / "combined" / path.name)
                records = {p: r for p, r in records.items() if p not in tested}
        if records:
            engine.assess(s, records, row["article"], known, "targeted")

    with ThreadPoolExecutor(12) as th:
        list(th.map(one, pool))
    status()


def pending_visual():
    v.batch(
        engine.pooled,
        [
            s
            for s in sorted(h.engine.selected())
            if not (ROOT / "visual" / (s + ".json")).exists()
        ],
        5,
    )


def resolve():
    pool = read(ROOT / "pool.json")["seeds"]
    ids = engine.seen()
    known = set(ids["dois"])
    for s in ("PMC1326228", "PMC6175200"):
        a = pool[s]["article"]
        if s == "PMC1326228":
            # Seed gives initials PR. Require the same KIT affiliation in Amsterdam.
            assert not any(
                x["family"].lower() == "klatser"
                for row in read(ROOT / "pool.json")["prior"].values()
                for x in row
            )
            q = '("klatser paul"[au] OR "klatser paul r"[au]) AND open access[filter]'
            path = ROOT / "expanded-name" / (s + ".json")
            if not path.exists():
                hits = engine.eutils("esearch", term=q, retmax=1000)["esearchresult"]
                papers = [k for k in hits["idlist"] if "PMC" + k not in set(ids["ids"])]
                records = {}
                for i in range(0, len(papers), 90):
                    r = engine.eutils("esummary", id=",".join(papers[i : i + 90]))[
                        "result"
                    ]
                    records.update({"PMC" + k: r[k] for k in r["uids"]})
                save(path, {"query": q, "records": records})
            rows = read(path)["records"]
        else:
            rows = {}
        rows.update(read(ROOT / "focus" / (s + ".json"))["records"])
        engine.assess(s, rows, a, known, "resolved")
    status()


def ranked_seeds():
    """Rank on availability, identity evidence and recency."""
    pool = read(ROOT / "pool.json")

    def rank(s):
        r = rows[s]
        strong = sum(
            x["tier"] == "orcid"
            or bool(x["link"]["coauthors"])
            or x["link"]["candidate_author"]["name"] == x["link"]["seed_author"]["name"]
            for x in r.values()
        )
        return (-len(r), -strong, -max(pool["seeds"][s]["findings"]), s)

    rows = roster()
    seeds = sorted([s for s in rows if rows[s]], key=rank)[:35]
    assert len(seeds) == 35
    return seeds


def choose():
    path = ROOT / "seeds.json"
    if path.exists():
        return read(path)
    seeds = ranked_seeds()
    engine.select(seeds)
    save(path, seeds)
    return seeds


def finalize_fetch():
    fetch(choose())
    print(len(engine.papers()))
    numeric()
    engine.references()
    engine.notices()
    engine.prep()


def books():
    import pandas as pd

    for path in sorted((ROOT / "papers").glob("*/*/*")):
        if path.suffix.lower() not in (".xls", ".xlsx", ".csv"):
            continue
        with path.open("rb") as f:
            head = f.readline(256)
        if (
            path.suffix.lower() == ".xls"
            and b"\t" in head
            and head.isascii()
            and b"\0" not in head
        ):
            frame = pd.read_csv(path, sep="\t", header=None, low_memory=False)
            nums = frame.apply(pd.to_numeric, errors="coerce")
            sheet = {
                "name": "TSV",
                "shape": frame.shape,
                "numeric": int(nums.count().sum()),
                "matches": engine.book_series(
                    nums.to_numpy(dtype=float), frame.columns
                ),
                "summaries": [],
            }
            save(
                ROOT / "books" / path.parent.name / (path.name + ".json"),
                {
                    "path": str(path),
                    "sha": digest(path),
                    "sheets": [sheet],
                    "computed": [],
                    "formula": [],
                },
            )
        else:
            engine.book(path)
    engine.workbook_context()


def labels():
    from tools.scanners import reagent_cellline_scanner as cells

    save(
        ROOT / "cells.json",
        {p: cells.inspect(v.xml(s, p).read_bytes())[1] for s, p in siblings()},
    )
    v.labels()


def gallery():
    from itertools import chain

    from PIL import Image, ImageDraw

    pairs = {}
    for f in chain(
        sorted((ROOT / "visual").glob("*.json")),
        sorted((ROOT / "intra").glob("*.json")),
    ):
        for i, r in enumerate(read(f)["hits"]):
            if r.get("scope") == "seed_only":
                continue
            boxes = r.get("boxes") or [p["box"] for p in r["panels"]]
            pair = tuple(
                sorted([(r[k], tuple(b)) for k, b in zip(("source", "target"), boxes)])
            )
            pairs.setdefault(pair, (f.stem, i, r["detector"]))
    rows = list(pairs.items())
    save(ROOT / "gallery.json", rows)
    for start in range(0, len(rows), 36):
        group = rows[start : start + 36]
        mosaic = Image.new("RGB", (1112, ((len(group) + 3) // 4) * 145), "white")
        draw = ImageDraw.Draw(mosaic)
        for i, (pair, (s, n, kind)) in enumerate(group):
            x, y = i % 4 * 278, i // 4 * 145
            draw.text(
                (x, y),
                f"{i + start} {s} / {n} {kind} {Path(pair[0][0]).parent.name}",
                fill="black",
            )
            for j, (path, (a, b, w, hgt)) in enumerate(pair):
                with Image.open(path) as im:
                    crop = im.crop((a - 28, b - 28, a + w + 28, b + hgt + 28))
                    crop.thumbnail((135, 125))
                    mosaic.paste(crop, (x + 138 * j, y + 18))
        mosaic.save(ROOT / f"triage-{start}.jpg", quality=91)


def index_scale(im):
    # Match v4's fractional source coordinates even when the short side
    # rounds to a nonintegral multiple of the original pixel pitch.
    import cv2 as cv

    if max(im.shape) <= 2400:
        return im
    scale = 2400 / max(im.shape)
    return cv.resize(im, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)


def flow_worker(job):
    from unittest.mock import patch

    from tools.scanners import within_panel_clonestamp_blot_splice_scanner as clone

    decode = clone.read
    with patch.object(clone, "read", lambda r: index_scale(decode(r))):
        return engine.flow_partition(job)


def flow_query():
    from concurrent.futures import ProcessPoolExecutor

    panels = engine.bridge_rows()[1]
    with ProcessPoolExecutor(4) as th:
        pieces = list(th.map(flow_worker, [(i, panels[i::4]) for i in range(4)]))
    save(
        engine.BRIDGE / "flow.json",
        {
            "panels": pieces[0]["panels"],
            "queries": sum(p["queries"] for p in pieces),
            "hits": [x for p in pieces for x in p["hits"]],
        },
    )


TEXT = {
    "PMC10585742": [
        (1, "0.08", "HR = 0.69, 95%CI 0.08–0.55, p = 0.017"),
        (3, "0.08", "HR = 0.69, 95%CI 0.08–0.55, p = 0.017"),
    ],
    "PMC8249795": [
        (12, "Chang liver", "two hepatocyte cell lines (L02 and Chang liver)")
    ],
    "PMC8564657": [
        (7, "LO2", "non-transformed liver cell line LO2"),
        (17, "LO2", "non-transformed LO2 cells"),
    ],
    "PMC11190115": [
        (3, "L02", "The HCC cell lines L02"),
        (8, "L02", "compared to L02 normal cells"),
    ],
    "PMC12269271": [
        (3, "SMMC7721", "Human HCC cells including the HepG2, SMMC7721"),
        (8, "SMMC7721", "in HepG2, SMMC7721 and Huh7 cells"),
    ],
}
DECISIONS = {
    "PMC6873609": (
        "microscopy_overlap",
        "Figure 5D labels overlapping intestinal fields Control and Rad. The same blue-channel detail aligns at offsets (228,98) in the PMC JPEG and (570,245) in the PDF. Check original fields and group assignment.",
    ),
    "PMC10585742": (
        "effect_ci",
        "Both abstract and results place the OS HR of 0.69 outside its reported 95% CI of 0.08–0.55. Check the OS and PFS model outputs.",
    ),
    "PMC6471754": (
        "effect_ci",
        "Table 4, pathologic N stage, prints OR 1960 outside 0.219–13.560 for ureteroileal complications. A missing decimal is plausible.",
    ),
    "PMC8843827": (
        "effect_ci",
        "Table 2 reports a multivariate HR of 1.432 outside 0.975–1.072 for hypoproteinemia. Check the original model.",
    ),
    "PMC8655855": (
        "conditional_mean",
        "Table 1 and discussion give timing means of 6.15 and 12.39 months. The preceding subgroup counts (11+41 and 7+9) imply 5.90 and 11.51. Verify missingness and subgroup denominators.",
    ),
    "PMC4520265": (
        "table_closure",
        "Table 1 reports 115 deaths but group counts sum to 174 (64 + 110), and 110/162 is 67.9% versus printed 31.7%. ICU stay and lactate means also fail pooling under the stated group sizes.",
    ),
    "PMC8249795": (
        "cell_attribution",
        "The paper interprets Figure S6B,C as two hepatocyte lines, L02 and Chang liver. Cellosaurus lists both as HeLa derivatives. Check authentication before interpreting tissue specificity.",
    ),
    "PMC8564657": (
        "cell_attribution",
        "Results explicitly interpret LO2 as a non-transformed liver comparator to HepG2. Cellosaurus CVCL_6926 lists a HeLa derivative. Check stock provenance.",
    ),
    "PMC11190115": (
        "cell_attribution",
        "Methods list L02 among HCC lines, while results call it the normal comparator in Figure 9K–O. Cellosaurus CVCL_6926 lists a HeLa derivative. Verify authentication and contrast.",
    ),
    "PMC12269271": (
        "cell_attribution",
        "Methods identify SMMC7721 as human HCC and Figure 4 reports results for that line. Cellosaurus CVCL_0534 lists a HeLa derivative. Verify stock and tissue attribution.",
    ),
}


def microscopy(path, folder, draw):
    import cv2 as cv
    import numpy as np
    import pymupdf

    image = path.parent / "fchem-07-00784-g0005.jpg"
    with pymupdf.open(path.with_suffix(".pdf")) as doc:
        assert 261 in {x[0] for x in doc[6].get_images()}
        pdf = cv.imdecode(np.frombuffer(doc.extract_image(261)["image"], np.uint8), 1)
    rows = []
    visuals = []
    for label, im in [("PMC JPEG", cv.imread(str(image))), ("PDF p.7", pdf)]:
        z = im.shape[1] / 671
        x, y, r, b = [round(i * z) for i in (19, 355, 196, 391)]
        left, top, right, bottom = [round(i * z) for i in (232, 350, 441, 501)]
        channel = im[:, :, 0].astype("float32")
        hp = channel - cv.GaussianBlur(channel, (0, 0), 2 * z)
        score = cv.matchTemplate(
            hp[top:bottom, left:right], hp[y:b, x:r], cv.TM_CCOEFF_NORMED
        )
        _, peak, _, (u, w) = cv.minMaxLoc(score)
        dx, dy = u + left - x, w + top - y
        controls = [
            float(score[w, u + k])
            for k in (-round(8 * z), round(8 * z))
            if 0 <= u + k < score.shape[1]
        ]
        assert peak > 0.85 and controls and max(controls) < 0.35
        rows.append(
            {
                "asset": label,
                "box": [x, y, r, b],
                "offset": [dx, dy],
                "hp_ncc": round(peak, 6),
                "shift_controls": controls,
            }
        )
        if draw:
            a = channel[y:b, x:r]
            c = channel[y + dy : b + dy, x + dx : r + dx]
            pair = np.hstack([a, c])
            pair = np.uint8(np.clip(pair * 1.2, 0, 255))
            inspect = cv.cvtColor(cv.resize(pair, (1080, 110)), cv.COLOR_GRAY2BGR)
            frame = im.copy()
            for i in (0, 1):
                cv.rectangle(
                    frame,
                    (x + i * dx, y + i * dy),
                    (r + i * dx, b + i * dy),
                    (0, 180, 255),
                    max(1, round(z)),
                )
            view = cv.resize(frame[round(344 * z) :, : round(448 * z)], (1080, 390))
            text = np.full((42, 1080, 3), 255, np.uint8)
            cv.putText(
                text,
                f"{label}    Fig 5D    Control / Rad    blue channel x1.2    high-pass NCC {peak:.3f}",
                (10, 28),
                0,
                0.75,
                (50, 50, 50),
                2,
            )
            visuals.extend([text, view, inspect])
    if draw:
        assert cv.imwrite(str(folder / "overlap.png"), np.vstack(visuals))
    return {"rows": rows, "jpeg_sha": digest(image)}


def text_checks(p, path, folder, draw):
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    from tools.scanners.contagion_portfolio_hunter import plain

    def key(t):
        return engine.clean(t).replace("-", "").casefold()

    tree = parse(path.read_bytes())
    rows = []
    with pymupdf.open(path.with_suffix(".pdf")) as doc:
        for i, (page, anchor, claim) in enumerate(TEXT[p]):
            pg = doc[page - 1]
            matches = [plain(x) for x in tree.iter("p") if key(claim) in key(plain(x))]
            assert matches, (p, claim)
            for box in pg.search_for(anchor):
                clip = pymupdf.Rect(0, box.y0 - 34, pg.rect.width, box.y1 + 34)
                content = pg.get_text(clip=clip)
                if key(claim) in key(content):
                    break
            else:
                raise ValueError((p, claim))
            rows.append(
                {
                    "page": page,
                    "claim": claim,
                    "xml_instances": len(matches),
                    "pdf_text": content,
                    "clip": list(clip),
                }
            )
            if draw:
                pix = pg.get_pixmap(clip=clip, matrix=pymupdf.Matrix(2, 2))
                panel = Image.new("RGB", (pix.width, pix.height + 46), "white")
                panel.paste(
                    Image.frombytes("RGB", (pix.width, pix.height), pix.samples),
                    (0, 46),
                )
                ImageDraw.Draw(panel).text(
                    (8, 8),
                    f"{p}  JATS    {claim.replace(chr(8211), chr(45))}    |    Published PDF p. {page}",
                    font=ImageFont.load_default(17),
                    fill="#123656",
                )
                panel.save(folder / f"text-{i}.png")
    if p == "PMC10585742":
        effects = read(ROOT / "numeric" / (p + ".json"))["effects"]
        assert len(effects) == 2 and all(
            x["proof"]["display"] == ["0.69", "0.08", "0.55"] for x in effects
        )
        return {"rows": rows, "recomputed": engine.arithmetic(effects[0])}
    from tools.scanners import reagent_cellline_scanner as cells

    registry = cells.inspect(path.read_bytes())[1]
    assert registry == read(ROOT / "cells.json")[p] and registry
    for item in registry.values():
        assert not item["str_context"] and any(
            "HeLa derivative" in x for x in item["registry"]
        )
    return {
        "rows": rows,
        "registry": registry,
        "scope": "Published labels only. Actual stocks unknown.",
    }


def table_checks(p, folder, draw):
    if draw:
        engine.table_proof(p)
    checks = read(folder / "checks.json")
    assert digest(Path(checks["xml"])) == checks["xml_sha"]
    assert digest(Path(checks["xml"]).with_suffix(".pdf")) == checks["pdf_sha"]
    rows = []
    for r in checks["rows"]:
        row = r["xml"]
        if row["rule"] == "R1c.range":
            continue
        assert r["matched"] == r["total"] > 0
        if p == "PMC8655855":
            sizes = [[52, 11, 41], [16, 7, 9]][r["index"]]
            assert all(str(t) in r["pdf_text"] for t in sizes)
            from tools.scanners.contagion_portfolio_hunter import plain

            tree = parse(Path(checks["xml"]).read_bytes())
            prev = next(
                tr.getprevious()
                for tr in tree.iter("tr")
                if plain(tr).startswith(row["source"]["cells"][0])
            )
            assert [int(plain(c).split()[0]) for c in prev.findall("td")[1:4]] == sizes
            row["proof"] = {"sizes": sizes}
        rows.append(dict(r, recomputed=engine.arithmetic(row)))
    assert rows
    return {"rows": rows}


def verify(p, draw=False):
    kind, summary = DECISIONS[p]
    assert not read(ROOT / "notices.json")[p]["updates"]
    folder = ROOT / "verification" / p
    if draw:
        folder.mkdir(parents=True, exist_ok=True)
    path = next((ROOT / "papers").glob(f"*/{p}/PMC*.xml"))
    if p in TEXT:
        data = text_checks(p, path, folder, draw)
    elif kind == "microscopy_overlap":
        data = microscopy(path, folder, draw)
    else:
        data = table_checks(p, folder, draw)
    return {
        "paper": p,
        "detector": kind,
        "summary": summary,
        "xml": str(path),
        "xml_sha": digest(path),
        "pdf_sha": digest(path.with_suffix(".pdf")),
        "proof": data,
    }


def verify_all():
    save(ROOT / "decisions.json", DECISIONS)
    for p in DECISIONS:
        proof = verify(p, True)
        save(ROOT / "verification" / p / "evidence.json", proof)
        print(p)


def vector_recheck(job):
    from tools.scanners import pdf_vector_roc_km_scatter_closure_scanner as vector

    s, p = job
    xml = v.xml(s, p)
    return (
        json.loads(json.dumps(vector.scan(xml.with_suffix(".pdf"), xml), default=str))
        == read(ROOT / "numeric" / (p + ".json"))["curves"]
    )


def vectors():
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(3) as th:
        jobs = siblings()
        result = {
            p: ok for (_, p), ok in zip(jobs, th.map(vector_recheck, jobs), strict=True)
        }
    save(ROOT / "vector-recheck.json", result)
    assert all(result.values())


NAME = "contagion_portfolio_hunter_v6_w29"
IDEAS = [
    (
        "Adjacent-field overlap at panel boundaries",
        "Search narrow opposing image edges in individual channels. Require the same displacement in native PDF and JPEG coordinates, shifted controls and conflicting group labels. Exclude time series and declared montages.",
    ),
    (
        "Conditional timing denominators",
        "Pair event-order duration rows with their preceding count rows and the arm totals. Verify event partitions in prose before checking pooled mean and variance intervals with rounding.",
    ),
    (
        "Comparator role drift across sections",
        "Check whether methods, results and figure captions assign mutually exclusive roles to the same named comparator. Require direct quotes in two formats and a registry conflict or a documented reversal. Exclude explicit provenance caveats.",
    ),
]
papers = engine.papers
BRIDGE = engine.BRIDGE
confirmed = engine.confirmed


def triage(row):
    return Counter(
        {
            k: len(row[k])
            for k in (
                "effects",
                "regression",
                "bounds",
                "metrics",
                "diagnostic",
                "scatter",
            )
        },
        curves=len(row["curves"]["hits"]),
        calibration=sum(bool(x.get("review")) for x in row["calibration"]),
        supplement=len(row["supplement"]["hits"]),
    )


def summarize():
    ids = papers()
    seeds = read(ROOT / "seeds.json")
    assert len(seeds) == 35 and len(ids) == len(siblings())
    visual = [read(ROOT / "visual" / f"{s}.json") for s in seeds]
    numeric_rows = [read(ROOT / "numeric" / f"{p}.json") for p in ids]
    intra = [read(ROOT / "intra" / f"{p}.json") for p in ids]
    clones = [r for p in ids for r in read(ROOT / "clone" / f"{p}.json").values()]
    books = [read(f) for f in sorted((ROOT / "books").glob("*/*.json"))]
    assert len(books) == sum(
        f.suffix.lower() in {".xls", ".xlsx", ".csv"}
        for f in (ROOT / "papers").glob("*/*/*")
    ) and not any(x.get("error") for x in books)
    bridge = {k: read(BRIDGE / f"{k}.json") for k in ["fields", "blot", "flow"]}
    refs = read(ROOT / "references.json")
    assert set(refs) == set(ids) == set(read(ROOT / "notices.json"))
    figures = sum(r["figures"] for r in intra)
    assert figures == len(clones) == bridge["fields"]["queries"]
    selected = [r["link"]["candidate_author"] for r in ids.values()]
    cells = read(ROOT / "cells.json")
    labels = read(ROOT / "labels.json")["portfolios"]
    assert set(cells) == set(ids) == set(read(ROOT / "vector-recheck.json"))
    assert all(read(ROOT / "vector-recheck.json").values())
    entries = {
        p: n for a in labels.values() for p, n in a["entries"].items() if p in ids
    }
    assert set(entries) == set(ids)
    proposals = Counter(
        cell_labels=sum(len(x) for x in cells.values()),
        primers=sum(len(a["flags"]) for a in labels.values()),
    )
    for row in numeric_rows:
        proposals.update(triage(row))
    proposals["clone"] = sum(len(r["hits"]) for r in clones)
    proposals["lab"] = sum(len(r["hits"]) for r in visual)
    proposals["intra"] = sum(len(r["hits"]) for r in intra)
    proposals["cross_index"] = sum(len(r["hits"]) for r in bridge.values())
    proposals["citation"] = sum(len(r["hits"]) for r in refs.values())
    proposals["workbooks"] = sum(
        len(r["computed"])
        + len(r["formula"])
        + sum(len(s["matches"]) + len(s["summaries"]) for s in r["sheets"])
        for r in books
    )
    return {
        "prior_seeds": len(read(ROOT / "pool.json")["prior"]),
        "pmcids_excluded": len(engine.seen()["ids"]),
        "pages": sum(x["curves"]["pages"] for x in numeric_rows),
        "plot_panels": sum(
            (Counter(x["curves"]["counts"]) for x in numeric_rows), Counter()
        ),
        "gencode_eligible_sibling_claims": sum(entries.values()),
        "gencode_eligible_seed_claims": sum(a["entries"][s] for s, a in labels.items()),
        "visual_scopes": Counter(y["scope"] for x in visual for y in x["hits"]),
        "verified": Counter(k for k, _ in DECISIONS.values()),
        "seeds": len(seeds),
        "siblings": len(ids),
        "senior_in_both": sum(x["last"] or x["corresponding"] for x in selected),
        "labs_with_verified_leads": len({ids[p]["seed"] for p in DECISIONS}),
        "pdfs": len(numeric_rows),
        "paper_pairs": sum(len(x["pairs"]) for x in visual),
        "figures_including_seeds": sum(sum(x["figures"].values()) for x in visual),
        "intra_figures": figures,
        "without_rasters": sum(not r["figures"] for r in intra),
        "strips_including_seeds": sum(x["strips"] for x in visual),
        "flow_including_seeds": sum(x["panels"] for x in visual),
        "clone_regions": sum(len(x["panels"]) for x in clones),
        "clone_images": len(clones),
        "tables": sum(x["tables"] for x in numeric_rows),
        "checks": sum(sum(x["checks"].values()) for x in numeric_rows),
        "references": sum(x["count"] for x in refs.values()),
        "workbooks": len(books),
        "formats": Counter(Path(b["path"]).suffix.lower() for b in books),
        "formula_cells": sum(b.get("formula_cells", 0) for b in books),
        "bridge": {
            k: {n: v for n, v in r.items() if n != "hits"} for k, r in bridge.items()
        },
        "proposals": proposals,
    }


def manifest():
    extra = {
        "cells.json",
        "labels.json",
        "vector-recheck.json",
        "gallery.json",
        "start.json",
        "review.md",
    }
    folders = {
        "combined",
        "targeted",
        "resolved",
        "pub-eval",
        "pmc-eval",
        "pubmed-search",
        "pmc-search",
        "extension",
        "summary",
        "expanded-name",
        "focus",
    }
    return engine.manifest() | {
        str(p.relative_to(ROOT)): digest(p)
        for p in ROOT.rglob("*")
        if p.is_file()
        and (
            p.name in extra
            or p.relative_to(ROOT).parts[0] in folders
            or p.parent == BRIDGE / "labs"
            or p.parent == BRIDGE / "overlays"
        )
    }


def replay():
    snapshot = read(ROOT / "pool.json")
    waves, prior = history()
    assert waves == snapshot["waves"] and set(prior) == set(snapshot["prior"])
    assert all(
        keys(a) == keys({"authors": snapshot["prior"][p]}) for p, a in prior.items()
    )
    assert set(ranked_seeds()) == set(choose())
    engine.check_identity()
    assert read(ROOT / "manifest.json") == manifest()
    assert summarize() == read(ROOT / "metrics.json")
    for p in DECISIONS:
        assert verify(p) == read(ROOT / "verification" / p / "evidence.json")
    train = engine.mapped("desc")
    sample = np.arange(0, len(train), 10007)
    _, sig = engine.project(train, train[sample])
    assert np.array_equal(sig, engine.mapped("sig")[sample])
    return {
        "artifacts": len(read(ROOT / "manifest.json")),
        "papers": len(papers()),
        "verified": len(DECISIONS),
        "projection_sample": len(sample),
        "vector_rescans": len(read(ROOT / "vector-recheck.json")),
    }


def freeze():
    save(ROOT / "metrics.json", summarize())
    save(ROOT / "manifest.json", manifest())
    save(ROOT / "replay.json", replay())


def register():
    checks = replay()
    m = summarize()
    ids = papers()
    start = read(ROOT / "start.json")
    stamp = now()
    elapsed = (
        datetime.fromisoformat(stamp) - datetime.fromisoformat(start)
    ).total_seconds()
    count = len(ids)
    raw = sum(m["proposals"].values())
    nitems = m["intra_figures"] + m["tables"] + m["workbooks"] + m["pdfs"]
    receipt = {
        "seeds": read(ROOT / "seeds.json"),
        "metrics": m,
        "started": start,
        "finished": stamp,
        "duration_sec": elapsed,
        "hits": {},
        "benchmarks": [],
        "ideas": [],
        "manifest_sha256": digest(ROOT / "manifest.json"),
        "replay": checks,
    }
    evidence = {p: verify(p) for p in DECISIONS}
    with sqlite3.connect("file:audit.db?mode=rw", uri=True, timeout=60) as db:
        db.execute("pragma foreign_keys=on")
        db.execute("begin immediate")
        if db.execute(
            "select 1 from sweep_runs where scanner_name=?", (NAME,)
        ).fetchone():
            raise RuntimeError("already registered")
        assert set(receipt["seeds"]) <= confirmed(db).keys()
        for table, field in [
            ("papers", "id"),
            ("papers", "pmcid"),
            ("scanner_hits", "paper_id"),
        ]:
            known = {
                x
                for row in db.execute(f"select {field},lower(doi) from {table}")
                for x in row
            }
            assert not {p for p, r in ids.items() if p in known or r["doi"] in known}
        run = db.execute(
            """insert into sweep_runs(scanner_name,corpus_description,papers_scanned,items_scanned,raw_hits,high_precision_hits,duration_sec,status,metrics_json,started_at,finished_at)
  values(?,?,?,?,?,?,?,'completed',?,?,?)""",
            (
                NAME,
                f"35 disjoint confirmed High/Critical lab seeds, {count} previously unseen PMC OA coauthored papers. Counts exclude seed papers from yield.",
                count,
                nitems,
                raw,
                len(evidence),
                elapsed,
                json.dumps(m),
                start,
                stamp,
            ),
        ).lastrowid
        receipt["sweep_id"] = run
        for p, proof in evidence.items():
            row = ids[p]
            meta = extract(v.xml(row["seed"], p).read_bytes())
            assert meta["doi"] == row["doi"]
            path = ROOT / "verification" / p / "evidence.json"
            data = {
                "seed": row["seed"],
                "link": row["link"],
                "evidence": str(path),
                "sha256": digest(path),
                "review": str(ROOT / "review.md"),
            }
            receipt["hits"][p] = db.execute(
                """insert into scanner_hits(sweep_id,scanner_name,detector_type,paper_id,doi,title,journal,year,summary,evidence_json,status,created_at)
    values(?,?,?,?,?,?,?,?,?,?,'new',?)""",
                (
                    run,
                    NAME,
                    proof["detector"],
                    p,
                    row["doi"],
                    meta["title"],
                    meta["journal"],
                    int(meta["year"]),
                    proof["summary"],
                    json.dumps(data),
                    stamp,
                ),
            ).lastrowid
        for title, method in IDEAS:
            receipt["ideas"].append(
                db.execute(
                    """insert into detector_ideas(agent_name,domain,name,mechanism,expected_fp_risk,created_at) values(?,?,?,?,?,?)""",
                    (NAME, "publication consistency", title, method, "medium", stamp),
                ).lastrowid
            )
        receipt["benchmarks"].append(
            db.execute(
                """insert into detector_benchmarks(detector_name,stage,papers_evaluated,items_evaluated,total_seconds,ms_per_paper,raw_hits,verified_hits,hit_rate_pct,notes,recorded_at) values(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    NAME,
                    "end_to_end",
                    count,
                    nitems,
                    elapsed,
                    1000 * elapsed / count,
                    raw,
                    len(evidence),
                    100 * len(evidence) / count,
                    "Wall time including acquisition, human-readable verification and replay. Raw counts include overlapping proposals. Verified leads await deep audit.",
                    stamp,
                ),
            ).lastrowid
        )
    save(ROOT / "receipt.json", receipt)
    with sqlite3.connect("file:audit.db?mode=ro", uri=True, timeout=60) as db:
        result = {
            "integrity": db.execute("pragma integrity_check").fetchall(),
            "foreign_keys": db.execute("pragma foreign_key_check").fetchall(),
            "hits": db.execute(
                "select id,paper_id,status from scanner_hits where sweep_id=? order by id",
                (run,),
            ).fetchall(),
        }
    save(ROOT / "db_checks.json", result)
    assert result["integrity"] == [("ok",)] and not result["foreign_keys"]
    print(run, receipt["hits"])


def bridge():
    engine.fields()
    files, _ = engine.bridge_rows()
    strips = [s for f in files for s in engine.ix.blot.read(vars(f))]
    save(BRIDGE / "blot.json", engine.blot_query(strips))
    flow_query()


def main():
    import argparse

    stages = (
        discover,
        metadata,
        expand,
        evaluate,
        focus,
        targeted,
        resolve,
        finalize_fetch,
        pending_visual,
        books,
        labels,
        bridge,
        gallery,
        vectors,
        verify_all,
        freeze,
        replay,
        register,
    )
    actions = {stage.__name__: stage for stage in stages}
    actions["within"] = engine.within_all
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=actions)
    if not __debug__:
        parser.error("Audit checks require assertions")
    result = actions[parser.parse_args().stage]()
    if result is not None:
        print(result)


if __name__ == "__main__":
    main()
