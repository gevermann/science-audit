"""Wave 28. Run with python -m tools.scanners.contagion_portfolio_hunter_v5 STAGE."""

import itertools
import json
import re
import sqlite3
import time
import unicodedata
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import contagion_portfolio_hunter_v4 as prior
from tools.scanners import cross_corpus_visual_blot_facs_index_v4 as ix
from tools.scanners.contagion_portfolio_hunter import (
    digest,
    extract,
    get,
    norm,
    parse,
    plain,
    read,
    save,
    seed_xml,
    seniors,
)

ROOT = Path("data/sweeps/contagion_portfolio_v5_w28")
spec = spec_from_file_location("portfolio_v5_engine", prior.__file__)
h = module_from_spec(spec)
spec.loader.exec_module(h)
v = h.v
h.ROOT = h.engine.ROOT = v.ROOT = ROOT
EXTRA = """4255101:changzhou 5938701:nanjing 6498652:nanchang 11910523:seoul 5112592:changsha 6688135:kaifeng 5327640:taipei 9845315:boston 5549059:wuhan 5746363:taipei 10462518:chengde 9374753:tianjin 7408873:camerino 11747550:shanghai 10638392:shaanxi 13820789:china 11132453:emirates 13816937:korea 13771035:china 11355533:china 13342003:turkey"""
POOL = {"PMC" + p: c for p, c in (x.split(":") for x in EXTRA.split())} | prior.POOL
v.CITIES = sorted(set(v.CITIES) | set(POOL.values()))


def now():
    return datetime.now(UTC).isoformat()


def fold(x):
    return norm(
        "".join(
            t for t in unicodedata.normalize("NFKD", x) if not unicodedata.combining(t)
        )
    )


def keys(a):
    return (
        {("name", fold(x["given"] + x["family"]).replace(" ", "")) for x in seniors(a)}
        | {
            ("name", "chunshengkang")
            for x in seniors(a)
            if x["name"] == "kang|chun sheng"
        }
        | {("id", x["orcid"]) for x in seniors(a) if x["orcid"]}
    )


def conflicts(a, b):
    return bool(keys(a) & keys(b))


def history():
    waves = prior.prior()
    receipt = read(prior.ROOT / "receipt.json")
    manifest = prior.ROOT / "manifest.json"
    assert digest(manifest) == receipt["manifest_sha256"]
    latest = {
        Path(k).parts[1]
        for k in read(manifest)
        if k.startswith("papers/") and k.endswith(".xml")
    }
    assert latest == set(receipt["seeds"])
    labs = [sorted(set(w.values())) for w in waves] + [sorted(latest)]
    ids = set().union(*labs)
    assert len(ids) == 90
    return labs, {p: h.seed(p) for p in sorted(ids)}


def confirmed(db):
    result = {}
    for (
        p,
        i,
    ) in db.execute("""select f.paper_id,f.id from findings f join reviews r on r.id=(select max(id) from reviews where finding_id=f.id)
 where r.verdict='confirmed' and r.final_severity in ('critical','high') order by f.id"""):
        result.setdefault(p, []).append(i)
    return result


def prepare():
    if (ROOT / "pool.json").exists():
        return
    save(ROOT / "start.json", now())
    waves, old = history()
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        highs = confirmed(db)
    seeds = {}
    for s, city in POOL.items():
        if s not in highs or s in old:
            continue
        a = h.seed(s)
        if any(conflicts(a, b) for b in old.values()) or not any(
            x["full"] for x in seniors(a)
        ):
            continue
        seeds[s] = {"city": city, "article": a, "findings": highs[s]}
    save(
        ROOT / "pool.json",
        {
            "waves": waves,
            "prior": {p: seniors(x) for p, x in old.items()},
            "seeds": seeds,
        },
    )


def seen():
    path = ROOT / "excluded.json"
    if path.exists():
        return read(path)
    ids = set()
    dois = set()
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        for table, col in [
            ("papers", "id"),
            ("papers", "pmcid"),
            ("scanner_hits", "paper_id"),
            ("mission_queue", "pmcid"),
        ]:
            for p, d in db.execute(f"select {col},doi from {table}"):
                ids.update(re.findall(r"PMC\d+", str(p).upper()))
                if d:
                    dois.add(d.lower())
        for (e,) in db.execute("select evidence_json from scanner_hits"):
            ids.update(re.findall(r"PMC\d+", e.upper()))
    import os

    for parent, dirs, files in os.walk(ROOT.parent):
        if Path(parent) == ROOT.parent:
            dirs.remove(ROOT.name)
        for name in dirs + files:
            ids.update(re.findall(r"PMC\d+", name.upper()))
        for name in files:
            if name.endswith(
                (".json", ".jsonl", ".csv", ".tsv", ".log", ".txt", ".md")
            ):
                with open(Path(parent) / name, "rb") as stream:
                    tail = b""
                    while chunk := stream.read(2**20):
                        data = tail + chunk
                        ids.update(
                            x.decode() for x in re.findall(rb"PMC[0-9]+", data.upper())
                        )
                        tail = data[-16:]
    save(path, {"ids": sorted(ids), "dois": sorted(dois)})
    return read(path)


def eutils(endpoint, **args):
    time.sleep(0.45)
    return json.loads(
        get(v.EUTIL + endpoint + ".fcgi", dict(db="pmc", retmode="json", **args))
    )


def discover():
    prepare()
    pool = read(ROOT / "pool.json")["seeds"]
    with ThreadPoolExecutor(1) as th:
        snap = th.submit(seen)
        for s in sorted(
            pool,
            key=lambda s: s not in ["PMC" + x.split(":")[0] for x in EXTRA.split()],
        ):
            path = ROOT / "search" / (s + ".json")
            if path.exists():
                continue
            terms = set()
            for a in seniors(pool[s]["article"]):
                if not a["full"]:
                    continue
                variants = {
                    a["given"],
                    fold(a["given"]),
                    fold(a["given"]).replace(" ", ""),
                }
                for t in variants:
                    terms.add(f'"{a["family"]} {t}"[au]')
            city = POOL[s]
            query = "(" + " OR ".join(sorted(terms)) + ") AND open access[filter]"
            if any(
                len(a["given"]) <= 6 and len(a["family"]) <= 6
                for a in seniors(pool[s]["article"])
            ) and city not in ("china", "korea"):
                query += f" AND ({city})"
            try:
                result = eutils("esearch", term=query, retmax=3000)["esearchresult"]
                save(path, {"query": query, "result": result})
                print(s, result["count"])
            except (OSError, ValueError, KeyError) as exc:
                print(s, repr(exc))
        ids = set(snap.result()["ids"])
    for s in pool:
        path = ROOT / "summary" / (s + ".json")
        if path.exists() or not (ROOT / "search" / path.name).exists():
            continue
        unseen = v.pool(s, ids)
        records = {}
        try:
            for i in range(0, min(220, len(unseen)), 75):
                r = eutils("esummary", id=",".join(p[3:] for p in unseen[i : i + 75]))[
                    "result"
                ]
                records.update({"PMC" + k: r[k] for k in r["uids"]})
            save(path, records)
            print("unseen", s, len(records))
        except (OSError, ValueError, KeyError) as exc:
            print(s, repr(exc))


