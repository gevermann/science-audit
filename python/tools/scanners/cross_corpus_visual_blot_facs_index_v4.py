"""Cross-paper image retrieval. Run with python -m tools.scanners.cross_corpus_visual_blot_facs_index_v4 STAGE."""

import json
import re
import sqlite3
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import blot_cross_corpus_v3_scanner as blot
from tools.scanners import facs_corpus_forensics_scanner as flow
from tools.scanners import papermill_cross_corpus_v3_scanner as fields

OUT = Path("data/sweeps/cross_corpus_v4_31k_w27")
W26 = OUT.parent / "within_panel_clonestamp_w26"
W19 = OUT.parent / "blot_v3_and_unscreened982_w19"
FEATURES = OUT / "features"
read, dump = fields.read, fields.dump
Raster = fields.v1.Raster


def inventory():
    loose = read(fields.v1.OUT / "loose.json")
    found = {}
    for p in sorted(Path("data").rglob("*")):
        if (
            not fields.RASTER.search(p.name)
            or OUT in p.parents
            or "overlays" in p.parts
        ):
            continue
        pmc = fields.original(p, loose)
        if (
            not pmc
            and len(p.parts) > 2
            and p.parts[2].startswith("contagion_portfolio")
            and flow.PMC.fullmatch(p.parent.name)
            and flow.PMC.fullmatch(p.parent.parent.name)
            and not fields.DERIVED.search(str(p))
        ):
            pmc = p.parent.name
        if pmc:
            sha = flow.sha(p.read_bytes())
            found.setdefault((pmc, sha), {"paper": pmc, "path": str(p), "sha": sha})
    expected = {
        r["sha"] for r in read(W26 / "inventory.json") if "/overlays/" not in r["path"]
    }
    missing = expected - {sha for p, sha in found}
    if missing:
        raise ValueError(sorted(missing))
    dump(OUT / "cached.json", list(found.values()))
    print("cached", len(found), len(expected), flush=True)


def prepare(rows):
    FEATURES.mkdir(exist_ok=True)
    reused = 0
    for row in rows:
        target = FEATURES / (row["sha"] + ".npz")
        if target.exists():
            continue
        prior = fields.OUT / "features" / target.name
        if prior.exists():
            target.hardlink_to(prior)
            reused += 1
    print("reused", reused, flush=True)
    print(fields.v2.prepare([Raster(**r) for r in rows], FEATURES, 4), flush=True)


def download(r):
    p = r["pmcid"]
    v = p + ".1"
    base = flow.S3 + v + "/"
    try:
        raw = flow.fetch(base + v + ".xml").content
        root = fields.parse(raw)
        ids = {
            flow.plain(n).lower() for n in root.findall(".//article-meta/article-id")
        }
        if (
            root.get("article-type") != "research-article"
            or root.findall(".//article-meta/related-article")
            or not {p.lower(), r["doi"].lower(), r["pmid"]} <= ids
        ):
            return
        names = sorted(
            {
                n.get("{http://www.w3.org/1999/xlink}href", "")
                for n in root.xpath(
                    "//fig[not(ancestor::supplementary-material)]//graphic"
                )
            }
        )
        if not names or any(
            Path(n).name != n or not n.lower().endswith((".jpg", ".jpeg", ".png"))
            for n in names
        ):
            return
        cr = flow.fetch("https://api.crossref.org/works/" + r["doi"]).json()["message"]
        if (
            cr["DOI"].lower() != r["doi"].lower()
            or cr["is-referenced-by-count"] < 50
            or cr.get("updated-by")
            or cr.get("update-to")
        ):
            return
        pdf = flow.fetch(base + v + ".pdf").content
        if not pdf.startswith(b"%PDF"):
            return
        assets = {v + ".pdf": pdf, v + ".xml": raw}
        for name in names:
            data = flow.fetch(base + name).content
            if cv.imdecode(np.frombuffer(data, np.uint8), 0) is None:
                return
            assets[name] = data
        return dict(
            r,
            citations=cr["is-referenced-by-count"],
            indexed=cr["indexed"],
            sha256={k: flow.sha(b) for k, b in assets.items()},
        ), assets
    except (
        fields.requests.RequestException,
        ValueError,
        KeyError,
        fields.etree.XMLSyntaxError,
    ) as e:
        print(p, str(e)[:130], flush=True)


