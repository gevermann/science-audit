"""Wave 30 senior portfolios. Run with python -m tools.scanners.contagion_portfolio_hunter_v7 STAGE."""

import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from tools.scanners import contagion_portfolio_hunter_v6 as prior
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

ROOT = Path("data/sweeps/contagion_portfolio_v7_w30")
spec = spec_from_file_location("portfolio_v7_engine", prior.__file__)
base = module_from_spec(spec)
sys.modules[spec.name] = base
spec.loader.exec_module(base)
engine, h, v = base.engine, base.h, base.v
base.ROOT = engine.ROOT = h.ROOT = h.engine.ROOT = v.ROOT = ROOT
engine.BRIDGE = ROOT / "bridge"
keys, fold, now = base.keys, base.fold, base.now
CITY = {
    "9044631": "wuhan OR jiaotong",
    "4899014": "harbin",
    "6489624": "wuhan",
    "3978564": "chongqing",
    "9845315": "brigham OR harvard",
    "7214160": "jiaotong",
    "12333307": "luzhou",
    "5767073": "nanjing",
    "9585024": "shenzhen",
    "6416269": "zhejiang OR shanghai",
    "13852242": "shandong",
    "13771035": "hong kong",
    "11355533": "shanghai",
    "6667499": "hebei",
    "8186082": "shenyang",
    "6399355": "nanjing",
    "6865000": "jinzhou",
    "8967875": "soochow",
    "6687390": "boulder",
    "12700423": "sahand",
    "11283519": "siteman OR st louis OR brca",
    "2821360": "jinzhou OR liaoning OR liberation",
    "10758601": "guiyang OR chongqing",
    "5699172": "wenzhou",
    "13838269": "kunming",
}


def history():
    waves, old = prior.history()
    r = read(prior.ROOT / "receipt.json")
    path = prior.ROOT / "manifest.json"
    assert digest(path) == r["manifest_sha256"]
    manifest = read(path)
    ids = sorted(r["seeds"])
    assert len(ids) == len(set(ids)) == 35 and not set(ids) & old.keys()
    for s in ids:
        f = next((prior.ROOT / "papers" / s / s).glob("PMC*.xml"))
        assert digest(f) == manifest[str(f.relative_to(prior.ROOT))]
        old[s] = extract(f.read_bytes(), v.CITIES)
    assert len(old) == 160
    return waves + [ids], old


def prepare():
    path = ROOT / "pool.json"
    if path.exists():
        return read(path)
    save(ROOT / "start.json", now())
    waves, old = history()
    forbidden = set().union(*(keys(a) for a in old.values()))
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        highs = engine.confirmed(db)
    seeds = {}
    rejected = {}
    for s, ids in reversed(highs.items()):
        if s in old:
            continue
        a = extract(seed_xml(s).read_bytes(), v.CITIES)
        if keys(a) & forbidden or not any(x["full"] for x in seniors(a)):
            rejected[s] = {
                "findings": ids,
                "conflict": sorted(keys(a) & forbidden),
                "authors": seniors(a),
            }
            continue
        seeds[s] = {"findings": ids, "article": a, "city": CITY.get(s[3:], "")}
    save(
        path,
        {
            "waves": waves,
            "prior": {s: seniors(a) for s, a in old.items()},
            "seeds": seeds,
            "rejected": rejected,
            "confirmed": len(highs),
        },
    )
    return read(path)


def query(s, row):
    terms = set()
    for a in seniors(row["article"]):
        for given in {
            fold(a["given"]),
            base.compact(a["given"]),
            fold(a["given"]).split()[0],
        }:
            terms.add(f'"{a["family"]} {given}"[fau]')
        if a["orcid"]:
            terms.add(a["orcid"] + "[auid]")
    if s == "PMC5699172":
        terms.add('"Chen Yanfan"[fau]')
    q = "(" + " OR ".join(sorted(terms)) + ') AND "pubmed pmc"[filter]'
    if row["city"]:
        q += " AND (" + " OR ".join(t + "[ad]" for t in row["city"].split(" OR ")) + ")"
    return q


def search(s, row):
    path = ROOT / "pubmed-search" / f"{s}.json"
    if not path.exists():
        term = query(s, row)
        r = json.loads(base.pubmed("esearch", term=term, retmode="json", retmax=1500))[
            "esearchresult"
        ]
        save(path, {"term": term, "ids": r["idlist"], "count": r["count"]})
    return read(path)["ids"]


base.search = search


def discover():
    pool = prepare()["seeds"]
    with ThreadPoolExecutor(1) as th:
        snap = th.submit(engine.seen)
        for s in sorted(pool, key=lambda s: -max(pool[s]["findings"])):
            try:
                r = base.records(s, pool[s])
                print(s, len(r))
            except (ValueError, OSError, KeyError) as e:
                print(s, str(e)[:170])
        print("excluded", len(snap.result()["ids"]))


base.BRIDGE = engine.BRIDGE


def supplement_pool():
    # The three initials are backed by author-specific corresp links in the JATS.
    pool = prepare()
    s = "PMC4611729"
    if s not in pool["seeds"]:
        a = extract(seed_xml(s).read_bytes(), v.CITIES)
        aliases = {"l|xu": "Lin", "w|de": "Wei", "zx|wang": "Zhaoxia"}
        for x in seniors(a):
            given = aliases[x["name"]]
            x.update(
                initial=x["name"],
                given=given,
                full=True,
                name=fold(given) + "|" + fold(x["family"]),
            )
        assert not keys(a) & set().union(
            *(keys({"authors": z}) for z in pool["prior"].values())
        )
        pool["seeds"][s] = {
            "article": a,
            "city": "nanjing",
            "findings": pool["rejected"].pop(s)["findings"],
        }
        save(ROOT / "pool.json", pool)
    return pool


