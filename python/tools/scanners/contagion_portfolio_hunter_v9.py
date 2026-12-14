"""Wave 34. Run as a module with prepare, discover, acquire, screen or replay."""

import json
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools.scanners import contagion_portfolio_hunter_v8 as old
from tools.scanners.contagion_portfolio_hunter import (
    digest,
    extract,
    parse,
    read,
    save,
    seed_xml,
    seniors,
)

ROOT = Path("data/sweeps/contagion_portfolio_v9_w34")
NAME = "contagion_portfolio_hunter_v9"
base, engine, h, v, suite = old.base, old.engine, old.h, old.v, old.suite
fold, keys, now = old.fold, old.keys, old.now


# v8's private engine is reused only in the CLI process.
def configure():
    old.ROOT = suite.ROOT = base.ROOT = engine.ROOT = h.ROOT = h.engine.ROOT = (
        v.ROOT
    ) = ROOT
    engine.BRIDGE = ROOT / "bridge"
    engine.cv.setNumThreads(1)


def already_seen_pmcids(db, data=Path("data")):
    seen = set()
    for (p,) in db.execute(
        "select pmcid from papers union select id from papers where upper(id) like 'PMC%' union select paper_id from scanner_hits where upper(paper_id) like 'PMC%'"
    ):
        p = str(p).strip().upper()
        if p.isdigit():
            p = "PMC" + p
        if old.ID.fullmatch(p):
            seen.add(p)
    for d in (data / "papers").glob("PMC*"):
        if old.ID.fullmatch(d.name) and any(
            f.is_file() and f.stat().st_size for f in d.glob("*.xml")
        ):
            seen.add(d.name)
    return seen


def history():
    waves, prior = old.prior.history()
    for ver in (7, 8):
        folder = next(ROOT.parent.glob(f"contagion_portfolio_v{ver}_w*"))
        receipt = read(folder / "receipt.json")
        manifest = read(folder / "manifest.json")
        assert digest(folder / "manifest.json") == receipt["manifest_sha256"]
        ids = sorted(receipt["seeds"])
        waves.append(ids)
        for s in ids:
            src = next((folder / "papers" / s / s).glob("PMC*.xml"))
            assert digest(src) == manifest[str(src.relative_to(folder))]
            prior[s] = extract(src.read_bytes(), v.CITIES)
    return waves, prior


def prepare():
    if (ROOT / "pool.json").exists():
        return read(ROOT / "pool.json")
    save(ROOT / "start.json", now())
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        db.execute("begin")
        ids = already_seen_pmcids(db)
        high = engine.confirmed(db)
        dois = {
            x.lower()
            for (x,) in db.execute(
                "select doi from papers union select doi from scanner_hits"
            )
            if x
        }
    print("exclusions", len(ids), "confirmed", len(high))
    if len(ids) > 50000:
        raise ValueError("check exclusion sources")
    save(ROOT / "excluded.json", {"ids": sorted(ids), "dois": sorted(dois)})
    waves, prior = history()
    used = set().union(*(keys(a) for a in prior.values()))
    selected = {}
    excluded = {}
    for s in sorted(high, key=lambda p: -max(high[p])):
        if s in prior:
            continue
        a = extract(seed_xml(s).read_bytes(), v.CITIES)
        if not keys(a) or keys(a) & used:
            excluded[s] = sorted(keys(a) & used) or ["no senior"]
            continue
        if len(selected) == 40:
            break
        used.update(keys(a))
        selected[s] = {"article": a, "findings": high[s], "sha256": digest(seed_xml(s))}
    pool = {
        "seeds": selected,
        "waves": waves,
        "prior_keys": sorted(set().union(*(keys(a) for a in prior.values()))),
        "confirmed": high,
        "rejected": excluded,
    }
    save(ROOT / "pool.json", pool)
    print("prior", len(prior), "selected", len(selected))
    return pool


# Search anchors and independent department/subject witnesses from the seed JATS.
ANCHORS = {
    "5294247": ("Nanjing Medical University", "oncology|second affiliated"),
    "4253418": ("Anderson Cancer Center", "breast|systems biology"),
    "8741864": (
        "Shandong University",
        "stomatology|bone metabolism|oral and maxillofacial",
    ),
    "3665590": ("Fudan", "pathology|shanghai cancer center"),
    "8208843": ("Albaha OR Marathwada", "computer science|information technology"),
    "2895614": ("Monastir OR Qatar", "immuno oncologie|genetic medicine|weill cornell"),
    "3915131": ("Sun Yat", "maxillofacial|stomatology|oral"),
    "4650544": ("Cleveland Clinic", "stem cell|lerner|molecular medicine"),
    "3920940": ("Kogarah", "prostate|cancer care|st george"),
    "5340802": ("Southwest Hospital", "gastrointestinal|general surgery"),
    "4669740": ("Xinhua Hospital", "general surgery|biliary|gallbladder"),
    "5424105": (
        "Southern Medical University",
        "stomatology|nanfang|cancer research institute",
    ),
    "8041556": ("Jouf", "computer science|computer and information"),
    "4742173": ("Quanzhou", "oncology|first hospital"),
    "6839096": ("Luke", "medical oncology|cancer institute"),
    "6919451": ("Xuzhou", "endocrinology|diabetes"),
    "6950814": (
        "Guangzhou",
        "guangdong pharmaceutical|molecular clinical pharmacology|fifth affiliated",
    ),
    "13187239": ("Jinzhou", "third affiliated|follicle|reproductive|gynecology"),
    "6949074": ("Nanchang OR Huazhong", "neurosurgery"),
    "4672921": ("Immunexpress", "seattle|brisbane"),
    "12700423": ("Sahand", "chemical engineering"),
    "12635670": ("Wenzhou", "first affiliated|nursing"),
    "13771035": (
        "Hong Kong Polytechnic",
        "civil and environmental|climate resilience|carbon neutrality",
    ),
    "13764880": ("Guadalajara", "nutrigene|nutrigen|biologia molecular"),
}


def initials(x):
    return "".join(t[0] for t in fold(x["given"]).split())


def query(s, a, broad=False):
    org, topic = ANCHORS[s[3:]]
    names = set()
    for x in seniors(a):
        for g in (initials(x), fold(x["given"]), base.compact(x["given"])):
            names.add(f'"{x["family"]} {g}"[au]')
    author = "(" + " OR ".join(sorted(names)) + ")"
    place = "(" + " OR ".join(f'"{t}"' for t in org.split(" OR ")) + ")"
    peers = [
        f'"{x["family"]} {initials(x)}"[au]'
        for x in a["authors"]
        if x not in seniors(a) and x["given"]
    ][:6]
    if broad:
        full = [
            f'"{x["family"]} {base.compact(x["given"])}"[au]'
            for x in seniors(a)
            if x["full"] and len(base.compact(x["given"])) >= 5
        ]
        extra = " OR ".join(full + [author + " AND " + place])
        return f"({extra}) AND open access[filter]"
    witness = " OR ".join(peers + [f'"{t}"' for t in topic.split("|")])
    return f"{author} AND {place} AND ({witness}) AND open access[filter]"


