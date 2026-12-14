"""Wave 21. Run as python -m tools.scanners.contagion_portfolio_hunter STAGE.

An identity link is a search filter only. No automatic promotion of matches.
"""

import hashlib
import itertools
import json
import re
import sqlite3
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import requests
from lxml import etree as ET

ROOT = Path("data/sweeps/contagion_portfolio_w21")
SEEDS = [
    "PMC" + i
    for i in [
        "5924760",
        "5691198",
        "6117920",
        "5978807",
        "6712726",
        "5731888",
        "6472070",
        "4637305",
        "5370022",
        "7498596",
        "5520212",
        "6435535",
        "11790874",
        "12350153",
        "11017241",
    ]
]
S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
CITIES = [
    "xuzhou",
    "tangshan",
    "nanjing",
    "guangzhou",
    "shenyang",
    "taipei",
    "jinzhou",
    "pohang",
    "seoul",
    "ningbo",
    "yichang",
    "chengdu",
    "madison",
    "rochester",
    "oxford",
    "odense",
]


def norm(s):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", s).casefold()))


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def encode(obj):
    return (
        json.dumps(
            obj,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
            default=str,
        )
        + "\n"
    )


def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".part")
    tmp.write_text(encode(obj))
    tmp.replace(p)


def read(p):
    return json.loads(p.read_bytes())


def parse(data):
    return ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True))


def plain(n):
    return "" if n is None else " ".join("".join(n.itertext()).split())


def affiliation(n, cities):
    raw = " ".join(
        n.xpath(
            ".//text()[not(ancestor::institution-id or ancestor::label or ancestor::email)]"
        )
    )
    fields = [re.sub("^the ", "", norm(x)) for x in re.split("[,;]", raw)]
    city = [
        c
        for c in cities
        if any(
            re.fullmatch(
                r"(?:[a-z]+ )?(?:\d+ )?" + re.escape(c) + r"(?: city)?(?: \d+)?", f
            )
            and "university" not in f
            for f in fields
        )
    ]
    org = [
        f
        for f in fields
        if re.search(
            r"\b(university|hospital|postech|medical center|medical college)\b", f
        )
        and f
        not in (
            "university",
            "hospital",
            "medical center",
            "second affiliated hospital",
            "first affiliated hospital",
        )
    ]
    return {
        "raw": " ".join(raw.split()),
        "city": city,
        "org": org,
        "departments": [f for f in fields if "department" in f],
    }


def orcid(s):
    m = re.fullmatch(
        r"(?:https?://orcid.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])",
        s.strip(),
        re.IGNORECASE,
    )
    if m:
        v = m[1].upper()
        total = 0
        for ch in v.replace("-", "")[:-1]:
            total = (total + int(ch)) * 2
        if "0123456789X"[(12 - total % 11) % 11] == v[-1]:
            return v
    return ""


def extract(data, cities=CITIES):
    root = parse(data)
    meta = root.find("front/article-meta")
    if meta is None:
        raise ValueError("no article metadata")
    affs = meta.xpath("aff|contrib-group/aff")
    byid = {a.get("id"): a for a in affs if a.get("id")}
    notes = (
        " " + norm(" ".join(plain(x) for x in meta.xpath("author-notes/corresp"))) + " "
    )
    nodes = meta.xpath(
        'contrib-group/contrib[not(@contrib-type) or @contrib-type="author"]'
    )
    authors = []
    for n in nodes:
        names = n.xpath("name|name-alternatives/name|string-name")
        if not names:
            continue
        given = plain(names[0].find("given-names"))
        family = plain(names[0].find("surname"))
        name = norm(given).replace(" ", "") + "|" + norm(family)
        full = any(len(t) > 1 for t in norm(given).split()) and bool(family)
        refs = [k for r in n.xpath('xref[@ref-type="aff"]/@rid') for k in r.split()]
        linked = n.findall("aff") + [byid[k] for k in refs if k in byid]
        if (
            not refs
            and not linked
            and len(affs) == 1
            and not meta.xpath("contrib-group/contrib/aff")
        ):
            linked = affs
        corr = (
            n.get("corresp") == "yes"
            or bool(n.xpath('xref[@ref-type="corresp"]'))
            or (" " + norm(given + " " + family) + " " in notes and full)
        )
        oid = orcid(plain(n.find('contrib-id[@contrib-id-type="orcid"]')))
        authors.append(
            {
                "name": name,
                "full": full,
                "given": given,
                "family": family,
                "orcid": oid,
                "corresponding": corr,
                "last": n is nodes[-1],
                "aff": [affiliation(a, cities) for a in linked],
            }
        )
    return {
        "authors": authors,
        "doi": plain(meta.find('article-id[@pub-id-type="doi"]')).lower(),
        "title": plain(meta.find("title-group/article-title")),
        "kind": root.get("article-type"),
        "year": plain(meta.find("pub-date/year")),
        "journal": plain(
            root.find("front/journal-meta/journal-title-group/journal-title")
        ),
        "pmcid": plain(meta.find('article-id[@pub-id-type="pmcid"]'))
        or plain(meta.find('article-id[@pub-id-type="pmc"]')),
    }