# Search PMC separately for papers without a MEDLINE author record.
def pmc():
    pool = supplement_pool()["seeds"]
    for s in sorted(pool, key=lambda s: -max(pool[s]["findings"])):
        row = pool[s]
        path = ROOT / "pmc-search" / f"{s}.json"
        if path.exists():
            continue
        terms = set()
        for x in seniors(row["article"]):
            family = x["family"]
            g = fold(x["given"])
            variants = {base.compact(g), g}
            if len(family) > 5:
                variants.add(g.split()[0])
            if s == "PMC5699172":
                terms.add('"Chen Yanfan"[au]')
            for name in variants:
                terms.add(f'"{family} {name}"[au]')
        q = "(" + " OR ".join(sorted(terms)) + ") AND open access[filter]"
        if row["city"]:
            q += " AND (" + row["city"] + ")"
        try:
            r = engine.eutils("esearch", term=q, retmax=5000)["esearchresult"]
            save(
                path,
                {
                    "query": q,
                    "ids": ["PMC" + p for p in r["idlist"]],
                    "count": r["count"],
                },
            )
            print(s, r["count"])
        except (ValueError, OSError, KeyError) as e:
            print(s, str(e)[:140])


def candidates(pool, excluded):
    for s, row in sorted(pool.items(), key=lambda x: -max(x[1]["findings"])):
        records = {}
        path = ROOT / "summary" / f"{s}.json"
        if path.exists():
            records = base.eligible_records(row["article"], read(path), excluded)
        ids = v.rank(row["article"], records)
        page = ROOT / "pmc-search" / path.name
        if page.exists():
            ids += [
                p for p in read(page)["ids"] if p not in excluded and p not in records
            ]
        extra = ROOT / "refined" / path.name
        if extra.exists():
            ids += sorted(set(read(extra)) - set(ids) - excluded)
        yield s, ids


def status():
    pool = prepare()["seeds"]
    excluded = set(engine.seen()["ids"])
    for s, ids in candidates(pool, excluded):
        print(
            s,
            len(ids),
            len(read(ROOT / "assess" / f"{s}.json"))
            if (ROOT / "assess" / f"{s}.json").exists()
            else "-",
        )


# Bind common names to the institution and service in the seed, never just a city.
WITNESSES = {
    "xiaoming|jin": ("harbin medical university", "pathology"),
    "yan|he": ("harbin medical university", "pathology"),
    "bin|xiong": (
        "zhongnan hospital",
        "gastrointestinal|colorectal|gastric|surgical oncology",
    ),
    "gang|tu": ("chongqing medical university", "endocrine surgery|breast"),
    "guanglun|yang": ("chongqing medical university", "endocrine surgery|breast"),
    "lin|xu": (
        "jiangsu cancer hospital|cancer hospital of nanjing|jiangsu province cancer hospital|cancer institute of jiangsu",
        "thoracic",
    ),
    "zhaoxia|wang": (
        "second affiliated hospital of nanjing medical university",
        "oncology",
    ),
    "wei|de": ("nanjing medical university", "biochemistry"),
    "ke|hu": ("renmin hospital of wuhan university", "respiratory"),
    "xi|chen": ("specally|wuhan institute of biotechnology", "wuhan"),
    "binghong|zhang": ("renmin hospital of wuhan university", "wuhan"),
    "bingyin|shi": ("xian jiaotong university", "first affiliated hospital"),
    "chengsheng|zhang": ("xian jiaotong university", "first affiliated hospital"),
}


def identity(s, a, b):
    import re

    rows = []
    for x in seniors(a):
        for y in b["authors"]:
            if not base.compatible(x, y):
                continue
            if x["orcid"] and y["orcid"] and x["orcid"] != y["orcid"]:
                continue
            shared = sorted(
                (v.w.fullnames(a) & v.w.fullnames(b)) - {x["name"], y["name"]}
            )
            org, dept = WITNESSES.get(x["name"], ("(?!)", "(?!)"))
            aff = fold(" ".join(z["raw"] for z in y["aff"])).replace("xi an", "xian")
            if x["orcid"] and x["orcid"] == y["orcid"]:
                basis = "orcid"
            elif re.search(org, aff) and (re.search(dept, aff) or shared):
                basis = "affiliation"
            elif len(shared) >= 2:
                basis = "coauthors"
            else:
                continue
            rows.append(
                {
                    "seed_author": x,
                    "candidate_author": y,
                    "basis": basis,
                    "coauthors": shared,
                }
            )
    if rows:
        return rows
    engine.POOL[s] = CITY.get(s[3:], engine.POOL.get(s, "__none__"))
    return (
        base.links(s, a, b)
        if s[3:] not in ("9044631", "4611729", "4899014", "6489624", "3978564")
        else []
    )


def static_file(folder, version, name):
    """Read a versioned file from NCBI's PMC OA distribution. No bucket searches."""
    from urllib.parse import quote

    assert Path(name).name == name and "/" not in version
    dest = folder / name
    if not dest.exists():
        raw = get(v.w.S3 + quote(version + "/" + name))
        if name.endswith(".pdf") and not raw.startswith(b"%PDF"):
            raise ValueError("invalid PDF")
        folder.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    return dest


def assess(s, p, a, known):
    # The immutable v1 article files are available only for PMC OA deposits.
    version = p + ".1"
    f = static_file(ROOT / "xml", version, version + ".xml")
    b = extract(f.read_bytes(), v.CITIES)
    doi = b["doi"]
    if (
        b["pmcid"].removeprefix("PMC") != p[3:]
        or not doi
        or doi in known
        or b["kind"] != "research-article"
    ):
        return "type or identifier"
    links = identity(s, a, b)
    if not links:
        return "identity"
    tree = parse(f.read_bytes())
    if tree.xpath(
        './/related-article[contains(@related-article-type,"retract") or contains(@related-article-type,"concern")]'
    ):
        return "notice"
    cr = h.engine.crossref(p, doi)
    proof = base.corroborate({"doi": doi, "links": links}, cr)
    if not proof or cr.get("update-to") or cr.get("updated-by"):
        return "Crossref"
    static_file(ROOT / "pdf", version, version + ".pdf")
    return dict(proof, seed=s, doi=doi, title=b["title"])