# Require an identifying institution, plus local context for short/common names.
ANCHORS = [
    "saint louis",
    "xinhua hospital",
    "shanghai pulmonary hospital",
    "qilu hospital",
    "peking union medical college",
    "zhongnan hospital",
    "sun yat sen university",
    "longhua hospital",
    "fudan university shanghai cancer center",
    "tri service general hospital",
    "taipei veterans general hospital",
    "university of camerino",
    "gulf medical university",
    "university of pittsburgh",
    "brigham and women s hospital",
    "tianjin university",
    "shantou university",
    "xijing hospital",
    "tongji hospital",
    "china medical university",
    "zhejiang university",
    "shenzhen university",
    "sixth people s hospital",
    "subei people s hospital",
    "yangzhou university",
    "jinzhou medical university",
    "southern medical university",
    "xian jiaotong university",
    "jiangsu university",
    "capital medical university",
    "nanjing medical university",
    "henan university",
    "second xiangya hospital",
    "central south university",
    "wuhan university",
    "university of montreal",
    "concordia university",
    "harvard medical school",
    "yale university",
    "university of colorado",
    "vanderbilt university",
    "washington university",
    "university of guadalajara",
    "universidad de guadalajara",
    "university of munich",
    "rechts der isar",
    "university of illinois",
    "korea advanced institute",
    "seoul national university",
    "ewha womans university",
    "korea university",
    "tianjin medical university",
    "hong kong polytechnic university",
    "bellvitge",
    "sainte justine",
    "ut southwestern",
    "medical university of south carolina",
    "shanghai jiao tong university",
    "anhui medical university",
    "shanghai university of traditional chinese medicine",
    "shandong university",
    "shanghai jiaotong university",
    "sichuan university",
    "nanchang university",
    "soochow university",
    "university of oxford",
    "huazhong university",
    "changchun institute",
    "university of liverpool",
    "university of cambridge",
    "shiraz university",
    "universidade federal de minas gerais",
    "universite de montreal",
    "university of minas gerais",
    "medical university of vienna",
    "hebrew university",
    "shanghai cancer center",
    "tongji university",
    "university of maryland",
    "shanghai chest hospital",
    "kaohsiung medical university",
    "shanghai sixth people s hospital",
    "renmin hospital",
    "national defense medical center",
    "xiangya hospital",
    "southeast university",
    "hebei medical university",
    "medical college of wisconsin",
    "sun yatsen university",
    "anhui provincial hospital",
    "shanghai general hospital",
    "shanghai cancer hospital",
    "simmons comprehensive cancer center",
    "cedars sinai",
    "neuroscience institute",
    "sun yat sen memorial hospital",
    "fondazione santa lucia",
    "sichuan cancer hospital",
]


def links(s, a, b):
    rows = v.identify(a, b)
    if rows:
        return rows
    shared = v.w.fullnames(a) & v.w.fullnames(b)
    for x in seniors(a):
        for y in b["authors"]:
            if (
                not x["full"]
                or (
                    fold(x["name"]) != fold(y["name"])
                    and not (
                        s == "PMC2914702"
                        and x["name"] == "kang|chun sheng"
                        and y["name"] == "chunsheng|kang"
                    )
                )
                or (x["orcid"] and y["orcid"] and x["orcid"] != y["orcid"])
            ):
                continue
            co = sorted(shared - {x["name"]})
            for u, t in itertools.product(x["aff"], y["aff"]):
                first, second = [
                    fold(k["raw"].replace("&", " and ")).replace("xi an", "xian")
                    for k in (u, t)
                ]
                orgs = [z for z in ANCHORS if z in first and z in second]
                dept = set(u["departments"]) & set(t["departments"])
                city = POOL[s] in first and POOL[s] in second
                unique = len(x["given"].replace(" ", "")) >= 6 or len(x["family"]) >= 6
                if (
                    orgs
                    and (
                        co
                        or dept
                        or unique
                        or (s == "PMC2914702" and "neurosurgery" in second)
                        or (s == "PMC3170614" and city)
                        or (city and len(orgs) > 1)
                    )
                ) or (len(co) >= 2 and city):
                    return [
                        {
                            "seed_author": x,
                            "candidate_author": y,
                            "basis": "affiliation",
                            "coauthors": co,
                            "institutions": orgs,
                            "departments": sorted(dept),
                        }
                    ]
    return []


def assess(s, records, seed, known, folder="assess"):
    path = ROOT / folder / f"{s}.json"
    if path.exists():
        return
    tested = {}
    matches = 0
    for p in v.rank(seed, records):
        if matches >= 12 or len(tested) >= 55:
            break
        row = records[p]
        doi = next(
            (
                t["value"].lower()
                for t in row.get("articleids", [])
                if t["idtype"] == "doi"
            ),
            None,
        )
        if not doi or doi in known or doi.startswith("10.1101/"):
            continue
        try:
            rec = v.jats(p)
            tested[p] = "type/DOI/assets"
            if (
                rec["kind"] != "research-article"
                or rec["doi"] != doi
                or not any(
                    k.endswith("/" + k.split("/")[0] + ".pdf") for k in v.inventory(p)
                )
            ):
                continue
            tested[p] = "identity"
            match = links(s, seed, rec)
            if not match:
                continue
            cr = h.engine.crossref(p, doi)
            proof = h.engine.corroborate({"doi": doi, "links": match}, cr)
            tested[p] = "Crossref"
            if not proof:
                continue
            tree = parse(next((ROOT / "xml").glob(p + ".*.xml")).read_bytes())
            if (
                tree.xpath(
                    './/related-article[contains(@related-article-type,"retract") or contains(@related-article-type,"concern")]'
                )
                or cr.get("update-to")
                or cr.get("updated-by")
            ):
                tested[p] = "notice"
                continue
            tested[p] = dict(proof, doi=doi, title=rec["title"], seed=s)
            matches += 1
        except (ValueError, KeyError, OSError) as e:
            tested[p] = "error " + str(e)
    save(path, tested)
    print(s, matches, len(tested))


def assess_all():
    pool = read(ROOT / "pool.json")["seeds"]
    known = set(seen()["dois"])
    with ThreadPoolExecutor(13) as th:
        jobs = [
            th.submit(assess, p.stem, read(p), pool[p.stem]["article"], known)
            for p in sorted((ROOT / "summary").glob("*.json"))
        ]
        for job in jobs:
            job.result()


def roster():
    data = {
        p.stem: {k: r for k, r in read(p).items() if isinstance(r, dict)}
        for p in sorted((ROOT / "assess").glob("*.json"))
    }
    for f in sorted((ROOT / "focused-assess").glob("*.json")):
        if f.stem in FOCUSED:
            data[f.stem] = {k: r for k, r in read(f).items() if isinstance(r, dict)}
    return data


def select(seeds):
    manifest = read(ROOT / "pool.json")
    old = set().union(*(keys({"authors": x}) for x in manifest["prior"].values()))
    snap = seen()
    ids = set(snap["ids"])
    dois = set(snap["dois"])
    elected = {}
    candidates = roster()
    for s in seeds:
        a = manifest["seeds"][s]
        key = keys(a["article"])
        assert key and not key & old and s not in manifest["prior"] and s not in elected
        old.update(key)
        accepted = {}
        for p, r in candidates[s].items():
            if p in ids or p in seeds or r["doi"] in dois:
                continue
            ids.add(p)
            dois.add(r["doi"])
            accepted[p] = r
        assert 0 < len(accepted) <= 12, s
        elected[s] = {
            "accepted": accepted,
            "confirmed": a["findings"],
            "seed_sha": digest(seed_xml(s)),
        }
    return elected


def assets(job):
    import shutil

    s, p = job
    dest = ROOT / "papers" / s / p
    dest.mkdir(parents=True, exist_ok=True)
    if p == s:
        source = seed_xml(p)
        files = [
            source,
            source.with_suffix(".pdf"),
            *(source.parent / "figures").glob("*"),
        ]
        for file in files:
            if file.is_file():
                shutil.copyfile(file, dest / file.name)
        return
    for k, size in v.inventory(p).items():
        suffix = Path(k).suffix.lower()
        if k.endswith("/" + k.split("/")[0] + ".xml"):
            shutil.copyfile(ROOT / "xml" / Path(k).name, dest / Path(k).name)
        elif suffix in {
            ".jpg",
            ".jpeg",
            ".tif",
            ".tiff",
            ".png",
            ".webp",
            ".xlsx",
            ".csv",
            ".xls",
        } or k.endswith("/" + k.split("/")[0] + ".pdf"):
            v.w.download(dest, k, size)
    assert v.xml(s, p).with_suffix(".pdf").is_file()


def acquire(seeds):
    rows = select(seeds)
    with ThreadPoolExecutor(14) as pool:
        jobs = {}
        for s, row in rows.items():
            dest = ROOT / "selected" / f"{s}.json"
            if dest.exists():
                assert read(dest) == row
                continue
            jobs[s] = [pool.submit(assets, (s, p)) for p in [s, *row["accepted"]]]
        for s, tasks in jobs.items():
            for task in tasks:
                task.result()
            save(ROOT / "selected" / f"{s}.json", rows[s])
            print("ready", s, len(rows[s]["accepted"]))


