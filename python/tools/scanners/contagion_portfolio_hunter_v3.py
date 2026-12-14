"""Wave 25 v3. Run with python -m tools.scanners.contagion_portfolio_hunter_v3 STAGE."""

import itertools
import json
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from urllib.parse import quote

from tools.scanners import contagion_portfolio_hunter_v2 as previous
from tools.scanners.contagion_portfolio_hunter import (
    digest,
    extract,
    fullnames,
    get,
    norm,
    orcid,
    parse,
    read,
    save,
    seed_xml,
    seniors,
)

ROOT = Path("data/sweeps/contagion_portfolio_v3_w25")
W21 = previous.w.ROOT
W25 = previous.ROOT
# Load the v2 stage functions with private module globals, including in worker processes.
spec = spec_from_file_location("portfolio_v3_engine", previous.__file__)
v = module_from_spec(spec)
spec.loader.exec_module(v)
v.ROOT = ROOT

GROUPS = {
    "visual": """4742383:tianjin 5682687:changzhou 4841441:jiaotong 6175200:shenyang 6307767:nanchang 5980212:chuncheon 5493112:vanderbilt 6721253:shanghai 6503193:lianyungang 5948209:jinan 6522595:hangzhou 6385235:shanghai 4826243:jinan 5173146:tianjin 6377662:shanghai 7295046:guangzhou 6683584:tianjin 5267379:guangzhou 7735421:shanghai 8006284:shanghai 4884997:wuhan 6399355:nanjing 5767073:nanjing 5106768:yangzhou 6667499:shijiazhuang 8052337:shanghai 7547657:jinan 4924363:shanghai 5270306:guangzhou 7214160:jiaotong 5522040:guangzhou 4859961:nanjing 10937713:dallas 4742206:guangzhou 6573066:montreal 11183070:beijing""",
    "source": """9076827:galway 8390751:tokyo 10761715:changchun 11283519:washington 7026152:hangzhou 6416269:hangzhou 11958652:hangzhou 7162891:yale 7655953:harvard 11258261:shanghai 11903621:nanning 9585024:shenzhen 8967875:suzhou 7611962:jerusalem 12537914:pittsburgh""",
    "clinical": """13672357:shantou 3448670:shanghai 8892692:nanchang 7160214:shanghai 8976557:sichuan 7069084:shaanxi 7396941:wuhan 8425448:beijing 7904034:tianjin 5498914:liverpool 4056889:barcelona 4527012:maryland 8474812:zhejiang 3968141:münster 4604731:beijing 7407427:beijing 3170614:paris 9380378:wuhan""",
}
CANDIDATES = {
    "PMC" + item.split(":")[0]: item.split(":")[1]
    for group in GROUPS.values()
    for item in group.split()
}
v.CITIES = sorted(
    set(
        v.CITIES
        + v.w.CITIES
        + list(CANDIDATES.values())
        + [
            "xi an",
            "nashville",
            "st louis",
            "boston",
            "chengdu",
            "new haven",
            "cambridge",
            "yamagata",
            "liège",
            "tianjin",
        ]
    )
)
v.CANDIDATES = CANDIDATES


def prior():
    first, second = (read(p / "receipt.json") for p in (W21, W25))
    assert digest(W21 / "manifest.json") == first["metrics"]["manifest_sha256"]
    assert digest(W25 / "manifest.json") == second["manifest_sha256"]
    w21 = {r["pmcid"]: r["seed_pmcid"] for r in read(W21 / "manifest.json")}
    w25 = {
        Path(k).parts[2]: Path(k).parts[1]
        for k in read(W25 / "manifest.json")
        if k.startswith("papers/") and k.endswith(".xml")
    }
    for rows, receipt in [(w21, first), (w25, second)]:
        assert len(set(rows.values())) == receipt["metrics"]["seeds"]
        assert len(rows) == receipt["metrics"]["siblings"] + receipt["metrics"]["seeds"]
    return w21, w25


def overlap(a, b):
    def contact(a, b):
        names = {x["name"] for x in b["authors"]}
        ids = {x["orcid"] for x in b["authors"] if x["orcid"]}
        return any(x["name"] in names or x["orcid"] in ids for x in seniors(a))

    return contact(a, b) or contact(b, a) or len(fullnames(a) & fullnames(b)) >= 2


def seed(s):
    return extract(seed_xml(s).read_bytes(), v.CITIES)


def setup():
    a, b = prior()
    old = [
        extract(next((folder / s / p).glob("PMC*.xml")).read_bytes(), v.CITIES)
        for folder, rows in [(W21 / "portfolios", a), (W25 / "papers", b)]
        for p, s in rows.items()
    ]
    snap = v.snapshot()
    excluded = {
        s
        for s in CANDIDATES
        if not snap["confirmed"][s]
        or s in a
        or s in b
        or any(overlap(seedrow, x) for seedrow in [seed(s)] for x in old)
    }
    print("excluded", sorted(excluded))
    save(ROOT / "prior.json", {"w21": a, "w25": b, "excluded": sorted(excluded)})
    v.CANDIDATES = {s: c for s, c in CANDIDATES.items() if s not in excluded}
    v.search()
    v.summaries()