def discover():
    pool = prepare()
    block = set(read(ROOT / "excluded.json")["ids"])
    for broad in (False, True):
        for s, r in pool["seeds"].items():
            path = ROOT / ("broad" if broad else "strict") / (s + ".json")
            if path.exists():
                continue
            q = query(s, r["article"], broad)
            try:
                d = engine.eutils("esearch", term=q, retmax=2000)["esearchresult"]
                ids = ["PMC" + p for p in d["idlist"] if "PMC" + p not in block]
                save(path, {"query": q, "count": d["count"], "ids": ids})
                print(s, broad, d["count"], len(ids))
            except (OSError, ValueError, KeyError) as exc:
                print(s, str(exc)[:250])


# Two correspondence-address collisions and an initials + department + coauthor collision.
ALIASES = {
    "PMC5340802": "PMC5354751",
    "PMC5424105": "PMC5522040",
    "PMC4669740": "PMC3448670",
}


def cohort():
    return {s: r for s, r in prepare()["seeds"].items() if s not in ALIASES}


def tight():
    for s, r in cohort().items():
        path = ROOT / "focused" / f"{s}.json"
        if path.exists():
            continue
        a = r["article"]
        org, topic = ANCHORS[s[3:]]
        names = []
        for x in seniors(a):
            if x["full"]:
                names.extend(
                    f'"{x["family"]} {g}"[au]'
                    for g in sorted({fold(x["given"]), base.compact(x["given"])})
                )
            else:
                names.append(f'"{x["family"]} {initials(x)}"[au]')
        place = " OR ".join(f'"{t}"' for t in org.split(" OR "))
        fields = " OR ".join(f'"{t}"' for t in topic.split("|"))
        q = (
            "("
            + " OR ".join(names)
            + f") AND ({place}) AND ({fields}) AND open access[filter]"
        )
        d = engine.eutils("esearch", term=q, retmax=1000)["esearchresult"]
        save(
            path,
            {"query": q, "count": d["count"], "ids": ["PMC" + p for p in d["idlist"]]},
        )
        print(s, d["count"])


def contacts(tree):
    return set(
        re.findall(
            r"[\w.+-]+@[\w.-]+", " ".join(tree.xpath("//article-meta//text()")).lower()
        )
    )


def links(s, a, b, contact=False):
    org, topic = ANCHORS[s[3:]]
    rows = []
    for x in seniors(a):
        for y in b["authors"]:
            if x["orcid"] and y["orcid"] and x["orcid"] != y["orcid"]:
                continue
            if base.compact(x["family"]) != base.compact(y["family"]):
                continue
            exact = x["full"] and y["full"] and base.compatible(x, y)
            if not exact and (
                x["full"] and y["full"] or not initials(y).startswith(initials(x))
            ):
                continue
            shared = sorted(
                (v.w.fullnames(a) & v.w.fullnames(b)) - {x["name"], y["name"]}
            )
            common = {
                fold(t["family"]) + " " + initials(t) for t in a["authors"] if t != x
            }
            peers = sorted(
                common
                & {
                    fold(t["family"]) + " " + initials(t)
                    for t in b["authors"]
                    if t != y
                }
            )
            aff = fold(" ".join(t["raw"] for t in y["aff"]))
            place = any(fold(o) in aff for o in org.split(" OR "))
            dept = bool(re.search(topic, aff))
            if x["orcid"] and x["orcid"] == y["orcid"]:
                basis = "ORCID"
            elif contact and (place or peers or exact):
                basis = "shared correspondence address"
            elif exact and (len(shared) >= 2 or place and (dept or shared)):
                basis = "full name and affiliation or coauthors"
            elif not exact and place and dept and len(peers) >= 2:
                basis = "initials, institution, department and multiple coauthors"
            else:
                continue
            rows.append(
                {
                    "seed_author": x,
                    "candidate_author": y,
                    "basis": basis,
                    "coauthors": shared,
                    "initial_pairs": peers,
                }
            )
    return rows


def assess(s, p, a, known, addresses):
    version = p + ".1"
    f = suite.static_file(ROOT / "xml", version, version + ".xml")
    data = f.read_bytes()
    b = extract(data, v.CITIES)
    doi = b["doi"]
    if (
        b["pmcid"].removeprefix("PMC") != p[3:]
        or not doi
        or doi in known
        or b["kind"] != "research-article"
    ):
        return "type or identifier"
    tree = parse(data)
    if tree.xpath(
        './/related-article[contains(@related-article-type,"retract") or contains(@related-article-type,"concern")]'
    ):
        return "notice"
    matches = links(s, a, b, bool(addresses & contacts(tree)))
    if s == "PMC5294247":
        matches = [m for m in matches if m["basis"] == "shared correspondence address"]
    if not matches:
        return "identity"
    cr = h.engine.crossref(p, doi)
    proof = base.corroborate({"doi": doi, "links": matches}, cr)
    if (
        not proof
        or cr.get("update-to")
        or cr.get("updated-by")
        or proof["citations"] is None
    ):
        return "Crossref"
    suite.static_file(ROOT / "pdf", version, version + ".pdf")
    return dict(proof, seed=s, doi=doi, title=b["title"])


def obtain(job):
    s, p = job
    folder = ROOT / "papers" / s / p
    folder.mkdir(parents=True, exist_ok=True)
    src = seed_xml(s) if p == s else ROOT / "xml" / (p + ".1.xml")
    tree = parse(src.read_bytes())
    version = (
        tree.findtext('front/article-meta/article-id[@pub-id-type="pmcid-ver"]')
        or p + ".1"
    )
    if not (folder / src.name).exists():
        (folder / src.name).write_bytes(src.read_bytes())
    if s != p:
        pdf = ROOT / "pdf" / (version + ".pdf")
        if not (folder / pdf.name).exists():
            (folder / pdf.name).hardlink_to(pdf)
    names = tree.xpath(
        '//*[self::graphic or self::media or self::supplementary-material or self::inline-graphic]/@*[local-name()="href"]'
    )
    missing = {}
    for name in sorted(set(names)):
        if Path(name).suffix.lower() not in {
            ".jpg",
            ".jpeg",
            ".tiff",
            ".tif",
            ".png",
            ".webp",
            ".xlsx",
            ".xls",
            ".csv",
        }:
            continue
        try:
            suite.static_file(folder, version, name)
        except (OSError, ValueError, AssertionError) as exc:
            missing[name] = str(exc)
    save(ROOT / "assets" / f"{p}.json", {"missing": missing, "version": version})