def seniors(p):
    return [a for a in p["authors"] if a["corresponding"] or a["last"]]


def fullnames(p):
    return {a["name"] for a in p["authors"] if a["full"]}


def identify(seed, paper):
    shared = fullnames(seed) & fullnames(paper)
    matches = []
    reason = "no exact full name or ORCID"
    for a in seniors(seed):
        for b in paper["authors"]:
            same = a["orcid"] and a["orcid"] == b["orcid"]
            if not same and not (a["full"] and b["full"] and a["name"] == b["name"]):
                continue
            if a["orcid"] and b["orcid"] and not same:
                reason = "conflicting ORCIDs"
                continue
            pairs = sorted(
                {
                    (city, org)
                    for u in a["aff"]
                    for v in b["aff"]
                    for city in set(u["city"]) & set(v["city"])
                    for org in set(u["org"]) & set(v["org"])
                }
            )
            co = sorted(shared - {a["name"], b["name"]})
            if same or pairs or len(co) >= 2:
                matches.append(
                    {
                        "basis": "orcid"
                        if same
                        else "institution"
                        if pairs
                        else "coauthors",
                        "seed_author": a,
                        "candidate_author": b,
                        "city_org": pairs,
                        "coauthors": co,
                    }
                )
            else:
                reason = "insufficient institution or coauthor support"
    return matches, "" if matches else reason


def get(url, params=None):
    for i in range(4):
        try:
            r = requests.get(
                url,
                params=params,
                timeout=40,
                headers={"User-Agent": "PortfolioAudit/1.0 (research; PMC OA)"},
            )
            r.raise_for_status()
            return r.content
        except requests.RequestException as exc:
            if i == 3 or (
                exc.response is not None and exc.response.status_code in (403, 404)
            ):
                raise
            time.sleep(2**i)


def inventory(pid):
    path = ROOT / "lists" / f"{pid}.json"
    if not path.exists():
        x = parse(get(S3, {"list-type": 2, "prefix": pid + "."}))
        if x.findtext("{*}IsTruncated") == "true":
            raise ValueError("truncated")
        files = {
            c.findtext("{*}Key"): int(c.findtext("{*}Size"))
            for c in x.findall("{*}Contents")
        }
        versions = [
            int(k.split("/")[0].split(".")[1])
            for k in files
            if k.endswith(".xml") and k.split("/")[0] + ".xml" == k.split("/")[-1]
        ]
        latest = f"{pid}.{max(versions, default=0)}/"
        save(path, {k: v for k, v in files.items() if k.startswith(latest)})
    return read(path)


def download(folder, key, size):
    p = folder / Path(key).name
    if not p.exists() or p.stat().st_size != size:
        data = get(S3 + quote(key))
        if len(data) != size:
            raise ValueError("size mismatch " + key)
        folder.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return p


def seed_xml(pid):
    return next((Path("data/papers") / pid).glob(pid + "*.xml"))


def search(pid, seed):
    path = ROOT / "search" / f"{pid}.json"
    if not path.exists():
        clauses = []
        for a in seniors(seed):
            cities = sorted({c for f in a["aff"] for c in f["city"]})
            if not a["full"] or not cities:
                continue
            clauses.append(
                '("'
                + a["family"]
                + " "
                + a["given"]
                + '"[au] AND ('
                + " OR ".join(cities)
                + "))"
            )
        if not clauses:
            raise ValueError("no search terms " + pid)
        query = "(" + " OR ".join(clauses) + ") AND open access[filter]"
        time.sleep(0.42)
        data = json.loads(
            get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                {"db": "pmc", "term": query, "retmode": "json", "retmax": 500},
            )
        )
        save(path, {"query": query, "result": data["esearchresult"]})
    return ["PMC" + x for x in read(path)["result"]["idlist"]]


def snapshot():
    path = ROOT / "seen.json"
    if not path.exists():
        db = sqlite3.connect("file:audit.db?mode=ro", uri=True)
        ids = set(SEEDS)
        dois = set()
        for t, col in [
            ("papers", "pmcid"),
            ("scanner_hits", "paper_id"),
            ("mission_queue", "pmcid"),
            ("papers", "id"),
        ]:
            for x, d in db.execute(f"select {col},doi from {t}"):
                ids.update(re.findall("PMC[0-9]+", str(x).upper()))
                if d:
                    dois.add(d.lower())
        for t in ("findings", "scanner_hits"):
            for (x,) in db.execute(f"select evidence_json from {t}"):
                ids.update(re.findall("PMC[0-9]+", str(x).upper()))
        db.close()
        save(path, {"ids": sorted(ids), "dois": sorted(dois)})
    return read(path)