def eligible():
    return [s for s in CANDIDATES if s not in read(ROOT / "prior.json")["excluded"]]


def assess(s):
    # v2 admission logic. Each process owns a private engine and output root.
    if not (ROOT / "assess" / f"{s}.json").exists():
        v.assess(s)


def preflight():
    with ThreadPoolExecutor(12) as workers:
        list(workers.map(assess, eligible()))


def candidates(s):
    rows = read(ROOT / "assess" / f"{s}.json")
    return {
        p: rows[p]
        for p in v.rank(seed(s), read(ROOT / "summary" / f"{s}.json"))
        if rows.get(p, {}).get("links")
    }


def crossref(p, doi):
    dst = ROOT / "crossref" / f"{p}.json"
    if not dst.exists() or "error" in read(dst):
        time.sleep(0.22)
        try:
            data = json.loads(
                get("https://api.crossref.org/works/" + quote(doi, safe="/"))
            )["message"]
            if data["DOI"].lower() != doi:
                raise ValueError("DOI mismatch")
            save(
                dst,
                {
                    k: data.get(k)
                    for k in (
                        "DOI",
                        "author",
                        "title",
                        "relation",
                        "update-to",
                        "updated-by",
                        "is-referenced-by-count",
                        "indexed",
                    )
                },
            )
        except (OSError, ValueError, KeyError) as exc:
            save(dst, {"error": str(exc)})
    return read(dst)


def corroborate(row, cr):
    if cr.get("DOI", "").lower() != row["doi"]:
        return
    for link in row["links"]:
        author = link["candidate_author"]
        for a in cr.get("author") or []:
            name = (
                norm(a.get("given", "")).replace(" ", "")
                + "|"
                + norm(a.get("family", ""))
            )
            oid = orcid(a.get("ORCID", ""))
            if name == author["name"] and not any(
                oid and known and oid != known
                for known in (author["orcid"], link["seed_author"]["orcid"])
            ):
                return {
                    "tier": link["basis"],
                    "crossref_orcid": oid,
                    "link": link,
                    "citations": cr.get("is-referenced-by-count"),
                }


def metadata():
    for s in eligible():
        rows = candidates(s)
        if len(rows) >= 4:
            print(
                s,
                len(rows),
                sum(
                    bool(corroborate(row, crossref(p, row["doi"])))
                    for p, row in rows.items()
                ),
            )


def conflicts():
    a, b = prior()
    return {
        s: seed(s) for s in sorted(set(a.values()) | set(b.values()) | set(eligible()))
    }


def choose(seeds):
    known = conflicts()
    assert set(seeds) <= set(eligible()) and len(set(seeds)) == len(seeds)
    assert not any(
        overlap(known[a], known[b]) for a, b in itertools.combinations(seeds, 2)
    )
    snap = v.snapshot()
    seen = set(snap["seen"])
    dois = set(snap["dois"])
    selected = {}
    for s in seeds:
        accepted = {}
        excluded = {}
        for p, row in candidates(s).items():
            record = v.jats(p)
            assert v.identify(known[s], record)
            cr = read(ROOT / "crossref" / f"{p}.json")
            match = corroborate(row, cr)
            tree = parse(next((ROOT / "xml").glob(p + ".*.xml")).read_bytes())
            if p in seen or row["doi"] in dois:
                excluded[p] = "seen"
            elif not match:
                excluded[p] = "Crossref"
            elif any(overlap(record, other) for k, other in known.items() if k != s):
                excluded[p] = "other lab"
            elif (
                tree.xpath(
                    './/related-article[contains(@related-article-type,"retract") or contains(@related-article-type,"concern")]'
                )
                or "preprint" in record["journal"].lower()
                or row["doi"].startswith("10.1101/")
            ):
                excluded[p] = "notice or preprint"
            elif len(accepted) >= 13:
                excluded[p] = "cap"
            else:
                seen.add(p)
                dois.add(row["doi"])
                accepted[p] = dict(match, doi=row["doi"], title=row["title"])
        selected[s] = {
            "accepted": accepted,
            "excluded": excluded,
            "confirmed": snap["confirmed"][s],
            "seed_sha": digest(seed_xml(s)),
        }
    return selected


def assets(job):
    from tools.scanners.multiformat_supplement_event_table_scanner import FORMATS

    s, p = job
    dest = ROOT / "papers" / s / p
    for key, size in v.inventory(p).items():
        if Path(key).suffix.lower() in FORMATS | {
            ".jpg",
            ".jpeg",
            ".png",
            ".webp",
            ".tiff",
            ".tif",
        } or key.endswith(
            ("/" + key.split("/")[0] + ".xml", "/" + key.split("/")[0] + ".pdf")
        ):
            v.w.download(dest, key, size)
    assert v.xml(s, p).with_suffix(".pdf").exists()
    return p


def visual(s):
    v.visual(s)


