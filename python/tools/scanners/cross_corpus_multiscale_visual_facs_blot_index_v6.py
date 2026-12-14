"""Wave 35. Run with python -m tools.scanners.cross_corpus_multiscale_visual_facs_blot_index_v6 STAGE.
All geometric models map B to A after optional horizontal reflection of B.
"""

import json
import os
import re
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import cross_corpus_visual_blot_if_index_v5 as prev
from tools.scanners import facs_scatter_constellation_forensics_scanner as facs
from tools.scanners import (
    multiscale_rotation_sift_microscopy_zoom_forensics_scanner as ms,
)
from tools.scanners import within_paper_blot_rotation_flip_speckle_v4_scanner as blot

D = Path("data/sweeps/cross_corpus_index_v6_w35")
flow = prev.flow
read = prev.read


def save(name, obj):
    path = D / name
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, sort_keys=True, default=lambda x: x.item()))
    tmp.replace(path)


def excluded():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        ids = {
            str(p).upper()
            for (p,) in db.execute(
                "select pmcid from papers union select id from papers union select paper_id from scanner_hits"
            )
        }
    ids.update(
        p.parent.name
        for p in Path("data/papers").glob("PMC*/*.xml")
        if p.stat().st_size
    )
    return sorted(
        {
            "PMC" + p.removeprefix("PMC")
            for p in ids
            if re.fullmatch("(?:PMC)?[0-9]+", p)
        }
    )


def harvest(supplement=False):
    if not (D / "excluded.json").exists():
        save("excluded.json", excluded())
    known = set(read(D / "excluded.json"))
    fresh = read(D / "fresh.json") if (D / "fresh.json").exists() else []
    known.update(r["pmcid"] for r in fresh)
    topics = [
        "breast cancer AND metastasis",
        "mesenchymal stem cells AND differentiation",
        "autophagy AND cancer",
        "neurodegeneration AND inflammation",
        "colorectal cancer AND invasion",
        "glucose metabolism AND cancer",
    ]
    old = {r["paper"] for r in base()}
    if supplement:
        topics = [
            "epithelial mesenchymal transition AND melanoma",
            "oxidative stress AND microglia",
            "mitophagy AND cardiomyocytes",
        ]
    for k, topic in enumerate(topics):
        goal = min(100, 25 * (k + 1))
        if supplement:
            goal = 100 + sum(r["pmcid"] in old for r in fresh)
        if len(fresh) >= goal:
            continue
        q = f"({topic}) AND (western blot OR immunofluorescence OR flow cytometry OR Transwell) AND pubmed pmc[sb] AND 2012:2021[dp] NOT (review[pt] OR retracted publication[pt])"
        ids = flow.eutils("esearch", term=q, sort="relevance", retmax=1200)[
            "esearchresult"
        ]["idlist"]
        for i in range(0, len(ids), 70):
            if len(fresh) >= goal:
                break
            rows = {}
            info = flow.eutils("esummary", id=",".join(ids[i : i + 70]))["result"]
            for uid in ids[i : i + 70]:
                a = info.get(uid, {})
                b = {j["idtype"]: j["value"] for j in a.get("articleids", [])}
                if b.get("pmc") and b.get("doi") and b["pmc"] not in known:
                    rows[uid] = {
                        "pmcid": b["pmc"],
                        "doi": b["doi"],
                        "pmid": uid,
                        "title": a["title"],
                        "query": q,
                    }
            if not rows:
                continue
            links = flow.eutils(
                "elink",
                dbfrom="pubmed",
                linkname="pubmed_pubmed_citedin",
                id=list(rows),
            )
            pool = []
            for link in links["linksets"]:
                n = sum(len(g["links"]) for g in link.get("linksetdbs", []))
                if n >= 35 and link.get("ids"):
                    pool.append(dict(rows[link["ids"][0]], links=n))
            pool.sort(key=lambda r: -r["links"])
            print(k, i, len(pool), flush=True)
            with ThreadPoolExecutor(4) as workers:
                while pool and len(fresh) < goal:
                    n = min(4, goal - len(fresh))
                    for res in workers.map(prev.v4.download, pool[:n]):
                        if not res:
                            continue
                        r, assets = res
                        p = r["pmcid"]
                        if (
                            (supplement and p in old)
                            or p in known
                            or p in excluded()
                            or len(assets) < 7
                        ):
                            continue
                        folder = D / "fresh" / p
                        folder.mkdir(exist_ok=True, parents=True)
                        for name, data in assets.items():
                            (folder / name).write_bytes(data)
                        fresh.append(r)
                        known.add(p)
                        save("fresh.json", fresh)
                        print(len(fresh), p, r["citations"], flush=True)
                    pool = pool[n:]


def base():
    return read(ms.OUT / "cached.json") + read(ms.OUT / "new.json")


def key(r):
    return r["paper"], r["sha"]


def extend(rows, part):
    have = {key(r) for r in read(facs.OUT / "figures.json")}
    strips = {key(r) for r in read(blot.OUT / "inventory.json")}
    todo = [
        (r, key(r) not in have, key(r) not in strips)
        for r in rows
        if key(r) not in have or key(r) not in strips
    ]
    t = time.monotonic()
    with (
        ProcessPoolExecutor(3, initializer=ms.setup) as pool,
        (D / (part + ".jsonl")).open("w") as f,
    ):
        for i, res in enumerate(pool.map(extra, todo, chunksize=10)):
            print(json.dumps(res), file=f)
            if i % 1000 == 0:
                print(i, len(todo), time.monotonic() - t, flush=True)


def extra(job):
    row, scatter, film = job
    panels = facs.job(row) if scatter else []
    if isinstance(panels, str):
        raise TypeError(row, panels)
    strips = [dict(row, **meta) for meta, _ in blot.segment(row)] if film else []
    return panels, strips