def evaluate():
    pool = prepare()["seeds"]
    snap = engine.seen()
    known = set(snap["dois"])

    def one(job):
        s, ids = job
        path = ROOT / "assess" / f"{s}.json"
        r = read(path) if path.exists() else {}
        for p in ids:
            if sum(isinstance(x, dict) for x in r.values()) >= 12:
                break
            if p in r:
                continue
            try:
                r[p] = assess(s, p, pool[s]["article"], known)
            except (ValueError, OSError, KeyError) as e:
                r[p] = str(e)[:180]
            save(path, r)
        save(path, r)
        print(s, len(ids), len(r), sum(isinstance(x, dict) for x in r.values()))

    with ThreadPoolExecutor(6) as th:
        list(th.map(one, candidates(pool, set(snap["ids"]))))


FOCUS = {
    "6503193": "lianyungang",
    "6307767": "nanchang AND urology",
    "5980212": "hallym AND surgery",
    "10761715": "changchun AND polymer",
    "12333307": "luzhou AND ophthalmology",
    "6952438": "oxford AND rheumatology",
    "5767073": '"nanjing medical university" AND biochemistry',
    "6399355": '(jiangsu AND cancer) OR "china pharmaceutical university"',
    "6660674": "huaihe",
    "6667499": "hebei AND cancer",
    "11355533": '"political science" AND shanghai',
    "5699172": "wenzhou AND radiology",
    "13838269": "kunming AND hospital",
    "8186082": '"china medical university" AND shenyang AND surgery',
    "12635670": "wenzhou AND nursing",
    "13771035": "hong kong AND polytechnic",
    "2447554": 'grosshadern OR "rechts der isar" OR munich',
    "9166801": "(chicago OR illinois OR chicago) AND biochemistry",
}


def expand():
    pool = prepare()["seeds"]
    snap = set(engine.seen()["ids"])
    for s, row in pool.items():
        dest = ROOT / "expanded" / f"{s}.json"
        if dest.exists() or s[3:] in (
            "4611729",
            "9044631",
            "4899014",
            "6489624",
            "3978564",
        ):
            continue
        terms = set()
        for x in seniors(row["article"]):
            g = fold(x["given"])
            for initial in {g[0], "".join(z[0] for z in g.split())}:
                terms.add(f'"{x["family"]} {initial}"[au]')
            if s == "PMC5699172":
                terms.add('"Chen Y"[au]')
        org = FOCUS.get(s[3:], base.FOCUS.get(s[3:], row["city"]))
        if not org:
            print("missing", s)
            continue
        q = (
            "("
            + " OR ".join(sorted(terms))
            + ") AND open access[filter] AND ("
            + org
            + ")"
        )
        r = engine.eutils("esearch", term=q, retmax=3000)["esearchresult"]
        ids = ["PMC" + p for p in r["idlist"] if "PMC" + p not in snap]
        save(dest, {"query": q, "ids": ids, "count": r["count"]})
        print(s, r["count"], len(ids))


def refine():
    """Check initial-search matches against PubMed full bylines before obtaining article files."""
    pool = prepare()["seeds"]
    ids = sorted(
        {p[3:] for f in (ROOT / "expanded").glob("*.json") for p in read(f)["ids"]}
    )
    pmids = {}
    print("unseen initials", len(ids))
    for i in range(0, len(ids), 160):
        path = ROOT / "map" / f"{i}.json"
        if not path.exists():
            r = engine.eutils("esummary", id=",".join(ids[i : i + 160]))["result"]
            save(
                path,
                {
                    x["value"]: "PMC" + k
                    for k in r["uids"]
                    for x in r[k]["articleids"]
                    if x["idtype"] == "pmid" and x["value"] and x["value"] != "0"
                },
            )
        pmids.update(read(path))
    keys = sorted(pmids)
    authors = {}
    for i in range(0, len(keys), 155):
        path = ROOT / "bylines" / f"{i}.json"
        if not path.exists():
            r = parse(
                base.pubmed("efetch", id=",".join(keys[i : i + 155]), retmode="xml")
            )
            save(
                path,
                {
                    pmids[a.findtext("MedlineCitation/PMID")]: [
                        {
                            "family": x.findtext("LastName", ""),
                            "given": x.findtext("ForeName", ""),
                        }
                        for x in a.iter("Author")
                    ]
                    for a in r.iter("PubmedArticle")
                },
            )
        authors.update(read(path))
    for f in sorted((ROOT / "expanded").glob("*.json")):
        people = seniors(pool[f.stem]["article"])
        extra = [
            p
            for p in read(f)["ids"]
            if p not in authors
            or any(base.compatible(a, b) for a in people for b in authors[p])
        ]
        save(ROOT / "refined" / f.name, extra)
        print(f.stem, len(extra))


def roster():
    return {
        f.stem: {p: r for p, r in read(f).items() if isinstance(r, dict)}
        for f in sorted((ROOT / "assess").glob("*.json"))
    }


def selection():
    pool = prepare()
    rows = roster()
    snap = engine.seen()
    excluded = set(snap["ids"])
    dois = set(snap["dois"])
    old = set().union(*(keys({"authors": a}) for a in pool["prior"].values()))

    def score(s):
        oa = int(read(ROOT / "pmc-search" / f"{s}.json")["count"])
        return (-len(rows[s]), -max(pool["seeds"][s]["findings"]), -oa, s)

    out = {}
    for s in sorted(pool["seeds"], key=score):
        seed = pool["seeds"][s]
        names = keys(seed["article"])
        if not names or names & old or s in pool["prior"]:
            continue
        old.update(names)
        accepted = {}
        for p, r in rows[s].items():
            if p in excluded or r["doi"] in dois:
                continue
            excluded.add(p)
            dois.add(r["doi"])
            accepted[p] = r
        assert len(accepted) <= 12
        out[s] = {
            "accepted": accepted,
            "confirmed": seed["findings"],
            "seed_sha": digest(seed_xml(s)),
        }
        if len(out) == 35:
            break
    assert len(out) == 35
    return out