def acquire(seeds):
    from concurrent.futures import ProcessPoolExecutor

    rows = choose(seeds)
    for s, row in rows.items():
        print(s, len(row["accepted"]), row["excluded"])
        assert row["accepted"]
        save(ROOT / "selected" / f"{s}.json", row)
    with ProcessPoolExecutor(5) as processes:
        pending = []
        for s, row in rows.items():
            with ThreadPoolExecutor(12) as threads:
                print(
                    "fetched",
                    s,
                    list(threads.map(assets, [(s, p) for p in [s, *row["accepted"]]])),
                )
            pending.append(processes.submit(visual, s))
        for task in pending:
            task.result()


def selected():
    return {p.stem: read(p) for p in sorted((ROOT / "selected").glob("*.json"))}


v.cohort = selected


def clinical(path):
    from collections import Counter

    from tools.scanners import calibration_nomogram_subgroup_closure_scanner as cal
    from tools.scanners import ml_diagnostic_closure_scanner as ml
    from tools.scanners import multiformat_supplement_event_table_scanner as supp
    from tools.scanners import regression_categorical_table_closure_scanner as reg

    raw = path.read_bytes()
    root = parse(raw)
    doc = cal.article(root)
    methods = reg.norm(
        " ".join(
            v.w.plain(x)
            for x in root.findall("body//p")
            if x.find(".//table-wrap") is None
            and not list(x.iterancestors("table-wrap"))
        )
    )
    stats = Counter()
    hits = []
    for i, t in enumerate(root.iter("table"), 1):
        wrap = next(t.iterancestors("table-wrap"), t)
        h, rows = reg.source_grid(t)
        record = {
            "index": i,
            "id": wrap.get("id"),
            "h": h,
            "rows": rows,
            "n": len(t.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr")) - len(rows),
            "label": v.w.plain(wrap.find("label")),
            "caption": v.w.plain(wrap.find("caption")),
            "foot": v.w.plain(wrap.find("table-wrap-foot")),
        }
        hits.extend(reg.scan_table(record, methods, stats))
    diagnostics = ml.scan_xml(raw, stats)
    calibration = cal.analyze(doc)
    files = sorted(
        f
        for f in path.parent.iterdir()
        if f.suffix.lower() in supp.FORMATS and f != path.with_suffix(".txt")
    )
    return {
        "tables": doc["total"],
        "checks": stats,
        "regression": hits,
        "diagnostic": diagnostics,
        "calibration": calibration,
        "files": [p.name for p in files],
        "supplement": supp.scan_paper(files, path),
    }


def local(job):
    s, p = job
    dst = ROOT / "clinical" / f"{p}.json"
    if not dst.exists():
        result = clinical(v.xml(s, p))
        save(dst, result)
        print(
            p,
            [
                (key, len(result[key]))
                for key in ("regression", "diagnostic", "calibration")
            ],
            result["supplement"]["errors"],
        )
    v.pdf_scan(job)


def block(s):
    v.blocks(s)


def signal(p):
    v.signal(p)


def local_suite(seeds):
    jobs = [job for job in v.papers() if job[0] in seeds]
    v.batch(local, jobs, 3)
    v.batch(
        signal,
        [p for s in seeds for p in v.sources(s) if p.suffix.lower() == ".xlsx"],
        2,
    )
    v.batch(block, seeds, 2)


def notices(p):
    report = v.notices(p)
    if p in HITS:
        result = title_search(p)
        assert result["pmid"] in result["titles"] and int(result["count"]) == len(
            result["titles"]
        )
        report["title_search"] = result
    return report


def publication(p):
    import re

    import pymupdf

    s = next(s for s, q in v.papers() if q == p)
    folder = ROOT / "verification" / p
    path = v.xml(s, p)
    doc = parse(path.read_bytes())
    record = {
        "seed": s,
        "pmcid": p,
        "notices": notices(p),
        "pdf": digest(path.with_suffix(".pdf")),
        "xml": digest(path),
        "title": v.jats(p)["title"],
    }
    record["disclosure_context"] = [
        v.w.plain(x)
        for x in doc.findall("body//p")
        if re.search(
            r"same (image|field|control|sample|data|section)|reus|re-us|reproduced|representative|shared control",
            v.w.plain(x),
            re.IGNORECASE,
        )
    ]
    print(p, record["title"], record["notices"])
    if (ROOT / "clinical" / f"{p}.json").exists():
        r = read(ROOT / "clinical" / f"{p}.json")
        record["clinical"] = [
            *r["regression"],
            *r["diagnostic"],
            *(x for x in r["calibration"] if x["review"]),
        ]
        if record["clinical"]:
            print(p, str(record["clinical"])[:700])
            record["tables"] = [v.w.plain(t) for t in doc.iter("table-wrap")]
            with pymupdf.open(path.with_suffix(".pdf")) as pdf:
                for i, pg in enumerate(pdf, 1):
                    text = pg.get_text()
                    if re.search(r"table\s*\d|1\.49|6\.94|AVR", text, re.IGNORECASE):
                        print(p, i, " ".join(text.split())[:95])
                        pg.get_pixmap(matrix=pymupdf.Matrix(1.6, 1.6)).save(
                            folder / f"page-{i}.png"
                        )
    save(folder / "publication.json", record)


def review_clinical():
    for path in sorted((ROOT / "clinical").glob("*.json")):
        r = read(path)
        if path.stem not in selected() and (
            r["regression"]
            or r["diagnostic"]
            or any(x["review"] for x in r["calibration"])
        ):
            publication(path.stem)


TABLES = {
    "PMC10243000": (
        5,
        "0.56(0.94",
        "BMI",
        "0.56(0.94-1.02)",
        "Table 3 reports a univariate BMI odds ratio of 0.56 outside its stated 95% CI of 0.94–1.02.",
    ),
    "PMC5175190": (
        5,
        "2.29",
        "Moderately differentiated",
        "2.29 (1.06-1.49)",
        "Table 3 reports a multivariate hazard ratio of 2.29 outside its 95% CI of 1.06–1.49 for moderately differentiated tumors.",
    ),
    "PMC11273019": (
        4,
        "29 (74)",
        "AVR",
        "29 (74)",
        "Table 1 lists 29 AVR and 8 Bentall procedures among 37 patients as 74% and 26%. The counts imply 78.4% and 21.6%.",
    ),
    "PMC9668450": (
        4,
        "122 (14.1)",
        "Biliary",
        "122 (14.1)",
        "Table 2 lists biliary etiology in 122 of 293 patients as 14.1%. The count implies 41.6%. All four etiology counts sum to 293.",
    ),
    "PMC6498652": (
        5,
        "4.04",
        "Mortality",
        "4.04",
        "Table 5 reports mortality logistic coefficient B = 1.34 and OR = 4.04. Even allowing nearest rounding, exp(B) lies between 3.800 and 3.839 to three decimals.",
    ),
}


def verify_table(p):
    import re

    import pymupdf

    folder = ROOT / "verification" / p
    doc = read(folder / "publication.json")
    page, anchor, label, value, summary = TABLES[p]
    (hit,) = doc["clinical"]
    assert any(label in cell for cell in hit["cells"]) and value in hit["cells"]
    path = v.xml(doc["seed"], p)
    with pymupdf.open(path.with_suffix(".pdf")) as pdf:
        pg = pdf[page - 1]
        matches = pg.search_for(anchor)
        assert matches, (p, anchor)
        rect = matches[0]
        clip = pymupdf.Rect(0, rect.y0 - 50, pg.rect.width, rect.y1 + 50)
        pg.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=clip).save(folder / "row.png")

        def clean(t):
            return re.sub(r"[\s\u200b]", "", t.replace("–", "-").replace("−", "-"))

        text = clean(pg.get_text())
        assert clean(value) in text and clean(label) in text, (p, value)
        doc.update(
            page=page,
            anchor=anchor,
            pdf_context=pg.get_text(clip=clip),
            summary=summary,
        )
    save(folder / "evidence.json", doc)


