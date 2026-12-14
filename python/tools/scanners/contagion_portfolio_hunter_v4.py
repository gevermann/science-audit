"""Wave 26. Run as python -m tools.scanners.contagion_portfolio_hunter_v4 STAGE."""

import itertools
import json
import sqlite3
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from tools.scanners import contagion_portfolio_hunter_v3 as previous
from tools.scanners.contagion_portfolio_hunter import (
    digest,
    extract,
    parse,
    read,
    save,
    seed_xml,
)

ROOT = Path("data/sweeps/contagion_portfolio_v4_w26")
spec = spec_from_file_location("portfolio_v4_engine", previous.__file__)
engine = module_from_spec(spec)
spec.loader.exec_module(engine)
v = engine.v
engine.ROOT = v.ROOT = ROOT
overlap = engine.overlap
extra = """4322803:xian 5424105:guangzhou 12635670:wenzhou 3354728:zibo 4672921:seattle 5543473:chiba 5590737:cambridge 5667994:shenyang 6113209:guangzhou 8006115:sabzevar 10086027:francisco 10409682:chengde 10796936:horizonte 10878443:seoul 11903686:nanning 11937524:daejeon 12103621:shanghai 12216328:montreal 13838269:kunming 2447554:munich 2821360:jinzhou 2914702:tianjin 3465282:nashville 3507842:munich 3580738:athens 3721216:dalian 3804627:amsterdam 3991516:jinan 4030259:hangzhou 4152397:yale 4472812:keelung 4512093:missouri 4526658:oxford 4669740:shanghai 4690290:ottawa 4915678:debrecen 4928661:beijing 5075192:taichung 5282868:london 5333470:hefei 5340802:chongqing 5397800:calgary 5491897:lüneburg 5504657:guangzhou 5527481:guangzhou 5613398:zhenjiang 5699172:wenzhou 5749553:liège 5848309:johannesburg 6660674:kaifeng 6687390:boulder 6756236:guangzhou 6838424:shanghai 6865000:jinzhou 6952438:oxford 7003780:nijmegen 7007222:philadelphia 7264390:ulm 7428590:athens 7498535:shanghai 7519869:binzhou 7783989:cangzhou 7802123:edmonton 7844613:zhengzhou 8035446:jiaxing 8186082:shenyang 8253860:manchester 8452639:birmingham 8531398:pozzuoli 8650300:shiraz 9166801:chicago 9987133:cheonan 13764880:guadalajara"""
POOL = (
    {"PMC" + x.split(":")[0]: x.split(":")[1] for x in extra.split()}
    | engine.CANDIDATES
    | engine.previous.CANDIDATES
)
v.CITIES = sorted(
    set(v.CITIES)
    | set(POOL.values())
    | {
        "st louis",
        "belo horizonte",
        "south san francisco",
        "new haven",
        "xi an",
        "liege",
    }
)
seed = engine.seed


def prior():
    a, b = engine.prior()
    folder = previous.ROOT
    r = read(folder / "receipt.json")
    assert digest(folder / "manifest.json") == r["manifest_sha256"]
    c = {
        Path(k).parts[2]: Path(k).parts[1]
        for k in read(folder / "manifest.json")
        if k.startswith("papers/") and k.endswith(".xml")
    }
    assert len(set(c.values())) == r["metrics"]["seeds"]
    assert len(c) == r["metrics"]["siblings"] + r["metrics"]["seeds"]
    assert len(set(a.values()) | set(b.values()) | set(c.values())) == 60
    return a, b, c


def prepare():
    prior_rows = prior()
    old = {}
    for base, rows in zip(
        (engine.W21 / "portfolios", engine.W25 / "papers", previous.ROOT / "papers"),
        prior_rows,
    ):
        for p, s in rows.items():
            old[p] = extract(
                next((base / s / p).glob("PMC*.xml")).read_bytes(), v.CITIES
            )
    v.CANDIDATES = POOL
    snap = v.snapshot()
    eligible = {}
    excluded = {}
    for s, c in POOL.items():
        if s in old or not snap["confirmed"][s]:
            excluded[s] = "prior or ineligible"
            continue
        a = seed(s)
        conflicts = [p for p, x in old.items() if overlap(a, x)]
        if conflicts:
            excluded[s] = conflicts
        else:
            eligible[s] = c
    save(
        ROOT / "prior.json",
        {"waves": prior_rows, "eligible": eligible, "excluded": excluded},
    )
    print(len(eligible), "eligible")
    return eligible


def discover():
    if not (ROOT / "started.json").exists():
        save(ROOT / "started.json", datetime.now(UTC).isoformat())
    eligible = prepare()
    snap = v.snapshot()
    seen = set(snap["seen"])
    dois = set(snap["dois"])

    def assess(s):
        engine.assess(s)
        for p, r in engine.candidates(s).items():
            if r["doi"] not in dois:
                engine.crossref(p, r["doi"])

    with ThreadPoolExecutor(10) as pool:
        jobs = []
        for s, c in sorted(
            eligible.items(), key=lambda item: -len(snap["confirmed"][item[0]])
        ):
            v.CANDIDATES = {s: c}
            try:
                v.search()
                path = ROOT / "summary" / f"{s}.json"
                if not path.exists():
                    ids = v.pool(s, seen)[:150]
                    records = {}
                    for i in range(0, len(ids), 75):
                        time.sleep(0.45)
                        data = json.loads(
                            v.get(
                                v.EUTIL + "esummary.fcgi",
                                {
                                    "db": "pmc",
                                    "id": ",".join(x[3:] for x in ids[i : i + 75]),
                                    "retmode": "json",
                                },
                            )
                        )["result"]
                        records.update({"PMC" + k: data[k] for k in data["uids"]})
                    save(path, records)
                jobs.append(pool.submit(assess, s))
            except (OSError, ValueError, KeyError) as e:
                print("search error", s, e)
        for job in jobs:
            job.result()