def digest(row):
    return flow.sha(Path(row["path"]).read_bytes()) == row["sha"]


def prepare():
    rows = base()
    with ThreadPoolExecutor(4) as pool:
        if not all(pool.map(digest, rows)):
            raise ValueError("stale source")
    print("checked", len(rows), flush=True)
    extend(rows, "base")


def archive(job):
    src, out, limit = job
    panels = ms.read(src)
    meta = []
    chunks = []
    for p in panels:
        d = p.desc[:limit].astype("uint8")
        meta.append([p.path, p.box, len(d)])
        chunks.append(d)
    if chunks:
        np.concatenate(chunks).tofile(out)
    return meta


def pack(files, name, limit=250):
    temp = D / name
    temp.mkdir(exist_ok=True)
    t = time.monotonic()
    jobs = [(src, temp / str(i), limit) for i, src in enumerate(files)]
    panels = []
    with ProcessPoolExecutor(3) as pool, (D / (name + ".bin")).open("wb") as f:
        for i, meta in enumerate(pool.map(archive, jobs, chunksize=10)):
            panels.extend(meta)
            p = jobs[i][1]
            if meta:
                f.write(p.read_bytes())
                p.unlink()
            if i % 1000 == 0:
                print(i, len(panels), time.monotonic() - t, flush=True)
    save(name + ".json", panels)


def cached():
    pack(
        [
            p
            for name in ("cached", "new")
            for p in sorted((ms.OUT / name).glob("*.npz"))
        ],
        "sift",
        limit=64,
    )


def rootsift(x):
    f = x.astype("f")
    return np.sqrt(f / np.maximum(1, f.sum(1, keepdims=True)))


def planes(sample):
    # Project onto the +1 eigenspace of the reflection permutation. Fit
    # covariance on the population so repeated edge features do not dominate.
    x = rootsift(sample)
    x = (x + ms.reflect(x)) * 0.5
    mean = x.mean(0)
    u, s, _ = np.linalg.svd(np.cov(x.T))
    rng = np.random.default_rng(35)
    proj = []
    for _ in range(5):
        q = np.linalg.qr(rng.standard_normal((64, 26)))[0]
        proj.append(((u[:, :64] / np.sqrt(s[:64] + 0.00035)) @ q).astype("f"))
    w = np.concatenate(proj, axis=1).T
    return mean, (w + ms.reflect(w)).T.copy() * 0.5


def signatures(d, mean, w):
    bits = ((rootsift(d) - mean) @ w > 0).reshape(len(d), 5, 26)
    return np.packbits(bits, axis=2).view("uint32")[:, :, 0]


def train():
    data = np.memmap(D / "sift.bin", "u1", "r").reshape(-1, 128)
    m, w = planes(data[::149])
    np.savez(D / "projection.npz", mean=m, w=w)


def known_pairs():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        return prev.fields.v1.known_pairs(db)


def inventory():
    import pymupdf

    rows = base()
    seen = {key(r) for r in rows}
    existing = {r["path"] for r in rows}
    fresh = read(D / "fresh.json")
    cohort = []
    for r in fresh:
        p = r["pmcid"]
        assert r["citations"] >= 50 and p not in read(D / "excluded.json")
        for name, sha in r["sha256"].items():
            path = D / "fresh" / p / name
            assert flow.sha(path.read_bytes()) == sha
            if name.endswith(".pdf"):
                with pymupdf.open(path) as doc:
                    assert len(doc) > 0
        if not any((p, sha) in seen for sha in r["sha256"].values()) and p not in {
            x[0] for x in seen
        }:
            cohort.append(r)
    save("cohort.json", cohort)
    assert len(cohort) >= 100
    loose = read(prev.fields.v1.OUT / "loose.json")
    delta = []
    for root, dirs, files in os.walk("data"):
        dirs.sort()
        if {"verification", "decoded", "dual", "overlays"}.intersection(
            Path(root).parts
        ) or (Path(root) == D):
            dirs[:] = ["fresh"] if Path(root) == D else []
            continue
        for name in sorted(files):
            path = Path(root) / name
            if str(path) in existing or not prev.fields.RASTER.search(name):
                continue
            owner = prev.fields.original(path, loose)
            if (
                not owner
                and flow.PMC.fullmatch(path.parent.name)
                and not prev.fields.DERIVED.search(str(path))
                and (
                    path.parts[2].startswith("contagion_portfolio")
                    or (
                        any(n.endswith(".xml") for n in files)
                        and re.search(
                            r"[-_](?:g|fig|f)\d+|^gr\d+|Fig\d+_HTML",
                            name,
                            re.IGNORECASE,
                        )
                    )
                )
            ):
                owner = path.parent.name
            if not owner:
                continue
            sha = flow.sha(path.read_bytes())
            if (owner, sha) in seen:
                continue
            seen.add((owner, sha))
            delta.append({"path": str(path), "paper": owner, "sha": sha})
    rows.extend(delta)
    print(
        "inventory",
        len(rows),
        len({r["sha"] for r in rows}),
        len({r["paper"] for r in rows}),
        len(cohort),
        flush=True,
    )
    save("inventory.json", rows)
    save("additional.json", delta)


def incremental():
    from collections import defaultdict

    delta = read(D / "additional.json")
    groups = defaultdict(list)
    for r in delta:
        groups[r["paper"]].append(r["path"])
    out = D / "features"
    out.mkdir(exist_ok=True)
    ms.run(
        ms.extract,
        [(out, p, v) for p, v in sorted(groups.items())],
        D / "delta.panels",
        3,
    )
    extend(delta, "extra")


