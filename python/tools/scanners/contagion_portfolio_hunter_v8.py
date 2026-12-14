"""Wave 32. Run python -m tools.scanners.contagion_portfolio_hunter_v8 STAGE."""

import json
import os
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from tools.scanners import contagion_portfolio_hunter_v7 as prior
from tools.scanners.contagion_portfolio_hunter import (
    digest,
    extract,
    parse,
    read,
    save,
    seed_xml,
    seniors,
)

ROOT = Path("data/sweeps/contagion_portfolio_v8_w32")
spec = spec_from_file_location("portfolio_v8_engine", prior.__file__)
suite = module_from_spec(spec)
sys.modules[spec.name] = suite
spec.loader.exec_module(suite)
base, engine, h, v = suite.base, suite.engine, suite.h, suite.v
suite.ROOT = base.ROOT = engine.ROOT = h.ROOT = h.engine.ROOT = v.ROOT = ROOT
fold, keys, now = base.fold, base.keys, base.now
NEW = {
    "4732840": "wuhan",
    "5334619": "huazhong OR wuhan",
    "4832867": "",
    "7678128": "jiaozuo",
    "4234874": "",
    "4369363": "taiwan",
    "5840730": "nanchang OR jiangxi",
    "11557922": "shenyang",
    "6136913": "zhejiang",
    "2821360": "jinzhou OR liaoning OR liberation",
    "8186082": "shenyang",
    "6416269": "zhejiang OR shanghai",
}
ARTICLE = re.compile(r"(PMC[0-9]+)(?:\.[0-9]+)?\.(?:xml|pdf)", re.IGNORECASE)
ID = re.compile(r"PMC[0-9]+")


def already_seen_pmcids(db, data=Path("data"), skip=ROOT):
    ids = set()
    for (p,) in db.execute("""select pmcid from papers where pmcid is not null union
        select paper_id from scanner_hits where paper_id like 'PMC%'"""):
        p = str(p).upper().strip()
        if p.isdigit():
            p = "PMC" + p
        if ID.fullmatch(p):
            ids.add(p)

    def add(folder):
        for f in folder.glob("PMC*"):
            if f.is_dir() and ID.fullmatch(f.name):
                ids.add(f.name)
            elif (m := ARTICLE.fullmatch(f.name)) and f.is_file() and f.stat().st_size:
                ids.add(m[1])

    add(data / "papers")
    for w in (data / "sweeps").iterdir():
        if w == skip or not w.is_dir():
            continue
        add(w)
        add(w / "xml")
        add(w / "papers")
        for d in (w / "papers").glob("PMC*"):
            add(d)
    return ids


def snapshot():
    path = ROOT / "excluded.json"
    if not path.exists():
        save(ROOT / "start.json", now())
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            ids = already_seen_pmcids(db)
            dois = {
                x.lower()
                for (x,) in db.execute(
                    "select doi from papers union select doi from scanner_hits"
                )
                if x
            }
        extra = {}
        for d, dirs, files in os.walk(ROOT.parent):
            if Path(d) == ROOT.parent:
                dirs.remove(ROOT.name)
            for name in files:
                m = ARTICLE.fullmatch(name)
                if m and m[1] not in ids and os.path.getsize(Path(d) / name):
                    extra.setdefault(m[1], str(Path(d) / name))
        save(
            path, {"ids": sorted(ids), "dois": sorted(dois), "additional_assets": extra}
        )
    return read(path)


def prepare():
    path = ROOT / "pool.json"
    if path.exists():
        return read(path)
    snap = snapshot()
    print(
        "requested",
        len(snap["ids"]),
        "additional assets",
        len(snap["additional_assets"]),
    )
    waves, history = prior.history()
    old = prior.read(prior.ROOT / "pool.json")["seeds"]
    receipt = read(prior.ROOT / "receipt.json")
    active = [
        s
        for s in receipt["seeds"]
        if read(prior.ROOT / "selected" / f"{s}.json")["accepted"]
    ]
    rescue = [s for s in receipt["seeds"] if s not in active]
    assert len(active) == 7 and len(rescue) == 28 and len(history) == 160
    history.update({s: old[s]["article"] for s in active})
    used = set().union(*(keys(a) for a in history.values()))
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        confirmed = engine.confirmed(db)
    seeds = {}
    for s in [*rescue, *("PMC" + i for i in NEW)]:
        a = extract(seed_xml(s).read_bytes(), v.CITIES)
        assert s not in history and keys(a) and not keys(a) & used and confirmed[s]
        used.update(keys(a))
        seeds[s] = {
            "article": a,
            "findings": confirmed[s],
            "city": NEW.get(s[3:], old.get(s, {}).get("city", "")),
        }
    assert len(seeds) == 40
    save(
        path,
        {"seeds": seeds, "prior_waves": waves, "active_v7": active, "rescued": rescue},
    )
    return read(path)


def discovery():
    pool = prepare()["seeds"]
    for s in pool:
        for kind in ["summary", "pmc-search", "refined"]:
            src = prior.ROOT / kind / f"{s}.json"
            if src.exists():
                save(ROOT / kind / src.name, read(src))
    for i in NEW:
        s = "PMC" + i
        try:
            print(s, len(base.records(s, pool[s])))
        except (OSError, ValueError, KeyError) as e:
            print(s, e)
    suite.supplement_pool = prepare
    suite.pmc()