def acquire(extension=False):
    snap = read(ROOT / "excluded.json")
    block = set(snap["ids"])
    known = set(snap["dois"])
    pool = cohort()

    if extension:
        block.update(read(ROOT / "extension-exclusions.json"))
        block.update(engine.papers())
        known.update(r["doi"] for r in engine.papers().values())
        pool = {
            s: r
            for s, r in pool.items()
            if not (ROOT / "selected" / f"{s}.json").exists()
        }

    def one(s):
        path = ROOT / "assess" / f"{s}.json"
        log = read(path) if path.exists() else {}
        a = pool[s]["article"]
        addresses = contacts(parse(seed_xml(s).read_bytes()))
        count = sum(isinstance(z, dict) for z in log.values())
        for stage in ["focused", "strict", "broad", "pubmed"]:
            src = ROOT / stage / f"{s}.json"
            if not src.exists():
                continue
            ids = read(src)["ids"]
            if stage in ["strict", "broad"] and len(ids) > 400:
                continue
            if s == "PMC5294247":
                ids = ids[:130]
            for p in ids:
                if count >= 15:
                    break
                if p in block or p in log:
                    continue
                try:
                    result = assess(s, p, a, known, addresses)
                except (OSError, ValueError, KeyError) as exc:
                    result = str(exc)[:200]
                log[p] = result
                count += isinstance(result, dict)
                save(path, log)
        save(path, log)
        print(s, len(log), count)
        return log

    ordered = sorted(pool, key=lambda s: -max(pool[s]["findings"]))
    with ThreadPoolExecutor(9) as th, ThreadPoolExecutor(8) as assets:
        jobs = []
        for s, log in zip(ordered, th.map(one, ordered), strict=True):
            accepted = {}
            for p, r in sorted(log.items()):
                if isinstance(r, dict) and p not in block and r["doi"] not in known:
                    accepted[p] = r
                    block.add(p)
                    known.add(r["doi"])
            save(
                ROOT / "selected" / f"{s}.json",
                {
                    "accepted": accepted,
                    "confirmed": pool[s]["findings"],
                    "seed_sha": pool[s]["sha256"],
                },
            )
            for p in [s, *accepted]:
                jobs.append(assets.submit(obtain, (s, p)))
        for j in jobs:
            j.result()
    engine.normalize_extensions()
    save(ROOT / "seeds.json", sorted(h.engine.selected()))
    print("siblings", len(base.siblings()))


def laboratory(s):
    import numpy as np

    from tools.scanners import colony_plate_xenograft_tumor_forensics_scanner as polar
    from tools.scanners import (
        within_paper_blot_rotation_flip_speckle_v4_scanner as blot,
    )

    polar.setup()
    members = [s, *h.engine.selected()[s]["accepted"]]
    if not all((ROOT / "assets" / f"{p}.json").exists() for p in members):
        raise ValueError(s)
    if len(members) == 1:
        return
    for p in members[1:]:
        engine.numeric((s, p))
    engine.pooled(s)
    for p in members[1:]:
        engine.within((s, p))
    old.clouds(s)
    regions = []
    rows = []
    images = []
    dst = ROOT / "cross" / f"{s}.json"
    if dst.exists():
        return
    for p in members:
        old.specialized((s, p))
        for path in v.images(v.xml(s, p).parent):
            row = {"paper": p, "path": str(path), "sha": digest(path)}
            regions.extend(polar.locate(blot.decode(row), p, str(path)))
            for info, data in blot.segment(row):
                rows.append(dict(row, **info))
                images.append(
                    np.frombuffer(data, dtype="uint8").reshape(
                        info["box"][3], info["box"][2]
                    )
                )
    result = polar.scan(regions)
    proposals = (
        [
            x
            for x in blot.propose(images, rows)
            if rows[x[0]]["paper"] != rows[x[1]]["paper"]
        ]
        if rows
        else []
    )
    cross = blot.matches(images, rows, proposals)
    save(
        dst,
        {
            "strips": rows,
            "proposals": len(proposals),
            "blots": cross,
            "polar": result,
            "members": members,
        },
    )
    print("completed", s, len(members) - 1, len(cross), len(result["hits"]))


def batch():
    seeds = [
        s
        for s, r in h.engine.selected().items()
        if r["accepted"]
        and not (ROOT / "cross" / f"{s}.json").exists()
        and all((ROOT / "assets" / f"{p}.json").exists() for p in [s, *r["accepted"]])
    ]
    print("ready", seeds)
    v.batch(laboratory, seeds, 4)


def molecular():
    from dataclasses import asdict

    from tools.scanners import (
        reagent_hairpin_sirna_amplicon_gencode_v3_scanner as reagent,
    )

    reg = reagent.v2.Registry()
    claims = {
        p: list(reagent.extract(p, parse(v.xml(s, p).read_bytes()), reg))
        for s, p in base.siblings()
    }
    hits = (
        reagent.audit([c for group in claims.values() for c in group], reg)
        if any(claims.values())
        else []
    )
    save(
        ROOT / "molecular.json",
        {
            "index_sha": digest(reagent.v2.INDEX),
            "claims": {p: [asdict(c) for c in group] for p, group in claims.items()},
            "hits": hits,
        },
    )


def bridge():
    for extra in (False, True):
        dst = engine.BRIDGE / ("extension.json" if extra else "fields.json")
        if dst.exists():
            continue
        group = [
            s for s in old.active() if (max(cohort()[s]["findings"]) > 2807) == extra
        ]
        if group:
            bridge_group(group, dst)


def bridge_group(group, dst):
    rasters = [x for s in group for x in engine.files(s)]
    cache = engine.BRIDGE / "features"
    cache.mkdir(parents=True, exist_ok=True)
    v.batch(engine.ix.fields.v2.extract, [(r, cache) for r in rasters], 3)
    save(dst, engine.field_query(rasters))


def quant():
    old.closure()
    save(ROOT / "denominators.json", suite.denominator_check())
    engine.references()
    # v5 keys PMID pages by offset only. Never mix two cohort snapshots.
    for path in (ROOT / "pubmed").glob("*.xml"):
        path.unlink()
    engine.notices()
    suite.versions()


def pubmed():
    for s, row in cohort().items():
        if (
            sum(
                isinstance(r, dict)
                for r in read(ROOT / "assess" / f"{s}.json").values()
            )
            >= 15
        ):
            continue
        path = ROOT / "pubmed" / f"{s}.json"
        if path.exists():
            continue
        org, topic = ANCHORS[s[3:]]
        names = set()
        for x in seniors(row["article"]):
            if x["full"]:
                for g in (
                    fold(x["given"]),
                    base.compact(x["given"]),
                    fold(x["given"]).split()[0],
                ):
                    names.add(f'"{x["family"]} {g}"[fau]')
            else:
                names.add(f'"{x["family"]} {initials(x)}"[au]')
            if x["orcid"]:
                names.add(f"{x['orcid']}[auid]")
        ad = " OR ".join(f'"{t}"[ad]' for t in org.split(" OR ") + topic.split("|"))
        query = (
            "(" + " OR ".join(sorted(names)) + f') AND ({ad}) AND "pubmed pmc"[filter]'
        )
        data = json.loads(
            base.pubmed("esearch", term=query, retmode="json", retmax=600)
        )["esearchresult"]
        ids = []
        for n in range(0, len(data["idlist"]), 120):
            articles = parse(
                base.pubmed(
                    "efetch", id=",".join(data["idlist"][n : n + 120]), retmode="xml"
                )
            )
            for item in articles.iter("PubmedArticle"):
                p = item.findtext('PubmedData/ArticleIdList/ArticleId[@IdType="pmc"]')
                if not p:
                    continue
                names = [
                    {
                        "family": y.findtext("LastName", ""),
                        "given": y.findtext("ForeName", ""),
                    }
                    for y in item.iter("Author")
                ]
                if any(
                    base.compatible(x, y)
                    or not x["full"]
                    and x["family"] == y["family"]
                    and initials(y).startswith(initials(x))
                    for x in seniors(row["article"])
                    for y in names
                ):
                    ids.append(p)
        save(path, {"query": query, "count": data["count"], "ids": ids})
        print(s, data["count"], len(ids))


