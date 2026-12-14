"""Wave 31 cross-paper index. Immutable v4 caches, separate v5 outputs."""

import json
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import cv2 as cv
import numpy as np

from tools.scanners import border_overlap_single_channel_fluorescence_scanner as channel
from tools.scanners import cross_corpus_visual_blot_facs_index_v4 as v4

OUT = Path("data/sweeps/cross_corpus_v5_50k_w31")
fields, flow, blot = v4.fields, v4.flow, v4.blot
read, dump = v4.read, v4.dump
cv.setNumThreads(1)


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
    for topic, goal in zip(
        (
            "gastric cancer",
            "hepatocellular carcinoma",
            "breast cancer",
            "lung cancer",
            "colorectal cancer",
            "glioma",
            "prostate cancer",
            "cancer OR carcinoma",
        ),
        (15, 30, 45, 60, 75, 90, 100, 100),
        strict=True,
    ):
        if len(chosen) >= goal:
            continue
        term = (
            "("
            + topic.replace(" OR ", "[ti] OR ")
            + "[ti]) AND (Transwell OR colony formation OR immunohistochemistry OR xenograft OR western blot) AND 2012:2020[dp] AND pubmed pmc[sb] NOT (review[pt] OR retracted publication[pt])"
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
                a = info.get(uid)
                if not a or not a.get("articleids"):
                    print("missing summary", uid, flush=True)
                    continue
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
                if not link.get("ids") or link["ids"][0] not in rows:
                    continue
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
                    for result in workers.map(v4.download, pool[:n]):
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
            print("exhausted " + topic, flush=True)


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
    dump(OUT / "cached.json", list(found.values()))
    print(len(found), len({p for p, sha in found}), flush=True)


W30 = OUT.parent / "border_channel_if_w30"


def reconcile():
    found = {(r["paper"], r["sha"]): r for r in read(OUT / "cached.json")}
    paths = {r["path"] for r in found.values()}
    for pid, entry in read(W30 / "manifest.json").items():
        for name in entry["figures"]:
            if name not in paths:
                sha = flow.sha(Path(name).read_bytes())
                found.setdefault((pid, sha), {"paper": pid, "path": name, "sha": sha})
    prior = {(r["paper"], r["sha"]) for r in read(v4.OUT / "inventory.json")}
    if prior - found.keys():
        raise ValueError("v4 inventory regression", len(prior - found.keys()))
    dump(OUT / "cached.json", list(found.values()))
    print(
        "reconciled",
        len(found),
        len({p for p, s in found}),
        len({s for p, s in found}),
        flush=True,
    )


def prepare(rows, folder=OUT):
    features = folder / "features"
    features.mkdir(exist_ok=True, parents=True)
    files = []
    for r in rows:
        target = features / (r["sha"] + ".npz")
        if not target.exists():
            prior = v4.FEATURES / target.name
            if prior.exists():
                target.symlink_to(prior.resolve())
            else:
                files.append(v4.Raster(**r))
    print("new", len(files), flush=True)
    return fields.v2.prepare(files, features, 5)


def finalize():
    rows = read(OUT / "cached.json") + read(OUT / "additional.json")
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


def split_planes(job):
    row, boxes = job
    if boxes is not None and not any(fl for _, _, fl in boxes):
        return len(boxes), 0, []
    image = channel.decode(row["path"])
    if boxes is None:
        boxes = [(p.box, p.channels, p.fluorescence) for p in channel.segment(image)]
    planes = []
    count = 0
    for box, _, fl in boxes:
        if not fl:
            continue
        count += 1
        x, y, w, h = box
        crop = image[y : y + h, x : x + w]
        for name, c in zip("BGR", cv.split(crop), strict=True):
            # Include weak channels even when another marker dominates the merge.
            if cv.meanStdDev(c)[1][0, 0] < 6:
                continue
            thumb = cv.resize(c[3:-3, 3:-3], (32, 32), interpolation=cv.INTER_AREA)
            detail = channel.highpass(thumb)
            if cv.meanStdDev(detail)[1][0, 0] < 2:
                continue
            z = blot.film.unit(np.clip(detail, -45, 45))
            d = cv.dct(z)[:14, :14]
            # Absolute DCT is reflection invariant. Symmetrizing handles transposition.
            desc = cv.normalize((abs(d) + abs(d.T)).ravel(), None).ravel()
            planes.append((box, name, desc))
    return len(boxes), count, planes


def index_planes(rows, folder):
    start = time.monotonic()
    folder.mkdir(exist_ok=True, parents=True)
    boxes = {}
    if (W30 / "unique.panels").exists():
        with (W30 / "unique.panels").open() as src:
            for line in src:
                _pid, panels, _errors = json.loads(line)
                boxes.update(panels)
    planes = []
    total = fluorescent = 0
    with ProcessPoolExecutor(3) as pool, (folder / "planes.bin").open("wb") as out:
        jobs = [(r, boxes.get(r["path"])) for r in rows]
        for i, (n, k, results) in enumerate(pool.map(split_planes, jobs, chunksize=12)):
            total += n
            fluorescent += k
            for box, name, d in results:
                planes.append([i, box, name])
                out.write(d.tobytes())
            if i % 5000 == 0:
                print("IF", i, total, fluorescent, len(planes), flush=True)
    dump(folder / "planes.json", planes)
    dump(
        folder / "stats.json",
        {
            "figures": len(rows),
            "panels": total,
            "fluorescent": fluorescent,
            "planes": len(planes),
            "seconds": time.monotonic() - start,
        },
    )


def supplement():
    """Unattributed numeric run folders can be resolved via adjacent PMC XML."""
    cache = read(OUT / "cached.json")
    seen = {(r["paper"], r["sha"]) for r in cache}
    additions = []
    for parent in (Path("data/sweeps"), Path("data/papers")):
        for p in sorted(parent.rglob("*")):
            if (
                OUT in p.parents
                or not fields.RASTER.search(p.name)
                or fields.DERIVED.search(str(p))
            ):
                continue
            directory = p.parent
            if directory.name == "figures" and not flow.PMC.search(str(p)):
                xml = list(directory.parent.glob("PMC*.xml"))
                if len(xml) != 1:
                    continue
                pid = flow.PMC.search(xml[0].name)[0]
            elif flow.PMC.fullmatch(directory.name) and (
                directory.parent.name
                in {
                    "stage",
                    "sources",
                    "preliminary",
                    "excluded",
                    "images",
                    "portfolios",
                    "cohort",
                }
                or (
                    directory.parent == Path("data/papers")
                    and p.suffix.lower() in {".tif", ".tiff", ".jpg", ".jpeg"}
                )
            ):
                pid = directory.name
            else:
                continue
            sha = flow.sha(p.read_bytes())
            if (pid, sha) not in seen:
                additions.append({"paper": pid, "path": str(p), "sha": sha})
                seen.add((pid, sha))
    dump(OUT / "additional.json", additions)
    print(len(additions), flush=True)


def neighbors(matrix, owners, limit):
    """Seeded approximate retrieval. Collapse reciprocal neighbours before verification."""
    if len(matrix) < 2:
        return
    cv.setRNGSeed(31)
    index = cv.flann_Index(matrix, {"algorithm": int(len(matrix) > 128), "trees": 4})
    pending = []
    for lo in range(0, len(matrix), 4096):
        ids, d = index.knnSearch(
            matrix[lo : lo + 4096], min(len(matrix), 18), params={"checks": 80}
        )
        u, v = np.where(d <= limit)
        i, j = u + lo, ids[u, v]
        keep = owners[i] != owners[j]
        i, j = i[keep], j[keep].astype(np.int64)
        pending.append(np.minimum(i, j) * len(matrix) + np.maximum(i, j))
    for key in np.unique(np.concatenate(pending)).tolist():
        yield divmod(key, len(matrix))


def eligible_planes(planes, jobs):
    # Decode once per figure and keep only the small regions used in verification.
    cache = {}
    previous = None
    for i in sorted({k for pair in jobs for k in pair}):
        row = planes[i]
        if row["path"] != previous:
            previous = row["path"]
            image = channel.decode(previous)
        x, y, w, h = row["box"]
        panel = channel.Panel(
            previous, row["box"], image[y : y + h, x : x + w], row["channel"], True
        )
        plane = channel.plane(panel, row["channel"])
        mask = channel.mask(panel)
        active = cv.inRange(abs(channel.highpass(plane)), 3, 150) & mask
        if (cv.resize(active, (4, 4), interpolation=cv.INTER_AREA) > 19).sum() >= 8:
            cache[i] = (plane, mask)
    print("eligible IF planes", len(cache), flush=True)
    return cache


def plane_match(a, b, first, second):
    left, ma = first
    right, mb = second
    best = None
    for k in range(4):
        rotated = np.rot90(left, k)
        h, w = right.shape
        if abs(np.log(rotated.shape[0] * w / (rotated.shape[1] * h))) > 0.15:
            continue
        raw = cv.resize(rotated, (w, h), interpolation=cv.INTER_LINEAR)
        mask = cv.resize(np.rot90(ma, k), (w, h), interpolation=cv.INTER_NEAREST)
        u, v = channel.highpass(raw), channel.highpass(right)
        for flip in (False, True):
            x, m = (cv.flip(u, 1), cv.flip(mask, 1)) if flip else (u, mask)
            response = cv.matchTemplate(v, x[6:-6, 6:-6], cv.TM_CCOEFF_NORMED)
            _, peak, _, (dx, dy) = cv.minMaxLoc(response)
            if peak < 0.5:
                continue
            result = channel.verify(x, v, m, mb, dx - 6, dy - 6)
            if result and (not best or best["zncc"] < result["zncc"]):
                best = dict(result, rotation=90 * k, flip=flip, papers=[a, b])
    return best


def scan_planes(rows, folders, output, *, resume=False):
    start = time.monotonic()
    planes = []
    parts = []
    offset = 0
    for folder in folders:
        stats = read(folder / "stats.json")
        for i, box, name in read(folder / "planes.json"):
            planes.append(dict(rows[i + offset], box=box, channel=name))
        parts.append(np.fromfile(folder / "planes.bin", np.float32).reshape(-1, 196))
        offset += stats["figures"]
    matrix = np.vstack(parts)
    assert offset == len(rows) and len(planes) == len(matrix)
    owners = np.unique([r["paper"] for r in planes], return_inverse=True)[1]
    jobs = (
        read(output / "pairs.json") if resume else list(neighbors(matrix, owners, 0.12))
    )
    print("IF proposals", len(jobs), flush=True)
    dump(output / "pairs.json", jobs)
    hits = []
    cache = eligible_planes(planes, jobs)
    verified = 0
    for i, j in jobs:
        if i not in cache or j not in cache:
            continue
        verified += 1
        result = plane_match(planes[i], planes[j], cache[i], cache[j])
        if result:
            hits.append(result)
    dump(output / "hits.json", hits)
    dump(
        output / "stats.json",
        {
            "proposals": len(jobs),
            "verified": verified,
            "hits": len(hits),
            "seconds": time.monotonic() - start,
        },
    )
    return hits


def flank_scores(a, b):
    """Reject blank flanks, weak matches and one-sided noise outside the bands."""
    clear = blot.background(a) & blot.background(b)
    clear[:2] = clear[-2:] = False
    clear[:, :2] = clear[:, -2:] = False
    y = np.arange(a.shape[0])[:, None]
    ha, hb = map(blot.film.texture, (a, b))
    scores = []
    for outer in (y < a.shape[0] * 0.36, y >= a.shape[0] * 0.64):
        mask = clear & outer
        if mask.sum() < max(50, 0.035 * a.size):
            return
        u, v = ha[mask], hb[mask]
        if (
            min(u.std(), v.std()) < 0.95
            or min(np.median(abs(u)), np.median(abs(v))) < 0.55
        ):
            return
        z = blot.film.ncc(u[None], v[None])
        if z < 0.55:
            return
        scores.append({"pixels": int(mask.sum()), "zncc": z})
    return scores


def strip_vectors(strip_id, strip):
    pixels = strip.pixels
    profile = blot.film.profile(pixels)[0][None]
    detail = np.clip(blot.film.highpass(pixels), -10, 10)
    detail[~blot.background(pixels)] = 0
    detail[10:22] = 0
    out = []
    for anchor in blot.film.windows(strip_id, strip):
        sl = np.s_[:, anchor.left : anchor.right]
        shape = blot.describe(pixels[sl])
        mass = blot.film.unit(
            cv.resize(profile[sl], (24, 1), interpolation=cv.INTER_AREA)
        )
        texture = blot.film.unit(
            cv.resize(detail[sl], (16, 8), interpolation=cv.INTER_AREA)
        )
        vector = np.concatenate(
            [
                abs(cv.dct(block)).ravel() * weight
                for block, weight in (
                    (shape[:128].reshape(8, 16), 1.0),
                    (mass, 0.4),
                    (texture, 0.7),
                )
            ]
        )
        out.append((anchor, shape, vector))
    return out


def scan_strips(items, folder):
    start = time.monotonic()
    folder.mkdir(exist_ok=True, parents=True)
    anchors = []
    for i, s in enumerate(items):
        for a, shape, vector in strip_vectors(i, s):
            anchors.append((a, shape, vector))
    stats = {
        "strips": len(items),
        "windows": len(anchors),
        "proposals": 0,
        "registered": 0,
    }
    matches = []
    if anchors:
        jobs, base, vec = zip(*anchors, strict=True)
        base, vec = np.stack(base), np.stack(vec)
        del anchors
        owners = np.unique([items[a.index].paper for a in jobs], return_inverse=True)[1]
        pairs = np.array(list(neighbors(vec, owners, 0.19)), dtype=np.int64).reshape(
            -1, 2
        )
        np.save(folder / "pairs.npy", pairs)
        print("blot proposals", len(pairs), flush=True)
        stats["proposals"] = len(pairs)
        for lo in range(0, len(pairs), 8192):
            i, j = pairs[lo : lo + 8192].T
            for mode in range(4):
                diff = blot.keys(base[i], mode) - base[j]
                for k in np.flatnonzero(np.einsum("ij,ij->i", diff, diff) <= 0.13):
                    a, b = jobs[i[k]], jobs[j[k]]
                    if not 0.71 <= a.width / b.width <= 1.41:
                        continue
                    s, t = items[a.index], items[b.index]
                    if not blot.film.plausible(
                        blot.film.texture(s.pixels),
                        blot.film.texture(t.pixels),
                        a,
                        b,
                        mode,
                    ):
                        continue
                    stats["registered"] += 1
                    h = blot.register(s, t, a, b, mode)
                    if (
                        not h
                        or h["grain_ncc"] < 0.65
                        or h["detail_ncc"] < 0.53
                        or h["hp_ncc"] < 0.80
                    ):
                        continue
                    sides = flank_scores(*blot.film.aligned(s, t, h))
                    if sides:
                        matches.append(dict(i=a.index, j=b.index, flanks=sides, **h))
    hits = blot.film.keep_best(matches)
    for h in hits:
        h["papers"] = [
            {
                "paper": q.paper,
                "path": q.path,
                "box": blot.film.original_box(q, h, key == "i"),
            }
            for key in ("i", "j")
            for q in [items[h[key]]]
        ]
    dump(folder / "hits.json", hits)
    dump(
        folder / "stats.json",
        dict(stats, hits=len(hits), seconds=time.monotonic() - start),
    )
    return hits


def tail_feature(r):
    dest = OUT / "features" / (r.sha + ".npz")
    if dest.exists():
        return False
    folder = OUT / "tail"
    fields.v2.extract((r, folder))
    try:
        dest.hardlink_to(folder / dest.name)
    except FileExistsError:
        return False
    finally:
        (folder / dest.name).unlink()
    return True


def accelerate():
    (OUT / "tail").mkdir(exist_ok=True)
    files = [
        v4.Raster(**r)
        for r in reversed(read(OUT / "cached.json"))
        if not (OUT / "features" / (r["sha"] + ".npz")).exists()
    ][:8500]
    with ProcessPoolExecutor(4) as pool:
        n = 0
        for i, result in enumerate(pool.map(tail_feature, files, chunksize=4)):
            n += result
            if i % 500 == 0:
                print(i, n, flush=True)


def history_refs():
    return [
        r
        for r in read(v4.OUT / "registrations.json")
        if v4.pair(r) in {("PMC4864275", "PMC5097976"), ("PMC4522960", "PMC4611729")}
    ]


def recall(hits):
    return [
        [
            i
            for i, h in enumerate(hits)
            if v4.pair(h) == v4.pair(ref)
            and v4.same_region(
                h,
                [
                    {
                        p["sha"]: ref[key]
                        for p, key in zip(
                            ref["papers"], ("source_box", "target_box"), strict=True
                        )
                    }
                ],
            )
        ]
        for ref in history_refs()
    ]


def exclusions():
    known = v4.known_pairs()
    previous = read(v4.OUT / "evidence.json")
    known.update(tuple(sorted(p["pmcid"] for p in h["papers"])) for h in previous)
    return known


def freeze():
    from collections import Counter

    import pymupdf

    rows = finalize()
    fresh = read(OUT / "fresh.json")
    prior = set(read(OUT / "prior.json"))
    prior.update(
        r["paper"] for r in read(OUT / "cached.json") + read(OUT / "additional.json")
    )
    ids = {r["pmcid"] for r in fresh}
    dois = {r["doi"].upper() for r in fresh}
    assert len(ids) == len(dois) == 100 and not (ids | dois) & prior
    pages = 0
    for row in fresh:
        pid = row["pmcid"]
        with pymupdf.open(OUT / "fresh" / pid / (pid + ".1.pdf")) as doc:
            assert len(doc) > 0
            pages += len(doc)
    citations = [r["citations"] for r in fresh]
    assert min(citations) >= 50
    stats = {
        "papers": len({r["paper"] for r in rows}),
        "figures": len(rows),
        "unique_hashes": len({r["sha"] for r in rows}),
        "fresh_papers": len(fresh),
        "fresh_figures": sum(r["paper"] in ids for r in rows),
        "pdf_pages": pages,
        "citation_range": [min(citations), max(citations)],
        "queries": Counter(r["query"] for r in fresh),
        "prior_overlaps": [],
    }
    print(stats, flush=True)
    dump(OUT / "cohort.json", stats)


def run_planes(replay=False):
    rows = read(OUT / "inventory.json")
    folders = [OUT / "IF-cache", OUT / "IF-extra"]
    if not replay:
        index_planes(rows[len(read(OUT / "cached.json")) :], folders[1])
    return scan_planes(rows, folders, OUT / ("V2-replay" if replay else "V2"))


def run_blots(replay=False):
    folder = OUT / "V3"
    if not replay:
        v4.strips(read(OUT / "inventory.json"), folder, OUT / "cached-strips")
    return scan_strips(blot.film.load(folder), OUT / "V3-replay" if replay else folder)


def build_fields(files, folder):
    """Reuse verified, saturation-filtered v4 rows, including empty images.

    Stream sorted chunks to disk so the complete descriptor matrix never needs
    a second resident copy. Refit the LSH planes on the combined population.
    """

    start = time.monotonic()
    previous = v4.OUT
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
        from zipfile import is_zipfile

        if r.sha in saved:
            sl = saved[r.sha]
            return positions[sl], descriptors[sl]
        target = folder / "features" / (r.sha + ".npz")
        deadline = time.monotonic() + 1800
        while not is_zipfile(target):
            if time.monotonic() > deadline:
                raise TimeoutError(target)
            time.sleep(1)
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

        def post(i):
            key = keys[i]
            packed = (key.astype(np.uint64) << 32) | indices
            packed.sort()
            np.save(folder / f"post{i}.npy", packed)

        with ThreadPoolExecutor(3) as pool:
            list(pool.map(post, range(len(keys))))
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


def run_fields(replay=False):
    if replay:
        files = [v4.Raster(**r) for r in read(OUT / "files.json")]
        dest = OUT / "replay"
        dest.mkdir(exist_ok=True)
    else:
        rows = field_rows(read(OUT / "inventory.json"))
        old = {r["sha"] for r in read(v4.OUT / "inventory.json")}
        files = [
            v4.Raster(**r) for r in sorted(rows, key=lambda r: r["sha"] not in old)
        ]
        dest = OUT
        build_fields(files, OUT)
    hits = v4.register_fields(OUT, dest, files)
    dump(dest / "historical.json", recall(hits))
    return hits


def interior_evidence(h):
    """Suppress agreements carried by the gutters of multi-panel IF arrays."""
    images = align(h, *(channel.decode(p["path"]) for p in h["papers"]))
    planes = [
        cv.extractChannel(im, "BGR".index(p["channel"]))
        for im, p in zip(images, h["papers"], strict=True)
    ]
    bad = np.zeros_like(planes[0])
    for im, plane in zip(images, planes, strict=True):
        ink = cv.inRange(im, (145, 145, 145), (255, 255, 255))
        ink[plane.mean(axis=1) > 135] = 255
        ink[:, plane.mean(axis=0) > 135] = 255
        bad |= cv.dilate(ink, np.ones((19, 19), np.uint8))
    bad[:8] = bad[-8:] = 255
    bad[:, :8] = bad[:, -8:] = 255
    u, v = map(channel.highpass, planes)
    valid = 255 - bad

    def measure(x, y, m):
        t = m > 0
        if t.sum() < 50 or min(x[t].std(), y[t].std()) < 3:
            return 0.0
        return fields.v2.photo.ncc(x[t], y[t])

    local = [
        measure(*c)
        for row in zip(*(np.array_split(s, 3) for s in (u, v, valid)), strict=True)
        for c in zip(*(np.array_split(t, 3, axis=1) for t in row), strict=True)
    ]
    return {
        "hp": measure(u, v, valid),
        "tiles": sum(t >= 0.65 for t in local),
        "pixels": int(cv.countNonZero(valid)),
    }


def supported_by_interior(evidence):
    return evidence["hp"] > 0.60 and evidence["tiles"] >= 4


def screen(kind):
    known = exclusions()
    rows = read(OUT / "inventory.json")
    sources = {r["sha"]: r for r in rows}
    prior = v4.previous_regions()
    for h in read(v4.OUT / "registrations.json"):
        prior.append(
            {
                p["sha"]: h[key]
                for p, key in zip(
                    h["papers"], ("source_box", "target_box"), strict=True
                )
            }
        )
    hits = read(
        OUT / "registrations.json" if kind == "V1" else OUT / kind / "hits.json"
    )
    result = []
    for i, h in enumerate(hits):
        pid, qid = v4.pair(h)
        if pid == qid:
            raise ValueError("same article")
        reason = "review"
        if (pid, qid) in known:
            reason = "historical"
        elif kind == "V1" and v4.same_region(h, prior):
            reason = "previous review"
        if kind == "V1":
            h["papers"] = [
                dict(sources[p["sha"]], box=h[key])
                for p, key in zip(
                    h["papers"], ("source_box", "target_box"), strict=True
                )
            ]
        if kind == "V2" and reason == "review":
            h["interior"] = interior_evidence(dict(h, kind=kind))
            if not supported_by_interior(h["interior"]):
                reason = "insufficient interior texture"
        result.append(dict(index=i, kind=kind, disposition=reason, **h))
    dump(OUT / f"{kind}-screen.json", result)
    return [h for h in result if h["disposition"] == "review"]


def context(root, stem):
    m = v4.context(root, stem)
    m.update(
        affiliations=[flow.plain(a) for a in root.xpath("//article-meta//aff")],
        journal=root.findtext(".//journal-title"),
        year=root.findtext(".//article-meta/pub-date/year"),
    )
    return m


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
    meta["xml"] = str(xml)
    meta["jpeg"] = Path(name).suffix.lower() in (".jpg", ".jpeg")
    if meta["ids"].get("pmcid", "").upper() != pid:
        raise ValueError("JATS ID mismatch")
    dump(folder / "article.json", meta)
    img = asset(Path(p["path"]).name)
    meta["jpeg"] = meta["jpeg"] and img.read_bytes().startswith(b"\xff\xd8")
    meta["source_matches"] = flow.sha(img.read_bytes()) == flow.sha(
        Path(p["path"]).read_bytes()
    )
    pdf = asset(key + ".pdf")
    meta.update(pdf=str(pdf), pdf_sha=flow.sha(pdf.read_bytes()), image=str(img))
    return meta


def review_hit(h):
    folder = OUT / "review" / (h["kind"] + "-" + str(h["index"]))
    folder.mkdir(exist_ok=True, parents=True)
    metadata = []
    cells = []
    for j, p in enumerate(h["papers"]):
        try:
            m = retrieve_source(p)
            meta_img = cv.imread(m["image"])
            paired = v4.pdf_image(m["pdf"], meta_img) or v4.rendered_figure(
                m["pdf"], meta_img
            )
            if not paired:
                m["error"] = "no whole PDF figure"
            else:
                pdf, m["object"] = paired
                cv.imwrite(str(folder / f"pdf{j}.png"), pdf)
                if h["kind"] == "V1":
                    size = fields.v1.read(p["path"]).shape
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
            article = OUT / "sources" / p["paper"] / "article.json"
            m = read(article) if article.exists() else {}
            m["error"] = str(exc)
        metadata.append(m)
    if len(cells) == 2:
        cv.imwrite(str(folder / "dual.png"), np.vstack(cells))
    notes = (
        v4.adjudicate(*metadata)
        if all("ids" in m for m in metadata)
        else {"hold": ["incomplete provenance"]}
    )
    for m in metadata:
        m.pop("reference_text", None)
    dump(folder / "evidence.json", dict(notes, papers=metadata))
    if len(cells) == 2:
        proof(h)
    print(
        h["kind"],
        h["index"],
        v4.pair(h),
        notes["hold"],
        [m.get("error") for m in metadata],
        flush=True,
    )


def review(kind):
    jobs = screen(kind)
    print(kind, len(jobs), flush=True)
    # One document per PMCID at a time to avoid competing writes to an asset.
    with ProcessPoolExecutor(4) as pool:
        while jobs:
            group = []
            used = set()
            for h in jobs:
                if not used.intersection(v4.pair(h)):
                    used.update(v4.pair(h))
                    group.append(h)
            list(pool.map(review_hit, group))
            jobs = [h for h in jobs if h not in group]


def notices():
    """Retrieve linked corrections and independent DOI searches for every new pair."""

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


def within_article(ref, pdf, box):
    """Estimate translation from each paper's own PDF without seeing its partner."""
    pdf = cv.resize(pdf, ref.shape[::-1], interpolation=cv.INTER_AREA)
    x, y, w, h = box
    region = ref[y : y + h, x : x + w]
    target = cv.copyMakeBorder(pdf, 8, 8, 8, 8, cv.BORDER_REPLICATE)[
        y : y + h + 16, x : x + w + 16
    ]
    z = cv.matchTemplate(target, region, cv.TM_CCOEFF_NORMED)
    _, peak, _, (col, row) = cv.minMaxLoc(z)

    def quadratic(a, b, c):
        return float((a - c) / (2 * (a - 2 * b + c))) if 2 * b > a + c else 0.0

    dx = col - 8
    dy = row - 8
    if 0 < row < 16 and 0 < col < 16:
        dx += quadratic(*z[row, col - 1 : col + 2])
        dy += quadratic(*z[row - 1 : row + 2, col])
    aligned = cv.warpAffine(
        pdf,
        np.float32([[1, 0, -dx], [0, 1, -dy]]),
        ref.shape[::-1],
        flags=cv.INTER_CUBIC,
    )
    return aligned, [dx, dy, peak]


def align(h, first, second):
    if h["kind"] == "V1":
        m = np.array(h["matrix"])
        x, y, w, height = h["target_box"]
        m[:, 2] -= (x, y)
        return cv.warpAffine(first, m, (w, height), flags=cv.INTER_CUBIC), second[
            y : y + height, x : x + w
        ]
    crops = []
    for image, p in zip((first, second), h["papers"], strict=True):
        x, y, w, height = p["box"]
        crops.append(image[y : y + height, x : x + w])
    a, b = crops
    if h["kind"] == "V2":
        a = np.rot90(a, h["rotation"] // 90)
        if h["flip"]:
            a = cv.flip(a, 1)
        a = cv.resize(a, b.shape[1::-1])
        ax, ay, bx, by, w, height = h["overlap"]
        return a[ay : ay + height, ax : ax + w], b[by : by + height, bx : bx + w]
    a = blot.film.orient(a, blot.film.MODES.index(h["transform"]))
    return cv.resize(a, b.shape[1::-1]), b


def score_alignment(a, b):
    photo = fields.v2.photo
    u, v = map(photo.highpass, (a, b))
    height, w = u.shape

    def score(dx, dy):
        l = np.s_[max(0, dy) : height + min(0, dy), max(0, dx) : w + min(0, dx)]
        r = np.s_[max(0, -dy) : height - max(0, dy), max(0, -dx) : w - max(0, dx)]
        return photo.ncc(u[l], v[r])

    controls = [
        score(x, y)
        for x, y in [
            (13, 0),
            (-13, 0),
            (0, 13),
            (0, -13),
            (9, 9),
            (-9, 9),
            (9, -9),
            (-9, -9),
        ]
    ]
    hp = score(0, 0)
    return {"hp": hp, "controls": controls, "margin": hp - max(map(abs, controls))}


def proof(h):
    folder = OUT / "review" / f"{h['kind']}-{h['index']}"
    evidence = read(folder / "evidence.json")
    jpeg = []
    pdf = []
    offsets = []
    for j, (p, meta) in enumerate(zip(h["papers"], evidence["papers"], strict=True)):
        if not meta.get("source_matches") or "object" not in meta:
            return
        if h["kind"] == "V2":

            def plane(path, name=p["channel"]):
                return cv.extractChannel(cv.imread(str(path)), "BGR".index(name))

            ref = plane(meta["image"])
            other = plane(folder / f"pdf{j}.png")
        else:
            ref = (
                fields.v1.read(meta["image"])
                if h["kind"] == "V1"
                else cv.imread(meta["image"], 0)
            )
            other = cv.imread(str(folder / f"pdf{j}.png"), 0)
        aligned, offset = within_article(ref, other, p["box"])
        offsets.append(offset)
        jpeg.append(ref)
        pdf.append(aligned)
    scores = {"offsets": offsets}
    images = []
    for name, frames in [("online", jpeg), ("pdf", pdf)]:
        a, b = align(h, *frames)
        scores[name] = score_alignment(a, b)
        path = folder / f"{name}-alignment.png"
        v4.zoom(path, a, b)
        im = cv.imread(str(path))
        label = f"{name}   high-pass ZNCC {scores[name]['hp']:.9f}   margin {scores[name]['margin']:.6f}"
        strip = np.full((36, im.shape[1], 3), 245, np.uint8)
        cv.putText(
            strip,
            label,
            (8, 24),
            cv.FONT_HERSHEY_SIMPLEX,
            min(0.65, im.shape[1] / 1250),
            0,
            1,
            cv.LINE_AA,
        )
        images.extend([strip, im])
    cv.imwrite(str(folder / "proof.png"), np.vstack(images))
    dump(folder / "scores.json", scores)
    return scores


def compare_replay(kind):
    if kind == "V1":
        folders = OUT, OUT / "replay"
        artifacts = [
            "candidates.json",
            "registrations.json",
            "historical.json",
            "overlays",
        ]
    else:
        folders = OUT / kind, OUT / (kind + "-replay")
        artifacts = ["hits.json", "pairs.json" if kind == "V2" else "pairs.npy"]

    def digest(path):
        if path.name == "registrations.json":
            rows = read(path)
            for row in rows:
                row.pop("overlay_path")
            return flow.sha(json.dumps(rows, sort_keys=True).encode())
        if path.name == "overlays":
            return flow.sha(
                b"".join(
                    p.name.encode() + bytes.fromhex(flow.sha(p.read_bytes()))
                    for p in sorted(path.glob("*.png"))
                )
            )
        return flow.sha(path.read_bytes())

    hashes = {name: [digest(folder / name) for folder in folders] for name in artifacts}
    dump(OUT / f"{kind}-replay.json", hashes)
    if not all(a == b for a, b in hashes.values()):
        raise ValueError(hashes)
    return hashes


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage",
        choices=[
            "inventory",
            "harvest",
            "freeze",
            "scan",
            "replay",
            "compare",
            "review",
            "notices",
        ],
    )
    parser.add_argument("--kind", choices=["V1", "V2", "V3"], default="V1")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    if args.stage == "inventory":
        inventory()
        reconcile()
        supplement()
    elif args.stage == "harvest":
        harvest()
    elif args.stage == "freeze":
        freeze()
    elif args.stage == "review":
        review(args.kind)
    elif args.stage == "notices":
        notices()
    elif args.stage == "compare":
        compare_replay(args.kind)
    else:
        if args.stage == "scan":
            if args.kind == "V1":
                prepare(field_rows(read(OUT / "inventory.json")))
            if args.kind == "V2":
                index_planes(read(OUT / "cached.json"), OUT / "IF-cache")
        runner = {"V1": run_fields, "V2": run_planes, "V3": run_blots}[args.kind]
        runner(args.stage == "replay")
        if args.stage == "replay":
            compare_replay(args.kind)


if __name__ == "__main__":
    main()