# Full name plus affiliation witnesses. Resolve ambiguous names to a department.
suite.WITNESSES.update(
    {
        "quanyan|liu": ("zhongnan hospital", "wuhan"),
        "zhisu|liu": ("zhongnan hospital", "wuhan"),
        "xiaoguang|zhao": ("jiaozuo", "oncology"),
        "rong|xu": ("huazhong", "pharmacology"),
        "neşe|atabey": ("dokuz eylul", "izmir"),
        "fusheng|wan": ("nan ?chang university", "jiangxi|biochemistry"),
        "haoli|liu": ("chang gung", "imaging|ultrasound|electrical"),
        "stephenp|ethier": ("medical university of south carolina", "charleston"),
        "brittany|turner ivey": ("medical university of south carolina", "charleston"),
        "jie|chen": ("china medical university", "occupational|environmental health"),
        "chao|li": ("china medical university", "occupational|environmental health"),
        "xiaoyi|sun": ("zhejiang university", "pharmacy|city college"),
        "yuanyuan|lv": ("zhejiang university", "pharmacy|city college"),
        "liang|han": ("jiaotong", "hepatobiliary|pancrea"),
        "zheng|wang": ("jiaotong", "hepatobiliary|pancrea"),
        "peng|huang": ("shenzhen university", "theranostics|biomedical engineering"),
        "carlosl|arteaga": ("vanderbilt|southwestern", "cancer|oncology"),
        "rongjian|su": ("liaoning medical|jinzhou medical", "jinzhou"),
        "dazhi|fu": ("china medical university", "general surgery"),
        "rui|yu": ("china medical university", "general surgery"),
        "yudong|zhou": ("zhejiang university", "neurobiology|ophthalmology"),
        "yi|shen": ("zhejiang university", "neurobiology|ophthalmology"),
        "fude|huang": ("shanghai advanced research", "shanghai"),
        "lili|liu": ("jinzhou medical", "gynecology"),
        "fen|yang": ("nanjing medical", "biochemistry"),
        "lihua|liu": ("hebei medical", "fourth hospital|immunotherapy"),
        "zhenfeng|ye": ("nanchang", "urology"),
        "xiaoqing|xi": ("nanchang", "urology"),
        "ling|yu": ("southwest medical", "ophthalmology"),
        "yamei|liu": ("shanghai university of political", "shanghai"),
        "guoxiang|he": ("guiqian", "cardiology"),
        "priyanka|verma": ("washington university", "st louis"),
        "inbal|goshen": ("hebrew university", "jerusalem"),
        "joonil|jun": ("university of illinois", "chicago"),
        "li|jia": ("brigham", "urology"),
        "haibin|shi": ("soochow", "radiation"),
    }
)


def evaluate():
    snap = snapshot()
    pool = prepare()["seeds"]
    block = set(snap["ids"]) | set(snap["additional_assets"])
    known = set(snap["dois"])

    def one(job):
        s, ids = job
        path = ROOT / "assess" / f"{s}.json"
        results = read(path) if path.exists() else {}
        for p in ids:
            if sum(isinstance(x, dict) for x in results.values()) >= 12:
                break
            if p in results:
                continue
            try:
                results[p] = suite.assess(s, p, pool[s]["article"], known)
            except (OSError, ValueError, KeyError) as exc:
                results[p] = str(exc)[:200]
            save(path, results)
        save(path, results)
        print(
            s,
            len(ids),
            len(results),
            sum(isinstance(x, dict) for x in results.values()),
        )

    with ThreadPoolExecutor(10) as th:
        list(th.map(one, suite.candidates(pool, block)))


def fetch():
    roster = suite.roster()
    tasks = [(s, p) for s in roster for p in [s, *roster[s]]]

    with ThreadPoolExecutor(12) as th:
        list(th.map(suite.assets, tasks))
    engine.normalize_extensions()


def broaden():
    # Search by initials and institutional context, including hyphenated variants.
    snap = snapshot()
    skip = set(snap["ids"]) | set(snap["additional_assets"])
    for s, row in prepare()["seeds"].items():
        if len(suite.roster()[s]) == 12:
            continue
        path = ROOT / "expanded" / f"{s}.json"
        if path.exists():
            continue
        org = suite.FOCUS.get(s[3:], base.FOCUS.get(s[3:], row["city"]))
        terms = set()
        for x in seniors(row["article"]):
            g = fold(x["given"])
            if org:
                for initial in {g[0], "".join(z[0] for z in g.split())}:
                    terms.add(f'("{x["family"]} {initial}"[au] AND ({org}))')
            for name in {g, base.compact(g)}:
                if len(name) >= 5:
                    terms.add(f'"{x["family"]} {name}"[au]')
            if x["orcid"]:
                terms.add(x["orcid"] + "[auid]")
        if not terms:
            continue
        q = "(" + " OR ".join(sorted(terms)) + ") AND open access[filter]"
        r = engine.eutils("esearch", term=q, retmax=3000)["esearchresult"]
        ids = ["PMC" + p for p in r["idlist"] if "PMC" + p not in skip]
        save(path, {"query": q, "ids": ids, "count": r["count"]})
        print(s, r["count"], len(ids))
    suite.refine()