# Coordinates manually localized in each publication asset. Exclude quadrant
# dividers, percentage text and panel labels from the comparison.
PAIRS = {
    "PMC5302980": (
        "PMC6721253",
        1,
        5,
        125,
        [(338, 206, 126, 109, 162, 0), (615, 370, 233, 203, 296, 0)],
        "Fig. 5G and H show the same histology field under Blank-NPs and PBS labels.",
    ),
    "PMC4255101": (
        "PMC5682687",
        0,
        5,
        22,
        [(181, 55, 84, 66, 289, 0), (184, 47, 126, 111, 425, 0)],
        "Fig. 6A panels b and e show matching scatter patterns for MCF-7 under ADR and HA-Kif4A, with different labels of 6.68% and 7.06%.",
    ),
}


def align(a, b, boxes, flow=False):
    import cv2 as cv
    import numpy as np

    x, y, w, h, dx, dy = boxes

    def crop(im, i, j):
        return im[j : j + h, i : i + w]

    left, right = crop(a, x, y), crop(b, x + dx, y + dy)

    def hp(im):
        z = cv.cvtColor(im, cv.COLOR_BGR2GRAY).astype(np.float32)
        return z - cv.GaussianBlur(z, (0, 0), 2)

    first, second = hp(left), hp(right)
    mask = np.ones((h, w), np.uint8)
    if flow:
        mask[:, round(0.33 * w) - 5 : round(0.33 * w) + 5] = 0
        mask[round(0.49 * h) - 5 : round(0.49 * h) + 5] = 0
        mask[int(0.57 * h) :, int(0.35 * w) :] = 0
    warp = np.eye(2, 3, dtype=np.float32)
    if not flow:
        # Estimate the coarse translation on an interior patch before subpixel fitting.
        _, _, _, (u, t) = cv.minMaxLoc(
            cv.matchTemplate(second, first[10:-10, 10:-10], cv.TM_CCOEFF_NORMED)
        )
        warp[:, 2] = (u - 10, t - 10)
    _, warp = cv.findTransformECC(
        first,
        second,
        warp,
        cv.MOTION_AFFINE,
        (cv.TERM_CRITERIA_COUNT | cv.TERM_CRITERIA_EPS, 100, 1e-6),
        mask,
        3,
    )
    assert np.max(abs(warp[:, :2] - np.eye(2))) < 0.07 and np.max(abs(warp[:, 2])) < 6
    registered = cv.warpAffine(
        right, warp, (w, h), flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP
    )
    mask[:5] = mask[-5:] = 0
    mask[:, :5] = mask[:, -5:] = 0
    if flow:
        mask[:, round(0.33 * w) - 8 : round(0.33 * w) + 8] = 0
        mask[round(0.49 * h) - 8 : round(0.49 * h) + 8] = 0
    valid = mask.astype(bool)

    def corr(z):
        return float(np.corrcoef(first[valid], z[valid])[0, 1])

    target = hp(registered)
    controls = [corr(np.roll(target, k, axis)) for k in [-5, 5] for axis in [0, 1]]
    diff = cv.convertScaleAbs(cv.absdiff(left, registered), alpha=3)
    diff[~valid] = 100
    overlay = np.hstack([left, registered, diff])
    return {
        "roi": boxes,
        "warp": warp.tolist(),
        "ncc": corr(target),
        "controls": controls,
        "pixels": int(valid.sum()),
    }, cv.resize(overlay, (900, round(300 * h / w)))