def inspect_xml(pid):
    files = inventory(pid)
    for k, v in files.items():
        if k.endswith("/" + k.split("/")[0] + ".xml"):
            p = download(ROOT / "xml", k, v)
            paper = extract(p.read_bytes())
            if paper["pmcid"].removeprefix("PMC") != pid[3:]:
                raise ValueError("mismatched PMCID " + paper["pmcid"])
            return p, paper
    raise ValueError("no PMC OA XML")


def fetch_assets(pid, folder):
    errors = []
    for k, v in inventory(pid).items():
        if k.lower().endswith((".jpg", ".jpeg", ".png", ".xlsx", ".xml")):
            try:
                download(folder, k, v)
            except (OSError, ValueError, ET.XMLSyntaxError, KeyError) as e:
                errors.append(str(e))
    save(folder / "assets.json", errors)


def harvest(limit=12, seeds=SEEDS):
    snap = snapshot()
    seen = set(snap["ids"])
    dois = set(snap["dois"])
    with ThreadPoolExecutor(10) as assets, ThreadPoolExecutor(6) as xml:
        jobs = []
        for pid in seeds:
            seed = extract(seed_xml(pid).read_bytes())
            seed["sha256"] = digest(seed_xml(pid))
            seed["pairs"] = list(
                itertools.islice(
                    itertools.combinations(
                        dict.fromkeys(a["name"] for a in seed["authors"] if a["full"]),
                        2,
                    ),
                    20,
                )
            )
            save(ROOT / "seeds" / f"{pid}.json", seed)
            folder = ROOT / "portfolios" / pid
            jobs.append(assets.submit(fetch_assets, pid, folder / pid))
            candidates = search(pid, seed)
            log = {p: "seen" for p in candidates if p in seen}
            todo = sorted(
                set(candidates) - seen,
                key=lambda p: (abs(int(p[3:]) - int(pid[3:])), p),
            )
            accepted = {}
            for j in range(0, len(todo), 6):
                batch = {p: xml.submit(inspect_xml, p) for p in todo[j : j + 6]}
                for p, f in batch.items():
                    try:
                        path, paper = f.result()
                    except (OSError, ValueError, ET.XMLSyntaxError, KeyError) as e:
                        log[p] = str(e)
                        continue
                    links, why = identify(seed, paper)
                    if not links:
                        log[p] = why
                    elif paper["doi"] in dois:
                        log[p] = "seen DOI"
                    elif paper["kind"] != "research-article":
                        log[p] = "not research article"
                    elif not any(
                        k.lower().endswith((".jpg", ".jpeg", ".png", ".xlsx"))
                        for k in inventory(p)
                    ):
                        log[p] = "no eligible assets"
                    elif len(accepted) >= limit:
                        log[p] = "cap"
                    else:
                        seen.add(p)
                        if paper["doi"]:
                            dois.add(paper["doi"])
                        accepted[p] = dict(
                            links=links,
                            xml_sha256=digest(path),
                            **{k: v for k, v in paper.items() if k != "authors"},
                        )
                        jobs.append(assets.submit(fetch_assets, p, folder / p))
                if len(accepted) >= limit:
                    break
            save(
                folder / "selection.json",
                {
                    "seed": pid,
                    "accepted": accepted,
                    "excluded": log,
                    "unassessed": sorted(set(candidates) - set(accepted) - set(log)),
                },
            )
            print(
                pid, len(candidates), len(accepted), list(log.values())[-3:], flush=True
            )
        for job in jobs:
            job.result()


def members(seed):
    return read(ROOT / "portfolios" / seed / "selection.json")["accepted"]


def citations(seeds=SEEDS):
    for seed in seeds:
        for pid, meta in members(seed).items():
            path = ROOT / "crossref" / f"{pid}.json"
            if path.exists() and "count" in read(path):
                continue
            doi = meta["doi"]
            if not doi:
                continue
            time.sleep(1.05)
            try:
                r = json.loads(
                    get("https://api.crossref.org/works/" + quote(doi, safe="/"))
                )["message"]
                if r["DOI"].lower() != doi:
                    raise ValueError("DOI mismatch")
                save(
                    path,
                    {
                        "doi": doi,
                        "count": r["is-referenced-by-count"],
                        "updates": r.get("update-to", []),
                        "indexed": r["indexed"],
                    },
                )
            except (OSError, ValueError, ET.XMLSyntaxError, KeyError) as e:
                save(path, {"doi": doi, "error": str(e)})


