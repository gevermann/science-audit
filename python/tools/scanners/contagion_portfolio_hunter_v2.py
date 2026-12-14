"""Wave 25 portfolio audit. Offline selection and scanning after acquisition.
Run with python -m tools.scanners.contagion_portfolio_hunter_v2 STAGE.
"""

import itertools
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from tools.scanners import contagion_portfolio_hunter as w
from tools.scanners.contagion_portfolio_hunter import (
    digest,
    extract,
    fullnames,
    get,
    norm,
    parse,
    read,
    save,
    seed_xml,
    seniors,
)

ROOT = Path("data/sweeps/contagion_portfolio_v2_w25")
CANDIDATES = {
    "PMC" + s: c
    for s, c in (
        x.split(":")
        for x in [
            "6706417:bucheon",
            "10758601:guiyang",
            "5463062:wenzhou",
            "5767073:nanjing",
            "9014619:zhengzhou",
            "5059856:guangzhou",
            "6997171:shenyang",
            "5386557:chongqing",
            "6765052:beijing",
            "11685769:purdue",
            "6994569:shanghai",
            "6169013:wuhan",
            "5689614:wuhan",
            "4694875:xian",
            "5024114:shanghai",
            "4029244:kaifeng",
            "12537914:pittsburgh",
            "8425448:beijing",
            "12333307:luzhou",
            "5716366:guangzhou",
            "10761715:changchun",
            "6441201:nanjing",
            "6954236:zurich",
            "5067669:nanjing",
            "5354751:chongqing",
            "7611962:jerusalem",
            "13852242:jinan",
            "12700423:tabriz",
            "11283519:washington",
            "10552216:shiraz",
            "5498914:liverpool",
            "8967875:suzhou",
        ]
    )
}
CITIES = sorted(
    set(CANDIDATES.values()) | {"xi an", "lanzhou", "west lafayette", "seoul"}
)
EUTIL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def search():
    for s, city in CANDIDATES.items():
        path = ROOT / "search" / f"{s}.json"
        if not path.exists():
            seed = extract(seed_xml(s).read_bytes(), CITIES)
            clauses = []
            for a in seniors(seed):
                geo = {
                    "xian": '"Xi an" OR Xian OR Jiaotong',
                    "beijing": "Beijing OR Lanzhou",
                    "bucheon": "Bucheon OR Seoul",
                }.get(city, city)
                terms = {
                    a["given"],
                    a["given"].replace("-", ""),
                    a["given"].replace("-", " "),
                }
                names = " OR ".join(f'"{a["family"]} {t}"[au]' for t in sorted(terms))
                clauses.append(f"(({names}) AND ({geo}))")
            query = "(" + " OR ".join(clauses) + ") AND open access[filter]"
            time.sleep(0.42)
            data = json.loads(
                get(
                    EUTIL + "esearch.fcgi",
                    {"db": "pmc", "term": query, "retmode": "json", "retmax": 500},
                )
            )
            save(path, {"query": query, "result": data["esearchresult"]})
        print(s, read(path)["result"]["count"])


def snapshot():
    dest = ROOT / "seen.json"
    if not dest.exists():
        old = set(w.SEEDS)
        for s in w.SEEDS:
            old.update(w.members(s))
        seen = set(old)
        dois = set()
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            for table, field in [
                ("papers", "id"),
                ("papers", "pmcid"),
                ("mission_queue", "pmcid"),
                ("scanner_hits", "paper_id"),
            ]:
                for pid, doi in db.execute(f"select {field},doi from {table}"):
                    seen.update(re.findall(r"PMC\d+", str(pid).upper()))
                    if doi:
                        dois.add(doi.lower())
            for table in ["findings", "scanner_hits"]:
                for (row,) in db.execute("select evidence_json from " + table):
                    seen.update(re.findall(r"PMC\d+", str(row).upper()))
            highs = {
                s: [
                    r[0]
                    for r in db.execute(
                        """select f.id from findings f join reviews r
            on r.id=(select max(id) from reviews where finding_id=f.id)
            where f.status='confirmed' and r.final_severity in ('critical','high')
            and f.paper_id=? order by f.id""",
                        (s,),
                    )
                ]
                for s in CANDIDATES
            }
        with sqlite3.connect(
            "file:data/corpus_cache/manifest.db?mode=ro", uri=True
        ) as db:
            seen.update(p for (p,) in db.execute("select pmcid from papers"))
        for p in Path("data").rglob("*.xml"):
            if ROOT not in p.parents:
                seen.update(re.findall(r"PMC\d+", str(p).upper()))
        save(
            dest,
            {
                "w21": sorted(old),
                "seen": sorted(seen),
                "dois": sorted(dois),
                "confirmed": highs,
            },
        )
    return read(dest)


def pool(s, seen):
    return [
        "PMC" + x
        for x in read(ROOT / "search" / f"{s}.json")["result"]["idlist"]
        if "PMC" + x not in seen
    ]


def summaries():
    seen = set(snapshot()["seen"])
    for s in CANDIDATES:
        path = ROOT / "summary" / f"{s}.json"
        if path.exists():
            continue
        rows = {}
        ids = pool(s, seen)
        for i in range(0, len(ids), 75):
            time.sleep(0.45)
            data = json.loads(
                get(
                    EUTIL + "esummary.fcgi",
                    {
                        "db": "pmc",
                        "id": ",".join(x[3:] for x in ids[i : i + 75]),
                        "retmode": "json",
                    },
                )
            )["result"]
            rows.update({"PMC" + k: data[k] for k in data["uids"]})
        save(path, rows)
        print(s, len(rows))