def verify_pair(p):
    import cv2 as cv
    import numpy as np

    cv.setNumThreads(1)
    s, i, page, xref, boxes, summary = PAIRS[p]
    hit = read(ROOT / "visual" / f"{s}.json")["hits"][i]
    folder = ROOT / "verification" / p
    record = read(folder / "publication.json")
    jpg = Path(hit["source"])
    assert jpg.parent.name == p and hit["source"] == hit["target"]
    record.update(jpeg=digest(jpg), page=page, xref=xref, hit=i, summary=summary)
    overlays = []
    for kind, arr, box in zip(
        ["JPEG", "PDF"],
        [cv.imread(str(jpg)), v.pdf_raster(s, p, page, xref)],
        boxes,
        strict=True,
    ):
        result, overlay = align(arr, arr, box, p == "PMC4255101")
        print(p, kind, result)
        record[kind] = result
        overlays.append(overlay)
    assert cv.imwrite(str(folder / "dual.png"), np.vstack(overlays))
    save(folder / "evidence.json", record)


def gallery():
    from PIL import Image, ImageDraw

    path = ROOT / "review" / "gallery.json"
    files = read(path) if path.exists() else {}
    for p in sorted((ROOT / "overlays").rglob("*.png")):
        key = str(p.relative_to(ROOT / "overlays"))
        if key not in files:
            files[key] = len(files)
    save(path, files)
    for i in range(0, len(files), 16):
        page = Image.new("RGB", (1320, 1000), "white")
        draw = ImageDraw.Draw(page)
        for j, name in enumerate(list(files)[i : i + 16]):
            x, y = j % 4 * 330, j // 4 * 250
            draw.text((x, y), f"{i + j} {name}", fill="black")
            with Image.open(ROOT / "overlays" / name) as im:
                im.thumbnail((327, 230))
                page.paste(im, (x, y + 15))
        page.save(path.parent / f"gallery-{i}.png")
    print(len(files))


def baseline():
    import cv2 as cv
    import numpy as np

    cv.setNumThreads(1)
    p = "PMC3682261"
    folder = ROOT / "verification" / p
    record = read(folder / "publication.json")
    s = record["seed"]
    jpg = v.xml(s, p).parent / "cc11518-1.jpg"
    a = cv.imread(str(jpg))
    record.update(
        jpeg=digest(jpg),
        page=5,
        xrefs=[80, 79],
        summary="Fig. 1D and F show matching baseline lung histology under distinct WT and Alox15 knockout genotype labels.",
    )
    record["JPEG"], first = align(a, a, (97, 469, 186, 125, 0, 168))
    record["PDF"], second = align(
        v.pdf_raster(s, p, 5, 80), v.pdf_raster(s, p, 5, 79), (18, 18, 500, 330, 0, 0)
    )
    assert cv.imwrite(str(folder / "dual.png"), np.vstack([first, second]))
    print(p, record["JPEG"], record["PDF"])
    save(folder / "evidence.json", record)


def title_search(p):
    """Retrieve titles by selective tokens. Require the original as a positive control."""
    import re

    folder = ROOT / "verification" / p
    path = folder / "title-terms.json"
    if path.exists():
        return read(path)
    record = {"title": v.jats(p)["title"], "notices": v.notices(p)}
    tokens = sorted(
        set(re.findall(r"\b[a-z]{4,}\b", record["title"].lower())),
        key=lambda w: (-len(w), w),
    )
    q = " AND ".join(x + "[ti]" for x in tokens[:6])
    time.sleep(0.45)
    res = json.loads(
        get(
            v.EUTIL + "esearch.fcgi",
            {"db": "pubmed", "term": q, "retmode": "json", "retmax": 100},
        )
    )["esearchresult"]
    ids = res["idlist"]
    titles = {}
    if ids:
        time.sleep(0.45)
        summary = json.loads(
            get(
                v.EUTIL + "esummary.fcgi",
                {"db": "pubmed", "id": ",".join(ids), "retmode": "json"},
            )
        )["result"]
        titles = {i: summary[i].get("title") for i in ids}
    result = {
        "query": q,
        "pmid": record["notices"]["pmid"],
        "titles": titles,
        "count": res["count"],
    }
    save(path, result)
    return result