def select():
    snap = snapshot()
    ids = set(snap["ids"]) | set(snap["additional_assets"])
    dois = set(snap["dois"])
    rows = suite.roster()
    for s, lab in prepare()["seeds"].items():
        accepted = {}
        for p, proof in rows[s].items():
            if p not in ids and proof["doi"] not in dois:
                accepted[p] = proof
                ids.add(p)
                dois.add(proof["doi"])
        assert len(accepted) <= 12
        row = {
            "accepted": accepted,
            "confirmed": lab["findings"],
            "seed_sha": digest(seed_xml(s)),
        }
        save(ROOT / "selected" / f"{s}.json", row)
    save(ROOT / "seeds.json", sorted(rows))


def visual():
    engine.cv.setNumThreads(1)
    rows = h.engine.selected()
    jobs = []
    for s, r in rows.items():
        path = ROOT / "visual" / f"{s}.json"
        if path.exists() and set(read(path)["figures"]) != {s, *r["accepted"]}:
            path.unlink()
        if not path.exists() and r["accepted"]:
            jobs.append(s)
    v.batch(engine.pooled, sorted(jobs, key=lambda s: -len(rows[s]["accepted"])), 5)


def specialized(job):
    import numpy as np

    from tools.scanners import (
        border_overlap_single_channel_fluorescence_scanner as border,
    )
    from tools.scanners import (
        within_paper_blot_rotation_flip_speckle_v4_scanner as blot,
    )

    s, p = job
    dst = ROOT / "special" / f"{p}.json"
    if dst.exists():
        return
    xml = v.xml(s, p)
    caps = engine.ix.flow.captions(parse(xml.read_bytes()))
    panels = []
    rows = []
    images = []
    for path in v.images(xml.parent):
        panels.extend(
            border.segment(border.decode(str(path)), str(path), caps.get(path.stem, ""))
        )
        r = {"paper": p, "path": str(path), "sha": digest(path)}
        for info, data in blot.segment(r):
            rows.append(dict(r, **info))
            images.append(
                np.frombuffer(data, dtype="uint8").reshape(
                    info["box"][3], info["box"][2]
                )
            )
    stats = {}
    edges = list(border.compare(panels, stats))
    seeds = list(blot.propose(images, rows)) if rows else []
    hits = blot.matches(images, rows, seeds)
    save(
        dst,
        {
            "panels": [
                {"path": a.figure, "box": a.box, "channels": a.channels} for a in panels
            ],
            "stats": stats,
            "edges": edges,
            "strips": rows,
            "proposals": len(seeds),
            "blots": hits,
        },
    )
    print(p, len(panels), len(rows), len(edges), len(hits))


def clouds(s):
    path = ROOT / "clouds" / f"{s}.json"
    if not path.exists() or read(path).get("members") != list(
        h.engine.selected()[s]["accepted"]
    ):
        suite.clouds(s)
        save(path, dict(read(path), members=list(h.engine.selected()[s]["accepted"])))


def active():
    return [s for s, r in h.engine.selected().items() if r["accepted"]]


def extra():
    engine.cv.setNumThreads(1)
    v.batch(specialized, base.siblings(), 3)
    v.batch(clouds, active(), 3)


def quantitative():
    engine.cv.setNumThreads(1)
    base.numeric()
    save(ROOT / "denominators.json", suite.denominator_check())
    engine.references()
    base.books()
    base.vectors()


def proposals():
    for folder in ("visual", "intra", "special", "clouds", "clone"):
        for f in sorted((ROOT / folder).glob("*.json")):
            r = read(f)
            if folder == "special":
                for hit in r["edges"]:
                    yield (
                        "edge",
                        [
                            (r["panels"][hit[i]]["path"], r["panels"][hit[i]]["box"])
                            for i in ("first", "second")
                        ],
                        hit["transform"],
                    )
                for hit in r["blots"]:
                    pair = []
                    for k, b in zip(["i", "j"], hit["boxes"]):
                        strip = r["strips"][hit[k]]
                        x, y = strip["box"][:2]
                        pair.append((strip["path"], [x + b[0], y + b[1], *b[2:]]))
                    yield "blot", pair, hit["mode"]
            elif folder == "clouds":
                for hit in r["hits"]:
                    pp = [r["panels"][i] for i in hit["ids"]]
                    if hit["raster"]["passed"] and any(
                        t["paper"] != f.stem for t in pp
                    ):
                        yield "cloud", [(t["path"], t["box"]) for t in pp], "identity"
            elif folder == "clone":
                if f.stem in prepare()["seeds"]:
                    continue
                for path, val in r.items():
                    for hit in val["hits"]:
                        x, y, _w, _hgt = hit["region"]
                        boxes = (
                            [hit["region"]] * 2
                            if hit["kind"] == "W3"
                            else [
                                [x + u, y + t, a, b]
                                for u, t, a, b in (hit["src"], hit["dst"])
                            ]
                        )
                        yield hit["kind"], [(path, b) for b in boxes], "identity"
            else:
                for hit in r["hits"]:
                    if hit.get("scope") == "seed_only":
                        continue
                    boxes = hit.get("boxes") or [x["box"] for x in hit["panels"]]
                    yield (
                        hit["detector"],
                        list(zip([hit["source"], hit["target"]], boxes)),
                        "identity",
                    )