def scope(seed, x, y):
    if x == y:
        return "within_sibling" if x != seed else "seed_only"
    return "cross_paper_with_seed" if seed in (x, y) else "cross_paper_sibling_pair"


def visual_pairs(groups, output=None):
    """Build each paper's features once. Use a separate index for every pair."""
    import cv2 as cv
    import numpy as np

    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    features = {k: mm.features(v) for k, v in groups.items()}
    hits = []
    for x, y in itertools.combinations(groups, 2):
        ma, pa, da = features[x]
        mb, pb, db = features[y]
        if min(len(pa), len(pb)) < 10:
            continue
        cv.setRNGSeed(21)
        split = len(groups[x])
        pts = pa + [(i + split, *rest) for i, *rest in pb]
        d = np.vstack([da, db])
        index = cv.flann_Index(d, {"algorithm": 1, "trees": 4})
        for flip in (False, True):
            for ((i, u), (j, v)), src, dst in mm.correspondences(pts, d, flip, index):
                if not i < split <= j:
                    continue
                a, b = groups[x][i], groups[y][j - split]
                for m, boxes, points in mm.models(src, dst, flip, False):
                    match = mm.confirm(
                        a, b, m, boxes[1], points, ma[i] == u, mb[j - split] == v
                    )
                    if not match:
                        continue
                    h, warp, target, mask = match
                    k, l = h["best"].split("/")
                    raw = mm.stats(
                        mm.planes(warp)[k].astype("float32"),
                        mm.planes(target)[l].astype("float32"),
                        mask,
                    )
                    h.update(
                        detector="cross_visual",
                        source=a.name,
                        target=b.name,
                        boxes=boxes,
                        matrix=m.tolist(),
                        flip=flip,
                        inliers=len(points),
                        raw=raw,
                    )
                    if output:
                        path = output / f"cross-{len(hits)}.png"
                        mm.render(path, a, b, boxes, warp, target, mask, h)
                        h["overlay"] = str(path)
                    hits.append(h)
    return hits


def blot_pairs(strips, seed, output=None):
    import cv2 as cv
    import numpy as np

    from tools.scanners import blot_cross_corpus_v3_scanner as blot

    hits = []
    for h in blot.scan(strips):
        a, b = strips[h["i"]], strips[h["j"]]
        if a.paper == b.paper == seed:
            continue
        h.update(
            detector="blot_v3",
            source=a.path,
            target=b.path,
            boxes=[
                blot.film.original_box(a, h, True),
                blot.film.original_box(b, h, False),
            ],
        )
        if output:
            path = output / f"blot-{len(hits)}.png"
            blot.render(path, a, b, h)
            u, v = blot.film.aligned(a, b, h)
            diff = cv.cvtColor(
                cv.convertScaleAbs(cv.absdiff(u, v), alpha=4), cv.COLOR_GRAY2BGR
            )
            im = cv.imread(str(path))
            cv.imwrite(str(path), np.vstack([im, cv.resize(diff, (im.shape[1], 220))]))
            h["overlay"] = str(path)
        hits.append(h)
    return hits


def flow_pairs(panels, seed, output):
    import numpy as np

    from tools.scanners import facs_corpus_forensics_scanner as f

    clouds = [f.cloud(f.crop(p), p["cue"]) for p in panels]
    desc = np.array([f.descriptor(c[0]) for c in clouds])
    hits = []
    for i, j in itertools.combinations(range(len(panels)), 2):
        if output.name == "supp" and not any(
            panels[z]["path"].endswith(".tif.png") for z in (i, j)
        ):
            continue
        a, b = panels[i], panels[j]
        if a["pmc"] == b["pmc"] == seed:
            continue
        if np.dot(desc[i], desc[j]) < 0.22:
            continue
        result = f.verify(clouds[i], clouds[j])
        if result:
            h, u, v = result
            path = output / f"flow-{len(hits)}.png"
            h.update(
                detector="FACS_F1",
                source=a["path"],
                target=b["path"],
                panels=[a, b],
                overlay=str(path),
                overlay_sha=f.overlay(path, a, b, u, v),
            )
            hits.append(h)
    return hits