def assets(job):
    import shutil

    s, p = job
    folder = ROOT / "papers" / s / p
    folder.mkdir(exist_ok=True, parents=True)
    src = seed_xml(s) if s == p else ROOT / "xml" / f"{p}.1.xml"
    doc = parse(src.read_bytes())
    version = (
        doc.findtext('front/article-meta/article-id[@pub-id-type="pmcid-ver"]')
        or p + ".1"
    )
    shutil.copyfile(src, folder / src.name)
    if s != p:
        pdf = ROOT / "pdf" / f"{version}.pdf"
        if not (folder / pdf.name).exists():
            (folder / pdf.name).hardlink_to(pdf)
    names = doc.xpath(
        '//*[self::graphic or self::media or self::supplementary-material or self::inline-graphic]/@*[local-name()="href"]'
    )
    suffixes = {".jpg", ".jpeg", ".tiff", ".tif", ".png", ".webp"}
    if s != p:
        suffixes.update({".xlsx", ".xls", ".csv"})
    for name in sorted(set(names)):
        if Path(name).suffix.lower() in suffixes:
            static_file(folder, version, name)
    print(s, p, len(list(folder.iterdir())))


def fetch():
    rows = selection()
    tasks = [(s, p) for s, r in rows.items() for p in [s, *r["accepted"]]]
    with ThreadPoolExecutor(9) as th:
        list(th.map(assets, tasks))
    engine.normalize_extensions()
    for s, r in rows.items():
        save(ROOT / "selected" / f"{s}.json", r)
    save(ROOT / "seeds.json", list(rows))


def constellation(rows):
    from tools.scanners import facs_scatter_constellation_forensics_scanner as geom

    panels = []
    for row in rows:
        found = geom.job(row)
        if isinstance(found, str):
            raise TypeError((row, found))
        panels.extend(found)
    pairs = geom.candidates(panels)
    hits = []
    scopes = []
    for i, j in pairs:
        a, b = panels[i], panels[j]
        scope = "within" if a["paper"] == b["paper"] else "cross"
        scopes.append(scope)
        hit = geom.screen_pair(a, b, geom.controls_for(a, b, panels))
        if hit:
            hits.append(dict(hit, scope=scope, ids=[i, j]))
    return {
        "figures": rows,
        "panels": panels,
        "pairs": pairs,
        "within": scopes.count("within"),
        "cross": scopes.count("cross"),
        "hits": hits,
    }


def clouds(s, recheck=False):
    engine.cv.setNumThreads(1)
    rows = [
        {"paper": p, "path": str(f), "sha": digest(f)}
        for p in [s, *h.engine.selected()[s]["accepted"]]
        for f in v.images(v.xml(s, p).parent)
    ]
    dest = ROOT / "clouds" / f"{s}.json"
    result = constellation(rows)
    if recheck:
        assert read(dest) == json.loads(v.w.encode(result))
    else:
        save(dest, result)
    print(
        s, len(rows), len(result["panels"]), len(result["pairs"]), len(result["hits"])
    )


def cloud_replay(s):
    clouds(s, True)


def visual():
    engine.cv.setNumThreads(1)
    seeds = read(ROOT / "seeds.json")
    v.batch(engine.pooled, seeds, 4)
    engine.within_all()
    base.gallery()


def geom():
    v.batch(clouds, read(ROOT / "seeds.json"), 3)


def bridge():
    engine.cv.setNumThreads(1)
    engine.prep()
    base.bridge()


def quantitative():
    base.numeric()
    engine.references()
    doc = parse(base.pubmed("efetch", id="26289847,26695144", retmode="xml"))
    save(
        ROOT / "retracted.json",
        [
            {
                "pmid": a.findtext("MedlineCitation/PMID"),
                "types": [x.text for x in a.iter("PublicationType")],
                "updates": [
                    (x.get("RefType"), x.findtext("PMID"))
                    for x in a.iter("CommentsCorrections")
                ],
            }
            for a in doc.iter("PubmedArticle")
        ],
    )
    engine.notices()
    base.books()
    base.vectors()


DECISIONS = {
    "PMC5787438": (
        "retracted_evidence",
        "Figure 2 gives Dadpay (2015) 8.44% weight in pooled overall survival, HR 0.41 (0.20-0.56). Table 1 links this study to reference 16, explicitly marked retracted in the bibliography and by PubMed. Refit excluding this study and check sensitivity.",
    ),
    "PMC13399811": (
        "table_closure",
        "Table 1 lists 235 grade 1/2 cases in HPBC (n=221). The two grades sum to 221 for TPBC and 299 for HPBC, reversing the column totals. Check for a transposed block.",
    ),
    "PMC4605492": (
        "effect_ci",
        "Table 1 places the Anti-Jo-1 OR of 1.056 outside 0.283–0.397. The printed counts imply OR 1.056. Also, 231/778 anti-dsDNA positives is 29.7%, versus 47.9% printed. Check the table against source counts.",
    ),
}
for paper, other in [("PMC9162783", "PMC9428335"), ("PMC9428335", "PMC9162783")]:
    DECISIONS[paper] = (
        "source_denominator",
        f"Table 1 gives entire-cohort IgM positivity as 22 (50%) for n=49. The source sheet covers 49 unique participants with 22 ever positive (44.9%). Check the denominator and repeat sampling. Same discrepancy in {other}, count as one cohort.",
    )