def harvest():
    prior = OUT / "prior.json"
    if not prior.exists():
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            known = {
                str(x).upper()
                for (x,) in db.execute(
                    "select pmcid from papers union select id from papers union select paper_id from scanner_hits union select pmcid from mission_queue union select doi from papers union select doi from scanner_hits"
                )
            }
        for path in Path("data").rglob("*"):
            if OUT not in path.parents:
                known.update(flow.PMC.findall(path.name))
        dump(prior, sorted(known))
    known = set(read(prior))
    state = OUT / "fresh.json"
    chosen = read(state) if state.exists() else []
    for r in chosen:
        known.update((r["pmcid"], r["doi"].upper()))
    for topic, goal in [
        ("myocardial infarction OR cardiac hypertrophy", 33),
        ("stem cells OR pluripotent", 66),
        ("cancer OR carcinoma", 100),
    ]:
        if len(chosen) >= goal:
            continue
        term = (
            "("
            + topic.replace(" OR ", "[ti] OR ")
            + "[ti]) AND (immunofluorescence OR flow cytometry OR western blot) AND 2012:2020[dp] AND pubmed pmc[sb] NOT (review[pt] OR retracted publication[pt])"
        )
        ids = flow.eutils("esearch", term=term, retmax=1800, sort="relevance")[
            "esearchresult"
        ]["idlist"]
        print(topic, len(ids), flush=True)
        for start in range(0, len(ids), 80):
            if len(chosen) >= goal:
                break
            batch = ids[start : start + 80]
            info = flow.eutils("esummary", id=",".join(batch))["result"]
            rows = {}
            for uid in batch:
                a = info[uid]
                b = {j["idtype"]: j["value"] for j in a["articleids"]}
                if (
                    b.get("pmc")
                    and b.get("doi")
                    and b["pmc"] not in known
                    and b["doi"].upper() not in known
                ):
                    rows[uid] = {
                        "pmcid": b["pmc"],
                        "pmid": uid,
                        "doi": b["doi"],
                        "title": a["title"],
                        "journal": a["source"],
                        "year": a["pubdate"][:4],
                        "query": term,
                    }
            if not rows:
                continue
            links = flow.eutils(
                "elink",
                dbfrom="pubmed",
                linkname="pubmed_pubmed_citedin",
                id=list(rows),
            )
            for link in links["linksets"]:
                rows[link["ids"][0]]["links"] = sum(
                    len(d["links"]) for d in link.get("linksetdbs", [])
                )
            pool = sorted(
                [r for r in rows.values() if r.get("links", 0) >= 38],
                key=lambda r: -r["links"],
            )
            print(start, len(rows), len(pool), flush=True)
            with ThreadPoolExecutor(5) as workers:
                while pool and len(chosen) < goal:
                    n = min(8, goal - len(chosen))
                    for result in workers.map(download, pool[:n]):
                        if not result:
                            continue
                        r, assets = result
                        if r["pmcid"] in known or r["doi"].upper() in known:
                            continue
                        folder = OUT / "fresh" / r["pmcid"]
                        folder.mkdir(parents=True, exist_ok=True)
                        for name, data in assets.items():
                            (folder / name).write_bytes(data)
                        chosen.append(r)
                        known.update((r["pmcid"], r["doi"].upper()))
                        dump(state, chosen)
                        print(len(chosen), r["pmcid"], r["citations"], flush=True)
                    pool = pool[n:]
        if len(chosen) < goal:
            raise RuntimeError("exhausted " + topic)


def strips(rows, folder, previous):
    folder.mkdir(exist_ok=True)
    blot.prepare(rows, folder, previous)
    dump(folder / "inventory.json", rows)