def status():
    counts = {}
    for f in sorted((ROOT / "assess").glob("*.json")):
        links = {p: r for p, r in read(f).items() if r.get("links")}
        cr = {p: ROOT / "crossref" / (p + ".json") for p in links}
        n = sum(
            bool(engine.corroborate(links[p], read(path)))
            for p, path in cr.items()
            if path.exists()
        )
        if links:
            counts[f.stem] = n
            print(
                f.stem,
                n,
                len(links),
                "*" if all(path.exists() for path in cr.values()) else "...",
            )
    print(len(counts), sum(counts.values()))


def choose(seeds):
    a, b, c = prior()
    old = set(a.values()) | set(b.values()) | set(c.values())
    snap = v.snapshot()
    eligible = read(ROOT / "prior.json")["eligible"]
    assert set(seeds) <= set(eligible) and len(set(seeds)) == len(seeds)
    known = {s: seed(s) for s in old | set(seeds)}
    assert not any(
        overlap(known[x], known[y]) for x, y in itertools.combinations(seeds, 2)
    )
    seen = set(snap["seen"]) | set(a) | set(b) | set(c)
    dois = set(snap["dois"])
    rows = {}
    for s in seeds:
        accepted = {}
        excluded = {}
        for p, row in engine.candidates(s).items():
            cr = read(ROOT / "crossref" / f"{p}.json")
            rec = v.jats(p)
            assert (
                rec["doi"] == row["doi"]
                and json.loads(json.dumps(identify(s, known[s], rec))) == row["links"]
            )
            match = engine.corroborate(row, cr)
            tree = parse(next((ROOT / "xml").glob(p + ".*.xml")).read_bytes())
            if p in seen or row["doi"] in dois:
                excluded[p] = "seen"
            elif not match:
                excluded[p] = "unconfirmed Crossref"
            elif any(overlap(rec, other) for k, other in known.items() if k != s):
                excluded[p] = "other lab"
            elif (
                tree.xpath(
                    './/related-article[contains(@related-article-type,"retract") or contains(@related-article-type,"concern")]'
                )
                or "preprint" in rec["journal"].lower()
                or row["doi"].startswith("10.1101/")
            ):
                excluded[p] = "notice or preprint"
            else:
                seen.add(p)
                dois.add(row["doi"])
                accepted[p] = dict(match, doi=row["doi"], title=row["title"], seed=s)
        rows[s] = {
            "accepted": accepted,
            "excluded": excluded,
            "confirmed": snap["confirmed"][s],
            "seed_sha": digest(seed_xml(s)),
        }
    return rows