def versions():
    """Recheck for later PMC deposits before promoting any original-version lead."""
    import time

    from tools.scanners import pdf_vector_roc_km_scatter_closure_scanner as vector

    ids = sorted(engine.papers())
    latest = {}
    for i in range(0, len(ids), 10):
        time.sleep(0.5)
        doc = parse(
            get(
                v.EUTIL + "efetch.fcgi",
                {
                    "db": "pmc",
                    "retmode": "xml",
                    "id": ",".join(p[3:] for p in ids[i : i + 10]),
                },
            )
        )
        for a in doc.iter("article"):
            version = a.findtext(
                'front/article-meta/article-id[@pub-id-type="pmcid-ver"]'
            )
            if not version:
                continue
            p = version.split(".")[0]
            latest[p] = version
            if version != p + ".1":
                xml = static_file(ROOT / "latest", version, version + ".xml")
                pdf = static_file(ROOT / "latest", version, version + ".pdf")
                assert extract(xml.read_bytes())["doi"] == engine.papers()[p]["doi"]
                result = vector.scan(pdf, xml)
                assert result == vector.scan(pdf, xml)
                save(ROOT / "latest" / (version + ".json"), result)
    assert set(latest) == set(ids)
    save(ROOT / "versions.json", latest)


def forest(src, folder, rows, draw):
    import cv2 as cv
    import numpy as np
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    p = "PMC5787438"
    kind, summary = DECISIONS[p]
    row = next(r for r in rows if "Dadpay" in r[0])
    assert "16" in row[0] and row[6] == "34" and row[10] == "OS"
    ref = next(
        x for x in read(ROOT / "references.json")[p]["hits"] if x["rid"] == "R16"
    )
    assert ref["pmids"] == ["26289847"] and "RETRACTED ARTICLE" in ref["reference"]
    pub = next(x for x in read(ROOT / "retracted.json") if x["pmid"] == "26289847")
    assert "Retracted Publication" in pub["types"]
    pdf = src.with_suffix(".pdf")
    jpeg = src.parent / "oncotarget-09-1279-g002.jpg"
    with pymupdf.open(pdf) as doc:
        text = doc[2].get_text(clip=pymupdf.Rect(0, 168, 600, 185))
        assert all(t in text for t in ("Dadpay [16]", "34", "OS", "Reported"))
        assert "Figure 2: Forest plot" in doc[4].get_text()
        assert "RETRACTED ARTICLE" in doc[10].get_text(
            clip=pymupdf.Rect(325, 145, 612, 225)
        )
        native = cv.imdecode(np.frombuffer(doc.extract_image(21)["image"], np.uint8), 0)
    jpg = cv.imread(str(jpeg), 0)
    aligned = cv.resize(native, jpg.shape[::-1], interpolation=cv.INTER_AREA)

    def corr(dy):
        return float(
            np.corrcoef(jpg[239:260].flatten(), aligned[239 + dy : 260 + dy].flatten())[
                0, 1
            ]
        )

    ncc = corr(0)
    controls = [corr(i) for i in (-13, 13)]
    assert ncc > 0.80 and ncc > max(controls) + 0.25
    weights = [
        7.80,
        7.12,
        8.49,
        7.94,
        4.64,
        8.40,
        7.75,
        8.44,
        6.75,
        8.00,
        5.66,
        8.37,
        4.22,
        6.41,
    ]
    assert abs(sum(weights) - 100) < 0.07
    if draw:
        folder.mkdir(exist_ok=True, parents=True)
        panel = Image.new("RGB", (1500, 670), "white")
        pen = ImageDraw.Draw(panel)
        for x, label, arr in [
            (10, "PMC JPEG    Figure 2", jpg),
            (755, "Published PDF    p. 5    Figure 2", aligned),
        ]:
            pen.text((x, 10), label, fill="#123656", font=ImageFont.load_default(19))
            panel.paste(Image.fromarray(arr), (x, 45))
            pen.rectangle((x + 3, 283, x + 724, 306), outline="#c43a22", width=2)
        pen.text(
            (10, 600),
            "Table 1    Dadpay [16]    34 participants    OS    |    PDF p. 11    RETRACTED ARTICLE    |    PubMed 26289847    Retracted Publication",
            fill="#123656",
            font=ImageFont.load_default(18),
        )
        panel.save(folder / "paired.png")
    return {
        "paper": p,
        "summary": summary,
        "detector": kind,
        "xml_sha": digest(src),
        "pdf_sha": digest(pdf),
        "jpeg_sha": digest(jpeg),
        "pubmed": pub,
        "reference": ref,
        "table_row": row,
        "pdf_row": text,
        "weights_pct": weights,
        "matched_row": 8,
        "row_ncc": ncc,
        "shift_controls": controls,
        "panel_sha": digest(folder / "paired.png"),
    }