def panels_worker(r):
    from tools.scanners.within_panel_clonestamp_blot_splice_scanner import (
        read as decode,
    )

    im = decode(r)
    if max(im.shape) > 2400:
        scale = 2400 / max(im.shape)
        im = cv.resize(im, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    return [
        {"box": box, "dots": dots, "cross": cross, "size": im.shape[:2]}
        for box, (_, _, cross, dots) in flow.extract(im, True)
        if dots >= 12
    ]


def panel_index(rows):
    # Persist negative extractions as well. A digest identifies geometry, not ownership.
    path = OUT / "panel-index.jsonl"
    cache = {}
    if path.exists():
        with path.open() as src:
            for line in src:
                if not line.endswith("\n"):
                    # Ignore interrupted writes and recompute this digest.
                    with path.open("rb+") as partial:
                        partial.seek(-len(line.encode()), 2)
                        partial.truncate()
                    break
                sha, boxes = json.loads(line)
                cache[sha] = boxes
    jobs = {r["sha"]: r for r in rows if r["sha"] not in cache}
    with ProcessPoolExecutor(6) as pool, path.open("a") as dst:
        for i, (sha, boxes) in enumerate(
            zip(jobs, pool.map(panels_worker, jobs.values(), chunksize=6), strict=True)
        ):
            cache[sha] = boxes
            dst.write(json.dumps([sha, boxes]) + "\n")
            if i % 1000 == 0:
                dst.flush()
                print(i, flush=True)
    panels = [dict(r, **box) for r in rows for box in cache[r["sha"]]]
    dump(OUT / "panels.json", panels)
    print(len(panels), flush=True)


def finalize():
    rows = read(OUT / "cached.json")
    fresh = read(OUT / "fresh.json")
    if len(fresh) != 100:
        raise ValueError("incomplete acquisition")
    for r in fresh:
        for name, sha in r["sha256"].items():
            path = OUT / "fresh" / r["pmcid"] / name
            if flow.sha(path.read_bytes()) != sha:
                raise ValueError(path)
            if fields.RASTER.search(name):
                rows.append({"paper": r["pmcid"], "path": str(path), "sha": sha})
    rows = list({(r["paper"], r["sha"]): r for r in rows}.values())
    dump(OUT / "inventory.json", rows)
    return rows


def zoom(path, a, b):
    def normalize(x):
        return cv.normalize(x, None, 0, 255, cv.NORM_MINMAX, dtype=cv.CV_8U)

    a, b = normalize(a), normalize(b)
    delta = cv.convertScaleAbs(cv.absdiff(a, b), alpha=3)
    image = np.hstack(
        [cv.merge([x, x, x]) for x in [a, b]]
        + [cv.merge([a, b, a]), cv.merge([delta] * 3)]
    )
    factor = min(1600 / image.shape[1], 550 / image.shape[0])
    path.parent.mkdir(exist_ok=True, parents=True)
    if not cv.imwrite(
        str(path),
        cv.resize(image, None, fx=factor, fy=factor, interpolation=cv.INTER_NEAREST),
    ):
        raise OSError(path)


def strip_pairs(items, folder):
    """One search covers four orientations. Reflection changes only DCT signs.

    Combine band shape with a clipped high-pass descriptor so generic dark
    ellipses do not dominate the neighbours. Resolve orientation before fitting.
    """
    anchors = [a for i, s in enumerate(items) for a in blot.film.windows(i, s)]
    if len(anchors) < 2:
        return
    ids = np.array([a.index for a in anchors])
    papers = np.unique([s.paper for s in items], return_inverse=True)[1][ids]
    widths = np.array([a.width for a in anchors])
    desc_path = folder / "descriptors.npy"
    if not desc_path.exists():
        matrix = np.lib.format.open_memmap(
            folder / "writing.npy",
            mode="w+",
            dtype=np.float32,
            shape=(len(anchors), 224),
        )
        for i, a in enumerate(anchors):
            matrix[i] = blot.describe(items[a.index].pixels[:, a.left : a.right])
        del matrix
        (folder / "writing.npy").replace(desc_path)
    base = np.load(desc_path, mmap_mode="r")
    path = folder / "invariant.npy"
    if not path.exists():
        invariant = np.lib.format.open_memmap(
            folder / "writing.npy", mode="w+", dtype=np.float32, shape=(len(base), 256)
        )
        for i, a in enumerate(anchors):
            crop = items[a.index].pixels[:, a.left : a.right]
            detail = np.clip(blot.film.highpass(crop), -10, 10)
            fine = blot.film.unit(
                cv.resize(detail, (16, 8), interpolation=cv.INTER_AREA)
            )
            invariant[i, :128] = np.abs(cv.dct(base[i, :128].reshape(8, 16))).ravel()
            invariant[i, 128:] = np.abs(cv.dct(fine)).ravel()
        del invariant
        (folder / "writing.npy").replace(path)
    invariant = np.load(path, mmap_mode="r")
    cv.setRNGSeed(27)
    index = cv.flann_Index(invariant, {"algorithm": int(len(base) > 128), "trees": 3})
    groups = [[] for mode in range(4)]
    for start in range(0, len(base), 2048):
        nn, d = index.knnSearch(
            invariant[start : start + 2048], min(len(base), 16), params={"checks": 64}
        )
        u, v = np.where(d <= 0.34)
        j = nn[u, v]
        i = u + start
        ratio = widths[i] / widths[j]
        ok = (papers[i] != papers[j]) & (ratio >= 0.71) & (ratio <= 1.41)
        i, j = i[ok], j[ok]
        if not len(i):
            continue
        for mode, group in enumerate(groups):
            diff = blot.keys(base[i], mode) - base[j]
            ok = np.einsum("ij,ij->i", diff, diff) <= 0.13
            group.append(
                np.minimum(i[ok], j[ok]) * len(base) + np.maximum(i[ok], j[ok])
            )
        if start % 40960 == 0:
            print("query", start, len(base), flush=True)
    for mode, group in enumerate(groups):
        codes = np.unique(np.concatenate(group)) if group else np.empty(0, np.int64)
        np.save(folder / f"mode{mode}.npy", codes)
        print("strip mode", mode, len(codes), flush=True)
        yield (
            mode,
            [
                (anchors[i], anchors[j])
                for i, j in (divmod(c, len(base)) for c in codes.tolist())
            ],
        )


def scan_strips(items, folder):
    from functools import lru_cache

    @lru_cache(512)
    def texture(i):
        return blot.film.texture(items[i].pixels)

    matches = []
    total = passed = 0
    for mode, jobs in strip_pairs(items, folder):
        total += len(jobs)
        local = []
        for a, b in jobs:
            i, j = a.index, b.index
            if not blot.film.plausible(texture(i), texture(j), a, b, mode):
                continue
            passed += 1
            h = blot.register(items[i], items[j], a, b, mode)
            if (
                h
                and h["grain_ncc"] >= 0.65
                and h["detail_ncc"] >= 0.53
                and h["hp_ncc"] >= 0.80
            ):
                local.append(dict(i=i, j=j, **h))
        dump(folder / f"mode{mode}.json", local)
        matches.extend(local)
    hits = blot.film.keep_best(matches)
    for k, h in enumerate(hits):
        s, t = [items[h[key]] for key in ("i", "j")]
        h["papers"] = [
            {
                "paper": item.paper,
                "path": item.path,
                "box": blot.film.original_box(item, h, j == 0),
            }
            for j, item in enumerate((s, t))
        ]
        zoom(folder / "overlays" / f"{k}.png", *blot.film.aligned(s, t, h))
    dump(
        folder / "stats.json",
        {
            "proposals": total,
            "registered": passed,
            "strips": len(items),
            "matches": len(hits),
        },
    )
    dump(folder / "hits.json", hits)
    return hits


def run_blots():
    rows = read(OUT / "inventory.json")
    folder = OUT / "X2"
    if (
        not (folder / "inventory.json").exists()
        or read(folder / "inventory.json") != rows
    ):
        previous = OUT / "cached-strips"
        if not (previous / "inventory.json").exists():
            previous = W19
        strips(rows, folder, previous)
        (folder / "descriptors.npy").unlink(missing_ok=True)
        (folder / "invariant.npy").unlink(missing_ok=True)
    return scan_strips(blot.film.load(folder), folder)


def events(image):
    """W15 masks rectangular frames, long crosshairs and corner labels.
    Remove residual gate segments and text-like connected components as well.
    """
    _a, mask, *_ = flow.cloud(image, True)
    ink = ((image.min(axis=2) < 206) & (mask > 0)).astype(np.uint8)
    h, w = ink.shape
    invalid = np.zeros_like(ink)
    length = max(9, round(min(w, h) * 0.11))
    for shape in ((length, 1), (1, length)):
        invalid |= cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones(shape, np.uint8))
    _, labels, stats, _ = cv.connectedComponentsWithStats(ink)
    letters = (
        (stats[:, 3] >= max(5, h * 0.034))
        & (stats[:, 3] < h * 0.13)
        & (stats[:, 2] < w * 0.12)
        & (stats[:, 4] >= 7)
    )
    invalid |= letters[labels].astype(np.uint8)
    mask = mask * (1 - cv.dilate(invalid, np.ones((3, 3), np.uint8)))
    return cv.GaussianBlur(np.float32(ink * mask), (0, 0), 0.8), mask