def field_match(a, b):
    fa, fb = ms.describe(a), ms.describe(b)
    if min(len(fa.desc), len(fb.desc)) < 18:
        return
    fa.desc, fb.desc = rootsift(fa.desc), rootsift(fb.desc)
    for flip in (False, True):
        d = ms.reflect(fb.desc) if flip else fb.desc
        fit = ms.fit(fa, fb, flip, d)
        if not fit or not 0.495 <= fit["scale"] <= 2.01:
            continue
        image = ms.warp(b, fit, a.shape)
        mask = cv.inRange(
            ms.interior(a) & ms.warp(ms.interior(b), fit, a.shape), 255, 255
        )
        mask = cv.erode(mask, np.ones((3, 3), "uint8"))
        _, _, w, h = cv.boundingRect(mask)
        if min(w, h) < 36 or cv.countNonZero(mask) < 1400:
            continue
        x, y = [ms.plane(i) for i in (a, image)]
        if min(cv.meanStdDev(i, mask=mask)[1].item() for i in (x, y)) < 7:
            continue
        raw = ms.fields.zncc(x.astype("f"), y.astype("f"), mask)
        u, v = [ms.fields.highpass(cv.GaussianBlur(i, (5, 5), 0.8)) for i in (x, y)]
        hp = ms.fields.zncc(u, v, mask)
        if hp < 0.78 or raw < 0.82:
            continue
        # Require broad support away from axes, glyphs, scale bars and panel borders.
        chunks = [
            (i, j)
            for i in np.array_split(np.arange(len(x)), 3)
            for j in np.array_split(np.arange(x.shape[1]), 3)
        ]
        tiles = []
        for i, j in chunks:
            sl = np.s_[i[0] : i[-1] + 1, j[0] : j[-1] + 1]
            m = mask[sl] > 0
            if m.sum() >= 110 and min(u[sl][m].std(), v[sl][m].std()) > 1.3:
                tiles.append(blot.corr(u[sl][m], v[sl][m]))
        if sum(z > 0.65 for z in tiles) < 3:
            continue
        src = fb.xy.copy()
        if flip:
            src[:, 0] = b.shape[1] - 1 - src[:, 0]
        pairs = cv.BFMatcher().knnMatch(d, fa.desc, k=2)
        pts = np.float32(
            [
                fa.xy[m.trainIdx]
                for m, n in pairs
                if m.distance < 0.75 * n.distance
                and np.linalg.norm(
                    np.array(fit["matrix"]) @ np.r_[src[m.queryIdx], 1]
                    - fa.xy[m.trainIdx]
                )
                <= 2
            ]
        )
        if len(pts) < 12:
            continue
        return dict(
            fit,
            raw=raw,
            hp=hp,
            tiles=tiles,
            area=cv.countNonZero(mask),
            hull=cv.contourArea(cv.convexHull(pts)),
            span=np.ptp(pts, axis=0).tolist(),
        )


@lru_cache(12)
def load_field(path):
    return ms.fields.decode(path)


def verify_field(job):
    a, b, n = job
    images = [ms.crop(load_field(p["path"]), p["box"]) for p in (a, b)]
    match = field_match(*images)
    if match:
        return {"a": a, "b": b, "votes": n, "jpeg": match, "kind": "field"}


def fields(names, out):
    meta = [r for name in names for r in read(D / (name + ".json"))]
    rows = read(D / "inventory.json") if len(names) > 1 else base()
    sources = {r["path"]: r for r in rows}

    def ref(i):
        p, box, _ = meta[i]
        return dict(sources[p], box=box)

    jobs = [(ref(i), ref(j), n) for i, j, n in read(D / (out + ".json"))]
    print("verifying", len(jobs), flush=True)
    hits = []
    with ProcessPoolExecutor(3, initializer=ms.setup) as pool:
        for i, h in enumerate(pool.map(verify_field, jobs, chunksize=8)):
            if h:
                hits.append(h)
            if i % 500 == 0:
                print(i, len(hits), flush=True)
    save(out + "-fields.json", hits)
    return {"tested": len(jobs), "hits": len(hits)}


def facs_cache():
    import pickle

    owners = {key(r): r for r in base()}
    rows = []
    for p in facs.compact():
        if key(p) in owners:
            p.update(owners[key(p)])
            rows.append(p)
    with (D / "flow.pickle").open("wb") as f:
        pickle.dump(rows, f, protocol=5)
    print("cached", len(rows), flush=True)
    with ProcessPoolExecutor(2) as pool:
        keys = list(pool.map(facs.hashes, (p["points"] for p in rows), chunksize=256))
    with (D / "hash.pickle").open("wb") as f:
        pickle.dump(keys, f, protocol=5)


def additional(index):
    for name in ("base", "extra"):
        with (D / (name + ".jsonl")).open() as f:
            for line in f:
                yield from json.loads(line)[index]