def verify(p, draw=False):
    import math
    import re

    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    from tools.scanners.contagion_portfolio_hunter import plain

    assert not read(ROOT / "notices.json")[p]["updates"]
    kind, summary = DECISIONS[p]
    src = v.xml(engine.papers()[p]["seed"], p)
    latest = read(ROOT / "versions.json")[p]
    if latest != src.stem:
        src = ROOT / "latest" / (latest + ".xml")
    pdf = src.with_suffix(".pdf")
    folder = ROOT / "verification" / p
    rows = [
        [plain(cell) for cell in row]
        for row in parse(src.read_bytes()).xpath("(//table)[1]//tr")
    ]
    if kind == "retracted_evidence":
        return forest(src, folder, rows, draw)
    page = 5
    if kind == "source_denominator":
        page = 4 if p == "PMC9162783" else 3
        indices = [0, next(i for i, r in enumerate(rows) if "SARS-COV-2 IgM" in r[0])]
        clips = [(75, 88), (157, 168)]
        tokens = [["49", "11", "33"], ["22", "50", "66.7"]]
        calc = cohort(src.parent / ("mmc1.xlsx" if page == 4 else "mmc2.xlsx"))
    elif kind == "table_closure":
        indices = [0, 17, 18]
        clips = [(32, 65), (332, 369)]
        calc = {
            "TPBC": 157 + 64,
            "HPBC": 235 + 64,
            "max_HPBC": 221,
            "excess": 235 - 221,
        }
        assert calc["TPBC"] == 221 and calc["HPBC"] == 299
        tokens = [["299", "221"], ["157", "235", "64", "64"]]
    else:
        indices = [0, 6, 9]
        clips = [(87, 105), (167, 182), (205, 220)]
        odds = (5 * 774) / (4 * 916)
        half = 1.96 * math.sqrt(1 / 5 + 1 / 774 + 1 / 4 + 1 / 916)
        calc = {
            "OR": odds,
            "approx_Wald_95": [odds * math.exp(i * half) for i in (-1, 1)],
            "anti_dsDNA_percent": 23100 / 778,
        }
        assert (
            round(odds, 3) == 1.056 and odds > 0.3975 and round(23100 / 778, 1) == 29.7
        )
        tokens = [["921", "778"], ["231", "47.9"], ["1.056", "0.283", "0.397"]]
    jats = [rows[i] for i in indices]

    def compact(x):
        return re.sub(r"\s+|\*", "", x.replace("–", "-")).casefold()

    with pymupdf.open(pdf) as doc:
        pg = doc[page - 1]
        rects = [pymupdf.Rect(0, y0, pg.rect.width, y1) for y0, y1 in clips]
        published = [pg.get_text(clip=r) for r in rects]
        for block, terms in zip(published, tokens, strict=True):
            assert all(t in block for t in terms), (block, terms)
        assert all(
            compact("".join(row)) in compact("".join(published)) for row in jats
        ), (jats, published)
        if draw:
            import textwrap

            folder.mkdir(exist_ok=True, parents=True)
            panel = Image.new("RGB", (1660, 335), "white")
            pen = ImageDraw.Draw(panel)
            font = ImageFont.load_default(18)
            for x, label in [
                (15, f"{p}    JATS Table 1"),
                (490, f"Published PDF    p. {page}    Table 1"),
            ]:
                pen.text((x, 12), label, font=font, fill="#183f66")
            for i, row in enumerate(jats):
                pen.multiline_text(
                    (15, 56 + 84 * i),
                    textwrap.fill(" | ".join(row).replace("–", "-"), 46),
                    fill="black",
                    font=font,
                )
            for i, r in enumerate(rects):
                pix = pg.get_pixmap(matrix=pymupdf.Matrix(1.92, 1.92), clip=r)
                panel.paste(
                    Image.frombytes("RGB", (pix.width, pix.height), pix.samples),
                    (480, 47 + 84 * i),
                )
            if kind == "source_denominator":
                pen.text(
                    (15, 243),
                    f"Source sheet    {calc['file']}    Sheet1    columns C and M    51 samples, 49 distinct IDs, 22 ever positive    22 / 49 = 44.9%",
                    font=font,
                    fill="#183f66",
                )
            panel.save(folder / "paired.png")
    return {
        "paper": p,
        "detector": kind,
        "summary": summary,
        "xml": str(src),
        "xml_sha": digest(src),
        "pdf_sha": digest(pdf),
        "page": page,
        "xml_rows": jats,
        "pdf_text": published,
        "arithmetic": calc,
        "panel_sha": digest(folder / "paired.png"),
    }


def proofs():
    save(ROOT / "decisions.json", DECISIONS)
    for p in DECISIONS:
        save(ROOT / "verification" / p / "evidence.json", verify(p, True))


def denominator_check():
    import re

    from tools.scanners.effect_ci_table_closure_scanner import grid

    result = []
    for s, p in base.siblings():
        tree = parse(v.xml(s, p).read_bytes())
        for t, table in enumerate(tree.iter("table"), 1):
            headers, rows = grid(table)
            for j, header in enumerate(headers):
                size = re.search(r"\bn\s*=\s*(\d+)\b", header, re.IGNORECASE)
                if not size or not (n := int(size[1])):
                    continue
                entries = []
                for row in rows:
                    m = re.fullmatch(r"(\d+)\s*\(\s*(\d+(?:\.\d+)?)\s*%\s*\)", row[j])
                    if not m:
                        continue
                    expected = 100 * int(m[1]) / n
                    entries.append((row, expected, abs(expected - float(m[2]))))
                if sum(diff <= 0.11 for _, _, diff in entries) < 5:
                    continue
                for row, expected, diff in entries:
                    if diff > 2:
                        result.append([p, t, header, row, expected])
    return result


def secondary():
    save(ROOT / "denominators.json", denominator_check())
    proofs()
    v.batch(cloud_replay, read(ROOT / "seeds.json"), 2)
    save(
        ROOT / "cloud-recheck.json",
        {s: digest(ROOT / "clouds" / f"{s}.json") for s in read(ROOT / "seeds.json")},
    )


def cohort(path):
    from collections import defaultdict

    from python_calamine import CalamineWorkbook

    sheet = CalamineWorkbook.from_path(path).get_sheet_by_index(0)
    rows = sheet.to_python()
    assert rows[0][2] == "ID" and "IgM" in rows[0][12]
    states = defaultdict(list)
    for r in rows[1:]:
        if r[2] and r[12] in {"(+)", "(-)"}:
            states[r[2]].append(r[12])
    n = len(states)
    total = sum(map(len, states.values()))
    positive = sum("(+)" in r for r in states.values())
    assert (n, total, positive) == (49, 51, 22)
    return {
        "file": path.name,
        "sha": digest(path),
        "sheet": sheet.name,
        "samples": total,
        "unique": n,
        "ever_positive": positive,
        "discordant": sum(len(set(x)) > 1 for x in states.values()),
        "percent": 100 * positive / n,
    }