def checks():
    for p in [
        *PAIRS,
        "PMC3682261",
        *TABLES,
        "PMC10520360",
        "PMC9886955",
        "PMC11099070",
    ]:
        if not (ROOT / "verification" / p / "publication.json").exists():
            publication(p)
        print(p, title_search(p))


def extra_files(s):
    """Materialize vetted archive tables under content-independent, safe filenames."""
    from collections import Counter

    from openpyxl import Workbook

    from tools.scanners import multiformat_supplement_event_table_scanner as supp

    listing = {}
    for p in [s, *selected()[s]["accepted"]]:
        for f in sorted(v.xml(s, p).parent.iterdir()):
            if f.suffix.lower() not in {".xls", ".ods", ".zip", ".txt"} or f == v.xml(
                s, p
            ).with_suffix(".txt"):
                continue
            for name, data in supp.documents(str(f), f.read_bytes()):
                ext = Path(name).suffix.lower()
                folder = ROOT / "expanded" / s / p
                folder.mkdir(parents=True, exist_ok=True)
                convert = ext in {".xls", ".ods", ".txt"}
                target = folder / (str(len(listing)) + (".xlsx" if convert else ext))
                if not target.exists():
                    if convert:
                        book = Workbook(write_only=True)
                        for sheet, origin, rows in supp.sheets(data, Counter()):
                            ws = book.create_sheet(sheet[:31])
                            for _ in range(origin[0]):
                                ws.append([])
                            for row in rows:
                                ws.append(
                                    [None] * origin[1]
                                    + [
                                        (
                                            "'" + x
                                            if isinstance(x, str) and x.startswith("=")
                                            else x
                                        )
                                        for x in row
                                    ]
                                )
                        book.save(target)
                    else:
                        target.write_bytes(data)
                listing[str(target)] = name
    save(ROOT / "archives" / f"{s}.json", listing)
    return list(map(Path, listing))


def expanded(s):
    from unittest.mock import patch

    extras = extra_files(s)
    if not extras:
        return
    for f in extras:
        if f.suffix == ".xlsx":
            v.signal(f)
    files = sorted(extras + v.sources(s))
    with patch.object(v, "sources", return_value=files):
        v.blocks(s)


def expand():
    v.batch(expanded, list(selected()), 2)


SEEDS = [
    "PMC" + n
    for n in [
        "4742383",
        "5682687",
        "4841441",
        "5493112",
        "6721253",
        "5948209",
        "6522595",
        "6377662",
        "6683584",
        "5173146",
        "8052337",
        "5270306",
        "5522040",
        "4859961",
        "7547657",
        "9076827",
        "8390751",
        "11958652",
        "7655953",
        "11258261",
        "8892692",
        "7160214",
        "8976557",
        "8474812",
        "3968141",
    ]
]


def cross_source():
    import pymupdf
    from openpyxl import load_workbook
    from PIL import Image, ImageDraw

    dst = ROOT / "verification" / "shared"
    dst.mkdir(exist_ok=True, parents=True)
    hits = read(ROOT / "blocks/PMC8052337.json")["hits"]
    rows = []
    preview = Image.new("RGB", (1050, 440), "white")
    draw = ImageDraw.Draw(preview)
    for i, (page, start, offset) in enumerate([(4, 6, 1), (2, 16, 17)]):
        f, ref = hits[0][str(i + 1)]
        path = Path(f)
        p = path.parent.name
        book = load_workbook(path, read_only=True, data_only=True)
        sheet = book[ref.split("!")[0]]
        values = [
            (row[0], row[offset], row[offset + 1], row[offset + 3])
            for row in sheet.iter_rows(
                min_row=start, max_row=start + 63, values_only=True
            )
        ]
        book.close()
        rows.append(values)
        draw.text(
            (8 + 520 * i, 8),
            p
            + "    ID                         N                          T                       P",
            fill="black",
        )
        for j, row in enumerate(values[:16]):
            for col, value in enumerate(row):
                draw.text(
                    (8 + i * 520 + col * 128, 33 + 24 * j), str(value), fill="black"
                )
        with pymupdf.open(v.xml("PMC8052337", p).with_suffix(".pdf")) as doc:
            doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(1.25, 1.25)).save(
                dst / f"{p}.png"
            )
    preview.save(dst / "shared.png")
    save(
        dst / "review.json",
        {
            "hits": hits,
            "equal_rows": sum(a == b for a, b in zip(*rows)),
            "reason": "Same outcomes and identifiers in related studies. The five-pair description concerns RNA-seq. No conflicting sample count established for the shared small-RNA analysis.",
        },
    )