def legacy_book(file):
    """Expose BIFF cached values and cell addresses to the same physics screen."""
    import struct
    from unittest.mock import patch

    import numpy as np
    import xlrd

    from tools.scanners import preclinical_workbook_physics_scanner as ph

    book = xlrd.open_workbook(file, on_demand=True)
    records = book.get_record_parts
    formulas = []

    def track():
        code, length, data = records()
        if code in (6, 518, 1030):
            i, j = struct.unpack_from("<HH", data)
            formulas.append((name, i, j))
        return code, length, data

    book.get_record_parts = track
    arrays = []
    errors = []
    for name in book.sheet_names():
        sheet = book.sheet_by_name(name)
        cells = []
        labels = []
        for i in range(sheet.nrows):
            for j, c in enumerate(sheet.row(i)):
                if c.ctype == xlrd.XL_CELL_NUMBER:
                    cells.append((i + 1, j + 1, c.value))
                elif c.ctype == xlrd.XL_CELL_TEXT:
                    labels.append((i + 1, j + 1, c.value))
                elif c.ctype == xlrd.XL_CELL_ERROR:
                    errors.append([name, i, j])
        values = np.array(cells, dtype=float).reshape(-1, 3)
        arrays.append(
            (
                name,
                labels,
                values[:, 0].astype(int),
                values[:, 1].astype(int),
                values[:, 2],
            )
        )
        book.unload_sheet(name)
    book.release_resources()
    with patch.object(ph, "sheets", return_value=arrays):
        counts, index = ph.book_index((0, {}))
        matches = list(index.matches())
        review = ph.screen_one((0, {}, next(file.parent.glob("PMC*.xml"))))
    failures = [
        {"formula_error": cell} for cell in errors if tuple(cell) in set(formulas)
    ]
    return {
        "hits": matches + list(ph.splices(matches)) + review["result"] + failures,
        "formula_cells": len(formulas),
        "stats": counts,
        "review": review,
    }


def workbook_scan():
    from unittest.mock import patch

    from tools.scanners import contagion_portfolio_hunter as original

    with patch.object(original, "ROOT", ROOT):
        for file in sorted((ROOT / "papers").glob("*/*/*")):
            if file.parent.name == file.parent.parent.name:
                continue
            if file.suffix.lower() not in {".csv", ".xls", ".xlsx"}:
                continue
            engine.book(file)
            if file.suffix.lower() == ".csv":
                continue
            path = ROOT / "physics" / file.parent.name / (file.name + ".json")
            if not path.exists():
                save(
                    path,
                    legacy_book(file)
                    if file.suffix.lower() == ".xls"
                    else original.physics_screen(file),
                )


def refine_roster():
    import shutil

    # Reject ambiguous initials. Exact address links identify the expansion of W Chen,
    # and the J Li correspondence address contains the full given name.
    seen = set(read(ROOT / "excluded.json")["ids"])
    known = set(read(ROOT / "excluded.json")["dois"])
    for s, row in sorted(cohort().items(), key=lambda t: -max(t[1]["findings"])):
        log = read(ROOT / "assess" / f"{s}.json")
        extra = ROOT / "expanded" / f"{s}.json"
        if extra.exists():
            log.update(read(extra))
        accepted = {}
        for p, r in sorted(log.items()):
            if not isinstance(r, dict) or p in seen or r["doi"] in known:
                continue
            if s == "PMC3915131" and r["link"]["candidate_author"]["name"] not in {
                "jinsong|li",
                "weiliang|chen",
            }:
                log[p] = "ambiguous expansion of initials"
                continue
            accepted[p] = r
            seen.add(p)
            known.add(r["doi"])
        assert len(accepted) <= 15
        dst = ROOT / "selected" / f"{s}.json"
        before = read(dst)["accepted"]
        if set(accepted) != set(before):
            print(
                s, "changed", set(accepted) - set(before), set(before) - set(accepted)
            )
            for p in set(before) - set(accepted):
                src = ROOT / "papers" / s / p
                if src.exists():
                    (ROOT / "discarded").mkdir(exist_ok=True)
                    shutil.move(src, ROOT / "discarded" / p)
            for p in set(accepted) - set(before):
                obtain((s, p))
            for key in ("visual", "clouds", "cross"):
                (ROOT / key / f"{s}.json").unlink(missing_ok=True)
            save(
                dst,
                {
                    "accepted": accepted,
                    "confirmed": row["findings"],
                    "seed_sha": row["sha256"],
                },
            )
        save(ROOT / "assess" / f"{s}.json", log)
    engine.normalize_extensions()
    print("final", len(base.siblings()))


# PDF points, top-left origin. Prespecified review windows are checked anew on replay.
TABLES = {
    "PMC11509948": (
        2,
        5,
        [45, 486, 565, 578],
        ["Placebo Group (n = 38)", "Age (years) 38.1 ± 11.2"],
        "Age dispersion bound",
        "Table 2 (p. 5) gives placebo n=38 and baseline age 38.1 ± 11.2. Methods (p. 2) specify ages 30 to 50. Even widening to [29.5, 51] for recorded ages, the maximum sample SD is below 11.15. Check eligibility exceptions or the SD transcription.",
    ),
    "PMC13810726": (
        1,
        4,
        [40, 244, 540, 682],
        [
            "Non-Amputation (n=479)",
            "Oral agents 183 (38.2%)",
            "Insulin 138 (8.6%)",
            "Insulin + oral agents 158 (33.0%)",
        ],
        "Closed denominator",
        "Table 1 (p. 4) shows 138 (8.6%) for insulin in 479 participants. The three medication counts sum to 479 and 138/479 rounds to 28.8%. Check the printed percentage.",
    ),
    "PMC7586031": (
        1,
        4,
        [302, 65, 598, 280],
        [
            "Coefficient HR",
            "hsa-mir-9-1 7.274 1.442 0.891 2.333 0.054",
            "hsa-mir-105-1 0.511 1.667",
        ],
        "Cox coefficient and HR",
        "Table 1 (p. 4) pairs hsa-mir-9-1 coefficient 7.274 with HR 1.442. Under one Cox model and unit, exp(7.274) is about 1442. The adjacent 0.511 and 1.667 agree within rounding. Check units, model definitions and transcription.",
    ),
    "PMC12891712": (
        2,
        5,
        [145, 430, 540, 593],
        [
            "Beta S.E Wald P OR",
            "TDCIPP −0.354 0.08 19.638 < 0.001 0.692",
            "Combined 1.381 0.195 50.213 < 0.001 4.182",
            "PES −0.331 0.081 16.924 < 0.001 0.718",
        ],
        "Logistic coefficients and ORs",
        "Table 2 (p. 5) gives TDCIPP beta −0.354 and OR 0.692, Combined beta 1.381 and OR 4.182. Under the same model and increment the respective ORs round to 0.702 and 3.979. Check scaling and model output.",
    ),
}


def odds(beta, ratio):
    from math import exp

    lo, hi = exp(beta - 0.0005), exp(beta + 0.0005)
    return {
        "beta": beta,
        "expected": [lo, hi],
        "printed": ratio,
        "disjoint": hi < ratio - 0.0005 or lo > ratio + 0.0005,
    }