def paired():
    from functools import lru_cache

    import cv2 as cv
    import numpy as np
    import pymupdf
    from PIL import Image, ImageDraw

    from tools.scanners import (
        within_paper_blot_rotation_flip_speckle_v4_scanner as blot,
    )

    cv.setNumThreads(1)
    dest = ROOT / "paired"
    dest.mkdir(exist_ok=True)

    @lru_cache(24)
    def locate(name):
        f = Path(name)
        jpg = cv.imread(name)
        gray = cv.cvtColor(jpg, cv.COLOR_BGR2GRAY)
        pdf = next(f.parent.glob("PMC*.pdf"), None)
        if not pdf:
            pdf = suite.static_file(
                f.parent, f.parent.name + ".1", f.parent.name + ".1.pdf"
            )
        with pymupdf.open(pdf) as doc:
            if f.name == "bioengineering-10-00617-g001.jpg":
                # The PDF flowchart is composed from hundreds of horizontal slices.
                box = [84, 460, 512, 751]
                assert len(doc[2].search_for("Succeed")) == 2
                pix = doc[2].get_pixmap(
                    matrix=pymupdf.Matrix(3, 3),
                    clip=pymupdf.Rect(box),
                    colorspace=pymupdf.csGRAY,
                )
                im = cv.resize(
                    np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width),
                    gray.shape[::-1],
                )
                meta = {"page": 3, "bbox": box}
            else:
                im, meta = blot.render_pdf(doc, gray)
        meta.pop("text", None)
        return jpg, im, meta

    checked = {}
    for kind, pair, mode in proposals():
        key = json.dumps(pair)
        if key in checked:
            continue
        i = len(checked)
        rec = {"kind": kind, "pair": pair, "mode": mode}
        checked[key] = rec
        page = Image.new("RGB", (720, 184), "white")
        draw = ImageDraw.Draw(page)
        draw.text(
            (4, 2),
            f"{i} {kind} {Path(pair[0][0]).parent.name}   PMC A/B                     PDF A/B    {mode}",
            fill="black",
        )
        crops = [[], []]
        meta = []
        try:
            for j, (name, (x, y, w, hgt)) in enumerate(pair):
                jpg, pdf, loc = locate(name)
                meta.append(loc)
                for k, a in enumerate((jpg, pdf)):
                    b = a[max(0, y - 14) : y + hgt + 14, max(0, x - 14) : x + w + 14]
                    tile = Image.fromarray(b[:, :, ::-1] if not k else b)
                    tile.thumbnail((176, 157))
                    page.paste(tile, (j * 180 + k * 360, 20))
                    crops[k].append(
                        (cv.cvtColor(a, cv.COLOR_BGR2GRAY) if not k else a)[
                            y : y + hgt, x : x + w
                        ]
                    )
            rec["registration"] = meta
            for label, (a, b) in zip(["jpeg", "pdf"], crops):
                if mode != "identity":
                    a = cv.flip(
                        a,
                        {"horizontal": 1, "vertical": 0, "180": -1, "rotate180": -1}[
                            mode
                        ],
                    )
                b = cv.resize(b, a.shape[::-1], interpolation=cv.INTER_AREA)
                rec[label] = {
                    "raw": blot.corr(a, b),
                    "residual": blot.corr(blot.residual(a), blot.residual(b)),
                    "control": blot.corr(
                        blot.residual(a), np.roll(blot.residual(b), 7, 1)
                    ),
                }
        except (ValueError, cv.error, OSError) as exc:
            rec["error"] = str(exc)
            print("unresolved", i, name, exc)
        page.save(dest / f"{i}.png")
    save(dest / "measurements.json", list(checked.values()))
    for i in range(0, len(checked), 16):
        out = Image.new("RGB", (1440, 184 * 8), "white")
        for n in range(i, min(i + 16, len(checked))):
            out.paste(
                Image.open(dest / f"{n}.png"), (720 * (n % 2), 184 * ((n - i) // 2))
            )
        out.save(dest / f"sheet-{i}.jpg", quality=93)


def table_closure(headers, rows):
    """Check adjacent CI/P columns and repeated partitions of binary marker status."""
    import itertools
    import math

    out = []
    blocks = {}
    for j, header in enumerate(headers[:-1]):
        if (
            re.search(
                r"\b(?:hr|or|rr|hazard ratio|odds ratio|risk ratio)\b",
                header,
                re.IGNORECASE,
            )
            and "95" in header
            and re.search(r"\bp\b", headers[j + 1], re.IGNORECASE)
            and "trend" not in headers[j + 1].lower()
        ):
            for r in rows:
                m = re.fullmatch(r"([\d.]+)\s*\(([\d.]+)\s*[-–,]\s*([\d.]+)\)", r[j])
                p = re.fullmatch(r"(0\.\d+)[*∗]?", r[j + 1])
                if not m or not p:
                    continue
                hr, lo, hi = map(float, m.groups())
                pv = float(p[1])
                if not 0 < lo < hr < hi:
                    continue
                if (pv < 0.025 and lo < 0.98 and hi > 1.02) or (
                    pv > 0.08 and (lo > 1.02 or hi < 0.98)
                ):
                    out.append(
                        {
                            "issue": "CI/P",
                            "label": r[0],
                            "column": header,
                            "hr": hr,
                            "ci": [lo, hi],
                            "p": pv,
                            "log_center": math.sqrt(lo * hi),
                        }
                    )
        if not (
            j >= 2
            and header.lower().endswith("high")
            and headers[j + 1].lower().endswith("low")
        ):
            continue
        groups = {}
        label = None
        for r in rows:
            if r[0] and not any(r[1:]):
                label = r[0]
                groups[label] = [0, 0, 0]
            if label and all(re.match(r"^\d+\b", r[k]) for k in [1, j, j + 1]):
                counts = [int(re.match(r"^\d+", r[k])[0]) for k in [1, j, j + 1]]
                if counts[0] != sum(counts[1:]):
                    out.append({"issue": "row", "label": r[0], "counts": counts})
                groups[label] = [a + b for a, b in zip(groups[label], counts)]
        blocks[header] = groups
    for marker, groups in blocks.items():
        for a, b in itertools.combinations(groups, 2):
            x, y = groups[a], groups[b]
            if x[0] and y[0] and (max(x[1] - y[1], x[2] - y[2]) > max(0, x[0] - y[0])):
                out.append(
                    {"issue": "partition", "marker": marker, "groups": {a: x, b: y}}
                )
    return out


def scan_tables():
    from tools.scanners.effect_ci_table_closure_scanner import grid

    results = {}
    for s, p in base.siblings():
        for i, t in enumerate(parse(v.xml(s, p).read_bytes()).iter("table"), 1):
            header, rows = grid(t)
            if issues := table_closure(header, rows):
                results.setdefault(p, []).append(
                    {"table": i, "issues": issues, "header": header, "rows": rows}
                )
    return results


def closure():
    save(ROOT / "closure.json", scan_tables())


TABLES = {
    "PMC9937765": (
        4,
        (44, 403, 555, 556),
        "Cox CI/P disagreement",
        "Table 1 reports adjusted CASC2 HR 1.879 (95% CI 0.711–2.425), P=0.004. Six CI/P pairs disagree on significance under matched two-sided inference. Check test definitions and transcription against the Cox output.",
    ),
    "PMC6599676": (
        14,
        (180, 434, 580, 667),
        "Inconsistent marker totals",
        "In Table 3, VEGFA-high counts total 63 by stage and 57 by nodal status among the same 90 cases. MIF-high totals 43 among 74 graded cases versus 33 among all 90. Missing grades alone cannot explain this. Check classification thresholds and column assignment.",
    ),
}


def table_proof(p, draw=False):
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    page, box, kind, summary = TABLES[p]
    xml = v.xml(engine.papers()[p]["seed"], p)
    pdf = xml.with_suffix(".pdf")
    (rec,) = read(ROOT / "closure.json")[p]
    with pymupdf.open(pdf) as doc:
        src = doc[page - 1]
        text = src.get_text(clip=pymupdf.Rect(box))
        pix = src.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=pymupdf.Rect(box))

    def tokens(t):
        return re.findall(r"\d+(?:\.\d+)?", t)

    numbers = tokens(text)
    # Require all numeric tokens in order, including non-flagged comparator rows.
    flat = tokens(" ".join(" ".join(r) for r in rec["rows"]))
    assert any(numbers[i : i + len(flat)] == flat for i in range(len(numbers)))
    if p == "PMC9937765":
        assert len(rec["issues"]) == 6 and rec["issues"][4]["p"] == 0.004
        assert "CASC2" in text and "Cox" in text
    else:
        assert len(rec["issues"]) == 3 and "VEGFA" in text and "MIF" in text
        assert "90 breast tumor specimens" in engine.plain(parse(xml.read_bytes()))
    dst = ROOT / "verification" / p / "paired.png"
    if draw:
        dst.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (pix.width + 940, max(pix.height + 56, 440)), "white")
        d = ImageDraw.Draw(img)
        font = ImageFont.truetype("DejaVuSans.ttf", 18)
        d.text(
            (14, 10),
            f"{p}   JATS XML   Table {rec['table']}",
            font=font,
            fill="#194878",
        )
        d.text((944, 10), f"Published PDF   p. {page}", font=font, fill="#194878")
        img.paste(
            Image.frombytes("RGB", (pix.width, pix.height), pix.samples), (940, 44)
        )
        cols = (
            [8, 390, 586, 676, 855]
            if p == "PMC9937765"
            else [8, 196, 286, 398, 520, 605, 718, 832]
        )
        titles = (
            ["Term", "HR (95% CI)", "P", "Adj HR (95% CI)", "P"]
            if p == "PMC9937765"
            else ["Variable", "Cases", "MIF high", "Low", "P", "VEGFA high", "Low", "P"]
        )
        for i, row in enumerate([titles, *rec["rows"]]):
            for x, val in zip(cols, row):
                d.text(
                    (x, 52 + 34 * i),
                    val,
                    font=ImageFont.truetype("DejaVuSans.ttf", 15),
                    fill="black" if i else "#194878",
                )
        img.save(dst)
    return {
        "summary": summary,
        "detector": kind,
        "xml_table": rec,
        "pdf_text": text,
        "page": page,
        "box": box,
        "xml": digest(xml),
        "pdf": digest(pdf),
        "panel_sha": digest(dst),
    }