def metrics_disagreement(figures, tables):
    from decimal import Decimal

    # Only flag unique metric values for subsequent endpoint review.
    pattern = re.compile(
        r"\b(R2|Q2|AUC|HR)\s*(?:=|:|of|was)\s*(\d*\.\d+)", re.IGNORECASE
    )

    def records(seq):
        out = {}
        for label, value in seq:
            value = unicodedata.normalize("NFKC", value)
            for m in pattern.finditer(value):
                out.setdefault(m[1].upper(), []).append((label, m[2], value[:500]))
        return out

    a, b = map(records, (figures, tables))
    return [
        {"metric": k, "figure": a[k][0], "table": b[k][0]}
        for k in sorted(a.keys() & b.keys())
        if len(a[k]) == len(b[k]) == 1
        and abs(Decimal(a[k][0][1]) - Decimal(b[k][0][1])) > Decimal("0.01")
    ]


def caption_metrics(tree):
    return metrics_disagreement(
        [(n.get("id"), plain(n.find("caption"))) for n in tree.iter("fig")],
        [(n.get("id"), plain(n)) for n in tree.iter("table-wrap")],
    )


def numeric(job):
    import pymupdf

    from tools.scanners import effect_ci_table_closure_scanner as ci
    from tools.scanners import grim_bhatia_davis_order_stats_scanner as grim
    from tools.scanners import pdf_vector_roc_km_scatter_closure_scanner as curves
    from tools.scanners import plot_vector_bar_scatter_clone_scanner as scatter

    s, p = job
    dst = ROOT / "numeric" / f"{p}.json"
    if dst.exists():
        return
    path = v.xml(s, p)
    tree = parse(path.read_bytes())
    result = h.engine.clinical(path)
    audit = ci.scan(tree)
    result["effects"] = audit.hits
    result["checks"].update(audit.checks)
    methods = grim.norm(
        " ".join(plain(n) for n in tree.xpath(".//body//p[not(ancestor::table-wrap)]"))
    )
    result["bounds"] = []
    for i, t in enumerate(tree.iter("table"), 1):
        wrap = next(t.iterancestors("table-wrap"), t)
        title = plain(wrap.find("caption"))
        table = [
            plain(wrap.find("label")) or str(i),
            wrap.get("id"),
            title,
            title + " " + plain(wrap.find("table-wrap-foot")),
            *ci.grid(t),
        ]
        result["bounds"].extend(
            grim.scan_table(table, methods, grim.age_bounds(methods), result["checks"])
        )
    pdf = path.with_suffix(".pdf")
    result["curves"] = curves.scan(pdf, path)
    with pymupdf.open(pdf) as doc:
        result["scatter"] = scatter.scan(doc)
    result["metrics"] = caption_metrics(tree)
    save(dst, result)
    print("numeric", p)


def references():
    from tools.scanners import retracted_evidence_meta_impact_scanner as ref

    index = ref.indexes()
    records = {}
    for s, p in v.papers():
        if s == p:
            continue
        refs = list(parse(v.xml(s, p).read_bytes()).iter("ref"))
        records[p] = {
            "count": len(refs),
            "hits": [m for r in refs if (m := ref.match(r, index))],
        }
    save(ROOT / "references.json", records)


FOCUS = {
    "2914702": '"Kang Chunsheng"[au] AND glioma AND Tianjin',
    "5527481": '("Liu Bo"[au] OR "Yang Yang"[au]) AND Guangzhou AND "Third Affiliated Hospital" AND (liver OR hepatocellular OR pancreas)',
    "6385235": '("Kang Jie"[au] OR "Li Jun"[au]) AND Shanghai AND ("Gongli Hospital" OR "Sixth People s Hospital") AND (colorectal OR gastric)',
    "6756236": '("Chen Daici"[au] OR "Yang Zihuan"[au] OR "Wang Lei"[au]) AND "Sixth Affiliated Hospital" AND Guangzhou AND colorectal',
    "4928661": '"Li Hui"[au] AND "Chao Yang Hospital" AND thoracic AND Beijing',
    "8006284": '"Zhu Jinshui"[au] AND Shanghai',
    "7295046": '("He Shanyang"[au] OR "Yao Shuzhong"[au]) AND Guangzhou',
    "8425448": '"Ma Wenbin"[au] AND Beijing AND neurosurgery',
    "7026152": '"Chen Zhong"[au] AND epilepsy AND Hangzhou',
    "7407427": '"Xu Jun"[au] AND "Peking Union" AND emergency',
    "4604731": '"Li Chun Sheng"[au] AND "Beijing" AND emergency',
    "11183070": '"Xu Bing He"[au] AND cancer',
    "3170614": '"Azoulay Elie"[au] AND intensive',
    "10937713": '"Arteaga Carlos"[au] AND breast',
    "7162891": '"Krystal John"[au] AND Yale',
    "8531398": '"Di Marzo Vincenzo"[au] AND (Naples OR CNR)',
    "3448670": '"Quan Zhiwei"[au] AND Shanghai',
}


def expand():
    snap = seen()
    excluded = set(snap["ids"])
    pool = read(ROOT / "pool.json")["seeds"]
    with ThreadPoolExecutor(9) as th:
        jobs = []
        for suffix, query in FOCUS.items():
            s = "PMC" + suffix
            if (ROOT / "selected" / f"{s}.json").exists():
                continue
            path = ROOT / "focused" / f"{s}.json"
            if not path.exists():
                q = query + " AND open access[filter]"
                result = eutils("esearch", term=q, retmax=500)["esearchresult"]
                ids = ["PMC" + k for k in result["idlist"] if "PMC" + k not in excluded]
                rec = {}
                for i in range(0, min(150, len(ids)), 75):
                    r = eutils("esummary", id=",".join(p[3:] for p in ids[i : i + 75]))[
                        "result"
                    ]
                    rec.update({"PMC" + k: r[k] for k in r["uids"]})
                save(path, {"query": q, "records": rec})
            records = read(path)["records"]
            print(s, len(records))
            if records:
                jobs.append(
                    th.submit(
                        assess,
                        s,
                        records,
                        pool[s]["article"],
                        set(snap["dois"]),
                        "focused-assess",
                    )
                )
        for job in jobs:
            job.result()


cv.setNumThreads(1)
BRIDGE = ROOT / "bridge"


def files(s):
    return [
        ix.Raster(p, str(f), digest(f))
        for p in h.engine.selected()[s]["accepted"]
        for f in v.images(v.xml(s, p).parent)
    ]


def prepare_query(s):
    out = BRIDGE / "labs" / f"{s}.json"
    if out.exists():
        return
    rasters = files(s)
    folder = BRIDGE / "features"
    folder.mkdir(parents=True, exist_ok=True)
    for r in rasters:
        ix.fields.v2.extract((r, folder))
    panels = [dict(vars(r), **u) for r in rasters for u in ix.panels_worker(vars(r))]
    save(out, {"files": [vars(r) for r in rasters], "panels": panels})
    print(s, len(rasters), len(panels))


def prep():
    v.batch(prepare_query, sorted(h.engine.selected()), 3)


FOCUSED = {
    "PMC" + s
    for s in [
        "2914702",
        "3170614",
        "4604731",
        "4928661",
        "5527481",
        "7295046",
        "8425448",
        "7407427",
        "11183070",
    ]
}


def seed_assets(s):
    dest = ROOT / "papers" / s / s
    for key, size in v.inventory(s).items():
        if Path(key).suffix.lower() in {
            ".jpg",
            ".jpeg",
            ".png",
            ".tif",
            ".tiff",
            ".webp",
        }:
            v.w.download(dest, key, size)

    print(s, len(list(v.images(dest))))


def repair():
    with ThreadPoolExecutor(10) as th:
        list(th.map(seed_assets, h.engine.selected()))


def pooled(s):
    from unittest.mock import patch

    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    # One neighbour graph per lab. Retain within-figure and within-paper edges.
    original = mm.scan

    def combined(groups, output):
        return original(list(itertools.chain.from_iterable(groups.values())), output)

    with (
        patch.object(mm, "scan", return_value=[]),
        patch.object(v.w, "visual_pairs", combined),
    ):
        h.images(s)