def sd_ceiling(n, lo, hi):
    # The sample variance equals n/(n-1) times the empirical population variance.
    return (hi - lo) / 2 * (n / (n - 1)) ** 0.5


def proof(p, draw=False):
    import pymupdf

    row = engine.papers()[p]
    src = v.xml(row["seed"], p)
    pdf = src.with_suffix(".pdf")
    tree = parse(src.read_bytes())
    index, page, box, strings, kind, summary = TABLES[p]
    table = list(tree.iter("table-wrap"))[index - 1]

    def compact(t):
        return re.sub(r"\s+", "", t.casefold()).replace("−", "-")

    def check(a, b, words):
        for word in words:
            if not all(compact(word) in compact(t) for t in [a, b]):
                raise ValueError((p, word))

    out = ROOT / "verification" / p
    if draw:
        out.mkdir(parents=True, exist_ok=True)
    rec = {
        "paper": p,
        "doi": row["doi"],
        "seed": row["seed"],
        "citations": row["citations"],
        "detector": kind,
        "summary": summary,
        "xml_sha": digest(src),
        "pdf_sha": digest(pdf),
        "table": index,
        "xpath": tree.getroottree().getpath(table),
        "page": page,
        "box": box,
        "strings": strings,
    }
    with pymupdf.open(pdf) as doc:

        def compare(node, page, box, words):
            region = pymupdf.Rect(box)
            check(" ".join(node.itertext()), doc[page - 1].get_text(clip=region), words)
            if draw:
                doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=region).save(
                    out / f"page-{page}.png"
                )

        compare(table, page, box, [f"Table {index}", *strings])
        if p == "PMC11509948":
            context = [150, 710, 580, 762]
            compare(tree.find("body"), 2, context, ["aged 30 to 50 years"])
            rec.update(
                methods_page=2,
                methods_box=context,
                age_range=[30, 50],
                sd_upper=sd_ceiling(38, 30, 50),
                widened_upper=sd_ceiling(38, 29.5, 51),
                printed_lower=11.15,
            )
            assert rec["widened_upper"] < 11.15
        elif p == "PMC13810726":
            rec.update(
                denominator=183 + 138 + 158, computed_pct=13800 / 479, printed_pct=8.6
            )
            assert rec["denominator"] == 479 and round(rec["computed_pct"], 1) == 28.8
        else:
            pairs = (
                [(7.274, 1.442), (0.511, 1.667)]
                if index == 1
                else [(-0.354, 0.692), (1.381, 4.182), (-0.331, 0.718)]
            )
            rec["checks"] = [odds(*pair) for pair in pairs]
            assert (
                all(t["disjoint"] for t in rec["checks"][:-1])
                and not rec["checks"][-1]["disjoint"]
            )
    if draw:
        save(out / "evidence.json", rec)
    return rec


def proofs():
    for p in TABLES:
        print(p, proof(p, True)["summary"])


MOLECULE = "PMC9811475"


def sequence_proof(draw=False):
    import hashlib

    import pymupdf

    from tools.scanners import (
        reagent_hairpin_sirna_amplicon_gencode_v3_scanner as scanner,
    )

    p = MOLECULE
    row = engine.papers()[p]
    src = v.xml(row["seed"], p)
    pdf = src.with_suffix(".pdf")
    tree = parse(src.read_bytes())
    saved = read(ROOT / "molecular.json")
    (hit,) = [r for r in saved["hits"] if r["claim"]["paper"] == p]
    claim = hit["claim"]
    xpath = claim["path"].split("#")[0]
    (para,) = tree.xpath(xpath)
    (printed,) = claim["printed"]
    assert printed in "".join(para.itertext()) and claim["gene"] == "SERPINB3"
    assert scanner.hairpin(printed) == claim["words"][0]
    assert hit["actual"] == "LCN2" and {x["gene"] for x in hit["proof"]} == {"LCN2"}
    box = [46, 565, 305, 627]
    folder = ROOT / "verification" / p
    with pymupdf.open(pdf) as doc:
        page = doc[12]
        text = page.get_text(clip=pymupdf.Rect(box))
        assert "Plasmids" in text and "SERPINB3 shRNA" in text
        assert printed in re.sub(r"[\s-]", "", text)
        if draw:
            folder.mkdir(parents=True, exist_ok=True)
            page.get_pixmap(clip=pymupdf.Rect(box), matrix=pymupdf.Matrix(3, 3)).save(
                folder / "page-13.png"
            )
    rec = {
        "paper": p,
        "seed": row["seed"],
        "doi": row["doi"],
        "citations": row["citations"],
        "detector": "Printed hairpin label vs GENCODE v47",
        "summary": "Plasmids, p. 13, labels the printed hairpin SERPINB3. Its 19-base arm has exact matches to six human GENCODE v47 transcript records, all assigned to LCN2. Check the printed label and sequence against the original record. This measures sequence identity only.",
        "page": 13,
        "box": box,
        "xpath": xpath,
        "xml_sha": digest(src),
        "pdf_sha": digest(pdf),
        "index_sha": saved["index_sha"],
        "printed_sha": hashlib.sha256(printed.encode()).hexdigest(),
        "sites": hit["proof"],
    }
    assert (
        len({x["transcript"] for x in hit["proof"]}) == 6
        and len(claim["words"][0]) == 19
    )
    if draw:
        save(folder / "evidence.json", rec)
    return rec


def verify():
    proofs()
    print(sequence_proof(True)["summary"])
    print(blot_proof(True)["summary"])


def paired():
    from unittest.mock import patch

    seeds = set(cohort())
    # Keep within-sibling rows and cross-paper comparisons. Skip seed-only matches.
    original = old.proposals

    def proposals():
        for kind, pair, mode in original():
            if not all(Path(path).parent.name in seeds for path, _ in pair):
                yield kind, pair, mode
        for f in sorted((ROOT / "cross").glob("*.json")):
            data = read(f)
            for hit in data["blots"]:
                pair = []
                for key, b in zip(("i", "j"), hit["boxes"], strict=True):
                    strip = data["strips"][hit[key]]
                    x, y = strip["box"][:2]
                    pair.append((strip["path"], [x + b[0], y + b[1], *b[2:]]))
                yield "blot_cross", pair, hit["mode"]

    previous = set()
    folder = ROOT
    while (folder / "paired/measurements.json").is_file():
        previous.update(
            json.dumps(r["pair"]) for r in read(folder / "paired/measurements.json")
        )
        folder = folder / "additional"
    todo = [r for r in proposals() if json.dumps(r[1]) not in previous]
    if not todo:
        return
    folder.mkdir(parents=True, exist_ok=True)
    with (
        patch.object(old, "proposals", return_value=todo),
        patch.object(old, "ROOT", folder),
    ):
        old.paired()


def extend():
    pool = prepare()
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        high = engine.confirmed(db)
        refreshed = already_seen_pmcids(db)
    previous = set(map(tuple, pool["prior_keys"])) | set().union(
        *(keys(a["article"]) for a in cohort().values())
    )
    for s, ids in high.items():
        if s in pool["confirmed"] or s[3:] not in ANCHORS:
            continue
        a = extract(seed_xml(s).read_bytes(), v.CITIES)
        if keys(a) & previous or not keys(a):
            continue
        previous.update(keys(a))
        pool["seeds"][s] = {
            "article": a,
            "findings": ids,
            "sha256": digest(seed_xml(s)),
        }
        pool["confirmed"][s] = ids
        print("additional seed", s)
    pool["extension_time"] = now()
    save(ROOT / "pool.json", pool)
    save(ROOT / "extension-exclusions.json", sorted(refreshed))
    tight()
    discover()
    acquire(True)