def cloud_check(s):
    engine.cv.setNumThreads(1)
    original = read(ROOT / "clouds" / f"{s}.json")
    original.pop("members")
    result = suite.constellation(original["figures"])
    assert original == json.loads(v.w.encode(result)), s
    print(s, "ok")


def recheck():
    v.batch(cloud_check, active(), 4)
    save(
        ROOT / "cloud-recheck.json",
        {s: digest(ROOT / "clouds" / f"{s}.json") for s in active()},
    )


VISUAL = {
    "PMC4253418": (
        "histology_reuse",
        "Figure 5B shows matching histology fields under Das and Ful+Das. The caption describes separate treatment groups. Check the original slides and panel assignment.",
    ),
    "PMC3418296": (
        "loading_control",
        "Figures 2C and 3A show closely matching seven-lane calnexin strips. The time labels differ in lanes 2, 3, 6 and 7. Check whether the control was shared and which time course is correct.",
    ),
}


def image_proof(p, draw=False):
    import cv2 as cv
    import numpy as np
    import pymupdf
    from PIL import Image, ImageDraw, ImageFont

    from tools.scanners import (
        within_paper_blot_rotation_flip_speckle_v4_scanner as blot,
    )

    cv.setNumThreads(1)
    kind, summary = VISUAL[p]
    xml = v.xml(engine.papers()[p]["seed"], p)
    pdf = xml.with_suffix(".pdf")
    hist = p == "PMC4253418"
    if hist:
        (hit,) = read(ROOT / "intra" / f"{p}.json")["hits"]
        paths = [hit["source"], hit["target"]]
        boxes = [[209, 405, 147, 124], [361, 273, 147, 124]]
        context = [[195, 393, 168, 141], [347, 261, 168, 141]]
    else:
        scan = read(ROOT / "special" / f"{p}.json")
        (hit,) = scan["blots"]
        strips = [scan["strips"][hit[k]] for k in ("i", "j")]
        paths = [x["path"] for x in strips]
        boxes = [x["box"] for x in strips]
        context = [[0, 255, 330, 162], [0, 0, 330, 310]]
    matrix = np.array(hit["matrix"], dtype="f")
    images = []
    registrations = []
    with pymupdf.open(pdf) as doc:
        for name in paths:
            jpeg = cv.imread(name, 0)
            rendered, meta = blot.render_pdf(doc, jpeg)
            meta.pop("text", None)
            registrations.append(meta)
            images.append([jpeg, rendered])

    def cut(img, box):
        x, y, w, hgt = box
        return img[y : y + hgt, x : x + w]

    def measure(a, b):
        if hist:
            # Stay clear of labels, borders, and the scale bars.
            roi = [222, 433, 106, 65]
            u = cut(a, roi)
            t = cut(
                cv.warpAffine(
                    b, matrix, a.shape[::-1], flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP
                ),
                roi,
            )
        else:
            u = cut(a, boxes[0])
            t = cv.warpAffine(
                cut(b, boxes[1]),
                matrix,
                u.shape[::-1],
                flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP,
            )
            u, t = [x[2:-2, 3:-3] for x in (u, t)]
        x, y = blot.residual(u), blot.residual(t)
        result = {
            "raw": blot.corr(u, t),
            "residual": blot.corr(x, y),
            "shifts": [blot.corr(x, np.roll(y, k, axis=1)) for k in (-13, -7, 7, 13)],
        }
        if not hist:
            result["flank"] = blot.measure(u, t)
        return result

    measurements = {k: measure(*z) for k, z in zip(["jpeg", "pdf"], zip(*images))}
    for score in measurements.values():
        assert (
            score["residual"] > 0.90
            and score["residual"] - max(map(abs, score["shifts"])) > 0.38
        )
        if not hist:
            assert score["flank"]["bg"] > 0.8
    dst = ROOT / "verification" / p / "paired.png"
    if draw:
        dst.parent.mkdir(parents=True, exist_ok=True)
        canvas = Image.new("RGB", (1360, 640 if not hist else 670), "white")
        d = ImageDraw.Draw(canvas)
        font = ImageFont.truetype("DejaVuSans.ttf", 19)
        for i, (fmt, scores) in enumerate(measurements.items()):
            left = 680 * i
            d.text(
                (left + 12, 12),
                p
                + "   "
                + ("PMC JPEG" if i == 0 else "Published PDF")
                + "   "
                + ("Fig. 5B" if hist else "Figs. 2C and 3A"),
                fill="#164e78",
                font=font,
            )
            for j in range(2):
                im = images[j][i]
                view = Image.fromarray(cut(im, context[j]))
                w = 315
                view = view.resize((w, round(w * view.height / view.width)))
                canvas.paste(view, (left + 10 + 335 * j, 45))
                roi = Image.fromarray(cut(im, boxes[j]))
                if hist:
                    roi = roi.resize((315, 266))
                    canvas.paste(roi, (left + 10 + 335 * j, 350))
                else:
                    roi = roi.resize((638, 78))
                    canvas.paste(roi, (left + 15, 389 + 110 * j))
                    d.text(
                        (left + 15, 361 + 110 * j),
                        [
                            "2C    0  /  15m  /  30m  /  1h  /  2h  /  4h  /  6h",
                            "3A    0  /  5m  /  15m  /  1h  /  2h  /  6h  /  12h",
                        ][j],
                        font=font,
                        fill="black",
                    )
            d.text(
                (left + 15, canvas.height - 40),
                f"Residual r = {scores['residual']:.3f}     Largest |shift r| = {max(map(abs, scores['shifts'])):.3f}",
                font=font,
                fill="#164e78",
            )

        canvas.save(dst)
    return {
        "detector": kind,
        "summary": summary,
        "xml": digest(xml),
        "pdf": digest(pdf),
        "paths": paths,
        "jpeg_sha": [digest(Path(x)) for x in paths],
        "registration": registrations,
        "measurements": measurements,
        "boxes": boxes,
        "matrix": hit["matrix"],
        "panel_sha": digest(dst),
    }