def scan_portfolio(seed):
    import cv2 as cv

    from tools.scanners import blot_cross_corpus_v3_scanner as blot
    from tools.scanners import facs_corpus_forensics_scanner as f
    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm
    from tools.scanners import reagent_cellline_scanner as cell

    cv.setNumThreads(1)
    out = ROOT / "overlays" / seed
    out.mkdir(parents=True, exist_ok=True)
    result = ROOT / "results" / f"{seed}.json"
    groups = {}
    strips = []
    panels = []
    hits = []
    reagent = {}
    for pid in [seed, *sorted(members(seed))]:
        folder = ROOT / "portfolios" / seed / pid
        if read(folder / "assets.json"):
            raise RuntimeError(pid)
        xml = next(folder.glob(pid + "*.xml")).read_bytes()
        caps = f.captions(parse(xml))
        if pid != seed:
            reagent[pid] = cell.inspect(xml)
        figures = []
        for p in sorted(folder.iterdir()):
            if p.name.endswith(".tif.png") or p.suffix.lower() not in (
                ".jpg",
                ".png",
                ".jpeg",
            ):
                continue
            caption = caps.get(p.stem, "")
            a = cv.imread(str(p))
            figures.append(mm.Figure(str(p), a, caption))
            strips.extend(blot.film.extract(a, pid, str(p)))
            detected = f.image_job(
                {"pmc": pid, "path": str(p), "cue": bool(f.CUE.search(caption))}
            )
            if isinstance(detected, str):
                raise TypeError(detected)
            panels.extend(detected)
        groups[pid] = figures
        if pid != seed:
            hits.extend(mm.scan(figures, out / pid))
    hits.extend(blot_pairs(strips, seed, out))
    hits.extend(flow_pairs(panels, seed, out))
    hits.extend(visual_pairs(groups, out))
    for h in hits:
        h["seed_pmcid"] = seed
        h["scope"] = scope(
            seed, *[Path(h[k]).parent.name for k in ("source", "target")]
        )
        h["sha256"] = {k: digest(Path(h[k])) for k in ("source", "target", "overlay")}
    save(
        result,
        {
            "seed": seed,
            "figures": {k: len(v) for k, v in groups.items()},
            "strips": len(strips),
            "panels": len(panels),
            "hits": hits,
            "reagent": reagent,
        },
    )
    return seed, len(hits)


def scan(seeds=SEEDS, workers=5):
    import traceback
    from concurrent.futures import ProcessPoolExecutor, as_completed

    failed = []
    with ProcessPoolExecutor(workers) as pool:
        futures = {pool.submit(scan_portfolio, s): s for s in seeds}
        for future in as_completed(futures):
            try:
                print(future.result(), flush=True)
            except Exception:  # noqa: BLE001 - persist each independent job failure with traceback
                traceback.print_exc()
                failed.append(futures[future])
    if failed:
        raise RuntimeError(failed)


def signal_screen(path):
    from collections import Counter
    from dataclasses import asdict

    import numpy as np

    from tools.scanners import signal_clone_scanner as s

    stats = Counter()
    rows = [
        (m, y)
        for m, y in s.measurements(path, stats)
        if not s.IDENTIFIER.search(m.header)
    ]
    meta = [m for m, y in rows]
    ys = [y for m, y in rows]
    idx = s.index_book(ys)
    blocks = list(
        s.block_matches(idx[np.argsort(idx["hash"], kind="stable")], ys, meta)
    )
    return {
        "stats": stats,
        "series": [asdict(m) for m in meta],
        "hits": list(s.multiset_matches(ys))
        + list(s.affine_matches(meta, ys))
        + blocks
        + list(s.splice_tails(blocks, ys, meta))
        + list(s.noise_matches(meta, ys, stats)),
    }


def physics_screen(path):
    from tools.scanners import preclinical_workbook_physics_scanner as ph

    cache = ROOT / "numeric"
    cache.mkdir(exist_ok=True)
    b = {"pid": path.parent.name, "sha": digest(path), "paths": [str(path.resolve())]}
    old = ph.CACHE
    try:
        ph.CACHE = cache
        ph.extract_one(b)
        stats, index = ph.book_index((0, b))
        pairs = list(index.matches())
        review = ph.screen_one((0, b, next(path.parent.glob("PMC*.xml"))))
        return {
            "hits": pairs + list(ph.splices(pairs)) + review["result"],
            "stats": stats,
            "review": review,
        }
    finally:
        ph.CACHE = old


def book_job(path):
    import traceback

    from tools.scanners import displaced_peak_and_synthetic_series_scanner as d
    from tools.scanners import ooxml_formula_hidden_forensics_scanner as o
    from tools.scanners import workbook_recompute_audit_scanner as r

    out = ROOT / "books" / path.parent.name / (path.name + ".json")
    data = read(out) if out.exists() else {}
    sha = digest(path)
    if data.get("sha256") != sha:
        data = {"sha256": sha, "path": str(path)}
    for name, fn in [
        ("signal", signal_screen),
        ("physics", physics_screen),
        ("series", lambda p: d.scan(d.worksheets(p))),
        ("formula", lambda p: o.analyze(o.extract(p))),
        ("recompute", lambda p: r.scan(o.extract(p), p)),
    ]:
        if name in data and "hits" in data[name]:
            continue
        try:
            data[name] = fn(path)
        except Exception:  # noqa: BLE001 - persist each independent job failure with traceback
            data[name] = {"error": traceback.format_exc()}
        save(out, data)
    return path.name, {
        k: len(v.get("hits", [])) if "hits" in v else "error"
        for k, v in data.items()
        if isinstance(v, dict)
    }