def inventory(pid):
    dst = ROOT / "lists" / f"{pid}.json"
    if not dst.exists():
        doc = parse(get(w.S3, {"list-type": 2, "prefix": pid + "."}))
        if doc.findtext("{*}IsTruncated") == "true":
            raise ValueError("truncated")
        items = {
            c.findtext("{*}Key"): int(c.findtext("{*}Size"))
            for c in doc.findall("{*}Contents")
        }
        versions = [
            int(k.split("/")[0].split(".")[1])
            for k in items
            if k.endswith("/" + k.split("/")[0] + ".xml")
        ]
        save(
            dst,
            {
                k: v
                for k, v in items.items()
                if k.startswith(f"{pid}.{max(versions, default=0)}/")
            },
        )
    return read(dst)


def jats(pid):
    files = inventory(pid)
    for k, v in files.items():
        if k.endswith("/" + k.split("/")[0] + ".xml"):
            path = w.download(ROOT / "xml", k, v)
            record = extract(path.read_bytes(), CITIES)
            if record["pmcid"].removeprefix("PMC") != pid[3:]:
                raise ValueError("id")
            return record
    raise ValueError("missing XML")


def rank(seed, summary):
    def initials(a):
        return norm(a["family"]) + " " + "".join(x[0] for x in norm(a["given"]).split())

    co = {initials(a) for a in seed["authors"] if a not in seniors(seed)}
    senior = {initials(a) for a in seniors(seed)}

    def key(pid):
        r = summary[pid]
        names = [norm(a["name"]) for a in r.get("authors", [])]
        return (
            -len(co.intersection(names)),
            not bool(senior.intersection(names[-2:])),
            abs(int(pid[3:]) - int(seed["pmcid"].removeprefix("PMC"))),
            pid,
        )

    return sorted(summary, key=key)


def identify(seed, p):
    for article in (seed, p):
        for author in article["authors"]:
            for aff in author["aff"]:
                hospital = "first affiliated hospital of wenzhou medical university"
                if hospital in norm(aff["raw"]):
                    aff["org"] = [hospital]
                    aff["city"] = ["wenzhou"]
    links, _ = w.identify(seed, p)
    valid = []
    for link in links:
        a, b = link["seed_author"], link["candidate_author"]
        if a["family"].casefold() != b["family"].casefold():
            continue
        common = set()
        for x, y in itertools.product(a["aff"], b["aff"]):
            if not set(x["org"]).intersection(y["org"]):
                continue
            common.update(set(x["departments"]) & set(y["departments"]))
        co = link["coauthors"]
        if (
            link["basis"] == "orcid"
            or (link["city_org"] and (co or common))
            or (
                len(co) >= 2
                and any(
                    set(x["org"]) & set(y["org"]) for x in a["aff"] for y in b["aff"]
                )
            )
        ):
            valid.append(dict(link, departments=sorted(common)))
    return sorted(valid, key=lambda r: (r["basis"] != "orcid", -len(r["coauthors"])))


def assess(s):
    seed = extract(seed_xml(s).read_bytes(), CITIES)
    summary = read(ROOT / "summary" / f"{s}.json")
    results = {}
    for pid in rank(seed, summary):
        if sum(bool(x.get("links")) for x in results.values()) >= 13:
            break
        try:
            p = jats(pid)
            links = identify(seed, p)
            ids = {a["idtype"]: a["value"] for a in summary[pid].get("articleids", [])}
            if (
                p["kind"] != "research-article"
                or not p["doi"]
                or ids.get("doi", "").lower() != p["doi"]
                or not any(
                    k.endswith("/" + k.split("/")[0] + ".pdf") for k in inventory(pid)
                )
            ):
                results[pid] = {"reason": "type, DOI or PDF"}
            else:
                results[pid] = {"links": links, "doi": p["doi"], "title": p["title"]}
        except (ValueError, OSError, KeyError) as exc:
            results[pid] = {"error": str(exc)}
        if len(results) >= 65:
            break
    save(ROOT / "assess" / f"{s}.json", results)
    print(
        s,
        len(results),
        sum(bool(x.get("links")) for x in results.values()),
        sum("error" in x for x in results.values()),
    )


def preflight():
    with ThreadPoolExecutor(12) as threads:
        list(threads.map(assess, CANDIDATES))


SEEDS = [
    "PMC" + n
    for n in [
        "6706417",
        "5463062",
        "9014619",
        "5059856",
        "6997171",
        "5386557",
        "6765052",
        "11685769",
        "6994569",
        "6169013",
        "5689614",
        "4694875",
        "5024114",
        "4029244",
        "5716366",
        "6441201",
        "5067669",
        "5354751",
        "6954236",
        "10552216",
    ]
]