def verify(p, draw=False):
    result = (table_proof if p in TABLES else image_proof)(p, draw)
    return json.loads(v.w.encode(result))


def metrics():
    from collections import Counter

    snap = snapshot()
    pool = prepare()
    labs = h.engine.selected()
    ids = engine.papers()
    assert len(labs) == 40 and len(pool["rescued"]) == 28
    assert not (ids.keys() & (set(snap["ids"]) | set(snap["additional_assets"])))
    assert (
        len(ids)
        == sum(len(z["accepted"]) for z in labs.values())
        == len({z["doi"] for z in ids.values()})
    )
    assert (
        set(ids)
        == set(read(ROOT / "notices.json"))
        == set(read(ROOT / "versions.json"))
    )
    assert all(t == p + ".1" for p, t in read(ROOT / "versions.json").items())

    def rows(folder, items):
        return [read(ROOT / folder / f"{p}.json") for p in items]

    visual = rows("visual", active())
    clouds = rows("clouds", active())
    for s, x, y in zip(active(), visual, clouds, strict=True):
        assert set(x["figures"]) == {s, *labs[s]["accepted"]}
        assert sum(x["figures"].values()) == len(y["figures"])
        assert len(x["pairs"]) == len(x["figures"]) * (len(x["figures"]) - 1) // 2
    intra = rows("intra", ids)
    special = rows("special", ids)
    clones = [a for t in rows("clone", ids) for a in t.values()]
    n_fig = sum(r["figures"] for r in intra)
    assert (
        n_fig
        == len(clones)
        == sum(x["figures"][p] for x in visual for p in x["figures"] if p in ids)
    )
    nums = rows("numeric", ids)
    books = [read(f) for f in sorted((ROOT / "books").glob("*/*.json"))]
    assert not any(b.get("error") for b in books)
    assert {b["path"] for b in books} == {
        str(f)
        for f in (ROOT / "papers").glob("*/*/*")
        if f.suffix.lower() in (".xls", ".xlsx", ".csv")
    }
    refs = read(ROOT / "references.json")
    triage = sum((base.triage(t) for t in nums), Counter())
    plots = sum((Counter(t["curves"]["counts"]) for t in nums), Counter())
    pairs = sum(len(x["pairs"]) for x in visual)
    surviving = {ids[p]["seed"] for p in TABLES | VISUAL}
    raw1 = sum(h["scope"] != "seed_only" for x in visual for h in x["hits"]) + sum(
        len(r["hits"]) for r in intra
    )
    raw2 = sum(k == "cloud" for k, _, _ in proposals())
    raw7 = (
        sum(triage.values())
        - triage["curves"]
        - triage["scatter"]
        + sum(len(r["hits"]) for r in refs.values())
        + len(read(ROOT / "denominators.json"))
        + sum(len(r["issues"]) for t in read(ROOT / "closure.json").values() for r in t)
    )
    raw8 = sum(
        len(b["formula"])
        + len(b["computed"])
        + sum(len(t["matches"]) + len(t["summaries"]) for t in b["sheets"])
        for b in books
    )
    categories = Counter(k for k, _ in VISUAL.values())
    pillars = [
        (
            "Visual / FACS / blot",
            pairs,
            "lab paper pairs",
            raw1,
            categories["histology_reuse"],
        ),
        (
            "Constellations",
            sum(len(t["panels"]) for t in clouds),
            "panels including seeds",
            raw2,
            0,
        ),
        (
            "Channel / border",
            sum(t["stats"]["tested"] for t in special),
            "eligible panel pairs",
            sum(len(t["edges"]) for t in special),
            0,
        ),
        (
            "Blot v4",
            sum(len(t["strips"]) for t in special),
            "strips",
            sum(len(t["blots"]) for t in special),
            categories["loading_control"],
        ),
        (
            "Clone stamp",
            sum(len(t["panels"]) for t in clones),
            "regions",
            sum(len(t["hits"]) for t in clones),
            0,
        ),
        ("PDF vector", len(nums), "PDFs", triage["curves"] + triage["scatter"], 0),
        (
            "Tables / references",
            sum(t["tables"] for t in nums),
            "tables",
            raw7,
            len(TABLES),
        ),
        ("Source data", len(books), "workbooks", raw8, 0),
    ]
    assessed = Counter(
        t.split(":")[0] if isinstance(t, str) else "eligible"
        for s in labs
        for t in read(ROOT / "assess" / f"{s}.json").values()
    )
    return {
        "pmcids_excluded": len(snap["ids"]),
        "extra_files": len(snap["additional_assets"]),
        "effective_exclusions": len(snap["ids"]) + len(snap["additional_assets"]),
        "seeds": len(labs),
        "rescued": len(pool["rescued"]),
        "new": len(NEW),
        "active": len(active()),
        "rescued_active": len(set(active()) & set(pool["rescued"])),
        "assessed": assessed,
        "siblings": len(ids),
        "rescued_siblings": sum(t["seed"] in pool["rescued"] for t in ids.values()),
        "figures": n_fig,
        "pairs": pairs,
        "seed_pairs": len(ids),
        "sibling_pairs": pairs - len(ids),
        "plots": plots,
        "pages": sum(n["curves"]["pages"] for n in nums),
        "references": sum(t["count"] for t in refs.values()),
        "table_checks": sum(sum(n["checks"].values()) for n in nums),
        "sources": Counter(Path(b["path"]).suffix.lower() for b in books),
        "formula_cells": sum(b.get("formula_cells", 0) for b in books),
        "positive_labs": len(surviving),
        "active_rate": 100 * len(surviving) / len(active()),
        "portfolio_rate": 100 * len(surviving) / len(labs),
        "pillars": [
            {"name": k, "screened": n, "unit": u, "raw": r, "verified": t}
            for k, n, u, r, t in pillars
        ],
    }