def validate_selection():
    from collections import Counter

    rows = selected()
    assert len(rows) == 25 and set(rows) == set(SEEDS)
    assert v.w.encode(rows) == v.w.encode(choose(SEEDS))
    ids = {
        p: {"seed": s, "tier": r["tier"], "citations": r["citations"], "doi": r["doi"]}
        for s, row in rows.items()
        for p, r in row["accepted"].items()
    }
    assert len(ids) == len(v.papers()) - 25 >= 220
    assert len({r["doi"] for r in ids.values()}) == len(ids)
    old1, old2 = prior()
    assert not (set(old1) | set(old2)).intersection(set(ids) | set(rows))
    old = [
        extract(next((folder / s / p).glob("PMC*.xml")).read_bytes(), v.CITIES)
        for folder, old_rows in [(W21 / "portfolios", old1), (W25 / "papers", old2)]
        for p, s in old_rows.items()
    ]
    for s in rows:
        a = seed(s)
        assert rows[s]["confirmed"] and not any(overlap(a, b) for b in old)
    print(len(ids), Counter(item["tier"] for item in ids.values()))
    save(ROOT / "identity.json", ids)
    save(ROOT / "cohort.json", rows)


def recheck_local(job):
    s, p = job
    old = ROOT / "clinical" / f"{p}.json"
    assert v.w.encode(clinical(v.xml(s, p))) == old.read_text(), p


def offline():
    validate_selection()
    for s, p in v.papers():
        path = v.xml(s, p)
        assert digest(path) == digest(
            seed_xml(s) if p == s else next((ROOT / "xml").glob(p + ".*.xml"))
        )
        assert path.with_suffix(".pdf").is_file()
    v.batch(recheck_local, v.papers(), 2)
    print("clinical replay matched")
    before = {
        f: digest(f) for f in [ROOT / "labels.json", *(ROOT / "tables").glob("*.json")]
    }
    v.labels()
    v.tables()
    assert before == {p: digest(p) for p in before}
    save(
        ROOT / "offline.json",
        {
            "papers": len(v.papers()),
            "tables": len(before) - 1,
            "clinical": "identical",
            "labels": "identical",
            "cohort": "identical",
        },
    )


NAME = "contagion_portfolio_hunter_v3_w25"
HITS = {
    "PMC3682261": "histology",
    "PMC4255101": "FACS",
    "PMC5302980": "histology",
    "PMC10243000": "clinical_interval",
    "PMC5175190": "clinical_interval",
    "PMC11273019": "clinical_percentage",
    "PMC9668450": "clinical_percentage",
    "PMC6498652": "clinical_coefficient",
}


BENCH = [
    (
        "author disambiguation",
        2,
        7,
        "ORCID and institution matches, conflicting identifiers and homonyms",
    ),
    (
        "clinical closure",
        3,
        3,
        "Coefficient, calibration and F1, one bad and one clean JATS article with three checks each",
    ),
    (
        "microscopy",
        4,
        4,
        "Four rotations with reflection, crop, channel reversal and scale",
    ),
    ("blot", 3, 3, "180 degree rotation and aspect change"),
    ("flow", 3, 3, "Shifted compressed clouds and unrelated plots"),
    (
        "archived source",
        1,
        2,
        "Three file pairs, one exact copy and two independent contrasts",
    ),
]
IDEAS = [
    (
        "Genotype labels on split PDF images",
        "Map separate PDF image objects to row and column headings by page coordinates. Confirm matching texture after masking scale bars. Require incompatible genotype labels and review shared controls.",
    ),
    (
        "Cross-workbook cohort linkage",
        "Compare ordered identifier and numeric columns together, then reconcile sample counts with the specific assay in each caption. Abstain for shared cohorts and ambiguous assay scope.",
    ),
    (
        "Quadrant labels and scatter detail",
        "Register scatter plots without axes or percentage labels. Verify fine detail independently in both formats and compare transcribed quadrant percentages only after checking group labels.",
    ),
]


def ledger():
    reviewed = read(ROOT / "review/gallery.json")
    decisions = {}
    for s in SEEDS:
        row = read(ROOT / "visual" / f"{s}.json")
        ids = [s, *selected()[s]["accepted"]]
        assert row["pairs"] == [list(pair) for pair in itertools.combinations(ids, 2)]
        for i, h in enumerate(row["hits"]):
            path = Path(h["overlay"])
            assert digest(path) == h["sha"]
            k = reviewed[str(path.relative_to(ROOT / "overlays"))]
            if h["scope"] == "seed_only":
                reason = "seed only"
            elif k in (17, 30, 33, 61):
                reason = "verified labels and independently aligned PDF"
            elif k in (31, 32):
                reason = "other plots in same paper, no independent claim retained"
            elif k in (50, 51):
                reason = "same antibody, related targets, supplemental images only"
            elif k == 80:
                reason = (
                    "regression schematic, independent measurements not established"
                )
            elif h["detector"] == "FACS_F1":
                reason = "cloud shape without distinctive matched texture"
            elif k in (94, 95, 96):
                assert digest(Path(h["source"])) == digest(Path(h["target"]))
                reason = "identical whole WebP assets with different filenames, no independent panel claim"
            elif h["detector"] == "blot_v3":
                reason = "short band resemblance without convincing fine detail"
            elif k in (15, 24, 25, 26, 27, 28, 64, 79, 81, 92, 93):
                reason = "channel or merge view of same field"
            elif k in (
                0,
                9,
                10,
                11,
                12,
                13,
                82,
                83,
                84,
                85,
                86,
                87,
                88,
                89,
                90,
                91,
                110,
            ):
                reason = "common map, anatomy or plotting coordinates"
            else:
                reason = "shared illustration, annotation or overview"
            decisions[k] = {
                "seed": s,
                "index": i,
                "scope": h["scope"],
                "detector": h["detector"],
                "overlay": str(path),
                "decision": reason,
            }
    assert len(decisions) == len(reviewed) == 115
    save(ROOT / "review_ledger.json", decisions)
    return list(decisions.values())