def choose():
    snap = snapshot()
    seen = set(snap["seen"])
    dois = set(snap["dois"])
    all_seeds = {s: extract(seed_xml(s).read_bytes(), CITIES) for s in SEEDS + w.SEEDS}
    assert len(all_seeds) == 35 and all(snap["confirmed"][s] for s in SEEDS)
    for a, b in itertools.permutations(all_seeds.values(), 2):
        assert not {x["name"] for x in seniors(a)} & fullnames(b)
        assert not {x["orcid"] for x in seniors(a) if x["orcid"]} & {
            x["orcid"] for x in b["authors"]
        }
        assert len(fullnames(a) & fullnames(b)) < 2
    selected = {}
    for s in SEEDS:
        rows = read(ROOT / "assess" / f"{s}.json")
        seed = all_seeds[s]
        accepted = {}
        excluded = {}
        for pid in rank(seed, read(ROOT / "summary" / f"{s}.json")):
            if pid not in rows:
                continue
            if not rows[pid].get("links"):
                excluded[pid] = rows[pid].get("reason", "identity")
                continue
            p = jats(pid)
            links = identify(seed, p)
            assert links
            if p["doi"] in dois or pid in seen:
                excluded[pid] = "seen"
            elif any(
                any(
                    a["name"] in fullnames(p)
                    or a["orcid"]
                    and a["orcid"] in {b["orcid"] for b in p["authors"]}
                    for a in seniors(other)
                )
                for k, other in all_seeds.items()
                if k != s
            ):
                excluded[pid] = "overlap"
            elif parse(next((ROOT / "xml").glob(pid + ".*.xml")).read_bytes()).xpath(
                './/related-article[contains(@related-article-type,"retract")]'
            ):
                excluded[pid] = "retracted"
            elif len(accepted) >= 11:
                excluded[pid] = "cap"
            else:
                accepted[pid] = {
                    "doi": p["doi"],
                    "title": p["title"],
                    "links": links,
                    "tier": links[0]["basis"],
                }
                seen.add(pid)
                dois.add(p["doi"])
        selected[s] = {
            "accepted": accepted,
            "excluded": excluded,
            "confirmed": snap["confirmed"][s],
            "seed_sha": digest(seed_xml(s)),
        }
    return selected


def cohort():
    return read(ROOT / "cohort.json")


def papers():
    return [(s, p) for s, row in cohort().items() for p in [s, *row["accepted"]]]


def assets(job):
    s, p = job
    dest = ROOT / "papers" / s / p
    for k, v in inventory(p).items():
        if k.lower().endswith(
            (
                ".jpg",
                ".jpeg",
                ".png",
                ".webp",
                ".xlsx",
                ".csv",
                ".tsv",
                ".xml",
                ".tif",
                ".tiff",
            )
        ) or k.endswith("/" + k.split("/")[0] + ".pdf"):
            w.download(dest, k, v)
    return p


def acquire():
    if not (ROOT / "cohort.json").exists():
        save(ROOT / "cohort.json", choose())
    with ThreadPoolExecutor(14) as pool:
        for p in pool.map(assets, papers()):
            print(p)


def crossref():
    for s, pid in papers():
        dst = ROOT / "crossref" / f"{pid}.json"
        if dst.exists() and "error" not in read(dst):
            continue
        doi = jats(pid)["doi"]
        time.sleep(1.05)
        try:
            data = json.loads(
                get("https://api.crossref.org/works/" + quote(doi, safe="/"))
            )["message"]
            if data["DOI"].lower() != doi:
                raise ValueError("DOI")
            save(
                dst,
                {
                    k: data.get(k)
                    for k in (
                        "DOI",
                        "author",
                        "relation",
                        "update-to",
                        "updated-by",
                        "is-referenced-by-count",
                        "title",
                        "indexed",
                    )
                },
            )
        except (OSError, ValueError, KeyError) as e:
            save(dst, {"error": str(e)})
        print(pid)


def exact_windows(strips, previous=(), folder=None):
    """Compare every window pair in tiles, independent of nearest-neighbour rank."""
    import numpy as np

    from tools.scanners import blot_cross_corpus_v3_scanner as blot

    anchors = [a for i, s in enumerate(strips) for a in blot.film.windows(i, s)]
    if not anchors:
        return
    d = np.stack(
        [blot.describe(strips[a.index].pixels[:, a.left : a.right]) for a in anchors]
    )
    for mode in range(4):
        q = blot.keys(d, mode)
        for start in range(0, len(q), 256):
            sim = q[start : start + 256] @ d[start:].T
            for i, j in zip(*np.where(np.triu(sim >= 0.845, 1))):
                yield anchors[start + i], anchors[start + j], mode


def blots(strips, out=None):
    from unittest.mock import patch

    from tools.scanners import blot_cross_corpus_v3_scanner as blot

    # Scoped to one portfolio worker. Retain the v3 registration and rendering.
    with patch.object(blot, "proposals", exact_windows):
        return w.blot_pairs(strips, None, out)


def flows(panels, out):
    from tools.scanners import facs_corpus_forensics_scanner as f

    hits = w.flow_pairs(panels, None, out)
    for h in hits:
        _, u, v = f.verify(*[f.cloud(f.crop(q), q["cue"]) for q in h["panels"]])
        h["texture"] = f.texture(u, v)
        h["distinctive"] = f.distinctive(h, h["texture"])
    return hits