def visual_controls():
    """Native PDF images and JPEG crops. Inspect residual texture independent of broad shapes."""
    from functools import lru_cache

    import cv2 as cv
    import numpy as np
    import pymupdf

    @lru_cache(6)
    def images(src):
        path = Path(src)
        jpg = cv.imread(src)
        xref = {
            "sciadv.aeb2892-f2.jpg": 60,
            "sciadv.aeb2892-f8.jpg": 204,
            "12935_2026_4326_Fig8_HTML.jpg": 197,
            "12888_2026_7988_Fig4_HTML.jpg": 105,
        }[path.name]
        with pymupdf.open(next(path.parent.glob("*.pdf"))) as doc:
            raw = doc.extract_image(xref)["image"]
        return jpg, cv.imdecode(np.frombuffer(raw, np.uint8), 1)

    def pair(srcs, boxes, vertical=False):
        rows = []
        result = []
        for index in (0, 1):
            views = []
            for src, (x, y, w, hgt) in zip(srcs, boxes, strict=True):
                im = images(src)[index]
                sx, sy = [
                    u / t for u, t in zip(im.shape[1::-1], images(src)[0].shape[1::-1])
                ]
                crop = im[
                    round(y * sy) : round((y + hgt) * sy),
                    round(x * sx) : round((x + w) * sx),
                ]
                views.append(crop)
            if vertical:
                views[1] = cv.flip(views[1], 0)
            size = tuple(
                min(i, j) for i, j in zip(views[0].shape[1::-1], views[1].shape[1::-1])
            )
            a, b = [cv.resize(t, size, interpolation=cv.INTER_AREA) for t in views]

            def detail(t):
                y = cv.cvtColor(t, cv.COLOR_BGR2GRAY).astype(np.float32)
                return y - cv.GaussianBlur(y, (0, 0), 1.1)

            x, y = detail(a), detail(b)
            ncc = float(cv.matchTemplate(x, y, cv.TM_CCOEFF_NORMED)[0, 0])
            result.append(ncc)
            rows.append(
                cv.resize(
                    np.hstack([a, b]),
                    (640, round(320 * size[1] / size[0])),
                    interpolation=cv.INTER_NEAREST,
                )
            )
        height = min(r.shape[0] for r in rows)
        return np.hstack([cv.resize(r, (640, height)) for r in rows]), result

    out = ROOT / "controls"
    out.mkdir(exist_ok=True)
    report = {}
    for i, r in enumerate(read(ROOT / "visual/PMC6489624.json")["hits"]):
        if r["detector"] != "blot_v3":
            continue
        panel, score = pair(
            [r["source"], r["target"]], r["boxes"], r["transform"] == "vertical"
        )
        report[f"blot{i}"] = score
        assert cv.imwrite(str(out / f"blot{i}.png"), panel)
    for name, pattern, boxes in [
        (
            "flow",
            "*/PMC13339260/*Fig8_HTML.jpg",
            [[477, 609, 97, 97], [477, 722, 97, 97]],
        ),
        (
            "jitter",
            "*/PMC13162430/*Fig4_HTML.jpg",
            [[48, 345, 150, 247], [359, 345, 150, 247]],
        ),
    ]:
        src = next((ROOT / "papers").glob(pattern))
        panel, score = pair([str(src)] * 2, boxes)
        report[name] = score
        assert cv.imwrite(str(out / f"{name}.png"), panel)
    save(out / "residual_ncc.json", report)