def spectrum(a):
    # Fourier magnitude preserves shifts. Radial whitening suppresses common density profiles.
    mag = np.abs(np.fft.rfft2(flow.resize(a, 64)))
    y, x = np.ogrid[-32:32, :33]
    r = np.rint(np.hypot(y, x)).astype(int)
    log = np.log1p(np.fft.fftshift(mag, axes=0))
    mean = np.bincount(r.ravel(), log.ravel()) / np.maximum(1, np.bincount(r.ravel()))
    return blot.film.unit((log - mean[r])[(r >= 3) & (r <= 18) & (y >= 0)])


def event_pairs(panels, desc, spec):
    # Blocked exact inverted rankings for both embeddings. No per-paper restriction
    # on retrieval except excluding same-paper scores before selecting neighbours.
    if len(panels) < 2:
        return
    owners = np.array([p["paper"] for p in panels])
    pairs = set()
    for data, limit in [(desc, 0.52), (spec, 0.38)]:
        k = min(len(data), 32)
        for start in range(0, len(data), 256):
            rows = slice(start, start + 256)
            sims = data[rows] @ data.T
            sims[owners[rows, None] == owners] = -np.inf
            for i, row in enumerate(sims, start):
                for j in np.argpartition(row, -k)[-k:]:
                    if row[j] >= limit:
                        pairs.add((min(i, int(j)), max(i, int(j))))
    yield from sorted(pairs)


def compare_events(first, second):
    result = flow.verify(first, second)
    if result:
        h, u, v = result
        info = flow.texture(u, v)
        if (
            flow.distinctive(h, info)
            and h["hp_ncc"] - max(map(abs, h["controls"])) >= 0.42
        ):
            return dict(h, **info), u, v


def event_scan(panels, clouds, folder):
    desc = np.stack([flow.descriptor(a) for a, m in clouds])
    spec = np.stack([spectrum(a) for a, m in clouds])
    np.save(folder / "spatial.npy", desc)
    np.save(folder / "spectrum.npy", spec)
    coarse = [flow.high(flow.resize(a, 56)) for a, m in clouds]
    hits = []
    count = attempts = 0
    for i, j in event_pairs(panels, desc, spec):
        count += 1
        target = cv.copyMakeBorder(coarse[j], 6, 6, 6, 6, cv.BORDER_CONSTANT)
        if (
            cv.minMaxLoc(cv.matchTemplate(target, coarse[i], cv.TM_CCOEFF_NORMED))[1]
            < 0.41
        ):
            continue
        attempts += 1
        result = compare_events(clouds[i], clouds[j])
        if result:
            h, u, v = result
            zoom(folder / "overlays" / f"{len(hits)}.png", u, v)
            hits.append(dict(i=i, j=j, papers=[panels[i], panels[j]], **h))
    dump(
        folder / "stats.json",
        {
            "panels": len(panels),
            "proposals": count,
            "registered": attempts,
            "matches": len(hits),
        },
    )
    dump(folder / "hits.json", hits)
    return hits


def run_flow(replay=False):
    from tools.scanners.within_panel_clonestamp_blot_splice_scanner import (
        read as decode,
    )

    folder = OUT / "X3"
    if replay:
        folder = folder / "replay"
    folder.mkdir(exist_ok=True)
    panels = read(OUT / "panels.json")
    clouds = []
    previous = None
    for p in panels:
        if p["sha"] != previous:
            im = decode(p)
            if list(im.shape[:2]) != p["size"]:
                scale = 2400 / max(im.shape)
                im = cv.resize(
                    im, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA
                )
            previous = p["sha"]
        x, y, w, h = p["box"]
        clouds.append(events(im[y : y + h, x : x + w]))
    return event_scan(panels, clouds, folder)


def pair(h):
    return tuple(sorted(p["paper"] for p in h["papers"]))


def known_pairs():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        known = fields.v1.known_pairs(db)
    known.update(pair(h) for group in fields.historical().values() for h in group)
    known.update(
        [
            ("PMC5504657", "PMC5716366"),
            ("PMC6117363", "PMC7442791"),
            ("PMC4965041", "PMC4990432"),
        ]
    )
    return known


def build_fields(files, folder):
    """Reuse verified, saturation-filtered W15 rows, including empty images.

    Stream sorted chunks to disk so the complete descriptor matrix never needs
    a second resident copy. Refit the LSH planes on the combined population.
    """
    import time

    start = time.monotonic()
    previous = fields.OUT
    if folder != OUT or not (previous / "owner.npy").exists():
        return fields.build(files, folder, workers=2)
    old = read(previous / "files.json")

    def mapped(name):
        return np.load(previous / (name + ".npy"), mmap_mode="r")

    owners = mapped("owner")
    bounds = np.searchsorted(owners, np.arange(len(old) + 1))
    saved = {
        r["sha"]: slice(int(a), int(b))
        for r, a, b in zip(old, bounds[:-1], bounds[1:], strict=True)
    }
    positions, descriptors = mapped("xy"), mapped("desc")

    def feature(r):
        if r.sha in saved:
            sl = saved[r.sha]
            return positions[sl], descriptors[sl]
        return fields.v2.indexed((r, folder / "features"))

    dump(folder / "files.json", [vars(f) for f in files])
    counts = []
    with (
        ThreadPoolExecutor(3) as pool,
        (folder / "xy.bin").open("wb") as xy,
        (folder / "desc.bin").open("wb") as desc,
    ):
        for start_at in range(0, len(files), 512):
            for x, d in pool.map(feature, files[start_at : start_at + 512]):
                counts.append(len(x))
                xy.write(x.tobytes())
                desc.write(d.tobytes())
            if start_at % 4096 == 0:
                print("indexed", len(counts), sum(counts), flush=True)
    n = sum(counts)
    for name, width, dtype in [("xy", 4, np.float32), ("desc", 128, np.uint8)]:
        raw = folder / (name + ".bin")
        if n:
            values = np.memmap(raw, dtype=dtype, mode="r", shape=(n, width))
            np.save(folder / (name + ".npy"), values)
            del values
        else:
            np.save(folder / (name + ".npy"), np.empty((0, width), dtype=dtype))
        raw.unlink()
    np.save(
        folder / "owner.npy", np.repeat(np.arange(len(files), dtype=np.int32), counts)
    )
    if n:
        keys, sig = fields.v2.binary_index(
            np.load(folder / "desc.npy", mmap_mode="r"), 16
        )
        np.save(folder / "sig.npy", sig)
        indices = np.arange(n, dtype=np.uint64)
        for i, key in enumerate(keys):
            packed = (key.astype(np.uint64) << 32) | indices
            packed.sort()
            np.save(folder / f"post{i}.npy", packed)
    stats = {
        "figures": len(files),
        "papers": len({f.paper for f in files}),
        "descriptors": n,
        "reused": sum(f.sha in saved for f in files),
        "textured_figures": sum(bool(k) for k in counts),
        "build_sec": time.monotonic() - start,
    }
    dump(folder / "stats.json", stats)
    print(stats, flush=True)