BLOT = "PMC4035537"


def blot_proof(draw=False):
    import cv2 as cv
    import numpy as np
    import pymupdf

    from tools.scanners import (
        within_paper_blot_rotation_flip_speckle_v4_scanner as blot,
    )

    cv.setNumThreads(1)
    p = BLOT
    row = engine.papers()[p]
    src = v.xml(row["seed"], p)
    pdf = src.with_suffix(".pdf")
    folder = ROOT / "verification" / p
    if draw:
        folder.mkdir(parents=True, exist_ok=True)
    regions = [
        [[26, 108, 103, 20], [141, 108, 103, 20]],
        [[40, 1014, 122, 25], [181, 1014, 123, 24]],
    ]
    labels = [["3691", "IN528"], ["IN528", "3691"]]
    context = [[0, 0, 330, 138], [0, 820, 398, 1051]]
    views = {"jpeg": [], "pdf": []}
    registration = []
    with pymupdf.open(pdf) as doc:
        for i, number in enumerate((6, 7)):
            path = src.parent / f"1085fig{number}.jpg"
            gray = cv.imread(str(path), cv.IMREAD_GRAYSCALE)
            im, meta = blot.render_pdf(doc, gray)
            assert meta["page"] == 10 + i and meta["whole_ecc"] > 0.95
            meta.pop("text", None)
            registration.append(
                {
                    "sha256": digest(path),
                    "source": str(path),
                    "figure": ["6A", "7C"][i],
                    "box_xywh": regions[i],
                    "labels": labels[i],
                    "context_xyxy": context[i],
                    "pdf": meta,
                }
            )
            for fmt, image in [("jpeg", gray), ("pdf", im)]:
                views[fmt].append(
                    [image[y : y + h, x : x + w] for x, y, w, h in regions[i]]
                )
                if draw:
                    x, y, u, t = context[i]
                    assert cv.imwrite(
                        str(folder / f"{fmt}-{number}.png"),
                        cv.resize(
                            image[y:t, x:u],
                            None,
                            fx=2,
                            fy=2,
                            interpolation=cv.INTER_CUBIC,
                        ),
                    )

    def measure(a, b):
        b = cv.resize(b, a.shape[::-1], interpolation=cv.INTER_AREA)
        x, y = blot.residual(a), blot.residual(b)

        def center(z):
            return z - z.mean(1, keepdims=True) - z.mean(0, keepdims=True) + z.mean()

        return {
            "raw": blot.corr(a, b),
            "residual": blot.corr(x, y),
            "double_centered": blot.corr(center(x), center(y)),
            "shift7": blot.corr(x, np.roll(y, 7, axis=1)),
        }

    matrices = {
        fmt: [[measure(a, b) for b in right] for a in left]
        for fmt, (left, right) in views.items()
    }
    for matrix in matrices.values():
        for i, line in enumerate(matrix):
            assert (
                line[i]["residual"] > 0.89
                and line[i]["residual"] > line[1 - i]["residual"] + 0.1
            )
    rec = {
        "paper": p,
        "seed": row["seed"],
        "doi": row["doi"],
        "citations": row["citations"],
        "detector": "Tubulin strip and cell model order",
        "summary": "Figures 6A and 7C (PDF pp. 10–11) display tubulin triplets in the same pixel order under reversed CSC labels (3691, IN528 vs IN528, 3691). Both residual correlations exceed 0.89 in JPEG and PDF. Shared controls may explain repetition. Check the cell-model headers against the lane map.",
        "registration": registration,
        "matrix_rows": "6A left, right",
        "matrix_columns": "7C left, right",
        "scores": matrices,
        "xml_sha": digest(src),
        "pdf_sha": digest(pdf),
    }
    if draw:
        save(folder / "evidence.json", rec)
    return rec


def same_model(header, adjacent):
    """Adjacent columns can straddle two regression models."""
    pattern = r"\b(univariate|multivariate|adjusted|unadjusted|crude)\b"
    return re.findall(pattern, header.lower()) == re.findall(pattern, adjacent.lower())