def screen():
    # Serial stages avoid concurrent creation of the same multi-page TIFF previews.
    visual()
    engine.within_all()
    extra()
    quantitative()
    closure()
    engine.notices()
    suite.versions()
    paired()
    recheck()


def manifest():
    paths = [
        "selected",
        "visual",
        "intra",
        "special",
        "clone",
        "clouds",
        "papers",
        "numeric",
        "books",
        "verification",
        "paired",
        "crossref",
        "assess",
    ]
    files = [
        f
        for parent in paths
        for f in (ROOT / parent).rglob("*")
        if f.is_file() and not f.name.startswith("viewsheet")
    ]
    files.extend(
        ROOT / (k + ".json")
        for k in [
            "start",
            "seeds",
            "pool",
            "excluded",
            "metrics",
            "closure",
            "denominators",
            "references",
            "notices",
            "versions",
            "vector-recheck",
            "cloud-recheck",
        ]
    )
    return {str(f.relative_to(ROOT)): digest(f) for f in sorted(files)}


def freeze():
    for p in TABLES | VISUAL:
        save(ROOT / "verification" / p / "evidence.json", verify(p, True))
    save(ROOT / "metrics.json", metrics())
    save(ROOT / "manifest.json", manifest())


def replay():
    recorded = read(ROOT / "manifest.json")
    assert manifest() == recorded
    assert scan_tables() == read(ROOT / "closure.json")
    pairs = read(ROOT / "paired/measurements.json")
    assert all("jpeg" in x and "pdf" in x for x in pairs)
    assert {json.dumps(x["pair"]) for x in pairs} == {
        json.dumps(pair) for _, pair, _ in proposals()
    }
    assert metrics() == read(ROOT / "metrics.json")
    assert all(read(ROOT / "vector-recheck.json").values()) and set(
        read(ROOT / "vector-recheck.json")
    ) == set(engine.papers())
    assert read(ROOT / "cloud-recheck.json") == {
        s: digest(ROOT / "clouds" / f"{s}.json") for s in active()
    }
    assert suite.denominator_check() == read(ROOT / "denominators.json")
    for p in TABLES | VISUAL:
        assert verify(p) == read(ROOT / "verification" / p / "evidence.json")
    return {
        "files": len(recorded),
        "verified": len(VISUAL | TABLES),
        "cloud_rescans": len(active()),
        "vector_rescans": len(engine.papers()),
        "manifest_sha256": digest(ROOT / "manifest.json"),
    }