def pooled_scan():
    v.batch(pooled, sorted(h.engine.selected()), 7)


def project(training, query, tables=16):
    # W27 fits planes on a deterministic strided subsample. Give that same
    # slice to the fitter and only the new descriptors to the encoder.
    class View:
        def __len__(self):
            return len(query)

        def __getitem__(self, key):
            if key.step is not None:
                return training[:: max(1, len(training) // 50000)]
            return query[key]

    return ix.fields.v2.binary_index(View(), tables)


def mapped(name):
    return np.load(ix.OUT / (name + ".npy"), mmap_mode="r")


def validate_projection():
    d = mapped("desc")
    sample = np.arange(0, len(d), 10007)
    k, s = project(d, d[sample])
    equal = np.mean(s == mapped("sig")[sample])
    print("same signature", equal)
    for i in range(2):
        p = mapped(f"post{i}")
        codes = (k[i].astype(np.uint64) << 32) | sample.astype(np.uint64)
        print(
            "same bucket",
            np.mean(p[np.searchsorted(p, codes).clip(max=len(p) - 1)] == codes),
        )


def book_series(arr, keys):
    # Fingerprint 16-row blocks including two-decimal projections. Retain
    # offsets for vertical shifts and verify raw values before emitting a pair.
    result = []
    if arr.shape[0] < 16:
        return result
    selected = np.flatnonzero(np.isfinite(arr).sum(0) >= 16)
    x = arr[:, selected].T.copy()
    if not len(x):
        return result
    for precision in (8, 2):
        t = np.round(x, precision)
        w = np.lib.stride_tricks.sliding_window_view(t, 16, axis=1)
        valid = np.isfinite(t)
        runs = np.cumsum(valid, dtype=np.int32, axis=1)
        good = runs[:, 15:].copy()
        good[:, 1:] -= runs[:, :-16]
        u, vv = np.where(
            (good == 16)
            & (w[:, :, 0] != w[:, :, 1])
            & (w[:, :, 7] != w[:, :, 8])
            & (w[:, :, 14] != w[:, :, 15])
        )
        if not len(u):
            continue
        # Stable unsigned rolling mixture of full-precision IEEE words.
        words = t.view(np.uint64)
        sig = words[u, vv].copy()
        for j in range(1, 16):
            sig = (sig ^ words[u, vv + j]) * np.uint64(1099511628211)
        sort = np.argsort(sig, kind="stable")
        eq = np.where(np.diff(sig[sort]) == 0)[0]
        tested = set()
        for i in eq:
            a, b = sort[i : i + 2]
            left, right = u[a], u[b]
            if left == right or (left, right) in tested:
                continue
            l, r = vv[a], vv[b]
            if not np.array_equal(w[left, l], w[right, r]) or len(set(w[left, l])) < 12:
                continue
            if np.std(np.diff(w[left, l])) < 1e-7:
                continue
            tested.add((left, right))
            result.append(
                {
                    "kind": "block",
                    "precision": precision,
                    "a": [str(keys[selected[left]]), int(l)],
                    "b": [str(keys[selected[right]]), int(r)],
                }
            )
    return result


def book(path):
    import zipfile

    import pandas as pd

    from tools.scanners import ooxml_formula_hidden_forensics_scanner as formula
    from tools.scanners import workbook_recompute_audit_scanner as rec

    dest = ROOT / "books" / path.parent.name / (path.name + ".json")
    if dest.exists() and "error" not in read(dest):
        return
    result = {
        "path": str(path),
        "sha": digest(path),
        "sheets": [],
        "formula": [],
        "computed": [],
    }
    try:
        if path.suffix.lower() == ".csv":
            frames = [("csv", pd.read_csv(path, header=None, low_memory=False))]
        else:
            xls = pd.ExcelFile(path, engine="calamine")
            frames = ((n, xls.parse(n, header=None)) for n in xls.sheet_names)
        for name, frame in frames:
            if frame.empty:
                continue
            nums = frame.apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
            matches = book_series(nums, frame.columns)
            summaries = []
            for ri, row in enumerate(frame.head(12).values):
                for j, x in enumerate(row):
                    if (
                        str(x).strip().lower() not in ("mean", "average", "avg")
                        or j < 3
                    ):
                        continue
                    raw = nums[ri + 1 :, j - 3 : j]
                    avg = nums[ri + 1 :, j]
                    valid = np.isfinite(raw).all(1) & np.isfinite(avg)
                    diff = valid & (abs(raw.mean(1) - avg) > 0.011)
                    if valid.sum() >= 5 and 0 < diff.sum() < valid.sum() * 0.2:
                        summaries.append([ri, j, np.flatnonzero(diff).tolist()])
            result["sheets"].append(
                {
                    "name": name,
                    "shape": nums.shape,
                    "numeric": int(np.isfinite(nums).sum()),
                    "matches": matches,
                    "summaries": summaries,
                }
            )
        if path.read_bytes()[:2] == b"PK" and zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                result["formula_cells"] = sum(
                    len(re.findall(rb"<f(?: |>)", z.read(k)))
                    for k in z.namelist()
                    if k.startswith("xl/worksheets/sheet") and k.endswith(".xml")
                )
            if result["formula_cells"] or path.stat().st_size < 1200000:
                result["formula"] = formula.scan_book(path)
            if path.stat().st_size < 1200000:
                result["computed"] = rec.scan_book(path)
    except Exception as exc:  # noqa: BLE001 - retain per-workbook parser failures for the completeness check
        result["error"] = repr(exc)
    save(dest, result)
    print(path.name, result.get("error", "ok"))


def books():
    files = [
        p
        for p in (ROOT / "papers").glob("*/*/*")
        if p.suffix.lower() in {".csv", ".xls", ".xlsx"}
    ]
    v.batch(book, sorted(files, key=lambda p: -p.stat().st_size), 2)


def probe(keys, sigs, desc, post, history_sig, history_desc):
    # Exact 24-bit keys. Exclude stop buckets before any pixel reads.
    order = np.argsort(keys)
    lo = (keys[order].astype(np.uint64) >> 1) << 33
    left = np.searchsorted(post, lo)
    size = np.searchsorted(post, lo + (1 << 33)) - left
    size[size > 12] = 0
    q = np.repeat(order, size)
    pos = np.repeat(left - np.cumsum(size) + size, size) + np.arange(len(q))
    packed = post[pos]
    ids = np.uint32(packed)
    flip = ((np.uint32(packed >> 32) ^ keys[q]) & 1).astype(bool)
    z = history_sig[ids]
    keep = np.bitwise_count(sigs[q] ^ np.where(flip, (z << 32) | (z >> 32), z)) <= 17
    q, ids, flip = q[keep], ids[keep], flip[keep]
    if not len(q):
        return np.empty(0, np.uint64)
    d = desc[q]
    if flip.any():
        d[flip] = ix.fields.v1.reflected(d[flip])
    delta = np.float32(d) - history_desc[ids]
    good = np.einsum("ij,ij->i", delta, delta) < (255 * 0.285) ** 2
    return ((q.astype(np.uint64) << 32) | (ids.astype(np.uint64) << 1) | flip)[good]


def field_query(files):
    cache = BRIDGE / "features"
    old = [ix.Raster(**r) for r in read(ix.OUT / "files.json")]
    train = mapped("desc")
    sig = mapped("sig")
    owner = mapped("owner")
    xy = mapped("xy")
    projected = []
    for r in files:
        a, d = ix.fields.v2.indexed((r, cache))
        # Spatially balanced RootSIFT order from v4.
        projected.append((a[:800], d[:800]))
    pos = np.vstack([a for a, d in projected])
    desc = np.vstack([d for a, d in projected])
    owners = np.repeat(np.arange(len(files)), [len(a) for a, d in projected])
    del projected
    print("queries", len(desc), flush=True)
    keys, sigs = project(train, desc)
    hits = []
    for i, k in enumerate(keys):
        post = mapped("post" + str(i))
        hit = probe(k, sigs, desc, post, sig, train)
        hits.append(hit)
        print(i, len(hit))
    matches = np.unique(np.concatenate(hits))
    q = np.uint32(matches >> 32)
    j = np.uint32(matches) >> 1
    good = np.bincount(q)[q] <= 8
    q, j = q[good], j[good]
    ids, rev = np.unique(j, return_inverse=True)
    codes = (
        (q.astype(np.uint64) << 32)
        | ((len(desc) + rev.astype(np.uint64)) << 1)
        | (matches[good] & 1)
    )
    tasks = ix.fields.v2.vote(
        codes,
        np.vstack([pos, xy[ids]]),
        np.r_[owners, owner[ids] + len(files)],
        files + old,
    )
    print("tasks", len(tasks))
    result = []
    for a, b, flip, l, r in tasks:
        target = old[b - len(files)]
        # Recompute original keypoints only in our output folder.
        ix.fields.v2.extract((target, cache))
        result.extend(
            ix.fields.registered((files[a], target, flip, l, r, cache, BRIDGE))
        )
    return {
        "figures": len(old),
        "queries": len(files),
        "points": len(desc),
        "votes": len(codes),
        "tasks": len(tasks),
        "hits": result,
    }


def bridge_rows():
    labs = [read(p) for p in sorted((BRIDGE / "labs").glob("*.json"))]
    assert len(labs) == 35
    return [ix.Raster(**f) for lab in labs for f in lab["files"]], [
        p for lab in labs for p in lab["panels"]
    ]


def fields():
    save(BRIDGE / "fields.json", field_query(bridge_rows()[0]))


def flow_partition(job):
    batch, new = job
    from functools import lru_cache

    from tools.scanners.within_panel_clonestamp_blot_splice_scanner import (
        read as decode,
    )

    old = read(ix.OUT / "panels.json")

    @lru_cache(16)
    def image(path, sha, size):
        im = decode({"path": path, "sha": sha})
        if tuple(im.shape[:2]) != size:
            im = cv.resize(im, size[::-1], interpolation=cv.INTER_AREA)
        return im

    def cloud(p):
        im = image(p["path"], p["sha"], tuple(p["size"]))
        x, y, w, h = p["box"]
        return ix.events(im[y : y + h, x : x + w])

    @lru_cache(2048)
    def target(j):
        return cloud(old[j])

    data = mapped("X3/spatial")
    spectrum = mapped("X3/spectrum")
    hits = []
    for start in range(0, len(new), 96):
        clouds = [cloud(p) for p in new[start : start + 96]]
        for mode in range(4):
            oriented = [
                tuple(np.ascontiguousarray(ix.blot.film.orient(x, mode)) for x in pair)
                for pair in clouds
            ]
            spatial = np.stack([ix.flow.descriptor(x) for x, _ in oriented]) @ data.T
            spec = np.stack([ix.spectrum(x) for x, _ in oriented]) @ spectrum.T
            for i, sim in enumerate(spatial):
                targets = set(np.argpartition(sim, -8)[-8:]) | set(
                    np.argpartition(spec[i], -8)[-8:]
                )
                for j in sorted(targets):
                    if sim[j] < 0.71 and spec[i, j] < 0.60:
                        continue
                    test = target(j)
                    a, b = [
                        ix.flow.high(ix.flow.resize(k[0], 56))
                        for k in (oriented[i], test)
                    ]
                    if (
                        cv.minMaxLoc(
                            cv.matchTemplate(
                                cv.copyMakeBorder(b, 6, 6, 6, 6, cv.BORDER_CONSTANT),
                                a,
                                cv.TM_CCOEFF_NORMED,
                            )
                        )[1]
                        < 0.5
                    ):
                        continue
                    result = ix.compare_events(oriented[i], test)
                    if result:
                        hit, x, y = result
                        ix.zoom(
                            BRIDGE / "overlays" / f"event{batch}-{len(hits)}.png", x, y
                        )
                        hits.append(
                            dict(papers=[new[start + i], old[j]], mode=mode, **hit)
                        )
        print("panels", batch, start)
    return {"panels": len(old), "queries": len(new), "hits": hits}


def flow_query(new):
    with ProcessPoolExecutor(5) as pool:
        chunks = list(pool.map(flow_partition, [(k, new[k::5]) for k in range(5)]))
    return {
        "panels": chunks[0]["panels"],
        "queries": sum(x["queries"] for x in chunks),
        "hits": [h for x in chunks for h in x["hits"]],
    }


def blot_query(new):
    film = ix.blot.film
    old = film.load(ix.OUT / "X2")

    def windows(items):
        return [a for i, s in enumerate(items) for a in film.windows(i, s)]

    anchors = windows(old)
    query = windows(new)
    base = mapped("X2/descriptors")
    assert len(base) == len(anchors)
    d = np.stack(
        [ix.blot.describe(new[a.index].pixels[:, a.left : a.right]) for a in query]
    )
    cv.setRNGSeed(28)
    index = cv.flann_Index(base, {"algorithm": 1, "trees": 4})
    hits = []
    for mode in range(4):
        ids, dist = index.knnSearch(ix.blot.keys(d, mode), 12, params={"checks": 96})
        for k, l in zip(*np.where(dist <= 0.13)):
            a, b = query[k], anchors[ids[k, l]]
            if not 0.71 <= a.width / b.width <= 1.41:
                continue
            s, t = new[a.index], old[b.index]
            if not film.plausible(
                film.texture(s.pixels), film.texture(t.pixels), a, b, mode
            ):
                continue
            hit = ix.blot.register(s, t, a, b, mode)
            if (
                hit
                and hit["grain_ncc"] >= 0.65
                and hit["detail_ncc"] >= 0.53
                and hit["hp_ncc"] >= 0.80
            ):
                ix.zoom(
                    BRIDGE / "overlays" / f"blot{len(hits)}.png",
                    *film.aligned(s, t, hit),
                )
                hits.append(
                    dict(
                        papers=[
                            {
                                "paper": r.paper,
                                "path": r.path,
                                "box": film.original_box(r, hit, i == 0),
                            }
                            for i, r in enumerate([s, t])
                        ],
                        **hit,
                    )
                )
        print("blot", mode, len(hits))
    return {"strips": len(old), "queries": len(new), "hits": hits}


def other_indices():
    files, panels = bridge_rows()
    save(
        BRIDGE / "blot.json",
        blot_query([s for f in files for s in ix.blot.read(vars(f))]),
    )
    save(BRIDGE / "flow.json", flow_query(panels))


def clean(value):
    return re.sub(
        r"[\s\u200b]",
        "",
        unicodedata.normalize("NFKC", value).translate(str.maketrans("–−‐", "---")),
    )


def table_proof(p):
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    path = next((ROOT / "papers").glob(f"*/{p}/PMC*.xml"))
    result = read(ROOT / "numeric" / (p + ".json"))
    figures = []
    reports = []
    folder = ROOT / "verification" / p
    folder.mkdir(exist_ok=True, parents=True)
    with pymupdf.open(path.with_suffix(".pdf")) as doc:
        for i, row in enumerate(
            result["regression"] + result["effects"] + result["bounds"]
        ):
            src = row.get("source", row)
            if not isinstance(src, dict) or "cells" not in src:
                continue
            cells = src["cells"]
            tokens = [n for c in cells[1:] for n in re.findall(r"\d+(?:\.\d+)?", c)]
            if not tokens:
                continue
            anchors = sorted(tokens, key=len, reverse=True)
            best = None
            for pg in doc:
                for box in pg.search_for(
                    "cholangitis" if "cholangitis" in cells[0] else anchors[0]
                ):
                    clip = pymupdf.Rect(0, box.y0 - 17, pg.rect.width, box.y1 + 17)
                    text = pg.get_text(clip=clip)
                    coverage = sum(t in clean(text) for t in tokens)
                    if best is None or coverage > best[0]:
                        best = (coverage, pg.number, clip, text)
            if best is None:
                print(p, i, "unlocated")
                continue
            count, page, clip, text = best
            pix = doc[page].get_pixmap(matrix=pymupdf.Matrix(1.55, 1.55), clip=clip)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            pair = Image.new("RGB", (im.width + 390, max(116, im.height + 34)), "white")
            pair.paste(im, (390, 25))
            draw = ImageDraw.Draw(pair)
            import textwrap

            draw.text(
                (6, 3),
                f"{p} JATS  {src.get('label', src.get('table'))}, row {src.get('row')}",
                fill="#074167",
                font=ImageFont.load_default(15),
            )
            draw.text(
                (405, 3),
                f"Published PDF p. {page + 1}",
                fill="#074167",
                font=ImageFont.load_default(15),
            )
            draw.multiline_text(
                (6, 25),
                textwrap.fill(" | ".join(cells), 48),
                fill="black",
                font=ImageFont.load_default(13),
            )
            pair.save(folder / f"row-{i}.png")
            figures.append(pair)
            reports.append(
                {
                    "index": i,
                    "xml": row,
                    "page": page + 1,
                    "clip": list(clip),
                    "pdf_text": text,
                    "matched": count,
                    "total": len(tokens),
                }
            )
            print(p, i, count, len(tokens), page + 1)
    if reports:
        save(
            folder / "checks.json",
            {
                "xml": str(path),
                "xml_sha": digest(path),
                "pdf_sha": digest(path.with_suffix(".pdf")),
                "rows": reports,
            },
        )
    return figures


def proof_sheet():
    from PIL import Image

    images = []
    for f in sorted((ROOT / "numeric").glob("*.json")):
        r = read(f)
        if r["regression"] or r["effects"] or r["bounds"]:
            images.extend(table_proof(f.stem))
    for start in range(0, len(images), 10):
        group = images[start : start + 10]
        sheet = Image.new(
            "RGB",
            (max(im.width for im in group), sum(im.height for im in group)),
            "white",
        )
        y = 0
        for im in group:
            sheet.paste(im, (0, y))
            y += im.height
        sheet.save(ROOT / f"tables{start}.png")


def notices():
    from lxml import etree

    pmids = {}
    for s, p in v.papers():
        if s == p:
            continue
        tree = parse(v.xml(s, p).read_bytes())
        k = tree.findtext('front/article-meta/article-id[@pub-id-type="pmid"]')
        if k:
            pmids[k] = p
    records = {}
    for i in range(0, len(pmids), 65):
        path = ROOT / "pubmed" / f"{i}.xml"
        path.parent.mkdir(exist_ok=True)
        if not path.exists():
            time.sleep(0.5)
            path.write_bytes(
                get(
                    v.EUTIL + "efetch.fcgi",
                    {
                        "db": "pubmed",
                        "id": ",".join(list(pmids)[i : i + 65]),
                        "retmode": "xml",
                    },
                )
            )
        for item in parse(path.read_bytes()).iter("PubmedArticle"):
            p = pmids[item.findtext("MedlineCitation/PMID")]
            records[p] = {
                "types": [plain(x) for x in item.iter("PublicationType")],
                "updates": [
                    etree.tostring(x, encoding="unicode")
                    for x in item.iter("CommentsCorrections")
                    if x.get("RefType") not in {"CommentIn", "CommentOn", "Cites"}
                ],
            }
    save(ROOT / "notices.json", records)
    print(len(records), {p: r for p, r in records.items() if r["updates"]})


def normalize_extensions():
    from PIL import Image

    for f in (ROOT / "papers").glob("*/*/*"):
        if f.suffix.lower() not in (".tif", ".tiff"):
            continue
        with Image.open(f) as im:
            if im.format == "JPEG":
                f.rename(f.with_suffix(".jpg"))


def hp(a, b):
    def high(x):
        x = np.float32(x)
        return x - cv.GaussianBlur(x, (0, 0), 1.5)

    return float(np.corrcoef(high(a).ravel(), high(b).ravel())[0, 1])


def scatter_proof():
    import pymupdf
    from python_calamine import CalamineWorkbook
    from scipy.optimize import linear_sum_assignment
    from scipy.spatial.distance import cdist

    p = "PMC9044631"
    folder = ROOT / "verification" / p
    folder.mkdir(exist_ok=True, parents=True)
    path = v.xml("PMC7396941", p)
    pdf = path.with_suffix(".pdf")
    jpeg = path.parent / "gr5.jpg"
    book = path.parent / "mmc5.xlsx"
    raw = (
        CalamineWorkbook.from_path(str(book))
        .get_sheet_by_name("LTNP vs STNP")
        .to_python()
    )
    image = cv.imread(str(jpeg))
    with pymupdf.open(pdf) as doc:
        pg = doc[12]
        pix = pg.get_pixmap(
            matrix=pymupdf.Matrix(4, 4), clip=pymupdf.Rect(55, 595, 534, 716)
        )
        render = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)[
            :, :, ::-1
        ]
        points = [
            (np.array(r["rect"]).reshape(2, 2).mean(0), r["fill"][0] > 0.8)
            for r in pg.get_drawings()
            if r["fill"]
            and max(r["fill"]) - min(r["fill"]) > 0.4
            and 1.72 < r["rect"].width < 1.8
            and 615 < r["rect"].y0 < 692
        ]
    cv.imwrite(
        str(folder / "figure5H.png"),
        np.vstack(
            [cv.resize(image[755:], (pix.width, round(171 * pix.width / 730))), render]
        ),
    )
    rows = []
    base = None
    for i, k in enumerate([56, 88, 26, 28, 30]):
        row = raw[k - 1]
        a, b = [np.asarray(z, float) for z in (row[9:39], row[39:])]
        assert abs(a.mean() - row[7]) < 1e-6 and abs(b.mean() - row[8]) < 1e-6
        x = round(52 + 134.4 * i)
        pic = image[808:909, x : x + 85]
        left = 94 + 87.172 * i
        u = round((left - 55) * 4)
        pic2 = render[116:395, u : u + 245]
        clouds = [
            np.array(
                [pt for pt, pink in points if pink == col and left < pt[0] < left + 63]
            )
            for col in [False, True]
        ]
        assert list(map(len, clouds)) == [33, 30]
        if base is None:
            base = clouds, pic, pic2
        distances = []
        for c, ref in zip(clouds, base[0]):
            d = cdist(c - c.mean(0), ref - ref.mean(0))
            distances.append(float(d[linear_sum_assignment(d)].max()))
        rows.append(
            {
                "row": k,
                "name": row[1],
                "means_LTNP_STNP": [a.mean(), b.mean()],
                "p_value": row[6],
                "pdf_points": [c.tolist() for c in clouds],
                "max_residual_pt": distances,
                "jpeg_hp": hp(pic, base[1]),
                "pdf_hp": hp(pic2, base[2]),
            }
        )
    save(
        folder / "checks.json",
        {
            "rows": rows,
            "page": 13,
            "sheet": "LTNP vs STNP",
            "sources": {str(f): digest(f) for f in (pdf, jpeg, path, book)},
        },
    )
    print([{k: v for k, v in r.items() if k != "pdf_points"} for r in rows])


def gallery():
    from PIL import Image, ImageDraw

    rows = []
    for f in sorted((ROOT / "visual").glob("*.json")):
        for i, r in enumerate(read(f)["hits"]):
            if r["scope"] == "seed_only":
                continue
            if r["detector"] == "FACS_F1" and not r["distinctive"]:
                continue
            rows.append((f.stem + " " + str(i), r))
    for group in range(0, len(rows), 32):
        img = Image.new("RGB", (1200, 8 * 164), "white")
        draw = ImageDraw.Draw(img)
        for i, (key, r) in enumerate(rows[group : group + 32]):
            x, y = (i % 4) * 300, (i // 4) * 164
            draw.text(
                (x, y),
                key + " " + Path(r["source"]).parent.name + " " + r["detector"],
                fill="black",
            )
            for j, k in enumerate(("source", "target")):
                with Image.open(r[k]) as im:
                    box = r["boxes"][j] if "boxes" in r else r["panels"][j]["box"]
                    a, b, w, height = box
                    area = im.crop(
                        (max(0, a - 40), max(0, b - 40), a + w + 40, b + height + 40)
                    )
                    area.thumbnail((146, 142))
                    img.paste(area, (x + j * 149, y + 17))
        img.save(ROOT / f"gallery{group}.jpg", quality=92)


def age_proof():
    import pymupdf

    p = "PMC5968471"
    x = v.xml("PMC4742206", p)
    folder = ROOT / "verification" / p
    folder.mkdir(exist_ok=True, parents=True)
    paths = [x.parent / f"12967_2018_1512_Fig{i}_HTML.jpg" for i in (2, 3)]
    jpegs = [cv.imread(str(y)) for y in paths]
    pdf = x.with_suffix(".pdf")
    with pymupdf.open(pdf) as doc:
        originals = [
            cv.imdecode(
                np.frombuffer(doc.extract_image(ref)["image"], np.uint8),
                cv.IMREAD_COLOR,
            )
            for ref in (134, 140)
        ]
    sheets = []
    results = []
    for source, pair in [("PMC", jpegs), ("PDF", originals)]:
        a, b = [
            cv.resize(im, (j.shape[1], j.shape[0]), interpolation=cv.INTER_AREA)
            for im, j in zip(pair, jpegs)
        ]
        sheets.append(np.hstack([a[:122], b[:122]]))
        for i, j in [(0, 1), (1, 0)]:
            left = a[31:115, 197 + 147 * i : 327 + 147 * i]
            right = b[27:145, 230 + 182 * j : 406 + 182 * j]
            scores = []
            for width in range(156, 165):
                scaled = cv.resize(
                    left, (width, round(width * 84 / 130)), interpolation=cv.INTER_CUBIC
                )
                _, score, _, (u, t) = cv.minMaxLoc(
                    cv.matchTemplate(right, scaled, cv.TM_CCOEFF_NORMED)
                )
                target = right[t : t + scaled.shape[0], u : u + width]
                scores.append((hp(scaled, target), score, u, t, width, scaled, target))
            z, raw, u, t, width, scaled, target = max(scores, key=lambda x: x[0])
            results.append(
                {
                    "format": source,
                    "fig2_week": i + 2,
                    "fig3_week": j + 2,
                    "hp": z,
                    "raw": raw,
                    "offset": [u, t],
                    "width": width,
                }
            )
            sheets.append(
                cv.resize(
                    np.hstack(
                        [
                            scaled,
                            target,
                            cv.convertScaleAbs(cv.absdiff(scaled, target), alpha=4),
                        ]
                    ),
                    (1594, 320),
                )
            )
    cv.imwrite(str(folder / "age.png"), np.vstack(sheets))
    save(
        folder / "checks.json",
        {
            "rows": results,
            "refs": [134, 140],
            "pages": [5, 6],
            "sources": {str(f): digest(f) for f in [x, pdf, *paths]},
        },
    )
    print(results)


def within(job):
    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    s, p = job
    dst = ROOT / "intra" / f"{p}.json"
    if dst.exists():
        return
    caps = ix.flow.captions(parse(v.xml(s, p).read_bytes()))
    figures = [
        mm.Figure(str(f), cv.imread(str(f)), caps.get(f.stem, ""))
        for f in v.images(v.xml(s, p).parent)
    ]
    folder = ROOT / "overlays" / s / p / "intra"
    folder.mkdir(exist_ok=True, parents=True)
    hits = mm.scan(figures, folder)
    save(dst, {"figures": len(figures), "hits": hits})
    print(p, len(hits))


def within_all():
    v.batch(within, [(s, p) for s, p in v.papers() if s != p], 5)


def band_review():
    import pymupdf

    p = "PMC12153368"
    x = v.xml("PMC7735421", p)
    with pymupdf.open(x.with_suffix(".pdf")) as d:
        im = cv.imdecode(np.frombuffer(d.extract_image(94)["image"], np.uint8), 0)
    a = im[930:965, 235:273]
    b = im[925:970, 340:390][:, ::-1]
    _, score, _, (u, w) = cv.minMaxLoc(cv.matchTemplate(b, a, cv.TM_CCOEFF_NORMED))
    b = b[w : w + a.shape[0], u : u + a.shape[1]]
    ix.zoom(ROOT / "band.png", a, b)
    save(ROOT / "band.json", {"paper": p, "pdf_hp": hp(a, b), "raw": score})


# Retain contradictions in the publication. These decisions concern reporting,
# not intent. A shared illustrative control alone is insufficient for a lead.
DECISIONS = {
    "PMC9044631": (
        "scatter_workbook",
        "Fig 5H repeats both dot clouds (33 STNP and 30 LTNP) across five differently named miRNAs. After translation all points agree within 0.0014 PDF pt. The PMC JPEG agrees. The mmc5 LTNP vs STNP sheet has five different mean pairs and the opposite direction for miR-574-5p.",
    ),
    "PMC5968471": (
        "age_label_reversal",
        "Figures 2a and 3a interchange the two-week and three-week WT dorsal photographs. Shared WT controls could explain reuse but not the reciprocal age labels. Both alignments have high-pass ZNCC above 0.92 in the JPEGs and 0.93 in the PDF.",
    ),
    "PMC7851498": (
        "logistic_beta_or",
        "Table 2 defines β as a regression coefficient. Eight multivariable logistic rows disagree with OR = exp(β) even allowing display rounding. CCL18 β 4.87 implies approximately 130.32 while OR is 1.34. Check predictor scaling and model provenance.",
    ),
    "PMC6998390": (
        "effect_ci",
        "Table 2 reports IDH1 mutant versus wild-type univariate HR 0.108 outside 0.602–1.176. The interval includes 1 despite reported P < 0.001. Check the original model output.",
    ),
    "PMC6825973": (
        "effect_ci",
        "Stage IV White OR 2.21 exceeds 1.21–1.71 in Table 2. In Table 3 the Other subgroup HR 2.39 exceeds 2.22–2.27 for Not Recommended. Both formats contain both discrepancies.",
    ),
    "PMC7877064": (
        "table_percent",
        "Table 1 has four contradictory percentages across total and training columns. For example 251/372 is 67.47% versus printed 37.1% and Child-Pugh A 103/186 is 55.38% versus 3.76%.",
    ),
    "PMC9448699": (
        "table_partition",
        "Table 1 divides 14 patients into 6 survivors and 8 non-survivors. Acute kidney injury totals 10 versus 3 + 8. Acute cholangitis or pancreatitis totals 2 versus 1 + 0.",
    ),
    "PMC7523862": (
        "pooled_means",
        "Tables 1 and 2 show four pooled means incompatible with the stated groups of 79 and 70. Onset to discharge implies 20.853 days versus 21.61. Check for unreported denominator changes.",
    ),
    "PMC13128850": (
        "pooled_means",
        "Table 1 BMI means of 27.1 and 18.9 in two groups of 100 imply a pooled mean of 23.0, incompatible with 22.5 after rounding.",
    ),
    "PMC11983890": (
        "pooled_means",
        "Table 1 operation duration for 25 VTE and 216 non-VTE cases implies a pooled 128.31 from 152.6 and 125.5. The reported 128.7 is outside rounding bounds under the printed denominators.",
    ),
}


def arithmetic(row):
    from decimal import Decimal
    from fractions import Fraction as F

    def bounds(token):
        val = F(token)
        half = F(1, 2 * 10 ** len(str(token).partition(".")[2]))
        return val - half, val + half

    proof = row["proof"]
    rule = row["rule"]
    if rule == "E1.containment":
        (a, b), (c, _d), (_e, f) = map(bounds, proof["display"])
        assert b < c or a > f
        return [str(a), str(b), str(c), str(f)]
    if rule == "E2.mean":
        n, u, w = proof["sizes"]
        assert u + w == n
        obs, left, right = [
            bounds(c.split("±")[0].strip()) for c in row["source"]["cells"][1:4]
        ]
        lo, hi = [(u * x + w * y) / n for x, y in zip(left, right)]
        assert hi < obs[0] or lo > obs[1]
        return list(map(str, [lo, hi, *obs]))
    if rule == "R1a":
        beta, ratio = row["cells"][5:7]
        lo, hi = [
            (Decimal(k.numerator) / Decimal(k.denominator)).exp() for k in bounds(beta)
        ]
        a, b = bounds(ratio.split()[0])
        assert F(lo) > b or F(hi) < a
        return list(map(str, [lo, hi, a, b]))
    if rule in {"R2a", "E2.count"}:
        total, x, y = [int(c.split()[0]) for c in row.get("source", row)["cells"][1:4]]
        assert total != x + y
        return [total, x + y]
    if rule == "R2b.percent":
        a, b = map(F, proof["display"])
        percent = F(100 * proof["count"], proof["N"])
        assert not a <= percent <= b
        return list(map(str, [percent, a, b]))
    raise ValueError(rule)


def verify(p):
    kind, summary = DECISIONS[p]
    folder = ROOT / "verification" / p
    checks = read(folder / "checks.json")
    assert not read(ROOT / "notices.json")[p]["updates"]
    if kind == "scatter_workbook":
        assert len(checks["rows"]) == 5 and all(
            max(r["max_residual_pt"]) < 0.0014 and min(r["pdf_hp"], r["jpeg_hp"]) > 0.85
            for r in checks["rows"]
        )
        assert len({tuple(r["means_LTNP_STNP"]) for r in checks["rows"]}) == 5
    elif kind == "age_label_reversal":
        assert {
            (r["format"], r["fig2_week"], r["fig3_week"])
            for r in checks["rows"]
            if r["hp"] > 0.92
        } == {(k, i, j) for k in ["PMC", "PDF"] for i, j in [(2, 3), (3, 2)]}
    else:
        path = Path(checks["xml"])
        assert (
            digest(path) == checks["xml_sha"]
            and digest(path.with_suffix(".pdf")) == checks["pdf_sha"]
        )
        for r in checks["rows"]:
            assert r["matched"] == r["total"] > 0
            r["recomputed"] = arithmetic(r["xml"])
    for path, sha in checks.get("sources", {}).items():
        assert digest(Path(path)) == sha
    return {"paper": p, "detector": kind, "summary": summary, "proof": checks}


def verify_all():
    age_proof()
    scatter_proof()
    for p in DECISIONS:
        if p not in ("PMC9044631", "PMC5968471"):
            table_proof(p)
        info = verify(p)
        save(ROOT / "verification" / p / "evidence.json", info)


def workbook_context():
    from python_calamine import CalamineWorkbook

    report = []
    for f in sorted((ROOT / "books").glob("*/*.json")):
        b = read(f)
        if not any(k["matches"] for k in b["sheets"]):
            continue
        wb = CalamineWorkbook.from_path(b["path"])
        for sheet in b["sheets"]:
            if not sheet["matches"]:
                continue
            raw = wb.get_sheet_by_name(sheet["name"]).to_python()
            for match in sheet["matches"]:
                row = {"path": b["path"], "sheet": sheet["name"], "match": match}
                for key in ("a", "b"):
                    col, start = match[key]
                    j = int(col)
                    row[key] = [
                        str(r[j])[:75]
                        for r in raw[:start]
                        if j < len(r) and isinstance(r[j], str) and r[j]
                    ][-2:]
                report.append(row)
    save(ROOT / "book_context.json", report)


NAME = "contagion_portfolio_hunter_v5_w28"
IDEAS = [
    (
        "Jitter and source-matrix reconciliation",
        "Pair grouped scatter panels by axis range and color. Assign translated centroids one-to-one in both arms and verify against named spreadsheet means. Exclude repeated reference groups.",
    ),
    (
        "Reciprocal age swaps in shared controls",
        "Find paired matches between longitudinal control grids, then test for a nonidentity permutation of printed ages across dorsal and ventral views. Suppress identical ages and documented insets.",
    ),
    (
        "Regression coefficient scale audit",
        "Intersect rounding intervals for log(OR)/beta across rows and check stated scaling, signs, and intercept separately. Prioritize tables incompatible with even one shared rescaling.",
    ),
]


def papers():
    return {
        p: r for lab in h.engine.selected().values() for p, r in lab["accepted"].items()
    }


def summarize():
    ids = papers()
    seeds = read(ROOT / "seeds.json")
    assert len(seeds) == 35 and len(ids) == 364
    visual = [read(ROOT / "visual" / f"{s}.json") for s in seeds]
    numeric_rows = [read(ROOT / "numeric" / f"{p}.json") for p in ids]
    intra = [read(ROOT / "intra" / f"{p}.json") for p in ids]
    clones = [r for p in ids for r in read(ROOT / "clone" / f"{p}.json").values()]
    books = [read(f) for f in sorted((ROOT / "books").glob("*/*.json"))]
    assert len(books) == 131 and not any(x.get("error") for x in books)
    bridge = {k: read(BRIDGE / f"{k}.json") for k in ["fields", "blot", "flow"]}
    refs = read(ROOT / "references.json")
    assert set(refs) == set(ids) == set(read(ROOT / "notices.json"))
    figures = sum(r["figures"] for r in intra)
    assert figures == len(clones) == bridge["fields"]["queries"]
    selected = [r["link"]["candidate_author"] for r in ids.values()]
    proposals = Counter()
    for r in numeric_rows:
        for k in (
            "effects",
            "regression",
            "bounds",
            "metrics",
            "diagnostic",
            "scatter",
        ):
            proposals[k] += len(r[k])
        proposals["curves"] += len(r["curves"]["hits"])
        proposals["calibration"] += sum(bool(x.get("review")) for x in r["calibration"])
        proposals["supplement"] += len(r["supplement"]["hits"])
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
        "prior_seeds": 90,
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
    dirs = {
        "selected",
        "numeric",
        "papers",
        "intra",
        "visual",
        "clone",
        "books",
        "verification",
        "overlays",
        "pubmed",
        "crossref",
        "focused-assess",
        "assess",
    }
    names = {
        "seeds.json",
        "pool.json",
        "excluded.json",
        "notices.json",
        "references.json",
        "book_context.json",
        "decisions.json",
    }
    return {
        str(p.relative_to(ROOT)): digest(p)
        for p in sorted(ROOT.rglob("*"))
        if p.is_file()
        and (
            p.relative_to(ROOT).parts[0] in dirs
            or (p.parent == ROOT and p.name in names)
            or (p.parent == BRIDGE and p.suffix == ".json")
        )
    }


def check_identity():
    rows = select(read(ROOT / "seeds.json"))
    assert rows == h.engine.selected()
    for s, lab in rows.items():
        for p, r in lab["accepted"].items():
            path = v.xml(s, p)
            assert digest(path) == digest(ROOT / "xml" / path.name)
            with path.with_suffix(".pdf").open("rb") as pdf:
                assert pdf.read(4) == b"%PDF"
            assert (
                caption_metrics(parse(path.read_bytes()))
                == read(ROOT / "numeric" / f"{p}.json")["metrics"]
            )
            proof = h.engine.corroborate(
                {"doi": r["doi"], "links": [r["link"]]},
                read(ROOT / "crossref" / f"{p}.json"),
            )
            assert proof and proof["link"] == r["link"]


def replay():
    check_identity()
    assert read(ROOT / "manifest.json") == manifest()
    assert summarize() == read(ROOT / "metrics.json")
    for p in DECISIONS:
        assert verify(p) == read(ROOT / "verification" / p / "evidence.json")
    train = mapped("desc")
    sample = np.arange(0, len(train), 10007)
    _, sig = project(train, train[sample])
    assert np.array_equal(sig, mapped("sig")[sample])
    return {
        "artifacts": len(read(ROOT / "manifest.json")),
        "papers": len(papers()),
        "verified": len(DECISIONS),
        "projection_sample": len(sample),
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
                "35 disjoint confirmed High/Critical lab seeds, 364 previously unseen PMC OA coauthored papers. Counts exclude seed papers from yield.",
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
                "review": str(ROOT / "decisions.json"),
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
    print(receipt)


def main():
    import argparse

    stages = {
        "discover": discover,
        "assess": assess_all,
        "expand": expand,
        "fetch": lambda: acquire(read(ROOT / "seeds.json")),
        "seed-images": repair,
        "extensions": normalize_extensions,
        "numeric": lambda: v.batch(
            numeric, [(s, p) for s, p in v.papers() if s != p], 2
        ),
        "references": references,
        "notices": notices,
        "books": books,
        "context": workbook_context,
        "pooled": pooled_scan,
        "within": within_all,
        "prep": prep,
        "fields": fields,
        "other": other_indices,
        "tables": proof_sheet,
        "verify": verify_all,
        "freeze": freeze,
        "replay": replay,
        "register": register,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=stages)
    if not __debug__:
        parser.error("Audit checks require assertions")
    result = stages[parser.parse_args().stage]()
    if result is not None:
        print(result)


if __name__ == "__main__":
    main()