def metrics():
    from collections import Counter

    ids = read(ROOT / "identity.json")

    def collect(folder, n):
        items = [read(p) for p in (ROOT / folder).glob("*.json")]
        assert len(items) == n
        return items

    total = len(ids) + 25
    visual = collect("visual", 25)
    pdf = collect("pdf", total)
    clinical = collect("clinical", total)
    tables = collect("tables", 25)
    blocks = collect("blocks", 25)
    signals = list((ROOT / "signals").glob("*/*.json"))
    reviews = ledger()
    labels = read(ROOT / "labels.json")
    m = {
        "seeds": 25,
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
    return m


def manifest():
    files = [
        ROOT / name
        for name in (
            "cohort.json",
            "identity.json",
            "prior.json",
            "seen.json",
            "labels.json",
            "review_ledger.json",
            "offline.json",
        )
    ]
    for folder in (
        "search",
        "summary",
        "assess",
        "lists",
        "xml",
        "selected",
        "papers",
        "crossref",
        "visual",
        "overlays",
        "clinical",
        "signals",
        "archives",
        "expanded",
        "pdf",
        "tables",
        "blocks",
        "verification",
        "review",
        "previews",
    ):
        files.extend(p for p in (ROOT / folder).rglob("*") if p.is_file())
    return {str(p.relative_to(ROOT)): digest(p) for p in sorted(files)}


def evidence():
    for p in HITS:
        publication(p)
    for p in TABLES:
        verify_table(p)
    for p in PAIRS:
        verify_pair(p)
    baseline()
    cross_source()


def freeze():
    evidence()
    print(metrics())
    save(ROOT / "manifest.json", manifest())


def replay():
    frozen = read(ROOT / "manifest.json")
    assert manifest() == frozen
    offline()
    evidence()

    m = metrics()
    now = manifest()
    changed = sorted(k for k in set(frozen) | set(now) if frozen.get(k) != now.get(k))
    save(
        ROOT / "replay.json",
        {
            "files": len(frozen),
            "changed": changed,
            "metrics": m,
            "stages": read(ROOT / "offline.json"),
        },
    )
    assert not changed, changed


def register():
    """One reviewed cohort, one atomic write. No promotion from raw proposals."""
    import sqlite3
    from datetime import UTC, datetime

    replay_result = read(ROOT / "replay.json")
    m = metrics()
    assert not replay_result["changed"] and m == replay_result["metrics"]
    assert read(ROOT / "manifest.json") == manifest()
    assert (
        "21 passed" in (ROOT / "tests.log").read_text()
        and "All checks passed" in (ROOT / "ruff.log").read_text()
    )
    ids = read(ROOT / "identity.json")
    evidence = {p: read(ROOT / "verification" / p / "evidence.json") for p in HITS}
    for p, row in evidence.items():
        assert row["pmcid"] == p and row["seed"] == ids[p]["seed"]
        assert row["notices"]["pmid"] in row["notices"]["title_search"]["titles"]
        if p not in TABLES:
            assert all(
                row[k]["ncc"] > 0.75 and max(map(abs, row[k]["controls"])) < 0.25
                for k in ("JPEG", "PDF")
            )
        else:
            assert row["clinical"] and row["pdf_context"]
    start = datetime.fromisoformat((ROOT / "start").read_text().strip())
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
        for s, row in selected().items():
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
                "25 disjoint confirmed High/Critical seed labs and 244 unseen OA siblings. All within-lab paper pairs.",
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
            if len(receipt["queue"]) < 8:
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


def main():
    import argparse

    stages = {
        "setup": setup,
        "preflight": preflight,
        "metadata": metadata,
        "acquire": lambda: acquire(SEEDS),
        "local": lambda: local_suite(SEEDS),
        "expand": expand,
        "tables": v.tables,
        "labels": v.labels,
        "gallery": gallery,
        "clinical-review": review_clinical,
        "notices": checks,
        "offline": offline,
        "freeze": freeze,
        "replay": replay,
        "register": register,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=stages)
    stages[parser.parse_args().stage]()


if __name__ == "__main__":
    main()