def books():
    from concurrent.futures import ProcessPoolExecutor, as_completed

    paths = [
        p
        for p in ROOT.glob("portfolios/*/*/*")
        if p.suffix.lower() == ".xlsx" and p.parent.name != p.parent.parent.name
    ]
    with ProcessPoolExecutor(3) as pool:
        futures = [
            pool.submit(book_job, p)
            for p in sorted(paths, key=lambda p: -p.stat().st_size)
        ]
        for f in as_completed(futures):
            print(f.result(), flush=True)


def pdfs(pids, supplements=False):
    def fetch(pid):
        folder = next(ROOT.glob("portfolios/*/" + pid))
        for key, size in inventory(pid).items():
            if key.lower().endswith(".pdf") and (
                supplements or Path(key).name.startswith(pid + ".")
            ):
                download(folder, key, size)

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(fetch, pids))


def supplements(seed):
    """Separate static supplementary rasters from the primary JPEG endpoint."""
    import cv2 as cv
    import numpy as np
    from PIL import Image

    from tools.scanners import blot_cross_corpus_v3_scanner as blot
    from tools.scanners import facs_corpus_forensics_scanner as f
    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    cv.setNumThreads(1)
    extra = {}
    base = ROOT / "portfolios" / seed
    out = ROOT / "overlays" / seed / "supp"
    out.mkdir(exist_ok=True, parents=True)
    for pid in [seed, *members(seed)]:
        for key, size in inventory(pid).items():
            if not key.lower().endswith((".tif", ".tiff")):
                continue
            p = download(base / pid, key, size)
            with Image.open(p) as im:
                im.thumbnail((2000, 2000))
                a = cv.cvtColor(np.array(im.convert("RGB")), cv.COLOR_RGB2BGR)
            preview = p.with_suffix(".tif.png")
            cv.imwrite(str(preview), a)
            extra.setdefault(pid, []).append(mm.Figure(str(preview), a))
    if not extra:
        return
    hits = []
    panels = []
    strips = []
    for pid in [seed, *members(seed)]:
        originals = [
            mm.Figure(str(p), cv.imread(str(p)))
            for p in sorted((base / pid).glob("*.jpg"))
        ]
        for a in originals + extra.get(pid, []):
            strips.extend(blot.film.extract(a.image, pid, a.name))
            panels.extend(f.image_job({"pmc": pid, "path": a.name, "cue": True}))
        if pid != seed and pid in extra:
            hits.extend(mm.scan(extra[pid], out / pid))
        # Match each supplemental paper to this paper. Enumerate supplemental pairs once below.
        hits.extend(
            visual_pairs(
                {
                    "main": originals,
                    "extra": list(itertools.chain.from_iterable(extra.values())),
                },
                out / pid / "pair",
            )
        )
    hits.extend(visual_pairs(extra, out))
    hits.extend(blot_pairs(strips, seed, out))
    hits.extend(flow_pairs(panels, seed, out))
    keep = []
    for h in hits:
        if not any(h[k].endswith(".tif.png") for k in ("source", "target")):
            continue
        h["scope"] = scope(
            seed, *[Path(h[k]).parent.name for k in ("source", "target")]
        )
        if h["scope"] != "seed_only":
            keep.append(h)
    save(
        ROOT / "supp" / f"{seed}.json",
        {"hits": keep, "files": sum(map(len, extra.values()))},
    )
    return seed, len(keep)


def baseline():
    """Simple random sample of local oncology sweep papers, before reading outcomes."""
    import random

    import cv2 as cv

    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    cv.setNumThreads(1)
    excluded = set(SEEDS).union(*(members(s) for s in SEEDS))
    pool = {}
    for p in sorted(Path("data/sweeps").glob("onco_intrapaper_img_w*/figures/PMC*")):
        if p.is_dir() and p.name not in excluded and list(p.glob("*.jpg")):
            pool[p.name] = p
    sample = random.Random(21).sample(sorted(pool), min(143, len(pool)))
    rows = {}
    for pid in sample:
        fs = sorted(pool[pid].glob("*.jpg"))
        figures = [mm.Figure(str(p), cv.imread(str(p))) for p in fs]
        rows[pid] = {
            "hits": len(mm.scan(figures)),
            "figures": len(fs),
            "path": str(pool[pid]),
        }
    save(ROOT / "baseline.json", {"population": len(pool), "seed": 21, "sample": rows})