def images(folder):
    import cv2 as cv
    import numpy as np
    from PIL import Image

    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            yield path
        if path.suffix.lower() in {".tiff", ".tif"}:
            with Image.open(path) as im:
                for page in range(im.n_frames):
                    im.seek(page)
                    target = ROOT / "previews" / folder.name / f"{path.name}.{page}.png"
                    target.parent.mkdir(exist_ok=True, parents=True)
                    view = im.convert("RGB")
                    view.thumbnail((1800, 1800))
                    if not cv.imwrite(str(target), np.asarray(view)[:, :, ::-1]):
                        raise OSError(target)
                    yield target


def visual(s):
    import cv2 as cv

    from tools.scanners import blot_cross_corpus_v3_scanner as blot
    from tools.scanners import facs_corpus_forensics_scanner as f
    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    cv.setNumThreads(1)
    dst = ROOT / "visual" / f"{s}.json"
    if dst.exists():
        return
    start = time.monotonic()
    out = ROOT / "overlays" / s
    groups = {}
    strips = []
    panels = []
    hits = []
    for pid in [s, *cohort()[s]["accepted"]]:
        folder = ROOT / "papers" / s / pid
        caps = f.captions(parse(next(folder.glob("PMC*.xml")).read_bytes()))
        figures = []
        for p in images(folder):
            im = cv.imread(str(p))
            caption = caps.get(p.stem, "")
            figures.append(mm.Figure(str(p), im, caption))
            strips.extend(blot.film.extract(im, pid, str(p)))
            found = f.image_job(
                {"pmc": pid, "path": str(p), "cue": bool(f.CUE.search(caption))}
            )
            if isinstance(found, str):
                raise TypeError(found)
            panels.extend(found)
        groups[pid] = figures
        (out / pid).mkdir(parents=True, exist_ok=True)
        hits.extend(mm.scan(figures, out / pid))
    print(s, "within", len(hits), len(strips), len(panels), flush=True)
    hits.extend(blots(strips, out))
    hits.extend(flows(panels, out))
    print(s, "visual", len(hits), flush=True)
    hits.extend(w.visual_pairs(groups, out))
    for h in hits:
        h["scope"] = w.scope(s, *(Path(h[k]).parent.name for k in ("source", "target")))
        h["sha"] = digest(Path(h["overlay"]))
    save(
        dst,
        {
            "seed": s,
            "pairs": list(itertools.combinations(groups, 2)),
            "figures": {k: len(v) for k, v in groups.items()},
            "strips": len(strips),
            "panels": len(panels),
            "hits": hits,
        },
    )
    print(s, "complete", len(hits), round(time.monotonic() - start, 2), flush=True)


def batch(fn, jobs, n):
    from concurrent.futures import ProcessPoolExecutor, as_completed

    with ProcessPoolExecutor(n) as pool:
        jobs = [pool.submit(fn, j) for j in jobs]
        for job in as_completed(jobs):
            job.result()


def scan():
    batch(visual, SEEDS, 8)


def xml(s, p):
    return next((ROOT / "papers" / s / p).glob("PMC*.xml"))


def pdf_scan(job):
    from tools.scanners import facs_corpus_forensics_scanner as facs
    from tools.scanners import pdf_bar_forest_delivery_forensics_scanner as pdf

    pdf.cv.setNumThreads(1)
    s, p = job
    path = xml(s, p)
    dst = ROOT / "pdf" / f"{p}.json"
    if dst.exists():
        return
    pdf.OUT = ROOT / "pdf"
    (pdf.OUT / "geometry").mkdir(exist_ok=True, parents=True)
    file = path.with_suffix(".pdf")
    row = {"pid": p, "paths": [str(file)]}
    key = digest(file)
    pdf.extract((key, row))
    record = pdf.analyze((key, row))
    images = {
        f.stem: f
        for f in path.parent.iterdir()
        if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
    }
    assets = []
    for label, name in pdf.graphics(parse(path.read_bytes())):
        im = images.get(Path(name).stem)
        if im:
            assets.append(
                {"label": label, "image": str(im), "xml": str(path), "sha": digest(im)}
            )
    pairs = pdf.delivery_job((key, row, assets))
    record["delivery"] = pairs["pairs"]
    record["hits"].extend(pdf.review_pairs(("w25", pairs, str(file))))
    record["facs"] = []
    for item in [path] + [
        f for f in sorted(path.parent.iterdir()) if f.suffix.lower() == ".xlsx"
    ]:
        hits, error = facs.text_job(
            {"kind": item.suffix.lower()[1:], "path": str(item)}
        )
        if error:
            raise ValueError(item, error)
        record["facs"].extend(hits)
    save(dst, record)
    print(p, len(assets), len(pairs["pairs"]), len(record["hits"]), len(record["facs"]))


def labels():
    """Count publication-label discrepancies, retaining only hashes and paper IDs."""
    from collections import Counter

    from tools.scanners import corpus_gencode_seek_blastn_v2_scanner as g

    hashes = {p.name: digest(p) for p in (g.FASTA, g.HGNC, g.INDEX)}
    assert hashes == read(g.INDEX.with_suffix(".json"))["sha256"]
    symbols = g.Registry()
    entries = [
        c
        for s, p in papers()
        for c in g.extract(p, parse(xml(s, p).read_bytes()), symbols)
    ]
    with g.INDEX.open() as f:
        exact, reference = g.match(entries, f)
    found = g.classify(entries, exact, reference, symbols)
    records = {}
    for s, row in cohort().items():
        ids = [s, *row["accepted"]]
        subset = [h for h in found if h["paper"] in ids]
        records[s] = {
            "entries": {p: sum(e.paper == p for e in entries) for p in ids},
            "shared": g.shared(subset),
            "flags": [
                {
                    "pid": h["paper"],
                    "reason": h["reason"],
                    "hashes": [c["sha256"] for c in h["claims"]],
                }
                for h in subset
            ],
        }
    save(
        ROOT / "labels.json",
        {
            "reference": hashes,
            "portfolios": records,
            "counts": Counter(h["reason"] for h in found),
        },
    )