def field_query(folder, files):
    """Limit peak RAM by splitting each sorted table only between super-buckets."""
    import time

    start = time.monotonic()

    def load(name):
        return np.load(folder / (name + ".npy"), mmap_mode="r")

    owner, desc, xy = map(load, ("owner", "desc", "xy"))
    if not len(desc):
        return [], {"matches": 0, "candidates": 0, "query_sec": 0}
    sig = load("sig")

    def table(k):
        packed = load("post" + str(k))
        # Low 32 bits are the descriptor ID, then parity and the adjacent probe bit.
        offsets = np.searchsorted(
            packed, np.arange(0, 1 << 25, 1 << 20, dtype=np.uint64) << 32
        )
        votes = [
            row
            for block in np.split(packed, offsets[1:])
            if len(block)
            for row in fields.probe(block, sig, desc, owner)
        ]
        result = np.concatenate(votes) if votes else np.empty(0, np.uint64)
        print("table", k, len(result), time.monotonic() - start, flush=True)
        return result

    with ThreadPoolExecutor(3) as pool:
        matches = np.unique(np.concatenate(list(pool.map(table, range(16)))))
    a, b = np.uint32(matches >> 32), np.uint32(matches) >> 1
    freq = np.bincount(np.concatenate((a, b)), minlength=len(desc))
    matches = matches[(freq[a] <= 8) & (freq[b] <= 8)]
    jobs = fields.v2.vote(matches, xy, owner, files)
    return jobs, {
        "matches": len(matches),
        "candidates": len(jobs),
        "query_sec": time.monotonic() - start,
    }


def register_fields(folder, output, files):
    import time

    jobs, stats = field_query(folder, files)
    start = time.monotonic()
    dump(
        output / "candidates.json",
        [(i, j, f, x.tolist(), y.tolist()) for i, j, f, x, y in jobs],
    )
    tasks = [
        (files[i], files[j], f, x, y, folder / "features", output)
        for i, j, f, x, y in jobs
    ]
    with ProcessPoolExecutor(3) as pool:
        hits = [
            h
            for group in pool.map(fields.registered, tasks, chunksize=5)
            for h in group
        ]
    stats.update(registrations=len(hits), verify_sec=time.monotonic() - start)
    dump(output / "registrations.json", hits)
    dump(output / "timing.json", stats)
    print(stats, flush=True)
    return hits


def field_scan(rows, folder, replay=False):
    files = [Raster(**r) for r in rows]
    if not replay:
        build_fields(files, folder)
    output = folder / "replay" if replay else folder
    hits = register_fields(folder, output, files)
    for k, h in enumerate(hits):
        a, b = [fields.v1.read(r["path"]) for r in h["papers"]]
        x, y, w, height = h["target_box"]
        m = np.array(h["matrix"])
        m[:, 2] -= (x, y)
        zoom(
            output / "zoom" / f"{k}.png",
            cv.warpAffine(a, m, (w, height), flags=cv.INTER_CUBIC),
            b[y : y + height, x : x + w],
        )
    return hits


def historical_recall(hits):
    # Match field locations on both sides, independent of which image was warped.
    refs = [
        h
        for h in read(fields.OUT / "registrations.json")
        if pair(h) in {("PMC6435535", "PMC6865000"), ("PMC5504657", "PMC5716366")}
    ]

    def locations(h):
        return {
            (p["paper"], p["sha"]): h[key]
            for p, key in zip(h["papers"], ("source_box", "target_box"), strict=True)
        }

    found = []
    for ref in refs:
        loc = locations(ref)
        matches = []
        for k, h in enumerate(hits):
            other = locations(h)
            if loc.keys() != other.keys():
                continue
            if all(
                x <= a + c / 2 <= x + w and y <= b + d / 2 <= y + height
                for key, (x, y, w, height) in loc.items()
                for a, b, c, d in [other[key]]
            ):
                matches.append(k)
        found.append({"pair": pair(ref), "matches": matches})
    return found


def validate_history():
    rows = {
        p["sha"]: p
        for h in read(fields.OUT / "registrations.json")
        if pair(h) in {("PMC6435535", "PMC6865000"), ("PMC5504657", "PMC5716366")}
        for p in h["papers"]
    }
    folder = OUT / "history"
    folder.mkdir(exist_ok=True)
    if not (folder / "features").exists():
        (folder / "features").symlink_to(FEATURES.resolve())
    hits = field_scan(list(rows.values()), folder)
    result = historical_recall(hits)
    dump(folder / "recall.json", result)
    print(result, flush=True)
    if len(result) != 7 or not all(r["matches"] for r in result):
        raise ValueError("historical recall")