def confirm_figure(pid, jpg, page, xref):
    """Re-detect a within-figure correspondence independently in each published raster."""
    import cv2 as cv
    import numpy as np
    import pymupdf

    from tools.scanners import intrapaper_multimodal_forensics_v2_scanner as mm

    cv.setNumThreads(1)
    folder = next(ROOT.glob("portfolios/*/" + pid))
    pdf = next(folder.glob(pid + ".*.pdf"))
    xml = next(folder.glob(pid + ".*.xml"))
    out = ROOT / "verification" / pid / Path(jpg).stem
    out.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(pdf) as doc:
        pg = doc[page - 1]
        if xref not in {a[0] for a in pg.get_images()}:
            raise ValueError("xref not on page")
        blob = doc.extract_image(xref)["image"]
        (out / "page.txt").write_text(pg.get_text())
        pg.get_pixmap().save(out / "page.png")
    data = {
        "pmcid": pid,
        "seed_pmcid": folder.parent.name,
        "scope": "within_sibling",
        "page": page,
        "xref": xref,
        "xml_sha256": digest(xml),
        "pdf_sha256": digest(pdf),
        "jpeg_sha256": digest(folder / jpg),
        "xref_sha256": hashlib.sha256(blob).hexdigest(),
    }
    for fmt, raw in [("JPEG", (folder / jpg).read_bytes()), ("PDF", blob)]:
        image = cv.imdecode(np.frombuffer(raw, np.uint8), 1)
        fig = mm.Figure(jpg + " " + fmt, image)
        cv.setRNGSeed(18)
        masks, pts, d = mm.features([fig])
        index = cv.flann_Index(d, {"algorithm": 1, "trees": 4})
        records = []
        for flip in (False, True):
            for ((_, i), (_, j)), src, dst in mm.correspondences(pts, d, flip, index):
                for m, boxes, inliers in mm.models(src, dst, flip, True):
                    result = mm.confirm(
                        fig, fig, m, boxes[1], inliers, masks[0] == i, masks[0] == j
                    )
                    if not result:
                        continue
                    h, u, v, mask = result
                    a, b = h["best"].split("/")
                    raw_stats = mm.stats(
                        mm.planes(u)[a].astype("float32"),
                        mm.planes(v)[b].astype("float32"),
                        mask,
                    )
                    path = out / f"{fmt}-{len(records)}.png"
                    h.update(
                        detector=fmt,
                        boxes=boxes,
                        inliers=len(inliers),
                        matrix=m.tolist(),
                        raw=raw_stats,
                        overlay=str(path),
                    )
                    mm.render(path, fig, fig, boxes, u, v, mask, h)
                    h["overlay_sha256"] = digest(path)
                    records.append(h)
        data[fmt] = records
    save(out / "evidence.json", data)
    return data


def survivors(seed):
    from tools.scanners import facs_corpus_forensics_scanner as f

    for group in ("results", "supp"):
        path = ROOT / group / f"{seed}.json"
        if not path.exists():
            continue
        for h in read(path)["hits"]:
            if h["detector"] == "FACS_F1":
                _, u, v = f.verify(*(f.cloud(f.crop(p), p["cue"]) for p in h["panels"]))
                detail = f.texture(u, v)
                if not f.distinctive(h, detail):
                    continue
                h.update(texture=detail, continuous=f.raw_detail(h))
            yield h


def manifest(seeds=SEEDS):
    rows = []
    for seed in sorted(seeds):
        folder = ROOT / "portfolios" / seed
        selection = members(seed)
        for pid in sorted([seed, *selection]):
            item = selection.get(pid)
            assets = {
                f.name: digest(f)
                for f in sorted((folder / pid).iterdir())
                if f.suffix.lower()
                in (".jpg", ".jpeg", ".png", ".xml", ".xlsx", ".pdf", ".tif", ".tiff")
            }
            if (
                item
                and item["xml_sha256"]
                != assets[next(n for n in assets if n.endswith(".xml"))]
            ):
                raise ValueError("changed XML " + pid)
            links = item["links"] if item else []
            key = (
                "seed"
                if not item
                else min(
                    (l["basis"] for l in links),
                    key=["orcid", "institution", "coauthors"].index,
                )
            )
            rows.append(
                {"seed_pmcid": seed, "pmcid": pid, "identity": key, "assets": assets}
            )
    return rows