def sources(s):
    return sorted(
        p
        for p in (ROOT / "papers" / s).glob("*/*")
        if p.suffix.lower() in {".xlsx", ".csv", ".tsv"}
    )


def signal(path):
    dst = ROOT / "signals" / path.parent.name / (path.name + ".json")
    if not dst.exists():
        record = w.signal_screen(path)
        save(dst, record)
        print(path.name, len(record["series"]), len(record["hits"]))


def signals():
    batch(
        signal,
        sorted(
            [p for s in SEEDS for p in sources(s) if p.suffix.lower() == ".xlsx"],
            key=lambda p: -p.stat().st_size,
        ),
        2,
    )


def article_features(tree, pid):
    from tools.scanners import crosspaper_tabhash_v2_ethics_scanner as tab

    m = tree.find("front/article-meta")
    return tab.features(
        tree,
        {
            "id": pid,
            "doi": m.findtext('article-id[@pub-id-type="doi"]', "").lower(),
            "pmid": m.findtext('article-id[@pub-id-type="pmid"]', ""),
            "kind": tree.get("article-type", ""),
        },
    )


def table_pairs(records):
    from tools.scanners import crosspaper_tabhash_v2_ethics_scanner as tab

    contexts = {}
    for a, b in itertools.combinations(records, 2):
        contexts[a + "-" + b] = tab.shared(records[a], records[b])
    tables = [
        (pid, i, tab.measurements(t)[0])
        for pid, row in records.items()
        for i, t in enumerate(row["tables"])
    ]
    hits = []
    for (a, i, x), (b, j, y) in itertools.combinations_with_replacement(tables, 2):
        for mode, matched in tab.compare(x, y, a == b, a == b and i == j):
            hits.append(
                {
                    "a": a,
                    "b": b,
                    "i": i,
                    "j": j,
                    "mode": mode,
                    "matched": matched,
                    "shared": contexts.get(a + "-" + b),
                }
            )
    return {
        "contexts": contexts,
        "tables": len(tables),
        "cells": sum(len(x) for _, _, x in tables),
        "hits": hits,
    }


def tables():
    for s, row in cohort().items():
        records = {
            p: article_features(parse(xml(s, p).read_bytes()), p)
            for p in [s, *row["accepted"]]
        }
        result = table_pairs(records)
        save(ROOT / "tables" / f"{s}.json", result)
        print(s, result["tables"], len(result["hits"]))


def series(path):
    import csv
    from collections import Counter
    from dataclasses import replace

    import numpy as np
    from openpyxl.utils import get_column_letter

    from tools.scanners import signal_clone_scanner as sc

    if path.suffix.lower() == ".xlsx":
        for m, y in sc.measurements(path, Counter()):
            yield replace(m, paper=path.parent.name), y
    else:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(
                stream, delimiter="," if path.suffix.lower() == ".csv" else "\t"
            )
            for j, col in enumerate(itertools.zip_longest(*rows, fillvalue="")):
                values = []
                for i, cell in enumerate((*col, "")):
                    try:
                        num = float(cell)
                        if np.isfinite(num):
                            values.append(num)
                            continue
                    except ValueError:
                        pass
                    if len(values) >= 8 and len(set(values)) >= 6:
                        yield (
                            sc.Series(
                                path.parent.name,
                                path.name,
                                get_column_letter(j + 1),
                                i - len(values) + 1,
                                col[0],
                                len(values),
                                len(set(values)),
                            ),
                            np.asarray(values),
                        )
                    values = []


def blocks(s):

    from tools.scanners import signal_clone_scanner as sc

    files = sources(s)
    rows = [(p, m, y) for p in files for m, y in series(p)]
    ys = [y for p, m, y in rows]
    index = sc.index_book(ys)
    index.sort(order="hash", kind="stable")
    hits = []
    for i, j, hit in sc.block_matches(index, ys, [m for p, m, y in rows]):
        if rows[i][0] == rows[j][0] and rows[i][0].suffix.lower() == ".xlsx":
            continue
        for k, t in enumerate((i, j), 1):
            p, m, _ = rows[t]
            hit[str(k)] = [str(p), m.ref(hit["start" + str(k)], hit["n"])]
        hits.append(hit)
    save(
        ROOT / "blocks" / f"{s}.json",
        {
            "files": [str(p) for p in files],
            "series": len(rows),
            "windows": len(index),
            "hits": hits,
        },
    )
    print(s, len(rows), len(hits))