def constellation(keys, owners):
    from scipy.sparse import csr_matrix

    cols = np.concatenate(keys)
    freq = np.bincount(cols, minlength=1800002)
    ind = np.r_[0, np.cumsum(list(map(len, keys)))]
    mat = csr_matrix(
        ((freq[cols] <= max(180, len(keys) // 350)).astype(np.int16), cols, ind),
        shape=(len(keys), len(freq)),
    )
    mat.eliminate_zeros()
    inv = mat.tocsc().T
    pairs = set()
    for rev in [False, True]:
        for i in range(0, len(keys), 256):
            q = mat[i : i + 256]
            if rev:
                q.indices ^= 1
            z = (q @ inv).tocoo()
            a, b = i + z.row, z.col
            keep = (a < b) & (z.data >= 8) & (owners[a] != owners[b])
            pairs.update(zip(a[keep].tolist(), b[keep].tolist()))
    return sorted(pairs)


def flow_match(a, b):
    panels = []
    for image in [b, a]:
        v = facs.events(facs.darkness(image))
        if v is None:
            return
        pts, _, g = v
        h, w = image.shape[:2]
        panels.append({"box": [0, 0, w, h], "points": pts / [w, h], "gates": g})
    p, q = panels
    geom = facs.consensus(p, q)
    if not geom:
        return
    metrics = facs.confirm(geom, p, q, [b, a], [])
    if not metrics["passed"]:
        return
    m = np.array(geom["matrix"])
    m[:, :2] /= b.shape[:2][::-1]
    raw = facs.correlation(
        (facs.darkness(b), facs.field(b, p["box"])[1]),
        (facs.darkness(a), facs.field(a, q["box"])[1]),
        m,
    )
    return dict(geom, matrix=m.tolist(), hp=metrics["rho"], raw=raw, controls=metrics)


def flow_search():
    import pickle

    with (D / "flow.pickle").open("rb") as f:
        rows = pickle.load(f)
    with (D / "hash.pickle").open("rb") as f:
        keys = pickle.load(f)
    for p in additional(0):
        p["points"] = np.asarray(p["points"])
        rows.append(p)
        keys.append(facs.hashes(p["points"]))
    print("panels", len(rows), flush=True)
    pairs = constellation(
        keys, np.unique([p["paper"] for p in rows], return_inverse=True)[1]
    )
    save("flow-pairs.json", pairs)
    print("pairs", len(pairs), flush=True)
    hits = []
    for i, j in pairs:
        a, b = rows[i], rows[j]
        if not facs.consensus(b, a):
            continue
        ra, rb = [ms.crop(facs.load(p["path"]), p["box"]) for p in (a, b)]
        if match := flow_match(ra, rb):
            refs = []
            for p in (a, b):
                ref = {k: v for k, v in p.items() if k != "points"}
                ref["size"] = facs.load(p["path"]).shape[:2][::-1]
                refs.append(ref)
            hits.append({"a": refs[0], "b": refs[1], "jpeg": match, "kind": "flow"})
    save("flow-hits.json", hits)
    return {
        "panels": len(rows),
        "events": sum(len(p["points"]) for p in rows),
        "pairs": len(pairs),
        "hits": len(hits),
    }


@lru_cache(1)
def documents():
    return read(ms.OUT / "index.json")


def asset(pid, ext):
    folder = D / "sources" / pid
    v = pid + ".1"
    paths = [Path(p) for p in documents().get(pid, {}).get(ext, [])]
    for base_dir in [
        folder,
        D / "fresh" / pid,
        ms.OUT / "fresh" / pid,
        prev.OUT / "sources" / pid,
    ]:
        paths.append(base_dir / (v + "." + ext))
    for path in sorted(paths, key=lambda p: len(str(p))):
        if path.stem in (pid, v) and path.is_file() and path.stat().st_size:
            return path
    folder.mkdir(exist_ok=True, parents=True)
    dest = folder / (v + "." + ext)
    dest.write_bytes(flow.fetch(flow.S3 + v + "/" + dest.name).content)
    return dest


@lru_cache(6)
def publication(pid, path):
    import pymupdf

    xml = asset(pid, "xml")
    root = flow.parse(xml.read_bytes())
    meta = prev.context(root, Path(path).stem)
    if meta["ids"].get("pmcid", "").upper() != pid:
        raise ValueError("JATS ID mismatch")
    for node in root.iter("fig"):
        if any(
            Path(g.get("{http://www.w3.org/1999/xlink}href", "")).stem
            == Path(path).stem
            for g in node.iter("graphic")
        ):
            meta["figure"] = " ".join(map(flow.plain, node.findall("label")))
            break
    meta.update(xml=str(xml), xml_sha256=flow.sha(xml.read_bytes()))
    jpg = ms.fields.decode(path)
    pdf = asset(pid, "pdf")
    meta.update(pdf=str(pdf), pdf_sha256=flow.sha(pdf.read_bytes()))
    result = prev.v4.pdf_image(pdf, jpg)
    if result:
        image, location = result
        with pymupdf.open(pdf) as doc:
            page = doc[location["page"] - 1]
            location["rects"] = [
                list(r) for r in page.get_image_rects(location["xref"])
            ]
    else:
        gray, location = blot.render_pdf(
            pymupdf.open(pdf), cv.cvtColor(jpg, cv.COLOR_BGR2GRAY)
        )
        image = cv.cvtColor(gray, cv.COLOR_GRAY2BGR)
    meta.update(location=location)
    return meta, jpg, image


def pair(h):
    return tuple(sorted(h[k]["paper"] for k in ("a", "b")))


def dual(h):
    crops = []
    papers = []
    errors = []
    for ref in (h["a"], h["b"]):
        try:
            path = Path(ref["path"])
            if not digest(ref) or not path.read_bytes().startswith(b"\xff\xd8"):
                raise ValueError("not source JPEG")
            meta, jpg, image = publication(ref["paper"], ref["path"])
            size = ref.get("size", jpg.shape[1::-1])
            boxes = [
                np.rint(np.tile(np.array(im.shape[1::-1]) / size, 2) * ref["box"])
                .astype(int)
                .tolist()
                for im in (jpg, image)
            ]
            papers.append(
                dict(
                    meta,
                    jpeg_box=boxes[0],
                    pdf_box=boxes[1],
                    pdf_dimensions=image.shape[1::-1],
                )
            )
            crops.append([ms.crop(im, box) for im, box in zip((jpg, image), boxes)])
        except (ValueError, RuntimeError, cv.error, OSError, AttributeError) as exc:
            errors.append([ref["paper"], str(exc)])
    if errors:
        return dict(h, errors=errors, hold=["incomplete provenance"])
    notes = prev.v4.adjudicate(*papers)
    for m in papers:
        m.pop("reference_text", None)
        if re.search(
            r"\b(atlas|template|schematic|diagram|anatomical|brain surface|MNI|cortical surface|x-ray|radiograph|public dataset)\b",
            m["caption"],
            re.IGNORECASE,
        ):
            notes["hold"].append("possible reference image")
    if h["kind"] == "field":
        match = field_match
    elif h["kind"] == "flow":
        match = flow_match
    else:
        match = strip_match
    result = match(crops[0][1], crops[1][1])
    if not result:
        notes["hold"].append("native PDF did not independently pass")
    code = flow.sha(json.dumps([h["a"], h["b"]], sort_keys=True).encode())[:16]
    rows = []
    for i, model in enumerate((h["jpeg"], result)):
        a, b = crops[0][i], crops[1][i]
        if model:
            aligned = (
                ms.warp(b, model, a.shape)
                if h["kind"] == "field"
                else cv.warpAffine(b, np.array(model["matrix"]), a.shape[1::-1])
            )
            x, y = [cv.cvtColor(im, cv.COLOR_BGR2GRAY) for im in (a, aligned)]
            merged = cv.merge((x, x, y))
        else:
            merged = np.zeros_like(a)
        rows.append(np.hstack([cv.resize(im, (300, 210)) for im in (a, b, merged)]))
    file = D / (code + ".png")
    cv.imwrite(str(file), np.vstack(rows))
    return dict(h, pdf=result, papers=papers, overlay=str(file), **notes)


def strip_vector(im):
    # DCT absolute coefficients are invariant to the two axis reflections.
    gray = cv.resize(im, (48, 12), interpolation=cv.INTER_AREA).astype("f")

    def unit(a):
        v = abs(cv.dct(a - a.mean())).ravel()
        return v / max(1e-5, cv.norm(v))

    flank = gray - cv.GaussianBlur(gray, (5, 5), 1)
    flank[4:8] = 0
    return np.r_[unit(cv.resize(gray, (20, 6))), 0.5 * unit(cv.resize(flank, (16, 6)))]


def flank_descriptor(a):
    # Estimate background grain separately from the lane edges.
    # Centered phase is compared in all four orientations before ECC.
    m = a >= np.percentile(a, 55)
    m &= cv.morphologyEx(a, cv.MORPH_GRADIENT, np.ones((3, 3), "uint8")) < 38
    f = blot.residual(a)
    if m.sum() < 80 or f[m].std() < 0.75:
        return np.zeros((8, 24), "f")
    t = cv.resize(np.clip(f, -6, 6) * m, (24, 8), interpolation=cv.INTER_AREA)
    return t / max(cv.norm(t), 1e-6)


def strip_match(a, b):
    if a.ndim == 3:
        a = cv.cvtColor(a, cv.COLOR_BGR2GRAY)
    if b.ndim == 3:
        b = cv.cvtColor(b, cv.COLOR_BGR2GRAY)
    h, w = a.shape
    k, n = b.shape
    if min(w, n) < 60 or min(h, k) < 10 or not 0.6 <= w / n <= 1.67:
        return
    best = None
    fa, fb = flank_descriptor(a), flank_descriptor(b)
    for mode in range(4):
        if np.sum(fa * blot.film.orient(fb, mode)) < 0.24:
            continue
        right = blot.film.orient(b, mode)
        y = cv.resize(right, (w, h), interpolation=cv.INTER_LINEAR)
        if blot.corr(a, y) < 0.72:
            continue
        # Blot v4 local residual screen before expensive affine refinement.
        # Search within a 4-px horizontal and 2-px vertical margin.
        core = blot.residual(a)[2:-2, 4:-4]
        if (
            core.std() < 0.45
            or cv.minMaxLoc(
                cv.matchTemplate(blot.residual(y), core, cv.TM_CCOEFF_NORMED)
            )[1]
            < 0.70
        ):
            continue
        init = np.float32([[n / w, 0, (n / w - 1) / 2], [0, k / h, (k / h - 1) / 2]])
        try:
            _, m = cv.findTransformECC(
                a, right, init.copy(), cv.MOTION_AFFINE, (3, 30, 1e-5), None, 3
            )
        except cv.error:
            continue
        if (
            abs(m[1, 0]) > 0.05
            or abs(m[0, 1]) > 0.18
            or abs(m[0, 0] * w / n - 1) > 0.1
            or abs(m[1, 1] * h / k - 1) > 0.2
        ):
            continue
        inv = cv.invertAffineTransform(m)
        change = np.array(
            [
                [-1, 0, n - 1] if mode & 1 else [1, 0, 0],
                [0, -1, k - 1] if mode & 2 else [0, 1, 0],
                [0, 0, 1],
            ]
        )
        matrix = inv @ change
        aligned = cv.warpAffine(b, matrix, (w, h), flags=cv.INTER_CUBIC)
        valid = cv.warpAffine(np.full_like(b, 255), matrix, (w, h)) == 255
        if valid.mean() < 0.93:
            continue
        tx, ty = np.max(np.abs(m - init), axis=1)
        x1, y1 = max(2, int(np.ceil(tx)) + 1), max(1, int(np.ceil(ty)) + 1)
        x = a[y1:-y1, x1:-x1]
        y = aligned[y1:-y1, x1:-x1]
        if min(x.shape) < 7 or not valid[y1:-y1, x1:-x1].all():
            continue
        raw = blot.corr(x, y)
        z = blot.measure(x, y)
        if (
            not z
            or raw < 0.9
            or z["hp"] < 0.88
            or z["bg"] < 0.55
            or z["noise"] < 1.2
            or z["null"] > 0.5
        ):
            continue
        flank = max(2, len(x) // 4)
        u, v = blot.residual(x), blot.residual(y)
        sides = [blot.corr(u[s], v[s]) for s in (slice(0, flank), slice(-flank, None))]
        background = (x >= np.percentile(x, 55)) & (y >= np.percentile(y, 55))
        for src in (x, y):
            background &= (
                cv.morphologyEx(src, cv.MORPH_GRADIENT, np.ones((3, 3), "uint8")) < 38
            )
        if (
            background.sum() < 80
            or min(u[background].std(), v[background].std()) < 0.75
        ):
            continue
        z["grain"] = blot.corr(u[background], v[background])
        if z["grain"] < 0.55 or z["hp"] - z["null"] < 0.40:
            continue
        if min(sides) < 0.45:
            continue
        if not best or best["hp"] < z["hp"]:
            best = dict(
                z, raw=raw, flanks=sides, mode=blot.MODES[mode], matrix=matrix.tolist()
            )
    return best


@lru_cache(3)
def gray_source(path):
    return cv.cvtColor(ms.fields.decode(path), cv.COLOR_BGR2GRAY)


def pixels(r):
    im = ms.crop(gray_source(r["path"]), r["box"])
    return 255 - im if r["inverted"] else im


def strip_cache():
    rows = read(blot.OUT / "strips.json")
    vec = np.stack([strip_vector(img) for img in blot.load_images(rows)])
    np.save(D / "cached-strips.npy", vec)
    print(len(rows), flush=True)


def strip_search(replay=False):
    paths = {key(r): r["path"] for r in read(D / "inventory.json")}
    rows = []
    ids = []
    for i, r in enumerate(read(blot.OUT / "strips.json")):
        if key(r) in paths:
            r.pop("offset")
            rows.append(dict(r, path=paths[key(r)]))
            ids.append(i)
    all_pixels = blot.load_images(read(blot.OUT / "strips.json"))
    images = [all_pixels[i] for i in ids]
    vec = np.load(D / "cached-strips.npy")[ids]
    more = list(additional(1))
    rows.extend(more)
    extra_images = [pixels(r).copy() for r in more]
    images.extend(extra_images)
    vec = np.vstack((vec, np.stack([strip_vector(im) for im in extra_images])))
    owners = np.unique([r["paper"] for r in rows], return_inverse=True)[1]
    print("blots", len(rows), flush=True)
    pairs = list(prev.neighbors(vec, owners, 0.112))
    if replay:
        assert [list(p) for p in pairs] == read(D / "strip-pairs.json")
    save("strip-pairs.json", pairs)
    save("strips.json", rows)
    hits = []
    print("proposals", len(pairs), flush=True)
    needed = {t for pair in pairs for t in pair}
    descriptors = np.stack(
        [
            flank_descriptor(im) if i in needed else np.zeros((8, 24), "f")
            for i, im in enumerate(images)
        ]
    )
    accepted = []
    for offset in range(0, len(pairs), 4096):
        batch_pairs = np.array(pairs[offset : offset + 4096])
        i, j = batch_pairs.T
        score = np.maximum.reduce(
            [
                np.einsum(
                    "ijk,ijk->i",
                    descriptors[i],
                    descriptors[
                        j, :: (-1 if mode & 2 else 1), :: (-1 if mode & 1 else 1)
                    ],
                )
                for mode in range(4)
            ]
        )
        accepted.extend(batch_pairs[score >= 0.24].tolist())
    print("flank", len(accepted), flush=True)

    def batch(pairs):
        matches = []
        for i, j in pairs:
            a, b = rows[i], rows[j]
            if a["inverted"] != b["inverted"]:
                continue
            if match := strip_match(images[i], images[j]):
                matches.append({"a": a, "b": b, "jpeg": match, "kind": "blot"})
        return matches

    with ThreadPoolExecutor(3) as pool:
        for i, b in enumerate(
            pool.map(
                batch, [accepted[j : j + 500] for j in range(0, len(accepted), 500)]
            )
        ):
            hits.extend(b)
            if i % 20 == 0:
                print(500 * i, len(hits), flush=True)
    save("strip-hits.json", hits)
    return {
        "panels": len(rows),
        "pairs": len(pairs),
        "flank_candidates": len(accepted),
        "hits": len(hits),
    }


def full_hash():
    pack(sorted((D / "features").glob("*.npz")), "all-delta")
    with np.load(D / "projection.npz") as params:
        mean, w = params["mean"], params["w"][:, :128].copy()
    rows = {r["path"]: r["paper"] for r in read(D / "inventory.json")}
    meta = read(D / "all-sift.json") + read(D / "all-delta.json")
    papers = np.unique([rows[p] for p, _, _ in meta], return_inverse=True)[1]
    np.stack((papers, [n for _, _, n in meta]), axis=1).astype("uint32").tofile(
        D / "counts.bin"
    )
    with (D / "hashes.bin").open("wb") as out:
        for name in ("all-sift", "all-delta"):
            data = np.memmap(D / (name + ".bin"), "u1", "r").reshape(-1, 128)
            for i in range(0, len(data), 32768):
                d = rootsift(data[i : i + 32768])
                np.packbits((d - mean) @ w > 0, axis=1).tofile(out)
                if i % 3276800 == 0:
                    print(name, i, len(data), flush=True)


def run_stage(name, fn):
    import datetime

    start = datetime.datetime.now(datetime.UTC)
    t = time.monotonic()
    stats = fn()
    result = {
        "start": start.isoformat(),
        "seconds": time.monotonic() - t,
        "stats": stats,
    }
    print(result, flush=True)
    save(name + "-stats.json", result)


def scan_flow():
    run_stage("flow", flow_search)


def scan_strips():
    run_stage("blot", strip_search)


def rerank(batch):
    # Ratio test using the same descriptors and threshold as geometric verification.
    out = []
    for i, j, n in batch:
        a, b = [descriptors[k] for k in (i, j)]
        if min(len(a), len(b)) < 18:
            continue
        for d in (b, ms.reflect(b)):
            sim = d @ a.T
            idx = sim.argmax(1)
            best = sim[np.arange(len(d)), idx]
            sim[np.arange(len(d)), idx] = -1
            good = 1 - best < (0.75**2) * (1 - sim.max(1))
            if good.sum() >= 18 and len(np.unique(idx[good])) >= 12:
                out.append([int(i), int(j), int(n)])
                break
    return out


def exact():
    import multiprocessing

    global descriptors
    descriptors = []
    mats = []
    for name in ("all-sift", "all-delta"):
        data = np.memmap(D / (name + ".bin"), "u1", "r").reshape(-1, 128)
        length = [r[2] for r in read(D / (name + ".json"))]
        buf = np.empty(data.shape, dtype="f")
        for i in range(0, len(data), 32768):
            buf[i : i + 32768] = rootsift(data[i : i + 32768])
        mats.append(buf)
        descriptors.extend(np.split(buf, np.cumsum(length)[:-1]))
    jobs = np.loadtxt(D / "votes.txt", dtype=int, ndmin=2)
    print("rerank", len(jobs), flush=True)
    out = []
    with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as pool:
        for i, r in enumerate(
            pool.map(rerank, [jobs[j : j + 500] for j in range(0, len(jobs), 500)])
        ):
            out.extend(r)
            if i % 50 == 0:
                print(i * 500, len(out), flush=True)
    save("exact.json", out)
    descriptors.clear()
    return {"proposals": len(jobs), "accepted": len(out)}


def checksums(names):
    return {name: flow.sha((D / name).read_bytes()) for name in names}


def replay_search():
    import subprocess

    names = ["votes.txt", "flow-pairs.json", "flow-hits.json"]
    initial = checksums(names)
    with (D / "votes-replay.txt").open("w") as f:
        subprocess.run(["./postings"], cwd=D, stdout=f, check=True)
    assert initial["votes.txt"] == flow.sha((D / "votes-replay.txt").read_bytes())
    flow_search()
    assert initial == checksums(names)
    save("replay-search.json", initial)


def candidate_id(h):
    return flow.sha(json.dumps([h["a"], h["b"]], sort_keys=True).encode())[:16]


def combine(include_strips=True):
    hits = {}
    for name in [
        "exact-fields.json",
        "flow-hits.json",
        "strip-hits.json",
    ]:
        if not include_strips and name == "strip-hits.json":
            continue
        for h in read(D / name):
            assert h["a"]["paper"] != h["b"]["paper"]
            hits.setdefault(candidate_id(h), h)
    return hits


def evidence(include_strips=True):
    prior = {}
    if (D / "evidence-index.json").exists():
        prior.update(read(D / "evidence-index.json"))
    known = known_pairs()
    output = {}
    for code, h in combine(include_strips).items():
        if pair(h) in known:
            r = dict(h, hold=["known pair"])
        elif code in prior:
            r = dict(prior[code], **h)
        else:
            r = dual(h)
        if "papers" in r and re.search(
            r"eLORETA|covid-19|covid-cxnet|x-ray|anatomical template",
            " ".join(p["title"] + " " + p["caption"] for p in r["papers"]),
            re.IGNORECASE,
        ):
            r["hold"].append("reference anatomy or public radiograph review")
        if r.get("errors"):
            for k in ("a", "b"):
                ref = h[k]
                try:
                    root = flow.parse(asset(ref["paper"], "xml").read_bytes())
                except (OSError, ValueError):
                    continue
                if root.get("article-type") == "correction":
                    r["hold"].append("JATS correction of the same article")
        r["hold"] = sorted(set(r["hold"]))
        output[code] = r
        print(code, pair(h), r.get("hold"), r.get("errors"), flush=True)
        save("evidence-index.json", output)


def rerun_matches():
    original = read(D / "evidence-index.json")
    for code, r in original.items():
        if r["kind"] == "field":
            m = verify_field((r["a"], r["b"], r["votes"]))
            assert m["jpeg"] == r["jpeg"], code
        if r["kind"] == "blot":
            assert strip_match(pixels(r["a"]), pixels(r["b"])) == r["jpeg"], code
        if not r.get("pdf"):
            continue
        result = dual(r)
        assert result["pdf"] == r["pdf"], code
    save(
        "replay-matches.json",
        dict(
            records=len(original),
            pdf=sum(bool(h.get("pdf")) for h in original.values()),
            **checksums(["evidence-index.json"]),
        ),
    )


def reviewed_regions():
    """Manual label review. Restrict the montage to its single KYSE150 panel.
    For the tiled page register the full page, extract at 600 dpi and match
    both PDF crops on the original figure sampling grids, without JPEG keypoints.
    """
    import pymupdf

    index = read(D / "evidence-index.json")
    groups = []
    for code in [
        "b1f1c0d9d28cb9e4",
        "e3c45ca065e68348",
        "dcbfbc95dde31e4e",
        "d7d2764489ce93d1",
    ]:
        h = index[code]
        if "known pair" in h["hold"]:
            raise ValueError("already queued")
        if code == "dcbfbc95dde31e4e":
            assert h["hold"] == ["article type or notice"]
            ref = dict(h["b"], box=[19, 394, 115, 81])
            h = dual(verify_field((h["a"], ref, h["votes"])))
            correction = asset("PMC6972003", "xml")
            body = flow.plain(flow.parse(correction.read_bytes()).find("body"))
            assert "Fig. 6 contains" in body
            h["correction"] = {
                "path": str(correction),
                "sha256": flow.sha(correction.read_bytes()),
                "scope": "PMC6280546 Fig. 6. The comparison here uses Fig. 3e.",
            }
            assert h["hold"] == ["article type or notice"]
            h["hold"] = []
        if code == "d7d2764489ce93d1":
            assert h["hold"] == ["native PDF did not independently pass"]
        panels = []
        for k, m in zip("ab", h["papers"]):
            ref = h[k]
            assert digest(ref)
            with pymupdf.open(m["pdf"]) as doc:
                loc = m["location"]
                page = doc[loc["page"] - 1]
                x, y, w, height = m["pdf_box"]
                if "xref" in loc:
                    data = doc.extract_image(loc["xref"])["image"]
                    img = cv.imdecode(np.frombuffer(data, "uint8"), 1)
                    crop = ms.crop(img, m["pdf_box"])
                    x0, y0, x1, y1 = loc["rects"][0]
                    scale = np.array([x1 - x0, y1 - y0]) / img.shape[1::-1]
                    rect = np.tile([x0, y0], 2) + np.tile(scale, 2) * [
                        x,
                        y,
                        x + w,
                        y + height,
                    ]
                else:
                    mat = np.array(loc["matrix"]) / loc["render_scale"]
                    rect = np.r_[mat @ [x, y, 1], mat @ [x + w, y + height, 1]]
                    pix = page.get_pixmap(dpi=600, clip=pymupdf.Rect(rect.tolist()))
                    crop = (
                        np.frombuffer(pix.samples, "uint8")
                        .reshape(pix.height, pix.width, 3)[:, :, ::-1]
                        .copy()
                    )
                    m["clip_dpi"] = 600
                m["pdf_points_xyxy"] = rect.tolist()
                m["native_crop_wh"] = list(crop.shape[1::-1])
                cv.imwrite(str(D / (code + k + "-pdf.png")), crop)
                if code == "d7d2764489ce93d1":
                    crop = cv.resize(
                        crop, tuple(ref["box"][2:]), interpolation=cv.INTER_AREA
                    )
                panels.append(crop)
        model = field_match(*panels)
        assert model and model["flip"] == h["jpeg"]["flip"]
        if code == "d7d2764489ce93d1":
            h["pdf"] = model
            h["pdf_grid"] = (
                "A 600 dpi page clip and B native xref, area resampled to 312x259 and 332x259 before independent registration"
            )
            h["hold"] = []
        assert not h["hold"] and model == h["pdf"]
        assert abs((model["angle"] - h["jpeg"]["angle"] + 180) % 360 - 180) < 1
        jpgs = [ms.crop(ms.fields.decode(h[k]["path"]), h[k]["box"]) for k in "ab"]
        assert field_match(*jpgs) == h["jpeg"]
        rows = []
        for (a, b), model in [(jpgs, h["jpeg"]), (panels, h["pdf"])]:
            aligned = ms.warp(b, model, a.shape)
            x, y = ms.plane(a), ms.plane(aligned)
            comp = cv.merge((x, x, y))
            controls = []
            for dx, dy in [(10, 0), (-10, 0), (0, 10), (0, -10)]:
                valid = (
                    ms.interior(a)
                    & np.roll(ms.warp(ms.interior(b), model, a.shape), (dy, dx), (0, 1))
                ) == 255
                valid[:10] = valid[-10:] = False
                valid[:, :10] = valid[:, -10:] = False
                u, v = [
                    ms.fields.highpass(cv.GaussianBlur(i, (5, 5), 0.8)) for i in (x, y)
                ]
                controls.append(
                    blot.corr(u[valid], np.roll(v, (dy, dx), (0, 1))[valid])
                )
            assert max(map(abs, controls)) < 0.4
            model["shift_controls"] = controls
            rows.append(
                np.hstack([cv.resize(im, (360, 260)) for im in (a, aligned, comp)])
            )
        h["overlay"] = str(D / (code + "-aligned.png"))
        cv.imwrite(h["overlay"], np.vstack(rows))
        h["source_candidate"] = code
        groups.append(h)
    save("verified.json", groups)


def rebuild():
    """Rebuild descriptors against the frozen inventory."""
    prepare()
    cached()
    train()
    incremental()
    pack(
        [
            p
            for name in ("cached", "new")
            for p in sorted((ms.OUT / name).glob("*.npz"))
        ],
        "all-sift",
    )
    full_hash()
    facs_cache()
    strip_cache()


def scan_fields():
    import subprocess

    subprocess.run(
        ["g++", "-std=c++17", "-O3", "-march=native", "postings.cpp", "-o", "postings"],
        cwd=D,
        check=True,
    )
    with (D / "votes.txt").open("w") as out:
        subprocess.run(["./postings"], cwd=D, stdout=out, check=True)
    run_stage("exact", exact)
    run_stage("geometry", lambda: fields(["all-sift", "all-delta"], "exact"))


def replay():
    replay_search()
    run_stage("blot-replay", lambda: strip_search(True))
    rerun_matches()
    old = checksums(["verified.json"])
    reviewed_regions()
    assert checksums(["verified.json"]) == old


if __name__ == "__main__":
    import argparse

    stages = {
        "harvest": harvest,
        "topup": lambda: harvest(True),
        "inventory": inventory,
        "rebuild": rebuild,
        "fields": scan_fields,
        "flow": scan_flow,
        "strips": scan_strips,
        "evidence": evidence,
        "reviewed": reviewed_regions,
        "replay": replay,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=stages)
    stages[parser.parse_args().stage]()