def mass_evidence():
    """Compare contiguous mass photometry event records, omitting export metadata."""
    import numpy as np
    import openpyxl
    import pymupdf
    from openpyxl.utils import get_column_letter as col

    from tools.scanners.facs_corpus_forensics_scanner import zncc

    pid = "PMC10978931"
    folder = next(ROOT.glob("portfolios/*/" + pid))
    out = ROOT / "verification" / pid
    out.mkdir(parents=True, exist_ok=True)
    path = next(folder.glob("*.xlsx"))
    book = openpyxl.load_workbook(path, read_only=True, data_only=False)
    plots = [
        (next(folder.glob("PMC*.pdf")), 7),
        (next(folder.glob("*MOESM1*.pdf")), 15),
    ]
    for pdf, page in plots:
        with pymupdf.open(pdf) as doc:
            pg = doc[page - 1]
            pg.get_pixmap(
                matrix=pymupdf.Matrix(2, 2),
                clip=pymupdf.Rect(0, 0, pg.rect.width, pg.rect.height * 0.55),
            ).save(out / f"page{page}.png")
    main, supp = "Fig. 4b-g", "Suppl. Fig. 9"
    rows = {s: list(book[s].values) for s in (main, supp)}

    def block(sheet, c):
        start = 7 if sheet == main else 8
        vals = rows[sheet]
        data = list(
            itertools.takewhile(
                lambda r: isinstance(r[c - 1], (float, int)), vals[start - 1 :]
            )
        )
        stop = start + len(data) - 1
        return {
            "sheet": sheet,
            "panel": vals[start - 4][c - 1],
            "condition": vals[start - 3][c - 1],
            "label_cell": col(c) + str(start - 2),
            "cells": f"{col(c)}{start}:{col(c + 8)}{stop}",
            "created": vals[stop + 2][c - 1],
        }, [r[c - 1 : c + 8] for r in data]

    evidence = []
    for s, c, t in [(main, 11, 43), (supp, 13, 53), (supp, 23, 63), (main, 1, 3)]:
        a, x = block(s, c)
        b, y = block(supp, t)
        if x != y or not x:
            raise ValueError((a, b))
        masses = np.array([r[4] for r in x], dtype=float)
        evidence.append(
            {
                "a": a,
                "b": b,
                "rows": len(x),
                "nonempty": sum(z is not None for r in x for z in r),
                "numeric": sum(isinstance(z, (int, float)) for r in x for z in r),
                "normalized_values_sha256": hashlib.sha256(
                    encode(x).encode()
                ).hexdigest(),
                "mass_zncc": zncc(masses, masses),
                "shifted": {
                    str(i): zncc(masses[i:], masses[:-i]) for i in [1, 5, 13, 31]
                },
                "shared_control": c == 1,
            }
        )
    data = {
        "pmcid": pid,
        "seed_pmcid": folder.parent.name,
        "scope": "within_sibling",
        "comparisons": evidence,
        "sha256": {
            p.name: digest(p)
            for p in [
                path,
                *(p for p, n in plots),
                next(folder.glob("*Fig4*.jpg")),
                next(folder.glob("PMC*.xml")),
            ]
        },
    }
    save(out / "events.json", data)
    return data


def run_stage():
    import argparse
    from concurrent.futures import ProcessPoolExecutor

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage",
        choices=[
            "harvest",
            "citations",
            "scan",
            "supplements",
            "books",
            "baseline",
            "manifest",
            "review",
            "verify",
        ],
    )
    parser.add_argument("--seeds", nargs="+", default=SEEDS)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--workers", type=int, default=4)
    global ROOT
    parser.add_argument("--output", type=Path, default=ROOT)
    parser.add_argument(
        "--cities",
        nargs="*",
        default=[],
        help="Additional exact city tokens for other seed sets",
    )
    args = parser.parse_args()
    ROOT = args.output
    CITIES.extend(norm(c) for c in args.cities if norm(c) not in CITIES)
    if not 1 <= args.limit <= 12:
        parser.error("limit must be between 1 and 12")
    if not all(re.fullmatch("PMC[0-9]+", p) for p in args.seeds):
        parser.error("invalid PMCID")
    if args.stage == "harvest":
        harvest(args.limit, args.seeds)
    elif args.stage == "scan":
        scan(args.seeds, args.workers)
    elif args.stage == "supplements":
        with ProcessPoolExecutor(args.workers) as pool:
            for job in pool.map(supplements, args.seeds):
                print(job, flush=True)
    elif args.stage == "manifest":
        save(ROOT / "manifest.json", manifest(args.seeds))
    elif args.stage == "review":
        import cv2 as cv

        cv.setNumThreads(1)
        for seed in args.seeds:
            save(ROOT / "review" / f"{seed}.json", list(survivors(seed)))
    elif args.stage == "verify":
        pdfs(["PMC5746363", "PMC10978931"], True)
        confirm_figure("PMC5746363", "oncotarget-08-110039-g001.jpg", 3, 7)
        mass_evidence()
    elif args.stage == "books":
        books()
    elif args.stage == "citations":
        citations(args.seeds)
    else:
        baseline()


if __name__ == "__main__":
    run_stage()