def context(root, stem):
    meta = root.find("front/article-meta")
    ids = {
        e.get("pub-id-type"): flow.plain(e).lower() for e in meta.findall("article-id")
    }
    authors = meta.xpath('./contrib-group/contrib[@contrib-type="author"]//name')
    refs = root.findall(".//ref-list/ref")
    return {
        "ids": ids,
        "article_type": root.get("article-type"),
        "authors": sorted(
            {re.sub(r"\W", "", flow.plain(a).casefold()) for a in authors}
        ),
        "surnames": sorted({a.findtext("surname", "").casefold() for a in authors}),
        "title": " ".join(meta.xpath("title-group/article-title//text()")),
        "caption": flow.captions(root).get(stem, ""),
        "refs": sorted(
            {flow.plain(e).lower() for ref in refs for e in ref.findall(".//pub-id")}
        ),
        "reference_text": " ".join(flow.plain(e).casefold() for e in refs),
        "related": meta.xpath("related-article/@related-article-type"),
    }


def adjudicate(a, b):
    shared = sorted(set(a["authors"]) & set(b["authors"]))
    overlap = sorted(set(a["surnames"]) & set(b["surnames"]))
    references = sorted(set(a["refs"]) & set(b["refs"]))
    reasons = set()
    for src, dst in ((a, b), (b, a)):
        if (
            src["article_type"] != "research-article"
            or src["related"]
            or fields.EXCLUDE.search(src["title"])
        ):
            reasons.add("article type or notice")
        if not src["caption"] or not src["ids"].get("doi") or not src["authors"]:
            reasons.add("incomplete provenance")
        if src["ids"].get("doi") == dst["ids"].get("doi"):
            reasons.add("same DOI")
        if re.search(
            r"adapted (from|with)|reprint|reproduc(?:ed|tion) (from|with)|permission|previously (published|reported)|schematic|illustration|atlas|BioRender|public(?:ly available)? (?:data|database)|protein atlas|TCGA|\bGSE\d+",
            src["caption"],
            re.IGNORECASE,
        ):
            reasons.add("possible attribution, schematic or shared source")
        if (
            any(
                value and (value in src["refs"] or value in src["reference_text"])
                for value in (
                    dst["ids"].get("doi"),
                    dst["ids"].get("pmcid"),
                    dst["title"].casefold(),
                )
            )
            or dst["ids"].get("pmid") in src["refs"]
        ):
            reasons.add("cross-citation")
    return {
        "shared_authors": shared,
        "shared_surnames": overlap,
        "shared_references": references,
        "hold": sorted(reasons),
    }


def field_rows(rows):
    """OpenCV cannot decode CMYK TIFF. Keep the original SHA as the descriptor key."""
    from PIL import Image

    converted = []
    for r in rows:
        if Path(r["path"]).suffix.lower() in {".tiff", ".tif"}:
            with Image.open(r["path"]) as im:
                if (
                    im.mode == "CMYK"
                    and not (fields.OUT / "features" / (r["sha"] + ".npz")).exists()
                ):
                    target = OUT / "decoded" / (r["sha"] + ".png")
                    if not target.exists():
                        target.parent.mkdir(exist_ok=True)
                        im.convert("L").save(target, icc_profile=None)
                    r = dict(r, path=str(target))
        converted.append(r)
    return converted


def scan_fields():
    rows = field_rows(read(OUT / "inventory.json"))
    prepare(rows)
    hits = field_scan(rows, OUT)
    dump(OUT / "historical.json", historical_recall(hits))


def scan_events():
    panel_index(read(OUT / "inventory.json"))
    run_flow()


def previous_regions():
    """Exclude only previously reviewed locations. A new region on the same figure still merits review."""
    regions = []
    for h in read(fields.OUT / "registrations.json"):
        regions.append(
            {
                p["sha"]: h[key]
                for p, key in zip(
                    h["papers"], ("source_box", "target_box"), strict=True
                )
            }
        )
    return regions


def same_region(h, regions):
    for region in regions:
        for p, key in zip(h["papers"], ("source_box", "target_box"), strict=True):
            if p["sha"] not in region:
                break
            a, b, c, d = h[key]
            x, y, w, height = region[p["sha"]]
            if not (
                x <= a + c / 2 <= x + w
                and y <= b + d / 2 <= y + height
                and a <= x + w / 2 <= a + c
                and b <= y + height / 2 <= b + d
            ):
                break
        else:
            return True
    return False


def screen(kind):
    hits = read(
        OUT / "registrations.json" if kind == "X1" else OUT / kind / "hits.json"
    )
    known = known_pairs()
    regions = previous_regions()
    sources = {r["sha"]: r for r in read(OUT / "inventory.json")}
    results = []
    for i, h in enumerate(hits):
        if pair(h) in known:
            disposition = "historical"
        elif kind == "X1" and same_region(h, regions):
            disposition = "reviewed W15"
        else:
            disposition = "review"
        if kind == "X1":
            h["papers"] = [
                dict(sources[p["sha"]], box=h[k])
                for p, k in zip(h["papers"], ("source_box", "target_box"), strict=True)
            ]
        results.append(dict(index=i, kind=kind, disposition=disposition, **h))
    dump(OUT / f"{kind}-screen.json", results)
    return [r for r in results if r["disposition"] == "review"]