def contacts():
    from PIL import Image, ImageDraw

    for file in sorted((ROOT / "visual").glob("*.json")):
        rows = read(file)["hits"]
        for offset in range(0, len(rows), 12):
            subset = rows[offset : offset + 12]
            path = ROOT / "review" / f"{file.stem}-{offset}.png"
            if path.exists():
                continue
            path.parent.mkdir(exist_ok=True)
            image = Image.new(
                "RGB",
                (420 * min(3, len(subset)), 320 * ((len(subset) + 2) // 3)),
                "white",
            )
            draw = ImageDraw.Draw(image)
            for j, h in enumerate(subset):
                x, y = j % 3 * 420, j // 3 * 320
                pair = " / ".join(Path(h[k]).parent.name for k in ["source", "target"])
                draw.text(
                    (x + 5, y + 3), f"{offset + j} {h['detector']} {pair}", fill="black"
                )
                with Image.open(h["overlay"]) as view:
                    view.thumbnail((415, 294))
                    image.paste(view, (x, y + 22))
            image.save(path)
            print(path)


def notices(pid):
    tree = parse(next((ROOT / "xml").glob(pid + ".*.xml")).read_bytes())
    folder = ROOT / "verification" / pid
    folder.mkdir(exist_ok=True, parents=True)
    pmid = tree.findtext('front/article-meta/article-id[@pub-id-type="pmid"]')
    path = folder / "pubmed.xml"
    if not path.exists():
        time.sleep(0.42)
        path.write_bytes(
            get(EUTIL + "efetch.fcgi", {"db": "pubmed", "id": pmid, "retmode": "xml"})
        )
    root = parse(path.read_bytes())
    assert root.findtext(".//MedlineCitation/PMID") == pmid
    cr = read(ROOT / "crossref" / f"{pid}.json")
    return {
        "pmid": pmid,
        "pubmed": [
            (x.get("RefType"), w.plain(x)) for x in root.iter("CommentsCorrections")
        ],
        "types": [w.plain(x) for x in root.iter("PublicationType")],
        "related": [dict(x.attrib) for x in tree.iter("related-article")],
        "crossref": {k: cr[k] for k in ["relation", "update-to", "updated-by"]},
    }


def lipid():
    import openpyxl
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    s, p = "PMC11685769", "PMC13862624"
    dest = ROOT / "verification" / p
    context = notices(p)
    path = xml(s, p)
    book = next(path.parent.glob("*MOESM3*.xlsx"))
    names = ["PC+SM", "FFA + LMIs (no int std)", "AC (no int std)"]
    wb = openpyxl.load_workbook(book, read_only=True, data_only=False)
    sheets = [list(wb[n].values) for n in names]
    points = []
    for i in range(42):
        rows = [105 + i, (14 if i < 14 else 20) + i, (72 if i < 14 else 133) + i]
        values = [a[r - 1] for a, r in zip(sheets, rows)]
        assert len({row[11:13] for row in values}) == 1
        for k, row in enumerate(values):
            maximum = max(row[2:10])
            assert (abs(row[11] - maximum) < 1e-5) == (k == 0)
            points.append(
                {
                    "sheet": names[k],
                    "row": rows[k],
                    "label": row[0],
                    "samples": row[2:10],
                    "blank": row[10],
                    "reported": row[11:13],
                    "maximum": maximum,
                    "ratio": maximum / row[10],
                }
            )
    wb.close()
    for key, size in inventory(p).items():
        if "MOESM" in key and key.endswith(".pdf"):
            w.download(dest, key, size)
    documents = [
        path.with_suffix(".pdf"),
        next(dest.glob("*MOESM2*.pdf")),
        next(dest.glob("*MOESM1*.pdf")),
    ]
    for file, n, label in zip(
        documents, [15, 1, 4], ["methods", "description", "supplement"]
    ):
        with pymupdf.open(file) as doc:
            doc[n - 1].get_pixmap(matrix=pymupdf.Matrix(1.6, 1.6)).save(
                dest / f"{label}.png"
            )
    image = Image.new("RGB", (1440, 1050), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("DejaVuSansMono.ttf", 14)
    for k, name in enumerate(names):
        x = k * 480 + 5
        draw.text((x, 6), name, fill="black", font=font)
        draw.text(
            (x, 32),
            "Row     L (max)    max C:J    M     max C:J / K",
            fill="black",
            font=font,
        )
        for j, pt in enumerate(points[k::3]):
            text = f"{pt['row']:3}   {pt['reported'][0]:10.4f} {pt['maximum']:10.4f}   {pt['reported'][1]:.1f}     {pt['ratio']:.5f}"
            draw.text(
                (x, 60 + j * 23),
                text,
                font=font,
                fill="#ad2512" if k and pt["ratio"] >= 1.3 else "#143c60",
            )
    image.save(dest / "comparison.png")
    save(
        dest / "evidence.json",
        {
            "notices": context,
            "rows": points,
            "hashes": {q.name: digest(q) for q in [book, path, *documents]},
            "above": [
                t for t in points if t["sheet"] != names[0] and t["ratio"] >= 1.3
            ],
        },
    )
    print(context)


def pdf_raster(s, p, page, xref):
    import cv2 as cv
    import numpy as np
    import pymupdf

    dest = ROOT / "verification" / p
    dest.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(xml(s, p).with_suffix(".pdf")) as doc:
        pg = doc[page - 1]
        assert xref in [x[0] for x in pg.get_images()]
        pg.get_pixmap(matrix=pymupdf.Matrix(1.65, 1.65)).save(dest / f"page-{page}.png")
        data = doc.extract_image(xref)["image"]
        arr = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_COLOR)
        cv.imwrite(str(dest / f"x-{xref}.png"), arr)
        return arr


def compare_views(s, i, refs):
    import cv2 as cv
    import numpy as np

    cv.setNumThreads(1)
    h = read(ROOT / "visual" / f"{s}.json")["hits"][i]
    boxes = h["boxes"] if "boxes" in h else [p["box"] for p in h["panels"]]
    dest = ROOT / "verification" / Path(h["source"]).parent.name
    views = []
    for key, box, (page, xref) in zip(("source", "target"), boxes, refs):
        path = Path(h[key])
        jpg = cv.imread(str(path))
        pid = path.parent.name
        pdf = pdf_raster(s, pid, page, xref)
        pair = []
        for arr in [jpg, pdf]:
            x, y, wid, ht = np.rint(
                np.array(box)
                * np.tile(np.array(arr.shape[1::-1]) / jpg.shape[1::-1], 2)
            ).astype(int)
            crop = arr[y : y + ht, x : x + wid]
            pair.append(cv.resize(crop, (340, round(340 * ht / wid))))
        views.append(pair)
    size = min(x.shape[0] for pair in views for x in pair)
    panel = np.vstack([np.hstack([views[k][j][:size] for k in (0, 1)]) for j in (0, 1)])
    cv.imwrite(str(dest / f"compare-{i}.png"), panel)
    save(
        dest / f"check-{i}.json",
        {"hit": h, "pages": refs, "notices": notices(dest.name)},
    )


def inspect():
    compare_views("PMC11685769", 4, [(24, 129), (7, 19)])
    compare_views("PMC5059856", 6, [(5, 51), (7, 93)])
    compare_views("PMC6994569", 0, [(9, 288)] * 2)
    compare_views("PMC6765052", 13, [(3, 8), (4, 12)])
    compare_views("PMC5067669", 7, [(6, 152)] * 2)
    compare_views("PMC5689614", 2, [(8, 121)] * 2)
    compare_views("PMC6441201", 1, [(6, 82)] * 2)
    compare_views("PMC6441201", 2, [(10, 214)] * 2)
    compare_views("PMC4029244", 11, [(6, 40), (8, 62)])
    compare_views("PMC5716366", 1, [(5, 121)] * 2)


def independent_table_matches(records):
    return [h for h in table_pairs(records)["hits"] if not h["shared"]]


def experimental_context(first, second):
    """Use on the matched panels' labels after review, never on mixed-figure prose."""
    return not any(
        re.search(
            r"\b(schematic|workflow|diagram|illustration|shared control|same field|merged channel)\b",
            label,
            re.IGNORECASE,
        )
        for label in (first, second)
    )


def repeat_image(i, page, xref, seed="PMC5689614"):
    import cv2 as cv

    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    cv.setNumThreads(1)
    h = read(ROOT / "visual" / f"{seed}.json")["hits"][i]
    jpg = Path(h["source"])
    p = jpg.parent.name
    dest = ROOT / "verification" / p
    record = {
        "notices": notices(p),
        "jpeg": digest(jpg),
        "pdf": digest(xml(seed, p).with_suffix(".pdf")),
        "page": page,
        "xref": xref,
    }
    for label, image in [
        ("JPEG", cv.imread(str(jpg))),
        ("PDF", pdf_raster(seed, p, page, xref)),
    ]:
        folder = dest / label
        folder.mkdir(exist_ok=True)
        hits = mm.scan([mm.Figure(label, image)], folder)
        record[label] = hits
        print(p, label, image.shape, [(h["boxes"], h["ncc"]) for h in hits])
    save(dest / "evidence.json", record)
    print(record["notices"])


def band_verify(s, i, refs):
    import cv2 as cv
    import numpy as np

    cv.setNumThreads(1)
    h = read(ROOT / "visual" / f"{s}.json")["hits"][i]
    pid = Path(h["source"]).parent.name
    dest = ROOT / "verification" / pid
    record = {
        "hit": h,
        "notices": notices(pid),
        "pdf": digest(xml(s, pid).with_suffix(".pdf")),
        "references": refs,
    }
    for label in ("JPEG", "PDF"):
        crops = []
        for key, box, (page, xref) in zip(("source", "target"), h["boxes"], refs):
            path = Path(h[key])
            jpg = cv.imread(str(path))
            arr = jpg if label == "JPEG" else pdf_raster(s, pid, page, xref)
            x, y, width, height = np.rint(
                np.array(box)
                * np.tile(np.array(arr.shape[1::-1]) / jpg.shape[1::-1], 2)
            ).astype(int)
            crops.append(
                cv.cvtColor(arr[y : y + height, x : x + width], cv.COLOR_BGR2GRAY)
            )
        a, b = crops
        if h["transform"] == "horizontal":
            a = cv.flip(a, 1)
        if h["transform"] == "180":
            a = cv.flip(a, -1)
        a = cv.resize(a, b.shape[::-1], interpolation=cv.INTER_CUBIC)
        _, mat = cv.findTransformECC(
            b,
            a,
            np.eye(2, 3, dtype="float32"),
            cv.MOTION_AFFINE,
            (cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 150, 1e-6),
        )
        u = cv.warpAffine(
            a, mat, b.shape[::-1], flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP
        )
        mask = cv.warpAffine(
            np.ones_like(a),
            mat,
            b.shape[::-1],
            flags=cv.INTER_NEAREST | cv.WARP_INVERSE_MAP,
        )
        valid = cv.erode(
            mask, np.ones((7, 7), "uint8"), borderType=cv.BORDER_CONSTANT, borderValue=0
        ).astype(bool)

        def hp(x):
            f = x.astype("float32")
            return f - cv.GaussianBlur(f, (0, 0), 1.15)

        def corr(a, b, mask=valid):
            return float(np.corrcoef(a[mask], b[mask])[0, 1])

        high = hp(u)
        target = hp(b)
        background = (
            valid
            & (b > np.percentile(b[valid], 55))
            & (u > np.percentile(u[valid], 55))
        )
        controls = [corr(high, np.roll(target, k, 1)) for k in (-11, -7, -4, 4, 7, 11)]
        record[label] = {
            "shape": b.shape,
            "matrix": mat.tolist(),
            "pixels": int(valid.sum()),
            "ncc": corr(u, b),
            "high": corr(high, target),
            "background": corr(high, target, background),
            "controls": controls,
        }
        print(
            pid,
            label,
            [round(record[label][k], 3) for k in ("ncc", "high", "background")],
            round(max(map(abs, controls)), 2),
        )
        view = np.vstack([u, b, cv.convertScaleAbs(cv.absdiff(u, b), alpha=4)])
        cv.imwrite(str(dest / f"{label}-strip.png"), cv.resize(view, None, fx=4, fy=4))
    save(dest / "evidence.json", record)


def bands():
    band_verify("PMC6441201", 2, [(10, 214)] * 2)
    band_verify("PMC4029244", 11, [(6, 40), (8, 62)])
    band_verify("PMC5689614", 2, [(8, 121)] * 2)
    band_verify("PMC5716366", 1, [(5, 121)] * 2)


def verify():
    repeat_image(0, 6, 119, "PMC5386557")
    repeat_image(1, 6, 82, "PMC6441201")
    repeat_image(0, 4, 82)
    repeat_image(1, 16, 81)
    bands()
    lipid()


def crosscheck():
    old = [
        extract(next(f.glob("PMC*.xml")).read_bytes(), CITIES)
        for f in (w.ROOT / "portfolios").glob("*/*")
        if f.is_dir()
    ]
    assert len(old) == len(snapshot()["w21"])
    checks = {}
    for s, row in cohort().items():
        a = extract(seed_xml(s).read_bytes(), CITIES)
        for b in old:
            assert (
                not identify(a, b)
                and not identify(b, a)
                and len(fullnames(a) & fullnames(b)) < 2
            )
        for p, entry in row["accepted"].items():
            cr = read(ROOT / "crossref" / f"{p}.json")
            assert cr["DOI"].lower() == entry["doi"]
            link = entry["links"][0]
            author = link["candidate_author"]
            match = [
                b
                for b in cr["author"]
                if norm(b.get("family", "")) == norm(author["family"])
                and norm(b.get("given", "")).replace(" ", "")
                == norm(author["given"]).replace(" ", "")
            ]
            assert match
            oid = w.orcid(match[0].get("ORCID", ""))
            for known in [link["seed_author"]["orcid"], author["orcid"]]:
                assert not (known and oid and oid != known)
            checks[p] = {
                "seed": s,
                "tier": entry["tier"],
                "crossref_name": True,
                "crossref_orcid": oid,
                "citations": cr["is-referenced-by-count"],
            }
    return checks


def fingerprint():
    paths = [ROOT / "labels.json", ROOT / "cohort.json", ROOT / "seen.json"]
    for folder in [
        "papers",
        "crossref",
        "visual",
        "signals",
        "pdf",
        "tables",
        "blocks",
        "overlays",
        "verification",
    ]:
        paths.extend(p for p in (ROOT / folder).rglob("*") if p.is_file())
    return {str(p.relative_to(ROOT)): digest(p) for p in sorted(paths)}


def replay():
    """Replay offline decisions and evidence without modifying audit.db."""
    original = fingerprint()
    assert w.encode(choose()) == w.encode(cohort())
    checks = crosscheck()
    save(ROOT / "identity.json", checks)
    tables()
    labels()
    verify()
    after = fingerprint()
    changed = sorted(
        k for k in set(after) | set(original) if original.get(k) != after.get(k)
    )
    save(
        ROOT / "replay.json",
        {
            "changed": changed,
            "files": len(original),
            "rerun": [
                "selection",
                "identity",
                "table comparisons",
                "published label screen",
                "dual-format measurements",
            ],
        },
    )
    if changed:
        raise ValueError(changed)
    save(ROOT / "manifest.json", original)


def main():
    import argparse

    jobs = {
        "search": search,
        "summaries": summaries,
        "preflight": preflight,
        "acquire": acquire,
        "crossref": crossref,
        "scan": scan,
        "pdf": lambda: batch(pdf_scan, papers(), 3),
        "signals": signals,
        "blocks": lambda: batch(blocks, SEEDS, 2),
        "tables": tables,
        "labels": labels,
        "contacts": contacts,
        "inspect": inspect,
        "verify": verify,
        "replay": replay,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=jobs)
    jobs[parser.parse_args().stage]()


if __name__ == "__main__":
    main()