NAME = "contagion_portfolio_hunter_v8_w32"
IDEAS = [
    (
        "Time-course control lane remapping",
        "Read lane time labels as ordered durations above aligned controls. Require concordant background texture in both formats and multiple incompatible time assignments after checking reversals, lane breaks and shared lysate disclosures.",
    ),
    (
        "Nested tissue-array margin bounds",
        "Group binary stain totals by antigen, threshold and cohort. Compare every partial stratum with the complete cohort. Exclude changes in scoring, unavailable specimen notes and separately normalized strata before flagging a subset larger than its parent.",
    ),
    (
        "Gate-independent event witnesses",
        "Mask axes, tick labels and quadrant lines in both plots. Fit an affine map on interior events and require replication on held-out sparse events in a PDF render. Calibrate against unrelated plots with identical gates.",
    ),
]


def register():
    from datetime import datetime

    checks = replay()
    m = metrics()
    ids = engine.papers()
    start = read(ROOT / "start.json")
    stamp = now()
    elapsed = (
        datetime.fromisoformat(stamp) - datetime.fromisoformat(start)
    ).total_seconds()
    count = len(ids)
    raw = sum(r["raw"] for r in m["pillars"])
    nitems = m["figures"] + sum(r["screened"] for r in m["pillars"][5:])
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
    evidence = {p: verify(p) for p in VISUAL | TABLES}
    with sqlite3.connect("file:audit.db?mode=rw", uri=True, timeout=60) as db:
        db.execute("pragma foreign_keys=on")
        db.execute("begin immediate")
        if db.execute(
            "select 1 from sweep_runs where scanner_name=?", (NAME,)
        ).fetchone():
            raise RuntimeError("already registered")
        assert set(receipt["seeds"]) <= engine.confirmed(db).keys()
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
                f"40 confirmed High/Critical seeds (28 previously unscreened portfolios, 12 new), {count} previously unseen PMC OA coauthored papers. Counts exclude seed papers from yield.",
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
                "review": str(ROOT / "README.md"),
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
    save(ROOT / "replay.json", checks)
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


def run():
    discovery()
    evaluate()
    broaden()
    evaluate()
    fetch()
    select()
    screen()


if __name__ == "__main__":
    stages = {
        fn.__name__: fn
        for fn in (
            run,
            discovery,
            evaluate,
            broaden,
            fetch,
            select,
            screen,
            freeze,
            replay,
            register,
        )
    }
    print(stages[sys.argv[1]]())