def retrieve_source(p):
    pid = p["paper"]
    folder = OUT / "sources" / pid
    folder.mkdir(exist_ok=True, parents=True)
    name = Path(p["path"]).name
    listing = folder / "listing.xml"
    if not listing.exists():
        listing.write_bytes(
            flow.fetch(flow.S3, **{"list-type": 2, "prefix": pid + "."}).content
        )
    versions = [
        n.text.split("/")[0]
        for n in fields.parse(listing.read_bytes()).findall(".//{*}Key")
        if n.text.endswith("/" + name)
    ]
    if not versions:
        raise ValueError("no matching PMC graphic")
    key = max(versions, key=lambda k: int(k.split(".")[1]))
    base = flow.S3 + key + "/"

    def asset(name):
        dst = folder / name
        if not dst.exists():
            dst.write_bytes(flow.fetch(base + name).content)
        return dst

    xml = asset(key + ".xml")
    root = fields.parse(xml.read_bytes())
    meta = context(root, Path(p["path"]).stem)
    if meta["ids"].get("pmcid", "").upper() != pid:
        raise ValueError("JATS ID mismatch")
    dump(folder / "article.json", meta)
    img = asset(Path(p["path"]).name)
    meta["source_matches"] = flow.sha(img.read_bytes()) == flow.sha(
        Path(p["path"]).read_bytes()
    )
    pdf = asset(key + ".pdf")
    meta.update(pdf=str(pdf), pdf_sha=flow.sha(pdf.read_bytes()), image=str(img))
    return meta


def pdf_image(pdf, original):
    """Find the best whole-figure PDF object. Require comparable aspect ratio and global correlation."""
    import pymupdf

    best = 0
    match = None
    gray = cv.cvtColor(original, cv.COLOR_BGR2GRAY)
    ref = flow.resize(np.float32(gray), 180)
    with pymupdf.open(pdf) as doc:
        for page in doc:
            for xref, _, w, h, *_ in page.get_images():
                if (
                    min(w, h) < 80
                    or abs(np.log(w * gray.shape[0] / (h * gray.shape[1]))) > 0.10
                ):
                    continue
                data = doc.extract_image(xref)["image"]
                image = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_COLOR)
                if image is None:
                    continue
                score = flow.zncc(
                    ref,
                    flow.resize(np.float32(cv.cvtColor(image, cv.COLOR_BGR2GRAY)), 180),
                )
                if score > best:
                    best = score
                    match = (
                        image,
                        {"page": page.number + 1, "xref": xref, "similarity": score},
                    )
    if best >= 0.72:
        return match


def rendered_figure(pdf, original):
    """Locate assembled figures by feature consensus on published page renders."""
    import pymupdf

    h, w = original.shape[:2]
    sift = cv.SIFT_create(nfeatures=1300)
    keys, d = sift.detectAndCompute(cv.cvtColor(original, cv.COLOR_BGR2GRAY), None)
    if d is None:
        return
    best = 0
    with pymupdf.open(pdf) as doc:
        for page in doc:
            pm = page.get_pixmap(
                matrix=pymupdf.Matrix(1.6, 1.6), colorspace=pymupdf.csGRAY
            )
            gray = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width)
            targets, t = sift.detectAndCompute(gray, None)
            if t is None or len(t) < 2:
                continue
            pairs = [
                m
                for m, n in cv.BFMatcher().knnMatch(d, t, k=2)
                if m.distance < 0.76 * n.distance
            ]
            if len(pairs) < 8:
                continue
            a = np.float32([keys[m.queryIdx].pt for m in pairs])
            b = np.float32([targets[m.trainIdx].pt for m in pairs])
            matrix, inliers = cv.estimateAffinePartial2D(a, b, ransacReprojThreshold=3)
            if (
                matrix is None
                or inliers.sum() < 8
                or matrix[0, 0] <= 0
                or abs(matrix[0, 1]) > 0.035 * matrix[0, 0]
            ):
                continue
            thumb = cv.warpAffine(
                gray, matrix, (w, h), flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP
            )
            score = flow.zncc(
                flow.resize(np.float32(thumb), 220),
                flow.resize(np.float32(cv.cvtColor(original, cv.COLOR_BGR2GRAY)), 220),
            )
            if score > max(0.48, best):
                pm = page.get_pixmap(matrix=pymupdf.Matrix(3.2, 3.2))
                image = np.frombuffer(pm.samples, np.uint8).reshape(
                    pm.height, pm.width, 3
                )
                view = cv.warpAffine(
                    image,
                    2 * matrix,
                    (w, h),
                    flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP,
                )
                best = score
                match = (
                    cv.cvtColor(view, cv.COLOR_RGB2BGR),
                    {
                        "page": page.number + 1,
                        "matrix": (2 * matrix).tolist(),
                        "similarity": score,
                        "inliers": int(inliers.sum()),
                    },
                )
                if score > 0.8:
                    break
    if best:
        return match