def metrics():
    from collections import Counter

    pool = prepare()
    labs = h.engine.selected()
    assert set(labs) == set(cohort()) == set(read(ROOT / "seeds.json"))
    forbidden = set(map(tuple, pool["prior_keys"]))
    prior = set().union(*pool["waves"])
    ids = engine.papers()
    excluded = set(read(ROOT / "excluded.json")["ids"])
    extra = set(read(ROOT / "extension-exclusions.json"))
    assert len(ids) == len(base.siblings()) == len({r["doi"] for r in ids.values()})
    assert not ids.keys() & excluded
    for s, row in labs.items():
        k = keys(pool["seeds"][s]["article"])
        assert s not in prior and k and not k & forbidden and len(row["accepted"]) <= 15
        assert digest(seed_xml(s)) == row["seed_sha"]
        forbidden.update(k)
        if max(row["confirmed"]) > 2807:
            assert not row["accepted"].keys() & extra
        for p, r in row["accepted"].items():
            cr = read(ROOT / "crossref" / f"{p}.json")
            assert (
                cr["DOI"].lower() == r["doi"]
                and cr["is-referenced-by-count"] == r["citations"]
                and r["citations"] is not None
            )

    def rows(folder, items):
        return [read(ROOT / folder / f"{p}.json") for p in items]

    active = old.active()
    visual = rows("visual", active)
    intra = rows("intra", ids)
    special = rows("special", ids)
    cross = rows("cross", active)
    clouds = rows("clouds", active)
    clones = [z for record in rows("clone", ids) for z in record.values()]
    for s, a, b, c in zip(active, visual, cross, clouds, strict=True):
        expected = {s, *labs[s]["accepted"]}
        assert set(a["figures"]) == set(b["members"]) == expected == {s, *c["members"]}
        assert len(a["pairs"]) == len(expected) * (len(expected) - 1) // 2
        assert sum(a["figures"].values()) == len(c["figures"])
    figures = sum(t["figures"] for t in intra)
    bridge_data = [
        read(engine.BRIDGE / f"{name}.json") for name in ("fields", "extension")
    ]
    assert figures == len(clones) == sum(r["queries"] for r in bridge_data)
    assert figures == sum(
        x["figures"][p] for x in visual for p in x["figures"] if p in ids
    )
    numerics = rows("numeric", ids)
    refs = read(ROOT / "references.json")
    genes = read(ROOT / "molecular.json")
    versions = read(ROOT / "versions.json")
    assert set(genes["claims"]) == set(versions) == set(refs) == set(ids)
    books = [
        read(f)
        for f in sorted((ROOT / "books").glob("*/*.json"))
        if f.parent.name in ids
    ]
    files = [
        p
        for p in (ROOT / "papers").glob("*/*/*")
        if p.parent.name in ids and p.suffix.lower() in (".xls", ".xlsx", ".csv")
    ]
    assert {r["path"] for r in books} == set(map(str, files)) and not any(
        r.get("error") for r in books
    )
    physics = [
        read(ROOT / "physics" / p.parent.name / (p.name + ".json"))
        for p in files
        if p.suffix.lower() in (".xlsx", ".xls")
    ]
    proposals = [x for r in visual for x in r["hits"] if x["scope"] != "seed_only"]
    microscopy = (
        sum(x["detector"] in ("V1", "V2") for x in proposals)
        + sum(len(x["hits"]) for x in intra)
        + sum(len(r["hits"]) for r in bridge_data)
    )
    plates = sum(
        sum(t["within"] + t["cross"] for t in r["polar"]["stats"].values())
        for r in cross
    )
    platehits = sum(len(t["polar"]["hits"]) for t in cross)
    geom = sum(
        t["raster"]["passed"] and any(r["panels"][i]["paper"] != s for i in t["ids"])
        for s, r in zip(active, clouds, strict=True)
        for t in r["hits"]
    )
    triage = sum((base.triage(r) for r in numerics), Counter())
    plots = triage.pop("curves", 0) + triage.pop("scatter", 0)
    bookhits = sum(
        len(b["formula"])
        + len(b["computed"])
        + sum(len(t["matches"]) + len(t["summaries"]) for t in b["sheets"])
        for b in books
    ) + sum(len(r["hits"]) for r in physics)
    paired_ci = []
    for p, records in read(ROOT / "closure.json").items():
        for rec in records:
            for t in rec["issues"]:
                if t["issue"] == "CI/P":
                    j = rec["header"].index(t["column"])
                    if not same_model(t["column"], rec["header"][j + 1]):
                        continue
                paired_ci.append([p, t])
    refhits = sum(len(x["hits"]) for x in refs.values())
    clinical = (
        sum(triage.values())
        + refhits
        + len(paired_ci)
        + len(read(ROOT / "denominators.json"))
    )
    pairs = sum(len(r["pairs"]) for r in visual)
    counts = [
        ("Visual", pairs, "lab paper pairs", microscopy, 0),
        ("Polar FFT", plates, "region pairs", platehits, 0),
        (
            "Channel and border",
            sum(t["stats"].get("tested", 0) for t in special),
            "panel pairs",
            sum(len(t["edges"]) for t in special),
            0,
        ),
        (
            "FACS",
            sum(len(t["panels"]) for t in clouds),
            "panels",
            geom + sum(t["detector"].startswith("FACS") for t in proposals),
            0,
        ),
        (
            "Blot",
            sum(len(t["strips"]) for t in cross),
            "strips",
            sum(len(t["blots"]) for t in special + cross)
            + sum(t["detector"].startswith("blot") for t in proposals),
            1,
        ),
        (
            "Clone",
            sum(len(t["panels"]) for t in clones),
            "regions",
            sum(len(t["hits"]) for t in clones),
            0,
        ),
        ("PDF vector", len(numerics), "PDFs", plots, 0),
        ("GENCODE v47", len(genes["claims"]), "XMLs", len(genes["hits"]), 1),
        ("Workbook", len(books), "files", bookhits, 0),
        (
            "Clinical and references",
            sum(t["tables"] for t in numerics),
            "tables",
            clinical,
            len(TABLES),
        ),
    ]
    return {
        "seeds": len(labs),
        "active": len(active),
        "prior": len(prior),
        "exclusions": len(excluded),
        "extension_exclusions": len(extra),
        "siblings": len(ids),
        "figures": figures,
        "seed_pairs": len(ids),
        "sibling_pairs": pairs - len(ids),
        "index_figures": bridge_data[0]["figures"],
        "index_hits": sum(len(t["hits"]) for t in bridge_data),
        "pages": sum(x["curves"]["pages"] for x in numerics),
        "claims": sum(map(len, genes["claims"].values())),
        "references": sum(x["count"] for x in refs.values()),
        "reference_matches": refhits,
        "clinical": triage,
        "formula_cells": sum(x.get("formula_cells", 0) for x in books + physics),
        "formats": Counter(p.suffix.lower() for p in files),
        "assessed": sum(len(t) for t in rows("assess", labs)),
        "by_seed": {s: len(r["accepted"]) for s, r in labs.items()},
        "pillars": [
            {"name": k, "screened": n, "unit": u, "raw": r, "verified": t}
            for k, n, u, r, t in counts
        ],
    }


def evidence():
    return {
        **{p: proof(p) for p in TABLES},
        MOLECULE: sequence_proof(),
        BLOT: blot_proof(),
    }


def manifest():
    folders = [
        "selected",
        "papers",
        "crossref",
        "assess",
        "strict",
        "focused",
        "broad",
        "pubmed",
        "numeric",
        "special",
        "intra",
        "visual",
        "clouds",
        "cross",
        "clone",
        "books",
        "physics",
        "verification",
        "latest",
        "paired",
        "additional",
        "previews",
        "assets",
        "bridge/overlays",
    ]
    files = [p for key in folders for p in (ROOT / key).rglob("*") if p.is_file()]
    files.extend(
        ROOT / name
        for name in (
            "pool.json",
            "excluded.json",
            "extension-exclusions.json",
            "seeds.json",
            "molecular.json",
            "notices.json",
            "versions.json",
            "closure.json",
            "denominators.json",
            "references.json",
            "bridge/fields.json",
            "bridge/extension.json",
            "metrics.json",
            "evidence.tsv",
        )
    )
    return {str(f.relative_to(ROOT)): digest(f) for f in sorted(files)}


def scripts():
    files = [Path(__file__), Path("tests/test_contagion_portfolio_hunter_v9.py")]
    for pattern in [
        "contagion_portfolio_hunter*",
        "*xenograft_tumor*",
        "border_overlap*",
        "facs_scatter_constellation*",
        "within_paper_blot_rotation_flip_speckle*",
        "*clonestamp*",
        "pdf_vector_roc*",
        "reagent_hairpin*",
        "corpus_gencode_seek*",
        "preclinical_workbook_physics*",
        "intrapaper_multimodal*",
        "cross_corpus_visual_blot_facs*",
        "effect_ci_table*",
        "regression_categorical*",
        "grim_bhatia*",
        "retracted_evidence*",
        "ooxml_formula*",
        "plot_vector_bar*",
    ]:
        files.extend(Path("tools/scanners").glob(pattern + ".py"))
    return {str(f.resolve().relative_to(Path.cwd())): digest(f) for f in files}


def freeze():
    import csv

    report = metrics()
    print(json.dumps(report))
    save(ROOT / "metrics.json", report)
    with (ROOT / "evidence.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(
            ["PMCID", "Seed", "DOI", "Citations", "Measurement", "Evidence SHA256"]
        )
        for p, r in evidence().items():
            f = ROOT / "verification" / p / "evidence.json"
            assert read(f) == r
            writer.writerow(
                [p, r["seed"], r["doi"], r["citations"], r["summary"], digest(f)]
            )
    save(ROOT / "manifest.json", manifest())