def summarize():
    from collections import Counter

    ids = engine.papers()
    seeds = read(ROOT / "seeds.json")
    labs = h.engine.selected()

    def records(folder, items):
        return [read(ROOT / folder / f"{p}.json") for p in items]

    visual = records("visual", seeds)
    intra = records("intra", ids)
    clones = [x for r in records("clone", ids) for x in r.values()]
    nums = records("numeric", ids)
    books = [read(f) for f in sorted((ROOT / "books").glob("*/*.json"))]
    assert len(books) == sum(
        f.suffix.lower() in {".xls", ".xlsx", ".csv"}
        for f in (ROOT / "papers").glob("*/*/*")
    )
    assert not any(b.get("error") for b in books)
    bridge = {k: read(engine.BRIDGE / f"{k}.json") for k in ["fields", "blot", "flow"]}
    refs = read(ROOT / "references.json")
    assert set(ids) == set(refs) == set(read(ROOT / "notices.json"))
    clouds = records("clouds", seeds)
    figures = sum(x["figures"] for x in intra)
    assert (
        figures
        == len(clones)
        == bridge["fields"]["queries"]
        == sum(r["paper"] in ids for x in clouds for r in x["figures"])
    )
    for s, x, y in zip(seeds, clouds, visual, strict=True):
        assert len(x["figures"]) == sum(y["figures"].values())
        assert set(y["figures"]) == {s, *labs[s]["accepted"]}
    proposals = sum((base.triage(n) for n in nums), Counter())
    proposals.update(
        lab=sum(len(x["hits"]) for x in visual),
        intra=sum(len(x["hits"]) for x in intra),
        clone=sum(len(x["hits"]) for x in clones),
        cross_index=sum(len(x["hits"]) for x in bridge.values()),
        citation=sum(len(x["hits"]) for x in refs.values()),
        denominator=len(read(ROOT / "denominators.json")),
        workbooks=sum(
            len(b["formula"])
            + len(b["computed"])
            + sum(len(t["matches"]) + len(t["summaries"]) for t in b["sheets"])
            for b in books
        ),
    )
    scopes = Counter()
    for s, x in zip(seeds, clouds, strict=True):
        for hit in x["hits"]:
            if hit["raster"]["passed"]:
                a, b = [x["panels"][i]["paper"] for i in hit["ids"]]
                scopes[v.w.scope(s, a, b)] += 1
    proposals["constellation"] = sum(scopes.values())
    active = sum(bool(r["accepted"]) for r in labs.values())
    positive = len({ids[p]["seed"] for p in DECISIONS})
    return {
        "prior_seeds": len(prepare()["prior"]),
        "confirmed_papers": prepare()["confirmed"],
        "seeds": len(seeds),
        "pmcids_excluded": len(engine.seen()["ids"]),
        "active_labs": active,
        "siblings": len(ids),
        "senior_in_both": sum(
            x["last"] or x["corresponding"]
            for x in (r["link"]["candidate_author"] for r in ids.values())
        ),
        "labs_with_verified_leads": positive,
        "selected_rate_pct": 100 * positive / len(seeds),
        "active_rate_pct": 100 * positive / active,
        "verified": Counter(k for k, _ in DECISIONS.values()),
        "paper_pairs": sum(len(x["pairs"]) for x in visual),
        "figures_including_seeds": sum(sum(x["figures"].values()) for x in visual),
        "strips_including_seeds": sum(x["strips"] for x in visual),
        "flow_including_seeds": sum(x["panels"] for x in visual),
        "intra_figures": figures,
        "without_rasters": sum(not x["figures"] for x in intra),
        "clone_regions": sum(len(x["panels"]) for x in clones),
        "visual_scopes": Counter(y["scope"] for x in visual for y in x["hits"]),
        "constellation": {
            "panels": sum(len(x["panels"]) for x in clouds),
            "sibling_panels": sum(
                r["paper"] in ids for x in clouds for r in x["panels"]
            ),
            "within_candidates": sum(x["within"] for x in clouds),
            "cross_candidates": sum(x["cross"] for x in clouds),
            "passed": scopes,
        },
        "pdfs": len(nums),
        "pages": sum(x["curves"]["pages"] for x in nums),
        "plot_panels": sum((Counter(x["curves"]["counts"]) for x in nums), Counter()),
        "tables": sum(x["tables"] for x in nums),
        "checks": sum(sum(x["checks"].values()) for x in nums),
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
    return base.manifest() | {
        str(f.relative_to(ROOT)): digest(f)
        for f in ROOT.rglob("*")
        if f.is_file()
        and (
            f.relative_to(ROOT).parts[0]
            in {
                "latest",
                "clouds",
                "controls",
                "expanded",
                "refined",
                "map",
                "bylines",
                "metadata",
            }
            or f.name
            in {
                "denominators.json",
                "cloud-recheck.json",
                "metrics.json",
                "versions.json",
                "retracted.json",
            }
        )
    }


def replay():
    import numpy as np

    waves, old = history()
    pool = prepare()
    assert (
        waves == pool["waves"]
        and {p: seniors(a) for p, a in old.items()} == pool["prior"]
    )
    rows = selection()
    assert list(rows) == read(ROOT / "seeds.json") and rows == h.engine.selected()
    ids = engine.papers()
    for p, r in ids.items():
        s = r["seed"]
        path = v.xml(s, p)
        assert digest(path) == digest(ROOT / "xml" / path.name)
        article = extract(path.read_bytes(), v.CITIES)
        assert article["doi"] == r["doi"]
        matches = identity(s, pool["seeds"][s]["article"], article)
        proof = base.corroborate(
            {"doi": r["doi"], "links": matches}, read(ROOT / "crossref" / f"{p}.json")
        )
        assert proof and proof["link"] == r["link"]
    vectors = read(ROOT / "vector-recheck.json")
    assert set(vectors) == set(ids) and all(vectors.values())
    assert read(ROOT / "cloud-recheck.json") == {
        s: digest(ROOT / "clouds" / f"{s}.json") for s in rows
    }
    assert denominator_check() == read(ROOT / "denominators.json")
    for p in DECISIONS:
        assert verify(p) == read(ROOT / "verification" / p / "evidence.json")
    frozen = read(ROOT / "manifest.json")
    assert manifest() == frozen and summarize() == read(ROOT / "metrics.json")
    train = engine.mapped("desc")
    sample = np.arange(0, len(train), 10007)
    _, sig = engine.project(train, train[sample])
    assert np.array_equal(sig, engine.mapped("sig")[sample])
    return {
        "additional_versions": len(list((ROOT / "latest").glob("*.json"))),
        "artifacts": len(frozen),
        "papers": len(ids),
        "verified": len(DECISIONS),
        "projection_sample": len(sample),
        "vector_rescans": len(vectors),
        "constellation_rescans": len(rows),
    }


def freeze():
    save(ROOT / "metrics.json", summarize())
    save(ROOT / "manifest.json", manifest())
    save(ROOT / "replay.json", replay())


def register():
    # Reuse the atomic register routine in the private module, including its
    # duplicate guards and the in-transaction check of current review status.
    base.NAME = "contagion_portfolio_hunter_v7_w30"
    base.IDEAS = [
        (
            "Cohort denominator provenance across companion articles",
            "Match table headers and subgroup partitions to unique workbook participant counts. Compare ever-positive and per-visit summaries and flag a repeated impossible percentage only if no declared denominator resolves it.",
        ),
        (
            "Local block permutation in stratified tables",
            "Fit column assignments to count and rounded percentage pairs within each categorical block. Report when only a nonidentity permutation restores group totals, with intact flanking blocks as controls.",
        ),
        (
            "Gate and box edge ablation for constellation matches",
            "Strip straight line supports including whiskers, outlines and quadrant boundaries before counting held-out event centroids. Require dot interior matches in the native PDF and a margin over the same plotting template.",
        ),
    ]
    base.DECISIONS = DECISIONS
    base.replay = replay
    base.summarize = summarize
    base.verify = verify
    base.register()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage",
        choices=[
            "discover",
            "pmc",
            "expand",
            "refine",
            "evaluate",
            "status",
            "fetch",
            "quantitative",
            "visual",
            "geom",
            "bridge",
            "secondary",
            "visual_controls",
            "versions",
            "proofs",
            "freeze",
            "replay",
            "register",
        ],
    )
    globals()[parser.parse_args().stage]()