def review_hit(h):
    folder = OUT / "review" / (h["kind"] + "-" + str(h["index"]))
    folder.mkdir(exist_ok=True, parents=True)
    metadata = []
    cells = []
    for j, p in enumerate(h["papers"]):
        try:
            m = retrieve_source(p)
            meta_img = cv.imread(m["image"])
            paired = pdf_image(m["pdf"], meta_img) or rendered_figure(
                m["pdf"], meta_img
            )
            if not paired:
                m["error"] = "no whole PDF figure"
            else:
                pdf, m["object"] = paired
                cv.imwrite(str(folder / f"pdf{j}.png"), pdf)
                if h["kind"] == "X1":
                    size = fields.v1.read(p["path"]).shape
                elif h["kind"] == "X3":
                    size = p["size"]
                else:
                    size = meta_img.shape[:2]
                x, y, w, height = p["box"]
                left, top, right, bottom = np.array(
                    [x, y, x + w, y + height]
                ) / np.tile(size[::-1], 2)
                images = []
                for image in (meta_img, pdf):
                    a, b, c, d = np.rint(
                        np.array([left, top, right, bottom])
                        * np.tile(image.shape[1::-1], 2)
                    ).astype(int)
                    crop = image[max(0, b) : d, max(0, a) : c]

                    def fit(im, width, ht):
                        scale = min(width / im.shape[1], ht / im.shape[0])
                        small = cv.resize(im, None, fx=scale, fy=scale)
                        out = np.full((ht, width, 3), 244, np.uint8)
                        out[: small.shape[0], : small.shape[1]] = small
                        return out

                    preview = image.copy()
                    cv.rectangle(
                        preview,
                        (a, b),
                        (c, d),
                        (0, 165, 255),
                        max(2, image.shape[1] // 300),
                    )
                    images.append(
                        np.vstack([fit(preview, 450, 410), fit(crop, 450, 190)])
                    )
                cells.append(np.hstack(images))
        except (ValueError, fields.requests.RequestException, OSError, cv.error) as exc:
            m = {"error": str(exc)}
        metadata.append(m)
    if len(cells) == 2:
        cv.imwrite(str(folder / "dual.png"), np.vstack(cells))
    notes = (
        adjudicate(*metadata)
        if all("ids" in m for m in metadata)
        else {"hold": ["incomplete provenance"]}
    )
    for m in metadata:
        m.pop("reference_text", None)
    dump(folder / "evidence.json", dict(notes, papers=metadata))
    print(
        h["kind"],
        h["index"],
        pair(h),
        notes["hold"],
        [m.get("error") for m in metadata],
        flush=True,
    )


def review(kind):
    jobs = screen(kind)
    print(kind, len(jobs), flush=True)
    # One document per PMCID at a time to avoid competing writes to an asset.
    with ThreadPoolExecutor(4) as pool:
        while jobs:
            group = []
            used = set()
            for h in jobs:
                if not used.intersection(pair(h)):
                    used.update(pair(h))
                    group.append(h)
            list(pool.map(review_hit, group))
            jobs = [h for h in jobs if h not in group]


def notices():
    """Retrieve linked corrections and independent DOI searches for every new pair."""
    import time

    for file in sorted((OUT / "sources").glob("*/article.json")):
        m = read(file)
        pid = file.parent.name
        target = file.with_name("notices.json")
        if target.exists() and "error" not in read(target):
            continue
        result = {}
        try:
            doi = m["ids"]["doi"]
            pmid = m["ids"]["pmid"]
            time.sleep(0.55)
            cr = flow.fetch("https://api.crossref.org/works/" + doi).json()["message"]
            if cr["DOI"].casefold() != doi:
                raise ValueError("DOI mismatch")
            result.update(
                citations=cr["is-referenced-by-count"],
                updates={k: cr.get(k, []) for k in ("update-to", "updated-by")},
            )
            data = flow.fetch(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
                db="pubmed",
                id=pmid,
                retmode="xml",
            ).content
            file.with_name("pubmed.xml").write_bytes(data)
            root = fields.parse(data)
            if root.findtext(".//MedlineCitation/PMID") != pmid:
                raise ValueError("PMID mismatch")
            result.update(
                links=root.xpath("//CommentsCorrections/@RefType"),
                types=root.xpath("//PublicationType/text()"),
            )
            query = f'"{doi}"[All Fields] AND (published erratum[pt] OR retraction of publication[pt] OR retracted publication[pt] OR correction[ti] OR corrigendum[ti] OR retraction[ti] OR erratum[ti] OR expression of concern[ti])'
            result.update(
                query=query,
                response=flow.eutils("esearch", term=query)["esearchresult"],
            )
        except (
            fields.requests.RequestException,
            ValueError,
            KeyError,
            fields.etree.XMLSyntaxError,
        ) as e:
            result["error"] = str(e)
        dump(target, result)
        print(
            pid,
            result.get("error"),
            result.get("links"),
            result.get("response", {}).get("count"),
            flush=True,
        )


def replay(kind):
    if kind == "X1":
        field_scan(read(OUT / "files.json"), OUT, True)
    elif kind == "X2":
        folder = OUT / "X2"
        (folder / "replay").mkdir(exist_ok=True)
        scan_strips(blot.film.load(folder), folder / "replay")
    elif kind == "X3":
        run_flow(replay=True)
    return compare_replay(kind)


def compare_replay(kind):
    folder = OUT if kind == "X1" else OUT / kind
    names = (
        ["candidates.json", "registrations.json"]
        if kind == "X1"
        else [
            "hits.json",
            "stats.json",
            "descriptors.npy",
            "invariant.npy",
            *[f"mode{m}.npy" for m in range(4)],
        ]
        if kind == "X2"
        else ["hits.json", "stats.json", "spatial.npy", "spectrum.npy"]
    )
    proof = {}
    for name in names:
        digests = []
        for root in (folder, folder / "replay"):
            raw = (root / name).read_bytes()
            if name == "registrations.json":
                rows = json.loads(raw)
                for row in rows:
                    row.pop("overlay_path")
                raw = json.dumps(rows, sort_keys=True).encode()
            digests.append(flow.sha(raw))
        proof[name] = digests
    for directory in ["overlays", "zoom"] if kind == "X1" else ["overlays"]:
        proof["png" if directory == "overlays" else directory] = [
            flow.sha(
                b"".join(
                    p.name.encode() + bytes.fromhex(flow.sha(p.read_bytes()))
                    for p in sorted((root / directory).glob("*.png"))
                )
            )
            for root in (folder, folder / "replay")
        ]
    dump(OUT / (kind + "-replay.json"), proof)
    if any(a != b for a, b in proof.values()):
        raise ValueError(proof)
    return proof


def main():
    import argparse

    from threadpoolctl import threadpool_limits

    jobs = {
        "inventory": inventory,
        "acquire": harvest,
        "freeze": finalize,
        "history": validate_history,
        "X1": scan_fields,
        "X2": run_blots,
        "X3": scan_events,
        "notices": notices,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=[*jobs, "review", "replay"])
    parser.add_argument("--kind", choices=["X1", "X2", "X3"])
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    with threadpool_limits(1):
        if args.stage in jobs:
            jobs[args.stage]()
        elif args.kind is None:
            parser.error("--kind is required for review or replay")
        elif args.stage == "review":
            review(args.kind)
        else:
            replay(args.kind)


if __name__ == "__main__":
    main()