def replay():
    assert read(ROOT / "manifest.json") == manifest()
    m = metrics()
    assert m == read(ROOT / "metrics.json")
    verified = evidence()
    from tools.scanners import reagent_hairpin_sirna_amplicon_gencode_v3_scanner as rg

    mol = read(ROOT / "molecular.json")
    assert digest(rg.v2.INDEX) == mol["index_sha"]
    reg = rg.v2.Registry()
    src = v.xml(verified[MOLECULE]["seed"], MOLECULE)
    claims = list(rg.extract(MOLECULE, parse(src.read_bytes()), reg))
    assert json.loads(v.w.encode(rg.audit(claims, reg))) == [
        r for r in mol["hits"] if r["claim"]["paper"] == MOLECULE
    ]

    notices = read(ROOT / "notices.json")
    versions = read(ROOT / "versions.json")
    for p, r in verified.items():
        assert r == read(ROOT / "verification" / p / "evidence.json")
        assert versions[p] == p + ".1" and not notices[p]["updates"]
    result = {
        "manifest_sha256": digest(ROOT / "manifest.json"),
        "files": len(read(ROOT / "manifest.json")),
        "scripts": scripts(),
        "checked": sorted(verified),
        "coverage": m["siblings"],
        "all_proofs_recomputed": True,
        "gencode_replay": True,
        "xml_pdf_pairs": m["siblings"],
        "crossref_counts": m["siblings"],
        "disjoint_prior_seed_count": m["prior"],
    }
    save(ROOT / "validation.json", result)
    return result


def register():
    from datetime import datetime

    validation = replay()
    m = read(ROOT / "metrics.json")
    reviewed = evidence()
    n = m["siblings"]
    items = sum(x["screened"] for x in m["pillars"])
    proposals = sum(x["raw"] for x in m["pillars"])
    start = read(ROOT / "start.json")
    end = now()
    elapsed = (
        datetime.fromisoformat(end) - datetime.fromisoformat(start)
    ).total_seconds()
    receipt = {
        "started": start,
        "finished": end,
        "elapsed_seconds": elapsed,
        "metrics": m,
        "seeds": sorted(cohort()),
        "hits": {},
        "validation": validation,
        "ideas": [],
    }
    metadata = {
        p: extract(v.xml(r["seed"], p).read_bytes()) for p, r in reviewed.items()
    }
    with sqlite3.connect("file:audit.db?mode=rw", uri=True, timeout=60) as db:
        db.execute("pragma foreign_keys=on")
        db.execute("begin immediate")
        if db.execute(
            "select 1 from sweep_runs where scanner_name=?", (NAME,)
        ).fetchone():
            raise ValueError("already registered")
        assert cohort().keys() <= engine.confirmed(db).keys()
        for p, r in reviewed.items():
            assert not db.execute(
                "select 1 from scanner_hits where paper_id=? or lower(doi)=? union all select 1 from papers where id=? or pmcid=? or lower(doi)=?",
                (p, r["doi"], p, p, r["doi"]),
            ).fetchone(), p
        run = db.execute(
            """insert into sweep_runs(scanner_name,corpus_description,papers_scanned,items_scanned,raw_hits,high_precision_hits,duration_sec,status,metrics_json,started_at,finished_at)
        values(?,?,?,?,?,?,?,'completed',?,?,?)""",
            (
                NAME,
                f"Wave 34. {m['seeds']} disjoint confirmed High/Critical seeds, {m['active']} with eligible coauthored papers. Targets 40 and 250 not reached. Ten screens, overlapping proposals, six paired measurements pending review.",
                n,
                items,
                proposals,
                len(reviewed),
                elapsed,
                json.dumps(m),
                start,
                end,
            ),
        ).lastrowid
        receipt["sweep_id"] = run
        for p, r in reviewed.items():
            f = ROOT / "verification" / p / "evidence.json"
            data = {
                "measurement": r,
                "evidence": str(f),
                "sha256": digest(f),
                "script": str(Path(__file__).resolve().relative_to(Path.cwd())),
                "script_sha256": digest(Path(__file__)),
                "manifest": validation["manifest_sha256"],
            }
            a = metadata[p]
            assert a["doi"] == r["doi"]
            receipt["hits"][p] = db.execute(
                """insert into scanner_hits(sweep_id,scanner_name,detector_type,paper_id,doi,title,journal,year,summary,evidence_json,status,created_at) values(?,?,?,?,?,?,?,?,?,?,'new',?)""",
                (
                    run,
                    NAME,
                    r["detector"],
                    p,
                    r["doi"],
                    a["title"],
                    a["journal"],
                    int(a["year"]),
                    r["summary"],
                    json.dumps(data),
                    end,
                ),
            ).lastrowid
        receipt["benchmark"] = db.execute(
            """insert into detector_benchmarks(detector_name,stage,papers_evaluated,items_evaluated,total_seconds,ms_per_paper,raw_hits,verified_hits,hit_rate_pct,notes,recorded_at)values(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                NAME,
                "end_to_end",
                n,
                items,
                elapsed,
                1000 * elapsed / n,
                proposals,
                len(reviewed),
                100 * len(reviewed) / n,
                "Wall clock including discovery, transfers and review. Proposal passes overlap. The rate measures queued papers only.",
                end,
            ),
        ).lastrowid
        for title, description in [
            (
                "Control triplet order versus cell-model headers",
                "Compare all four pairings of two separately labelled loading-control triplets after whole-figure registration in two formats. Require agreement on ordering after row and column centering. Suppress matching labels and check declared common samples.",
            ),
            (
                "Model boundaries in adjacent CI and P columns",
                "Extract model qualifiers from adjacent columns before testing CI/P closure. Suppress univariate-to-multivariate boundary crossings and trend tests. Retain the original cells and table coordinates for review.",
            ),
        ]:
            receipt["ideas"].append(
                db.execute(
                    "insert into detector_ideas(agent_name,domain,name,mechanism,expected_fp_risk,created_at)values(?,?,?,?,?,?)",
                    (
                        NAME,
                        "publication consistency",
                        title,
                        description,
                        "medium",
                        end,
                    ),
                ).lastrowid
            )
    save(ROOT / "receipt.json", receipt)
    with sqlite3.connect("file:audit.db?mode=ro", uri=True, timeout=60) as db:
        result = {
            "integrity_check": [x for (x,) in db.execute("pragma integrity_check")],
            "foreign_key_check": len(db.execute("pragma foreign_key_check").fetchall()),
            "queue": db.execute(
                "select id,paper_id,status from scanner_hits where sweep_id=? order by id",
                (run,),
            ).fetchall(),
            "benchmark_table": "detector_benchmarks",
            "findings_written": 0,
        }
    save(ROOT / "db_checks.json", result)
    print(run, receipt["benchmark"], receipt["ideas"], result)
    assert result["integrity_check"] == ["ok"] and result["foreign_key_check"] == 0
    assert {p: i for i, p, status in result["queue"] if status == "new"} == receipt[
        "hits"
    ]


def screen():
    batch()
    # Large-image previews must finish before another pass can consume them.
    bridge()
    quant()
    workbook_scan()
    molecular()
    paired()


if __name__ == "__main__":
    configure()
    stages = [
        prepare,
        discover,
        tight,
        pubmed,
        acquire,
        extend,
        refine_roster,
        batch,
        molecular,
        workbook_scan,
        quant,
        bridge,
        paired,
        screen,
        verify,
        freeze,
        replay,
        register,
    ]
    {fn.__name__: fn for fn in stages}[sys.argv[1]]()