def clone_scan(path):
    import cv2 as cv
    import numpy as np

    from tools.scanners import within_panel_clonestamp_blot_splice_scanner as clone

    image = cv.imread(str(path))
    result = clone.scan(image)
    for i, hit in enumerate(result["hits"]):
        x, y, w, h = hit["region"]
        region = image[y : y + h, x : x + w]
        if hit["kind"] == "W3":
            right = region.copy()
            cv.line(right, (hit["x"], 0), (hit["x"], h), (0, 0, 255), 1)
            overlay = np.hstack([region, right])
        else:

            def crop(key, hit=hit, region=region):
                u, t, a, b = hit[key]
                return region[t : t + b, u : u + a]

            left = crop("src")
            right = clone.orient(crop("dst"), hit["mode"])
            overlay = np.hstack(
                [left, right, cv.convertScaleAbs(cv.absdiff(left, right), alpha=4)]
            )
        out = (
            ROOT
            / "overlays"
            / path.parent.parent.name
            / path.parent.name
            / f"stamp-{path.name}-{i}.png"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        assert cv.imwrite(
            str(out),
            cv.resize(overlay, None, fx=4, fy=4, interpolation=cv.INTER_NEAREST),
        )
        hit.update(
            overlay=str(out),
            source=str(path),
            target=str(path),
            detector=hit["kind"],
            sha=digest(out),
        )
    return result


def images(s):
    import cv2 as cv

    cv.setNumThreads(1)
    v.visual(s)
    for p in [s, *engine.selected()[s]["accepted"]]:
        out = ROOT / "clone" / f"{p}.json"
        if not out.exists():
            results = {
                str(path): clone_scan(path) for path in v.images(v.xml(s, p).parent)
            }
            save(out, results)
            print(
                "clone", p, len(results), sum(len(r["hits"]) for r in results.values())
            )


def numeric(s):
    from unittest.mock import patch

    for p in [s, *engine.selected()[s]["accepted"]]:
        engine.local((s, p))
    if not (ROOT / "blocks" / f"{s}.json").exists():
        files = sorted(supplemental(s) + v.sources(s))
        for file in files:
            if file.suffix.lower() == ".xlsx":
                v.signal(file)
        with patch.object(v, "sources", return_value=files):
            v.blocks(s)


def acquire(seeds):
    from concurrent.futures import ProcessPoolExecutor

    rows = choose(seeds)
    for s, row in rows.items():
        print(s, len(row["accepted"]), row["excluded"])
        assert row["accepted"]
        path = ROOT / "selected" / f"{s}.json"
        if path.exists():
            assert read(path) == json.loads(json.dumps(row))
        else:
            save(path, row)
    with ProcessPoolExecutor(5) as workers:
        jobs = []
        for s, row in rows.items():
            with ThreadPoolExecutor(14) as threads:
                print(
                    "fetched",
                    s,
                    list(
                        threads.map(
                            engine.assets, [(s, p) for p in [s, *row["accepted"]]]
                        )
                    ),
                )
            jobs.extend([workers.submit(fn, s) for fn in (images, numeric)])
        for job in jobs:
            job.result()


# Keep the original strings in each link. Match equivalent names only in the
# specified department and city or, for Yale, with independent coauthor support.
ALIASES = {
    "PMC7519869": (
        "binzhou",
        (
            "binzhou medical university hospital",
            "affiliated hospital of binzhou medical university",
        ),
        "breast surgery",
    ),
    "PMC4152397": (
        "",
        ("yale university school of medicine", "yale school of medicine"),
        "department of psychiatry",
    ),
    "PMC3580738": (
        "athens",
        ("university of athens",),
        "4th department of internal medicine",
    ),
    "PMC3991516": (
        "jinan",
        ("qilu hospital of shandong university",),
        "department of emergency",
    ),
    "PMC4512093": (
        "st louis",
        (
            "washington university school of medicine",
            "washington university in st louis school of medicine",
        ),
        "division of pulmonary and critical care medicine",
    ),
    "PMC7003780": (
        "nijmegen",
        ("radboud university medical center",),
        "department of gastroenterology and hepatology",
    ),
}


def identify(s, a, b):
    if s not in ALIASES:
        return v.identify(a, b)
    from copy import deepcopy

    city, orgs, department = ALIASES[s]
    a, b = deepcopy(a), deepcopy(b)
    for rec in (a, b):
        for x in rec["authors"]:
            for aff in x["aff"]:
                raw = v.norm(aff["raw"].replace("&", " and "))
                if department in raw and any(
                    org in raw and city in raw.replace(org, "") for org in orgs
                ):
                    aff.update(
                        org=[orgs[0]],
                        departments=[department],
                        city=[city] if city else [],
                    )
    links = v.identify(a, b)
    if city:
        return links
    # City absent in this seed. Require full name, same school and department and a shared coauthor.
    return [
        dict(link, basis="school_department_coauthor", departments=[department])
        for link in v.w.identify(a, b)[0]
        if link["coauthors"]
        and all(
            any(
                orgs[0] in aff["org"] and department in aff["departments"]
                for aff in link[k]["aff"]
            )
            for k in ("seed_author", "candidate_author")
        )
    ] or links


def enrich(s):
    f = ROOT / "assess" / f"{s}.json"
    rows = read(f)
    a = seed(s)
    count = 0
    for p in v.rank(a, read(ROOT / "summary" / f"{s}.json")):
        if "links" not in rows.get(p, {}):
            continue
        row = rows[p]
        row["links"] = identify(s, a, v.jats(p)) if count < 16 else []
        if row["links"]:
            count += 1
            engine.crossref(p, row["doi"])
    save(f, rows)
    print(s, count)


SEEDS = [
    "PMC" + n
    for n in [
        "3354728",
        "4322803",
        "10086027",
        "10878443",
        "11937524",
        "5543473",
        "3721216",
        "4915678",
        "5075192",
        "4472812",
        "4690290",
        "5282868",
        "5397800",
        "4526658",
        "12103621",
        "5749553",
        "7519869",
        "7844613",
        "8253860",
        "4512093",
        "7428590",
        "9987133",
        "3580738",
        "3991516",
        "7003780",
        "8452639",
        "7264390",
        "7007222",
        "11903686",
        "7802123",
    ]
]


def cohort():
    rows = choose(SEEDS)
    assert len(rows) == 30
    ids = {p: row for lab in rows.values() for p, row in lab["accepted"].items()}
    print("admitted", len(ids), Counter(r["tier"] for r in ids.values()))
    assert len(ids) >= 260
    stored = engine.selected()
    for s, row in rows.items():
        if stored.get(s) != json.loads(json.dumps(row)):
            print(
                "mismatch",
                s,
                set(row["accepted"]) ^ set(stored.get(s, {}).get("accepted", {})),
            )
    assert stored == json.loads(json.dumps(rows))
    return rows, ids


def screen_notices(p):
    path = ROOT / "verification" / p / "context.json"
    if not path.exists():
        s = next(s for s, q in v.papers() if q == p)
        xml = v.xml(s, p)
        import re

        root = parse(xml.read_bytes())
        notices = v.notices(p)
        notices["title_search"] = engine.title_search(p)
        ctx = {
            "pmcid": p,
            "seed": s,
            "title": v.jats(p)["title"],
            "notices": notices,
            "xml": digest(xml),
            "pdf": digest(xml.with_suffix(".pdf")),
            "disclosure_context": [
                v.w.plain(el)
                for el in root.findall("body//p")
                if re.search(
                    r"same (image|field|control|sample|data|section)|reus|re-us|reproduced|representative|shared control|previously (shown|published|reported)",
                    v.w.plain(el),
                    re.IGNORECASE,
                )
            ],
        }
        save(path, ctx)
    return read(path)


def clinical_review():
    import pymupdf

    for f in sorted((ROOT / "clinical").glob("*.json")):
        p = f.stem
        r = read(f)
        if p in SEEDS or not (
            r["regression"]
            or r["diagnostic"]
            or any(x["review"] for x in r["calibration"])
            or r["supplement"]["hits"]
        ):
            continue
        ctx = screen_notices(p)
        print(p, ctx["title"], ctx["notices"])
        xml = v.xml(ctx["seed"], p)
        with pymupdf.open(xml.with_suffix(".pdf")) as doc:
            for row in r["regression"]:
                print(
                    p,
                    row["label"],
                    row["headers"],
                    row["cells"],
                    [
                        (i + 1, len(pg.search_for(row["cells"][0][:18])))
                        for i, pg in enumerate(doc)
                        if pg.search_for(row["cells"][0][:18])
                    ],
                )


TABLES = {
    "PMC4912756": (
        [(7, "1 (55)", 0)],
        "Table 1 reports 1 (55%) aged 46–55 among 19 workshop participants. One of 19 is 5.26%.",
    ),
    "PMC8546928": (
        [(6, "1.43", 0)],
        "Table 2 lists odds ratio 1.43 for unknown anaerobic threshold, outside its stated 95% CI of 0.53–1.17.",
    ),
    "PMC12224662": (
        [(7, "0.17", 0)],
        "The univariable odds ratio for intraprocedural bleeding is 0.17, outside the stated 95% CI of 0.23–1.28.",
    ),
    "PMC8457649": (
        [
            (4, "Fluoroquinolone", 0),
            (6, "1.10", 1),
            (6, "Catheter-related", 2),
            (10, "1.12", 3),
        ],
        "Table 1 reports 19 overall versus 10 + 6 by group for fluoroquinolone. Table 3 gives age HR 1.10 (0.99–1.03) and catheter-related HR 0.45 (1.11–1.82). Table 5 gives adjusted APACHE II HR 1.12 (1.15–1.20). Each estimate lies outside its reported 95% CI.",
    ),
    "PMC9059084": (
        [(4, "28.2", 0), (4, "71.8", 1)],
        "Table 1 lists 3 (28.2%) and 5 (71.8%) in the two metastasis categories for the TP group (n = 78). The printed counts sum to 8 and imply 3.8% and 6.4%.",
    ),
    "PMC9125911": (
        [(6, "1.106", 0)],
        "Table 2 gives multivariate HR 1.106 for age ≥65 years, outside the printed 95% CI of 0.99–1.03.",
    ),
    "PMC9913875": (
        [(7, "Bleeding, all grades", 0)],
        "Table 2 lists 4 all-grade bleeding cases overall, but 4 and 1 in the two treatment groups (47 + 49 = 96).",
    ),
}


def table_evidence(p):
    import re

    import pymupdf
    from PIL import Image, ImageDraw

    def clean(text):
        return re.sub(
            r"[\s\u200b]",
            "",
            text.replace("–", "-").replace("−", "-").replace("‐", "-"),
        )

    folder = ROOT / "verification" / p
    ctx = screen_notices(p)
    rows = read(ROOT / "clinical" / f"{p}.json")["regression"]
    path = v.xml(ctx["seed"], p)
    proof = []
    with pymupdf.open(path.with_suffix(".pdf")) as pdf:
        checks, summary = TABLES[p]
        for page, anchor, i in checks:
            row = rows[i]
            pg = pdf[page - 1]
            values = [
                clean(c)
                for c in row["cells"]
                if any(t.isdigit() for t in c) and len(c) > 2
            ]
            candidates = []
            for rect in pg.search_for(anchor):
                clip = pymupdf.Rect(0, rect.y0 - 35, pg.rect.width, rect.y1 + 35)
                text = pg.get_text(clip=clip)
                if all(val in clean(text) for val in values):
                    candidates.append((clip, text))
            assert candidates, (p, page, anchor, values)
            clip, text = candidates[0]
            pix = pg.get_pixmap(matrix=pymupdf.Matrix(1.8, 1.8), clip=clip)
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            img = Image.new("RGB", (im.width, im.height + 45), "white")
            img.paste(im, (0, 45))
            draw = ImageDraw.Draw(img)
            draw.text((4, 2), f"{p}  JATS  " + " | ".join(row["headers"]), fill="black")
            draw.text(
                (4, 18),
                " | ".join(row["cells"]) + f"      PDF p. {page} below",
                fill="black",
            )
            img.save(folder / f"row-{i}.png")
            pg.get_pixmap(matrix=pymupdf.Matrix(1.4, 1.4)).save(
                folder / f"page-{page}.png"
            )
            proof.append(
                {"page": page, "xml_row": row, "pdf_context": text, "clip": list(clip)}
            )
    save(folder / "evidence.json", dict(ctx, proof=proof, summary=summary))


raw_images = v.images


def bounded_images(folder):
    from PIL import Image

    for path in raw_images(folder):
        with Image.open(path) as im:
            if im.width * im.height > 6000000:
                dst = ROOT / "previews" / folder.name / (path.name + ".png")
                dst.parent.mkdir(exist_ok=True, parents=True)
                if not dst.exists():
                    im.thumbnail((2400, 2400))
                    im.convert("RGB").save(dst)
                path = dst
        yield path


v.images = bounded_images


def scan_images(seeds):
    from concurrent.futures import ProcessPoolExecutor, as_completed

    with ProcessPoolExecutor(5) as pool:
        jobs = {pool.submit(images, s): s for s in seeds}
        for job in as_completed(jobs):
            print(jobs[job], job.exception() or "ok")
        for job in jobs:
            job.result()


def supplemental(s):
    """The publisher supplied one RAR4 with a .zip extension."""
    import subprocess

    from tools.scanners import multiformat_supplement_event_table_scanner as supp

    files = engine.extra_files(s)
    result = []
    mapping = read(ROOT / "archives" / f"{s}.json")
    for path in files:
        if path.suffix.lower() != ".zip":
            result.append(path)
            continue
        assert path.read_bytes().startswith(b"Rar!\x1a\x07\x00")
        members = subprocess.check_output(
            ["bsdtar", "-tf", path], text=True
        ).splitlines()
        assert len(members) == 9 and all(x.endswith(".xlsx") for x in members)
        recovered = []
        for i, name in enumerate(members):
            target = path.with_name(f"rar-{i}.xlsx")
            data = subprocess.check_output(["bsdtar", "-xOf", path, "--", name])
            assert len(data) < 500000 and data.startswith(b"PK")
            target.write_bytes(data)
            recovered.append(target)
            mapping[str(target)] = mapping[str(path)] + "!" + name
        del mapping[str(path)]
        p = path.parent.name
        save(ROOT / "recovered" / f"{p}.json", supp.scan_paper(recovered, v.xml(s, p)))
        result.extend(recovered)
    save(ROOT / "archives" / f"{s}.json", mapping)
    return result


def verify_axis():
    """Re-screen a numeric header mistaken for a measurement in an NMR matrix."""
    from dataclasses import replace
    from unittest.mock import patch

    import numpy as np

    from tools.scanners import signal_clone_scanner as sc

    path = next((ROOT / "papers").glob("*/PMC4767415/pone.0149823.s001.xlsx"))
    original = sc.measurements

    def body(path, stats):
        for m, y in original(path, stats):
            if m.sheet == "NMR dataset" and m.row == 1 and not m.header:
                yield (
                    replace(
                        m,
                        row=2,
                        n=len(y) - 1,
                        distinct=len(np.unique(y[1:])),
                        header=str(y[0]),
                    ),
                    y[1:],
                )
            else:
                yield m, y

    with patch.object(sc, "measurements", body):
        result = v.w.signal_screen(path)
    save(ROOT / "review" / "axis.json", result)
    print(len(result["hits"]), Counter(h[2]["kind"] for h in result["hits"]))


NAME = "contagion_portfolio_hunter_v4_w26"
IDEAS = [
    (
        "Numeric spectral header influence check",
        "Identify regularly spaced numeric headers across adjacent columns. Repeat each affine test without the header and reject relations lost on removal. Record leverage and the two correlations.",
    ),
    (
        "Time-label coverage for source traces",
        "Read paired axis and signal columns under time labels. Before escalating an exact trace match, require both time points to be visible in the cited PDF panel. Distinguish auxiliary measurements and fitted curves.",
    ),
    (
        "Patient versus specimen denominator mapping",
        "Link table row groups to their stated units and enrollment counts in the text. Require closure of adjacent categories in the same unit before testing an apparent percentage mismatch.",
    ),
]
BENCH = [
    (
        "v4.clinical",
        3,
        3,
        "Regression, diagnostic and calibration inconsistencies paired with correctly rounded controls.",
    ),
    (
        "v4.clone",
        4,
        4,
        "Mirrored lane, copied background and two rotated photographic patches. Independent untouched images and strips.",
    ),
    (
        "v4.microscopy",
        4,
        4,
        "Four rotated and reflected crops with independent texture controls.",
    ),
    (
        "v4.blot",
        3,
        3,
        "Three rotated and aspect-rescaled films and three independent controls.",
    ),
    (
        "v4.facs",
        3,
        6,
        "Three shifted JPEG clouds. Each triplet includes two independent comparisons.",
    ),
    (
        "v4.identity",
        2,
        7,
        "Two corroborated identities. Five homonyms or partial matches and two Crossref ORCID conflicts.",
    ),
]
HITS = {p: "regression_categorical_table_closure" for p in TABLES}
HITS["PMC13649496"] = "within_paper_score_plot_labels"


def visual_rows():
    for s, group in engine.selected().items():
        r = read(ROOT / "visual" / f"{s}.json")
        members = [s, *group["accepted"]]
        assert set(r["figures"]) == set(members) and r["pairs"] == [
            list(pair) for pair in itertools.combinations(members, 2)
        ]
        for i, h in enumerate(r["hits"]):
            yield s, i, h
        for p in members:
            scans = read(ROOT / "clone" / f"{p}.json")
            assert len(scans) == r["figures"][p]
            for path, scan in scans.items():
                for i, h in enumerate(scan["hits"]):
                    yield (
                        s,
                        f"{Path(path).name}-{i}",
                        dict(h, scope="seed_only" if p == s else "within_sibling"),
                    )


def decision(h):
    p = Path(h["source"]).parent.name
    if h["scope"] == "seed_only":
        return "Prior seed, outside novelty screen"
    if p == "PMC13649496":
        return "Verified plot discrepancy, combined with Table 2 in one paper record"
    if h["detector"] == "blot_v3":
        return "Short band shapes without sufficient matching independent detail"
    if h["detector"] == "FACS_F1":
        assert not h["distinctive"]
        return "Different sparse event patterns or common gate geometry"
    if h["detector"] == "W1":
        return {
            "PMC11240386": "Repeated wells in a plate illustration",
            "PMC6321131": "Repeated lettering in a diagram",
        }[p]
    if p == "PMC11143010":
        return "Same reference image shown with different segmentations"
    if p == "PMC7618075":
        return "Common anatomical background with different highlights"
    if p == "PMC6006920":
        return "Exercise illustration with the same demonstrator"
    if p in {"PMC6637640", "PMC8625573", "PMC8316405"}:
        return (
            "Shared graph layout or embedding, no incompatible measurements established"
        )
    if p in {
        "PMC12466913",
        "PMC5014412",
        "PMC5171921",
        "PMC12490246",
        "PMC6787458",
        "PMC5678071",
        "PMC6675873",
        "PMC11818293",
    }:
        return "Individual channels and merges or repeated illustration elements"
    assert p in {
        "PMC10188358",
        "PMC12008267",
        "PMC8285900",
        "PMC11021570",
        "PMC4681168",
        "PMC11168464",
        "PMC6097104",
        "PMC10023827",
        "PMC13591936",
        "PMC11725781",
    }
    return "Repeated schematic, text or icon"


def ledger():
    rows = []
    for s, i, h in visual_rows():
        assert digest(Path(h["overlay"])) == h["sha"]
        rows.append(
            dict(
                seed=s,
                index=i,
                disposition=decision(h),
                **{
                    k: h[k]
                    for k in ("detector", "overlay", "scope", "source", "target", "sha")
                },
            )
        )
    assert {Path(row["overlay"]) for row in rows} == set(
        (ROOT / "overlays").rglob("*.png")
    )
    return rows


def offline():
    from concurrent.futures import ProcessPoolExecutor

    rows, ids = cohort()
    assert json.loads(json.dumps(rows)) == read(ROOT / "cohort.json")
    assert json.loads(json.dumps(ids)) == read(ROOT / "identity.json")
    assert len({r["doi"] for r in ids.values()}) == len(ids)
    for s, group in rows.items():
        records = {}
        for p in [s, *sorted(group["accepted"])]:
            path = v.xml(s, p)
            if p != s:
                assert digest(path) == digest(ROOT / "xml" / path.name)
            records[p] = v.article_features(parse(path.read_bytes()), p)
        assert json.loads(json.dumps(v.table_pairs(records), default=str)) == read(
            ROOT / "tables" / f"{s}.json"
        )
    with ProcessPoolExecutor(2) as workers:
        assert all(workers.map(check_clinical, v.papers()))
    for p in TABLES:
        table_evidence(p)
    plot_evidence()
    return {
        "seeds": len(rows),
        "siblings": len(ids),
        "clinical": len(v.papers()),
        "tables": len(rows),
        "evidence": len(HITS),
    }


def check_clinical(job):
    s, p = job
    result = engine.clinical(v.xml(s, p))
    return json.loads(json.dumps(result, default=str)) == read(
        ROOT / "clinical" / f"{p}.json"
    )


def manifest():
    prefix = {
        "papers",
        "selected",
        "search",
        "summary",
        "assess",
        "lists",
        "xml",
        "crossref",
        "clinical",
        "pdf",
        "signals",
        "archives",
        "expanded",
        "recovered",
        "tables",
        "blocks",
        "visual",
        "overlays",
        "clone",
        "previews",
        "verification",
        "review",
    }
    extra = {
        "prior.json",
        "seen.json",
        "labels.json",
        "identity.json",
        "cohort.json",
        "review_ledger.json",
        "started.json",
    }
    return {
        str(p.relative_to(ROOT)): digest(p)
        for p in sorted(ROOT.rglob("*"))
        if p.is_file() and (p.relative_to(ROOT).parts[0] in prefix or p.name in extra)
    }


def freeze():
    save(ROOT / "review_ledger.json", ledger())
    save(ROOT / "manifest.json", manifest())


def replay():
    expected = read(ROOT / "manifest.json")
    result = offline()
    assert read(ROOT / "review_ledger.json") == ledger()
    observed = manifest()
    changed = sorted(
        k for k in set(expected) | set(observed) if expected.get(k) != observed.get(k)
    )
    report = {
        "changed": changed,
        "files": len(observed),
        "metrics": metrics(),
        "recomputed": result,
    }
    save(ROOT / "replay.json", report)
    print(report)
    assert not changed


def metrics():
    from collections import Counter

    ids = read(ROOT / "identity.json")

    def collect(folder, n):
        items = [
            read(ROOT / folder / f"{p}.json")
            for p in (SEEDS if n == 30 else [*SEEDS, *ids])
        ]
        assert len(items) == n
        return items

    total = len(ids) + 30
    visual = collect("visual", 30)
    pdf = collect("pdf", total)
    clinical = collect("clinical", total)
    tables = collect("tables", 30)
    blocks = collect("blocks", 30)
    signals = list((ROOT / "signals").glob("*/*.json"))
    reviews = ledger()
    labels = read(ROOT / "labels.json")
    m = {
        "seeds": 30,
        "siblings": len(ids),
        "identity": Counter(r["tier"] for r in ids.values()),
        "seed_sibling": len(ids),
        "sibling_sibling": sum(len(x["pairs"]) for x in visual) - len(ids),
        "figures": sum(sum(x["figures"].values()) for x in visual),
        "strips": sum(x["strips"] for x in visual),
        "panels": sum(x["panels"] for x in visual),
        "visual": Counter(x["detector"] for x in reviews),
        "scopes": Counter(x["scope"] for x in reviews),
        "pdfs": total,
        "pdf_pairs": sum(len(x["delivery"]) for x in pdf),
        "tables": sum(x["tables"] for x in tables),
        "clinical_tables": sum(x["tables"] for x in clinical),
        "checks": sum(
            sum(x["checks"].values()) + len(x["calibration"]) for x in clinical
        ),
        "supplements": Counter(
            Path(f).suffix.lower() for r in clinical for f in r["files"]
        ),
        "supplement_sheets": sum(
            x["supplement"]["stats"].get("sheets", 0) for x in clinical
        ),
        "supplement_errors": sum(len(x["supplement"]["errors"]) for x in clinical),
        "workbooks": len(signals),
        "source_files": sum(len(x["files"]) for x in blocks),
        "series": sum(x["series"] for x in blocks),
        "windows": sum(x["windows"] for x in blocks),
        "label_entries": sum(
            sum(x["entries"].values()) for x in labels["portfolios"].values()
        ),
        "verified": len(HITS),
    }
    m["proposals"] = {
        "visual": len(reviews),
        "pdf": sum(len(x["hits"]) + len(x["facs"]) for x in pdf),
        "labels": sum(labels["counts"].values()),
        "tabhash": sum(len(x["hits"]) for x in tables),
        "blocks": sum(len(x["hits"]) for x in blocks),
        "signals": sum(len(read(p)["hits"]) for p in signals),
        "supplements": sum(len(x["supplement"]["hits"]) for x in clinical),
        "regression": sum(len(x["regression"]) for x in clinical),
        "diagnostic": sum(len(x["diagnostic"]) for x in clinical),
        "calibration": sum(
            sum(y["review"] for y in x["calibration"]) for x in clinical
        ),
    }
    clones = [
        r for _, p in v.papers() for r in read(ROOT / "clone" / f"{p}.json").values()
    ]
    assert len(clones) == m["figures"]
    m.update(
        clone_images=len(clones),
        clone_panels=sum(len(r["panels"]) for r in clones),
        clone_strips=sum(len(r["strips"]) for r in clones),
        clone_hits=sum(len(r["hits"]) for r in clones),
    )
    recovered = read(ROOT / "recovered/PMC10779251.json")
    assert not recovered["errors"] and not recovered["hits"]
    m["supplement_sheets"] += recovered["stats"]["sheets"]
    m["recovered_workbooks"] = 9
    m["unresolved_supplement_errors"] = m["supplement_errors"] - 1
    m["labs_with_hits"] = len({ids[p]["seed"] for p in HITS})
    return m


def register():
    """One reviewed cohort, one atomic write. No promotion from raw proposals."""
    if not __debug__:
        raise RuntimeError("Registration requires assertions enabled")
    replay_result = read(ROOT / "replay.json")
    m = metrics()
    assert not replay_result["changed"] and m == replay_result["metrics"]
    assert read(ROOT / "manifest.json") == manifest()
    assert (
        "27 passed" in (ROOT / "tests.log").read_text()
        and "All checks passed" in (ROOT / "ruff.log").read_text()
    )
    ids = read(ROOT / "identity.json")
    evidence = {p: read(ROOT / "verification" / p / "evidence.json") for p in HITS}
    for p, row in evidence.items():
        assert row["pmcid"] == p and row["seed"] == ids[p]["seed"]
        assert (
            set(row["notices"]["title_search"]["titles"]) == {row["notices"]["pmid"]}
            and not any(row["notices"][k] for k in ("pubmed", "related"))
            and not any(row["notices"]["crossref"].values())
        )
        if p not in TABLES:
            assert all(
                row[k]["LC"]["ncc"] > 0.95
                and max(map(abs, row[k]["LC"]["controls"])) < 0.1
                for k in ("WebP", "PDF")
            )
        else:
            assert row["proof"] and all(x["pdf_context"] for x in row["proof"])
    start = datetime.fromisoformat(read(ROOT / "started.json"))
    now = datetime.now(UTC)
    stamp = now.isoformat()
    duration = (now - start).total_seconds()
    raw = sum(m["proposals"].values())
    receipt = {
        "started": start.isoformat(),
        "finished": stamp,
        "duration_sec": duration,
        "metrics": m,
        "manifest_sha256": digest(ROOT / "manifest.json"),
        "raw_hits": raw,
        "hits": {},
        "queue": [],
        "ideas": [],
        "benchmarks": [],
    }
    with sqlite3.connect("file:audit.db?mode=rw", uri=True, timeout=30) as db:
        db.execute("pragma foreign_keys=on")
        db.execute("begin immediate")
        if db.execute(
            "select 1 from sweep_runs where scanner_name=?", (NAME,)
        ).fetchone():
            raise RuntimeError("Already registered")
        for table, field in [
            ("papers", "id"),
            ("papers", "pmcid"),
            ("scanner_hits", "paper_id"),
            ("mission_queue", "pmcid"),
        ]:
            known = {
                x
                for row in db.execute(f"select {field},lower(doi) from {table}")
                for x in row
            }
            collisions = [
                p for p, row in ids.items() if p in known or row["doi"] in known
            ]
            if collisions:
                raise ValueError(table, collisions)
        for s, row in engine.selected().items():
            confirmed = {
                r[0]
                for r in db.execute(
                    """select f.id from findings f join reviews r on r.id=(select max(id) from reviews where finding_id=f.id)
                where f.paper_id=? and f.status='confirmed' and r.final_severity in ('high','critical')""",
                    (s,),
                )
            }
            if not confirmed.intersection(row["confirmed"]):
                raise ValueError("seed no longer eligible", s)
        run = db.execute(
            """insert into sweep_runs(scanner_name,corpus_description,papers_scanned,items_scanned,raw_hits,high_precision_hits,duration_sec,status,metrics_json,started_at,finished_at)
            values(?,?,?,?,?,?,?,'completed',?,?,?)""",
            (
                NAME,
                "30 disjoint confirmed High/Critical seed labs and 290 unseen OA siblings. All within-lab paper pairs.",
                len(v.papers()),
                m["figures"] + m["tables"] + m["source_files"] + m["pdfs"],
                raw,
                len(HITS),
                duration,
                json.dumps(m),
                start.isoformat(),
                stamp,
            ),
        ).lastrowid
        receipt["sweep_id"] = run
        for p in sorted(HITS, key=lambda p: -ids[p]["citations"]):
            record = evidence[p]
            s = ids[p]["seed"]
            meta = extract(v.xml(s, p).read_bytes(), v.CITIES)
            path = ROOT / "verification" / p / "evidence.json"
            details = {
                "scope": "within_sibling",
                "evidence": str(path),
                "sha256": digest(path),
                "review": str(ROOT / "README.md"),
                **ids[p],
            }
            item = (p, meta["doi"], meta["title"], meta["journal"], int(meta["year"]))
            assert meta["doi"] == ids[p]["doi"]
            receipt["hits"][p] = db.execute(
                """insert into scanner_hits(sweep_id,scanner_name,detector_type,paper_id,doi,title,journal,year,summary,evidence_json,created_at)
             values(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run,
                    NAME,
                    HITS[p],
                    *item,
                    record["summary"],
                    json.dumps(details),
                    stamp,
                ),
            ).lastrowid
            if len(receipt["queue"]) < 10:
                citations = ids[p]["citations"]
                figures = read(ROOT / "visual" / f"{s}.json")["figures"][p]
                db.execute(
                    """insert into mission_queue(pmcid,doi,title,journal,year,citations,focus_slug,priority_score,has_xlsx,has_xml,has_pdf,figure_count,source_reason,status,created_at,updated_at)
                    values(?,?,?,?,?,?,'author_contagion',?,?,1,1,?,?,'queued',?,?)""",
                    (
                        *item,
                        citations,
                        citations,
                        int(
                            any(
                                f.suffix.lower() == ".xlsx"
                                for f in v.xml(s, p).parent.iterdir()
                            )
                        ),
                        figures,
                        f"{NAME} {s} within_sibling {HITS[p]}",
                        stamp,
                        stamp,
                    ),
                )
                receipt["queue"].append(p)
        for title, method in IDEAS:
            receipt["ideas"].append(
                db.execute(
                    """insert into detector_ideas(agent_name,domain,name,mechanism,expected_fp_risk,created_at)
                values(?,?,?,?,?,?)""",
                    (NAME, "publication consistency", title, method, "medium", stamp),
                ).lastrowid
            )
        for stage, pos, neg, note in BENCH:
            receipt["benchmarks"].append(
                db.execute(
                    """insert into detector_benchmarks(detector_name,stage,items_evaluated,raw_hits,verified_hits,notes,recorded_at)
                values(?,?,?,?,?,?,?)""",
                    (
                        NAME,
                        stage,
                        pos + neg,
                        pos,
                        pos,
                        f"Synthetic only. {pos} positives recovered, {neg} negatives rejected. {note}",
                        stamp,
                    ),
                ).lastrowid
            )
        queue = db.execute(
            "select pmcid,status from mission_queue where source_reason like ?",
            (NAME + " %",),
        ).fetchall()
        assert sorted(queue) == sorted((p, "queued") for p in receipt["queue"])
    receipt["seeds"] = SEEDS
    save(ROOT / "receipt.json", receipt)
    with sqlite3.connect("file:audit.db?mode=ro", uri=True, timeout=30) as db:
        checks = {
            "integrity_check": db.execute("pragma integrity_check").fetchall(),
            "foreign_key_check": db.execute("pragma foreign_key_check").fetchall(),
            "hits": db.execute(
                "select id,paper_id from scanner_hits where sweep_id=? order by id",
                (run,),
            ).fetchall(),
            "queue_at_commit": queue,
            "ruff": (ROOT / "ruff.log").read_text().strip(),
            "pytest": (ROOT / "tests.log").read_text().strip(),
            "benchmarks": BENCH,
            "replay": replay_result,
        }
    save(ROOT / "verification.json", checks)
    assert checks["integrity_check"] == [("ok",)] and not checks["foreign_key_check"]
    print(receipt)


def source_review():
    import numpy as np
    import pymupdf
    from openpyxl import load_workbook
    from PIL import Image, ImageDraw

    p = "PMC11794891"
    ctx = screen_notices(p)
    path = v.xml(ctx["seed"], p)
    file = next(path.parent.glob("*MOESM6*.xlsx"))
    book = load_workbook(file, read_only=True, data_only=False)
    sheet = book["figure 2h"]
    labels, *rows = sheet.iter_rows(
        min_row=4, max_row=1502, min_col=7, max_col=10, values_only=True
    )
    book.close()
    assert labels[1::2] == ("45min", "60min")
    xy = np.asarray(rows, dtype=float)
    assert xy.shape == (1498, 4) and np.array_equal(xy[:, :2], xy[:, 2:])
    dest = ROOT / "verification" / p
    with pymupdf.open(path.with_suffix(".pdf")) as doc:
        doc[3].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(dest / "page-4.png")
        panel = doc[3].get_pixmap(
            matrix=pymupdf.Matrix(3, 3), clip=pymupdf.Rect(53, 448, 222, 603)
        )
    overlay = Image.new("RGB", (1070, 510), "white")
    draw = ImageDraw.Draw(overlay)
    draw.text(
        (18, 12),
        "Source, figure 2h        G:H  45 min                 I:J  60 min",
        fill="black",
    )
    for i, row in enumerate(rows[:18]):
        draw.text(
            (18, 40 + 24 * i), "    ".join(f"{x: .11f}" for x in row), fill="black"
        )
    draw.text((550, 12), "Published PDF, Figure 2h, page 4", fill="black")
    overlay.paste(
        Image.frombytes("RGB", (panel.width, panel.height), panel.samples), (550, 35)
    )
    overlay.save(dest / "comparison.png")
    save(
        dest / "decision.json",
        dict(
            ctx,
            source=digest(file),
            equal_rows=len(rows),
            decision="Hold. PDF Fig. 2h shows only 0, 15 and 30 min. The additional source columns G:H and I:J agree exactly, but the PDF cannot corroborate their presentation as distinct plotted measurements.",
        ),
    )


def plot_evidence():
    import cv2 as cv
    import numpy as np
    import pymupdf

    cv.setNumThreads(1)
    s, p = "PMC5397800", "PMC13649496"
    ctx = screen_notices(p)
    dest = ROOT / "verification" / p
    xml = v.xml(s, p)
    doc = parse(xml.read_bytes())
    captions = [v.w.plain(list(doc.iter("fig"))[i].find("caption")) for i in (0, 3)]
    table = v.w.plain(list(doc.iter("table-wrap"))[1])
    assert "culture-positive" in captions[0] and "other bacterial causes" in captions[1]
    with pymupdf.open(xml.with_suffix(".pdf")) as pdf:
        text = " ".join(pdf[5].get_text().split())
        pdf[5].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(dest / "page-6.png")
    for pair in ["0.625 0.464", "0.436 0.284", "0.455 0.288", "0.657 0.374"]:
        assert pair in text and pair.replace(" ", "") in table
    h = read(ROOT / "visual" / f"{s}.json")["hits"][1]
    paths = [Path(h[k]) for k in ["source", "target"]]
    assert all(x.parent == xml.parent for x in paths)
    ctx.update(
        captions=captions,
        table=table,
        pdf_table=text,
        assets={x.name: digest(x) for x in paths},
        pages=[5, 10],
        xrefs=[362, 620],
    )
    overlay = []
    for key, a, b, dy in [
        ("WebP", *[cv.imread(str(path)) for path in paths], -2),
        ("PDF", v.pdf_raster(s, p, 5, 362), v.pdf_raster(s, p, 10, 620), -3),
    ]:
        ctx[key] = {}
        for name, u in zip(["NMR", "LC", "GC"], [245, 685, 1100], strict=True):
            box = [round(q * a.shape[1] / 1600) for q in [u, 140, 295, 365]] + [0, dy]
            result, im = engine.align(a, b, box)
            ctx[key][name] = result
            assert result["ncc"] > 0.95
            overlay.append(cv.resize(im, (600, 247)))
    assert cv.imwrite(str(dest / "dual.png"), np.vstack(overlay))
    ctx["summary"] = (
        "Figures 1 and 4 show matching point patterns on all three platforms under different group labels (culture status versus bacterial etiology). Both NMR plots print R²Y 0.625 and Q²Y 0.464, whereas Table 2 gives 0.436 and 0.284 for the second comparison."
    )
    save(dest / "evidence.json", ctx)


def acquire_all():
    acquire(SEEDS)
    rows, ids = cohort()
    save(ROOT / "cohort.json", rows)
    save(ROOT / "identity.json", ids)


def main():
    import argparse

    stages = {
        "discover": discover,
        "enrich": lambda: list(map(enrich, ALIASES)),
        "status": status,
        "acquire": acquire_all,
        "tables": v.tables,
        "labels": v.labels,
        "review": clinical_review,
        "gallery": v.contacts,
        "axis": verify_axis,
        "source": source_review,
        "plots": plot_evidence,
        "evidence": lambda: list(map(table_evidence, TABLES)),
        "freeze": freeze,
        "replay": replay,
        "register": register,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=stages)
    stage = parser.parse_args().stage
    stages[stage]()


if __name__ == "__main__":
    main()
