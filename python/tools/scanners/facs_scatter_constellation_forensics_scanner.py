"""Wave 29. Run as a module from workspace root. No automatic hit promotion."""

import itertools
import re
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import cv2 as cv
import numpy as np
from scipy.spatial import cKDTree

from tools.scanners import cross_corpus_visual_blot_facs_index_v4 as prior
from tools.scanners.facs_corpus_forensics_scanner import PMC, eutils, sha

OUT = Path("data/sweeps/facs_constellation_w29")
read, dump = prior.read, prior.dump
cv.setNumThreads(1)


def harvest():
    snapshot = OUT / "prior.json"
    if not snapshot.exists():
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            known = {
                str(v).upper()
                for (v,) in db.execute(
                    "select pmcid from papers union select id from papers union select paper_id from scanner_hits union select pmcid from mission_queue union select doi from papers union select doi from scanner_hits"
                )
            }
        for path in Path("data").rglob("*"):
            if OUT not in path.parents:
                known.update(PMC.findall(path.name.upper()))
        dump(snapshot, sorted(known))
    known = set(read(snapshot))
    state = OUT / "fresh.json"
    chosen = read(state) if state.exists() else []
    for r in chosen:
        known.update([r["pmcid"], r["doi"].upper()])
    for topic, goal in [
        ('(T cells[ti] OR lymphocyte*[ti]) AND "flow cytometry"[tiab]', 20),
        (
            '(leukemia[ti] OR lymphoma[ti] OR myeloma[ti]) AND ("flow cytometry"[tiab] OR "FACS"[tiab])',
            40,
        ),
        (
            '(cancer[ti] OR carcinoma[ti]) AND ("annexin V"[tiab] OR "cell cycle"[tiab]) AND "flow cytometry"[tiab]',
            65,
        ),
        ('(metabolom*[ti]) AND ("OPLS-DA"[tiab] OR "PCA"[tiab] OR "PLS-DA"[tiab])', 80),
    ]:
        if len(chosen) >= goal:
            continue
        term = (
            topic
            + " AND 2011:2020[dp] AND pubmed pmc[sb] NOT (review[pt] OR retracted publication[pt])"
        )
        ids = eutils("esearch", term=term, retmax=1600, sort="relevance")[
            "esearchresult"
        ]["idlist"]
        print(term, len(ids))
        for start in range(0, len(ids), 70):
            if len(chosen) >= goal:
                break
            info = eutils("esummary", id=",".join(ids[start : start + 70]))["result"]
            rows = {}
            for uid in info["uids"]:
                a = info[uid]
                b = {j["idtype"]: j["value"] for j in a.get("articleids", [])}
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
            links = eutils(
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
                [r for r in rows.values() if r.get("links", 0) >= 34],
                key=lambda r: -r["links"],
            )
            print(start, len(rows), len(pool))
            with ThreadPoolExecutor(7) as workers:
                while pool and len(chosen) < goal:
                    n = min(7, goal - len(chosen))
                    for result in workers.map(prior.download, pool[:n]):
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
                        known.update([r["pmcid"], r["doi"].upper()])
                        dump(state, chosen)
                        print(len(chosen), r["pmcid"], r["citations"])
                    pool = pool[n:]
        if len(chosen) < goal:
            raise RuntimeError("exhausted " + topic)


def inventory():
    """Keep distinct source rasters once per PMCID. Exclude review montages."""
    f = prior.fields
    loose = read(f.v1.OUT / "loose.json")
    found = {}
    skipped = []
    sources = defaultdict(set)
    for xml in Path("data/sweeps").glob("*/*.keys.xml"):
        for pmc, name in re.findall(
            rb"<Key>(PMC\d+)\.\d+/([^<]+)</Key>", xml.read_bytes()
        ):
            sources[xml.parent, Path(name.decode()).stem].add(pmc.decode())
    db = sqlite3.connect("file:audit.db?mode=ro", uri=True)
    cases = dict(db.execute("select cast(id as text),paper_id from findings"))
    for base in ("data/papers", "data/sweeps"):
        for p in sorted(Path(base).rglob("*")):
            if (
                not f.RASTER.search(p.name)
                or "overlays" in p.parts
                or (OUT in p.parents and "fresh" not in p.parts)
            ):
                continue
            pmc = f.original(p, loose)
            if not pmc and not f.DERIVED.search(str(p)):
                if PMC.fullmatch(p.parent.name) and (
                    PMC.fullmatch(p.parent.parent.name)
                    or p.parent.parent.name in {"preliminary", "sources", "dual", "pdf"}
                    or re.search(r"MOESM|\.(?:tiff?|jpg|webp)$", p.name, re.IGNORECASE)
                ):
                    pmc = p.parent.name
                elif "exact_runs" in p.parts and p.parent.name == "figures":
                    pmc = cases.get(p.parent.parent.name)
                elif re.match(
                    r"PMC\d+[-_].*(?:MOESM|image\d+|ESM|supp)", p.name, re.IGNORECASE
                ):
                    pmc = PMC.match(p.name)[0]
                else:
                    ids = sources.get((p.parent, re.sub(r"-s\d+$", "", p.stem)), set())
                    if len(ids) == 1:
                        pmc = next(iter(ids))
            if not pmc or not PMC.fullmatch(pmc):
                skipped.append(str(p))
                continue
            digest = sha(p.read_bytes())
            found.setdefault(
                (pmc, digest), {"paper": pmc, "path": str(p), "sha": digest}
            )
    dump(OUT / "excluded_paths.json", skipped)
    dump(OUT / "inventory.json", list(found.values()))
    print(len(found), len({k[0] for k in found}), len(skipped))


def darkness(image):
    return cv.bitwise_not(
        cv.min(cv.min(image[:, :, 0], image[:, :, 1]), image[:, :, 2])
    )


def rectangles(plane):
    _h, _w = plane.shape
    boxes = set()
    # Closed frames, L-shaped axes and disconnected rectangular subplots.
    for level in (36, 102):
        ink = cv.threshold(plane, level, 255, cv.THRESH_BINARY)[1]
        lines = cv.bitwise_or(
            *[
                cv.morphologyEx(ink, cv.MORPH_OPEN, np.ones(shape, np.uint8))
                for shape in ((1, 31), (31, 1))
            ]
        )
        for c in cv.findContours(lines, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)[0]:
            x, y, a, b = cv.boundingRect(c)
            if min(a, b) < 62 or not 0.46 < a / b < 2.25:
                continue
            block = lines[y : y + b, x : x + a]
            if (
                np.max(block[-5:].sum(1)) < 0.72 * 255 * a
                or np.max(block[:, :5].sum(0)) < 0.72 * 255 * b
            ):
                continue
            boxes.add((x, y, a, b))
    # Unframed plots separated by strips of whitespace.
    if (plane < 35).mean() > 0.82:

        def spans(mask):
            active = cv.morphologyEx(
                mask.astype(np.uint8)[None, :],
                cv.MORPH_CLOSE,
                np.ones((1, 31), np.uint8),
            )[0]
            return prior.flow.groups(active)

        for i, j in spans((plane > 60).any(1)):
            if j - i < 62:
                continue
            for a, b in spans((plane[i:j] > 60).any(0)):
                if b - a >= 62 and 0.46 < (b - a) / (j - i) < 2.25:
                    q = (int(a), int(i), int(b - a), int(j - i))
                    if not any(overlap(q, t) > 0.5 for t in boxes):
                        boxes.add(q)
    return sorted(boxes, key=lambda q: (-q[2] * q[3], q))


def lattice(points):
    for axis in points.T:
        if len(np.unique(np.rint(axis))) < min(12, 0.35 * len(points)):
            return True
        # Strong periodicity with arbitrary phase; ignore single-pixel raster steps.
        freqs = np.arange(3, min(42, np.ptp(axis) / 4), 0.25) / np.ptp(axis)
        if (
            len(freqs)
            and np.max(abs(np.exp(2j * np.pi * freqs[:, None] * axis).mean(1))) > 0.87
        ):
            return True
    return False


def events(plane):
    h, w = plane.shape
    side = min(h, w)
    ink = (plane > (55 if side < 190 else 100)).astype(np.uint8)
    if not 0.001 < ink.mean() < 0.45 or (plane > 35).mean() > 0.56:
        return
    valid = np.ones_like(ink)
    gates = 0
    for axis, mask in [(plane, valid), (plane.T, valid.T)]:
        n = len(axis)
        pad = max(2, round(0.012 * n))
        mask[: pad + 1] = mask[-pad - 1 :] = 0
        lines = prior.flow.groups((axis > (48 if side < 190 else 85)).mean(1) > 0.60)
        if len(lines) > 9:
            return
        gates += int(any(0.11 * n < a < 0.89 * n for a, b in lines))
        for a, b in lines:
            mask[max(0, a - pad) : b + pad] = 0
    if gates == 2:
        y, x = np.ogrid[:h, :w]
        valid[(np.minimum(x, w - x) < 0.28 * w) & (np.minimum(y, h - y) < 0.17 * h)] = 0
    ink *= valid
    _, labels, stats, cent = cv.connectedComponentsWithStats(ink)
    if len(stats) < 10 or len(stats) > 2200 or np.count_nonzero(stats[1:, 4] >= 1) < 9:
        return
    x, y, a, b, area = stats.T
    limit = max(4, side * 0.048)
    dot = (
        (a <= limit)
        & (b <= limit)
        & (area >= max(1, (side / 350) ** 2))
        & (area >= 0.32 * a * b)
        & (np.maximum(a, b) <= 2.25 * np.minimum(a, b))
    )
    dot[0] = False
    # Mask horizontal text runs (aligned strokes, including punctuation between letters).
    glyph = (b >= max(4, side * 0.021)) & (a <= side * 0.14) & (b < side * 0.13)
    for j in np.flatnonzero(glyph):
        run = (
            glyph
            & (abs(y + b - y[j] - b[j]) <= max(1, b[j] * 0.18))
            & (abs(x - x[j]) < 3 * b[j])
        )
        if run.sum() >= 3:
            cv.rectangle(
                valid,
                (int(x[run].min() - 2), int(y[run].min() - 2)),
                (int((x + a)[run].max() + 2), int((y + b)[run].max() + 2)),
                0,
                -1,
            )
    # Suppress dense clusters and non-event strokes in the corroborating image.
    big = (~dot) & (area >= 4)
    if side < 190:
        big = (np.maximum(a, b) > 9) & (np.minimum(a, b) < 5)
    big[0] = False
    valid[cv.dilate(big[labels].astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = 0
    if side < 190:
        local = cv.GaussianBlur(plane, (7, 7), 1.4)
        valid[local > 108] = 0
        ink = (
            (plane == cv.dilate(plane, np.ones((3, 3), np.uint8)))
            & (plane > 47)
            & (cv.subtract(plane, local) > 26)
        ).astype(np.uint8)
        ink *= valid
        _, _, stats, cent = cv.connectedComponentsWithStats(ink)
        dot = stats[:, 4] <= 4
        dot[0] = False
    points = cent[dot]
    if len(points) < 15:
        return
    u, v = np.rint(points).astype(int).T
    points = points[valid[v, u] > 0]
    if len(points) < 15:
        return
    dist = cKDTree(points).query(points, k=4)[0]
    order = np.argsort(-(dist[:, 1] + dist[:, 3] * 0.35))
    order = order[dist[order, 1] >= max(2, side * 0.008)][:400]
    pts = points[order]
    if len(pts) < 15 or min(np.ptp(pts, axis=0) / [w, h]) < 0.22 or lattice(pts):
        return
    if np.linalg.det(np.cov((pts / [w, h]).T)) < 0.000025:
        return
    return pts, valid, gates


def overlap(box, other):
    x, y, w, h = box
    a, b, c, d = other
    return (
        max(0, min(x + w, a + c) - max(x, a))
        * max(0, min(y + h, b + d) - max(y, b))
        / min(w * h, c * d)
    )


def crop(plane, box):
    x, y, w, h = box
    return plane[y : y + h, x : x + w]


def segment(image):
    plane = darkness(image)
    panels = []
    for box in rectangles(plane):
        if any(overlap(box, p["box"]) > 0.55 for p in panels):
            continue
        result = events(crop(plane, box))
        if result:
            pts, _, gates = result
            panels.append(
                {
                    "box": box,
                    "points": (pts / box[2:]).round(7).tolist(),
                    "gates": gates,
                }
            )
    return panels


def load(path):
    image = cv.imread(str(path))
    if image is None:
        from PIL import Image

        image = cv.cvtColor(np.array(Image.open(path).convert("RGB")), cv.COLOR_RGB2BGR)
    if max(image.shape) > 2000:
        scale = 2000 / max(image.shape)
        image = cv.resize(image, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    return image


def job(row):
    try:
        return [dict(row, **p) for p in segment(load(row["path"]))]
    except (ValueError, OSError, cv.error) as e:
        return str(e)


def extract():
    start = time.monotonic()
    rows = read(OUT / "inventory.json")
    panels = []
    errors = []
    with ProcessPoolExecutor(5) as pool:
        for i, result in enumerate(pool.map(job, rows, chunksize=8)):
            if isinstance(result, str):
                errors.append([rows[i], result])
            else:
                panels.extend(result)
            if i % 2000 == 0:
                print(i, len(panels), len(errors), time.monotonic() - start, flush=True)
    dump(OUT / "panels.json", panels)
    dump(
        OUT / "extraction.json", {"errors": errors, "seconds": time.monotonic() - start}
    )


def split(n):
    # Reserve at least 18 events on the query side, even on small panels.
    return max(3, min(36, n - 18, max(9, n // 3)))


def triangles(points):
    m = min(36, len(points))
    x = points[:m]
    near = cKDTree(x).query(x, k=5)[1]
    triples = np.concatenate(
        [near[:, [0, i, j]] for i, j in itertools.combinations(range(1, 5), 2)]
    )
    triples = np.unique(np.sort(triples, axis=1), axis=0)
    p = x[triples]
    edges = np.linalg.norm(p[:, [1, 2, 0]] - p[:, [2, 0, 1]], axis=2)
    order = edges.argsort(1)
    ids = np.take_along_axis(triples, order, axis=1)
    lengths = np.take_along_axis(edges, order, axis=1)
    ratios = lengths[:, :2] / lengths[:, 2:]
    u, v = (x[ids[:, 1:]] - x[ids[:, :1]]).transpose(1, 0, 2)
    area = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    ok = (abs(area) > 0.09 * lengths[:, 2] ** 2) & (lengths[:, 2] > 0.075)
    return ids[ok], ratios[ok], area[ok] > 0


def hashes(points):
    ids, r, sign = triangles(points)
    # Fine similarity bins (both chiralities queried below), coarser
    # location-conditioned bins for slight JPEG centroid jitter.
    a, b = np.rint(r * 512).astype(int).T
    fine = (a * 513 + b) * 2 + sign
    a, b = np.rint(r * 48).astype(int).T
    v = points[ids]
    length = np.rint(np.linalg.norm(v[:, 0] - v[:, 1], axis=1) * 48).astype(int)
    radius = np.rint(np.linalg.norm(v.mean(1) - 0.5, axis=1) * 48).astype(int)
    coarse = 600000 + ((((a * 49 + b) * 70 + length) * 36 + radius) % 600001) * 2 + sign
    return np.unique(np.r_[fine, coarse])


def candidates(panels):
    from scipy.sparse import csr_matrix

    if not panels:
        return []
    keys = [hashes(np.asarray(p["points"])) for p in panels]
    n = len(keys)
    cols = np.concatenate(keys)
    ind = np.r_[0, np.cumsum(list(map(len, keys)))]
    freq = np.bincount(cols, minlength=1800002)
    mat = csr_matrix(
        ((freq[cols] <= max(180, n // 350)).astype(np.int16), cols, ind),
        shape=(n, len(freq)),
    )
    mat.eliminate_zeros()
    # An inverted file of postings. Mirror lookup swaps the handedness bit.
    rev = mat.tocsc()
    del keys, cols
    mirror = mat.copy()
    mirror.indices ^= 1
    pairs = set()
    print("postings", mat.nnz, flush=True)

    def retrieve(start):
        result = []
        for q in (mat, mirror):
            scores = (q[start : start + 128] @ rev.T).tocoo()
            keep = (scores.data >= 8) & (scores.row + start < scores.col)
            result.extend(
                zip((scores.row[keep] + start).tolist(), scores.col[keep].tolist())
            )
        return result

    with ThreadPoolExecutor(4) as pool:
        for batch in pool.map(retrieve, range(0, n, 128)):
            pairs.update(batch)
    print("triangle pairs", len(pairs), flush=True)
    # Within a paper allow weaker triangle evidence when many events also
    # coincide in normalized panel coordinates (including resized frames).
    papers = defaultdict(list)
    for i, p in enumerate(panels):
        papers[p["paper"]].append(i)
    for group in papers.values():
        if len(group) < 2:
            continue
        pts = [np.array(panels[i]["points"]) for i in group]
        labels = np.repeat(group, list(map(len, pts)))
        tree = cKDTree(np.vstack(pts))
        for i, x in zip(group, pts):
            train = x[: split(len(x))]
            hits = tree.query_ball_point(train, 0.023)
            votes = Counter(j for row in hits for j in set(labels[row]) if j > i)
            pairs.update(
                (i, int(j)) for j, v in votes.items() if v >= max(5, 0.42 * len(train))
            )
    return sorted(pairs)


def transform(x, m):
    return x @ m[:, :2].T + m[:, 2]


def assign(tree, x, radius):
    dist, idx = tree.query(x, distance_upper_bound=radius)
    order = dist.argsort()
    order = order[dist[order] < radius]
    _, first = np.unique(idx[order], return_index=True)
    i = order[first]
    return i, idx[i], dist[i]


def fit(x, y, size):
    """Rank affine triangle hypotheses using only query training points."""
    a = x[: split(len(x))]
    b = y * size
    tree = cKDTree(b)
    seeds = [np.column_stack([np.diag(size), np.zeros(2)])]
    ia, ra, _ = triangles(a) if len(a) >= 5 else ([], [], [])
    ib, rb, _ = triangles(y)
    if len(ia) and len(ib):
        d, j = cKDTree(rb).query(ra)
        for i in d.argsort()[:24]:
            if d[i] > 0.035:
                break
            m = cv.getAffineTransform(np.float32(a[ia[i]]), np.float32(b[ib[j[i]]]))
            singular = np.linalg.svd(m[:, :2] / size[:, None], compute_uv=False)
            if 0.52 < singular[-1] and singular[0] < 1.95:
                seeds.append(m)
    maps = np.array(seeds)
    pred = np.einsum("nij,kj->nki", maps[:, :, :2], a) + maps[:, None, :, 2]
    distances = tree.query(pred)[0]
    top = np.minimum(distances, 2.8).sum(1).argmin()
    m = maps[top]
    for radius in (2.8, 1.65):
        i, j, _ = assign(tree, transform(a, m), radius)
        if len(i) < max(4, len(a) * 0.24):
            return
        model, inliers = cv.estimateAffine2D(
            a[i], b[j], ransacReprojThreshold=1.4, maxIters=300, confidence=0.995
        )
        if model is None or inliers.sum() < max(4, len(a) * 0.22):
            return
        m = model
    # Remove the targets used in fitting before counting held-out support.
    remaining = np.delete(b, j, axis=0)
    if len(remaining) < 18:
        return
    return m, transform(x[len(a) :], m), remaining


def consensus(p, q):
    x, y = np.asarray(p["points"]), np.asarray(q["points"])
    if min(len(x), len(y)) < 22:
        return
    size = np.array(q["box"][2:])
    result = fit(x, y, size)
    if result is None:
        return
    m, probe, target = result
    i, j, dist = assign(cKDTree(target), probe, 1.32)
    fraction = len(i) / min(len(probe), len(target))
    if len(i) < 18 or fraction < 0.34 or np.mean(dist**2) >= 1:
        return
    # Conditional shuffle diagnostic. Preserve x and y marginals within
    # vertical strips. Never interpret as a search-adjusted significance test.
    rng = np.random.default_rng(207)
    null = np.broadcast_to(target, (199, *target.shape)).copy()
    for block in np.array_split(target[:, 0].argsort(), min(4, len(target) // 10)):
        null[:, block, 1] = rng.permuted(null[:, block, 1], axis=1)
    counts = [len(assign(cKDTree(t), probe, 1.32)[0]) for t in null]
    prob = (1 + sum(c >= len(i) for c in counts)) / 200
    if prob > 0.01 or len(i) < np.mean(counts) * 1.8:
        return
    return {
        "matrix": m.tolist(),
        "matched": len(i),
        "fraction": fraction,
        "rms": float(np.sqrt(np.mean(dist**2))),
        "p": prob,
        "null_max": max(counts),
        "source": (x[split(len(x)) :][i] * p["box"][2:]).tolist(),
        "target": target[j].tolist(),
    }


def field(image, box):
    plane = crop(darkness(image), box)
    result = events(plane)
    if result is None:
        raise ValueError("panel did not reproduce")
    _, valid, _ = result
    hp = plane.astype(np.float32)
    hp -= cv.GaussianBlur(hp, (0, 0), 1.4)
    return hp, valid


def correlation(left, right, m):
    a, ma = left
    b, mb = right
    h, w = b.shape
    warped = cv.warpAffine(a, m, (w, h))
    common = (cv.warpAffine(ma, m, (w, h), flags=cv.INTER_NEAREST) > 0) & (mb > 0)
    if common.sum() < 0.17 * w * h:
        return 0.0
    return prior.flow.zncc(warped[common], b[common])


def corroborate(left, right, hit, controls):
    m = np.array(hit["matrix"])
    m[:, :2] /= np.array(left[0].shape[::-1])
    rho = correlation(left, right, m)
    shifted = []
    for dx, dy in itertools.product((-5, 0, 5), repeat=2):
        if dx or dy:
            offset = m.copy()
            offset[:, 2] += [dx, dy]
            shifted.append(correlation(left, right, offset))
    unrelated = []
    for control in controls:
        r = np.array(control[0].shape) / right[0].shape
        unrelated.append(correlation(left, control, m * r[::-1, None]))
    return {
        "rho": rho,
        "shifted": shifted,
        "unrelated": unrelated,
        "passed": bool(rho >= 0.36 and rho > max(map(abs, shifted + unrelated)) + 0.20),
    }


def screen_pair(p, q, controls):
    hit = consensus(p, q)
    if hit:
        hit["raster"] = confirm(
            hit, p, q, [cached_image(t["path"]) for t in (p, q)], controls
        )
        return hit


def finalize_inventory():
    import pymupdf

    start = time.monotonic()
    base = {(r["paper"], r["sha"]) for r in read(OUT / "base.json")}
    rows = {}
    for r in read(OUT / "inventory.json"):
        rows.setdefault((r["paper"], Path(r["path"]).stem), r)
    cohort = read(OUT / "fresh.json")
    old = set(read(OUT / "prior.json"))
    fresh = {r["pmcid"] for r in cohort}
    assert len(fresh) == 80 and not fresh & old
    pages = 0
    for r in cohort:
        d = OUT / "fresh" / r["pmcid"]
        assert r["citations"] >= 45 and r["doi"].upper() not in old
        for f, digest in r["sha256"].items():
            assert sha((d / f).read_bytes()) == digest
            if f.endswith(".pdf"):
                with pymupdf.open(d / f) as doc:
                    pages += len(doc)
            elif not f.endswith(".xml"):
                assert (r["pmcid"], Path(f).stem) in rows
    delta = [r for r in rows.values() if (r["paper"], r["sha"]) not in base]
    print("delta", len(delta), "total", len(rows), flush=True)
    with ProcessPoolExecutor(4) as pool:
        extra = list(pool.map(job, delta, chunksize=8))
    errors = [[r, v] for r, v in zip(delta, extra) if isinstance(v, str)]
    dump(OUT / "delta.json", [p for v in extra if isinstance(v, list) for p in v])
    dump(OUT / "figures.json", list(rows.values()))
    dump(
        OUT / "additional.json",
        {
            "errors": errors,
            "seconds": time.monotonic() - start,
            "additional": len(delta),
            "pdf_pages": pages,
        },
    )


def compact():
    rows = read(OUT / "figures.json")
    keys = {(r["paper"], r["sha"]) for r in rows}
    panels = []
    for file in ("panels.json", "delta.json"):
        for p in read(OUT / file):
            if (p["paper"], p["sha"]) in keys:
                p["points"] = np.asarray(p["points"])
                panels.append(p)
    return panels


@lru_cache(16)
def cached_image(path):
    return load(path)


@lru_cache(96)
def cached_field(path, box):
    return field(cached_image(path), box)


def support(g, pts):
    # Reject line ridges and extended glyphs. An isolated dot should end
    # before the perimeter of a small square centered at the event.
    x, y = np.rint(pts).astype(int).T
    r = max(2, round(min(g.shape) * 0.017))
    a = cv.copyMakeBorder(g, r, r, r, r, cv.BORDER_CONSTANT, value=255)
    u, v = np.mgrid[-r : r + 1, -r : r + 1]
    ring = np.maximum(abs(u), abs(v)) == r
    near = a[y[:, None] + v[ring] + r, x[:, None] + u[ring] + r]
    return float(np.mean((near > 110).mean(1) < 0.12))


def confirm(hit, p, q, images, controls):
    sizes = np.array(q["box"][2:])
    singular = np.linalg.svd(
        np.array(hit["matrix"])[:, :2] / sizes[:, None], compute_uv=False
    )
    if singular[-1] < 0.5 or singular[0] > 2:
        return {"passed": False, "reject": "distortion"}
    isolation = min(
        support(crop(darkness(image), panel["box"]), hit[key])
        for image, panel, key in zip(images, (p, q), ("source", "target"))
    )
    views = [field(image, t["box"]) for image, t in zip(images, (p, q))]
    result = corroborate(*views, hit, controls)
    result["isolation"] = isolation
    if isolation < 0.55:
        result.update(passed=False, reject="connected strokes")
    return result


def pixel_batch(task):
    path, batch = task
    import faulthandler

    faulthandler.enable()
    if not path.exists():
        for hit in batch:
            p, q = hit["panels"]
            hit["raster"] = confirm(
                hit,
                p,
                q,
                [cached_image(t["path"]) for t in (p, q)],
                controls_for(p, q, PANELS),
            )
        dump(path, batch)
    return path


def controls_for(p, q, panels):
    result = []
    for r in panels:
        if (
            r["paper"] not in (p["paper"], q["paper"])
            and r["gates"] == q["gates"]
            and 0.6 < r["box"][2] / q["box"][2] < 1.6
        ):
            result.append(cached_field(r["path"], tuple(r["box"])))
            if len(result) == 3:
                break
    return result


def geometry_batch(task):
    path, batch = task
    import faulthandler

    faulthandler.enable()
    if not path.exists():
        hits = [hit for pair in batch if (hit := verify_job(pair))]
        dump(path, hits)
    return path


def verify_job(pair):
    i, j = pair
    p, q = PANELS[i], PANELS[j]
    hit = consensus(p, q)
    if hit:
        hit["ids"] = [i, j]
        hit["panels"] = [{k: v for k, v in t.items() if k != "points"} for t in (p, q)]
        return hit


def scan(replay=False, resume=False):
    global PANELS
    start = time.monotonic()
    PANELS = compact()
    print("indexed", len(PANELS), flush=True)
    folder = OUT / "replay" if replay else OUT
    if resume:
        pairs = read(folder / "pairs.json")
    else:
        pairs = candidates(PANELS)
        dump(folder / "pairs.json", pairs)
    print("candidates", len(pairs), time.monotonic() - start, flush=True)
    import multiprocessing

    tasks = [
        (folder / "batches" / f"{i}.json", pairs[i : i + 256])
        for i in range(0, len(pairs), 256)
    ]
    if not resume:
        for path, _ in tasks:
            path.unlink(missing_ok=True)
    hits = []
    with ProcessPoolExecutor(5, mp_context=multiprocessing.get_context("fork")) as pool:
        for path in pool.map(geometry_batch, tasks):
            hits.extend(read(path))
    print("geometric", len(hits), time.monotonic() - start, flush=True)
    dump(folder / "aligned.json", hits)
    tasks = [
        (folder / "pixels" / f"{i}.json", hits[i : i + 20])
        for i in range(0, len(hits), 20)
    ]
    if not resume:
        for path, _ in tasks:
            path.unlink(missing_ok=True)
    with ProcessPoolExecutor(4, mp_context=multiprocessing.get_context("fork")) as pool:
        hits = [h for path in pool.map(pixel_batch, tasks) for h in read(path)]
    dump(folder / "geometry.json", hits)
    passed = [h for h in hits if h["raster"]["passed"]]
    dump(folder / "matches.json", passed)
    by_paper = Counter(p["paper"] for p in PANELS)
    within = sum(k * (k - 1) // 2 for k in by_paper.values())
    checked = sum(PANELS[i]["paper"] == PANELS[j]["paper"] for i, j in pairs)
    rows = read(OUT / "figures.json")
    fresh = {r["pmcid"] for r in read(OUT / "fresh.json")}
    both = [read(OUT / k) for k in ("extraction.json", "additional.json")]
    elapsed = time.monotonic() - start
    duration = elapsed + sum(r["seconds"] for r in both)
    stats = {
        "papers": len({r["paper"] for r in rows}),
        "figures": len(rows),
        "errors": [x for r in both for x in r["errors"]],
        "fresh": len(fresh),
        "fresh_figures": sum(r["paper"] in fresh for r in rows),
        "fresh_panels": sum(p["paper"] in fresh for p in PANELS),
        "panels": len(PANELS),
        "events": sum(len(p["points"]) for p in PANELS),
        "within": within,
        "cross": len(PANELS) * (len(PANELS) - 1) // 2 - within,
        "within_checked": checked,
        "cross_checked": len(pairs) - checked,
        "geometry": len(hits),
        "matches": len(passed),
        "seconds": duration,
        "matching_seconds": elapsed,
        "figures_per_second": len(rows) / duration,
    }
    dump(folder / "metrics.json", stats)
    print(stats, flush=True)


def novel():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        seen = {
            str(v).upper()
            for (v,) in db.execute(
                "select id from papers union select pmcid from papers union select paper_id from scanner_hits union select paper_id from findings"
            )
        }
    ids = [
        i
        for i, h in enumerate(read(OUT / "matches.json"))
        if all(p["paper"] not in seen for p in h["panels"])
    ]
    dump(OUT / "novel.json", ids)
    return ids


@lru_cache(12)
def publication(pid, filename):
    import pymupdf

    pid = str(pid)
    path = Path(filename)
    folder = OUT / "sources" / pid
    folder.mkdir(parents=True, exist_ok=True)

    def asset(ext):
        for root in [
            path.parent,
            path.parent.parent,
            Path("data/papers") / pid,
            folder,
        ]:
            for stem in [pid + ".1", pid]:
                f = root / (stem + ext)
                if f.exists():
                    return f
        name = pid + ".1" + ext
        raw = prior.flow.fetch(prior.flow.S3 + pid + ".1/" + name).content
        (folder / name).write_bytes(raw)
        return folder / name

    xml = asset(".xml")
    root = prior.fields.parse(xml.read_bytes())
    meta = prior.context(root, path.stem)
    if pid.lower() not in meta["ids"].values():
        raise ValueError("JATS identifier mismatch")
    pdf = asset(".pdf")
    original = load(path)
    found = prior.pdf_image(pdf, original) or prior.rendered_figure(pdf, original)
    if found is None:
        raise ValueError("PDF figure alignment failed")
    raster, info = found
    view = cv.resize(raster, original.shape[1::-1], interpolation=cv.INTER_AREA)
    with pymupdf.open(pdf) as doc:
        text = doc[info["page"] - 1].get_text()
    meta.update(
        pdf=str(pdf),
        xml=str(xml),
        pdf_sha=sha(pdf.read_bytes()),
        alignment=info,
        page_text=text,
    )
    return original, view, meta


def overlay(images, hit):
    cells = []
    for img, p, key in zip(images, hit["panels"], ("source", "target")):
        x, y, w, h = p["box"]
        cell = cv.resize(img[y : y + h, x : x + w], (360, 360))
        for i, (u, v) in enumerate(hit[key]):
            color = tuple(
                int(k)
                for k in cv.applyColorMap(
                    np.uint8([[i * 47 % 256]]), cv.COLORMAP_TURBO
                )[0, 0]
            )
            cv.circle(
                cell,
                (round((u + 0.5) * 360 / w), round((v + 0.5) * 360 / h)),
                4,
                color,
                1,
                cv.LINE_AA,
            )
        cells.append(cell)
    return np.hstack(cells)


def dual(index, panels):
    hit = read(OUT / "matches.json")[index]
    folder = OUT / "review" / str(index)
    folder.mkdir(parents=True, exist_ok=True)
    published = {}
    meta = []
    try:
        for p in hit["panels"]:
            if p["path"] not in published:
                published[p["path"]] = publication(p["paper"], p["path"])
            meta.append(published[p["path"]][2])
        originals, pdfs, fields = [], [], []
        for j, p in enumerate(hit["panels"]):
            original, view, _ = published[p["path"]]
            originals.append(original)
            pdfs.append(view)
            for label, image in [("source", original), ("pdf", view)]:
                cv.imwrite(str(folder / f"{j}-{label}.png"), image)
            # The same gate/text exclusions and geometric model in both formats.
            mask = field(original, p["box"])[1]
            hp = crop(darkness(view), p["box"]).astype(np.float32)
            fields.append((hp - cv.GaussianBlur(hp, (0, 0), 1.4), mask))
        result = corroborate(*fields, hit, controls_for(*hit["panels"], panels))
        cv.imwrite(
            str(folder / "overlay.png"),
            np.vstack([overlay(originals, hit), overlay(pdfs, hit)]),
        )
        hold = (
            prior.adjudicate(*meta)["hold"]
            if hit["panels"][0]["paper"] != hit["panels"][1]["paper"]
            else []
        )
        if not all(m["caption"] for m in meta):
            hold.append("missing caption")
        report = {"index": index, "pdf": result, "metadata": meta, "hold": hold}
    except (ValueError, OSError, RuntimeError, KeyError, cv.error) as e:
        report = {"index": index, "hold": [str(e)], "metadata": meta}
    dump(folder / "evidence.json", report)
    print(index, report.get("pdf", {}).get("rho"), report["hold"], flush=True)


def review(indices):
    panels = compact()
    for index in indices:
        dual(index, panels)


def contact(indices):
    hits = read(OUT / "matches.json")
    for first in range(0, len(indices), 24):
        sheet = np.full((6 * 156, 4 * 288, 3), 245, np.uint8)
        for k, i in enumerate(indices[first : first + 24]):
            h = hits[i]
            y, x = 156 * (k // 4), 288 * (k % 4)
            for j, p in enumerate(h["panels"]):
                img = crop(load(p["path"]), p["box"])
                u = x + j * 140
                sheet[y + 20 : y + 152, u : u + 136] = cv.resize(img, (136, 132))
            cv.putText(
                sheet,
                f"{i} {p['paper']} r={h['raster']['rho']:.2f}",
                (x + 2, y + 15),
                cv.FONT_HERSHEY_SIMPLEX,
                0.46,
                (0, 0, 0),
                1,
                cv.LINE_AA,
            )
        cv.imwrite(str(OUT / f"sheet-{first}.jpg"), sheet)


def replay_check():
    digests = {}
    for name in ["pairs.json", "geometry.json", "matches.json"]:
        digest = sha((OUT / name).read_bytes())
        if digest != sha((OUT / "replay" / name).read_bytes()):
            raise ValueError(f"replay differs at {name}")
        digests[name] = digest
    dump(OUT / "replay_check.json", digests)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=["harvest", "index", "scan", "replay", "contact", "review"]
    )
    parser.add_argument("ids", nargs="*", type=int)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.stage == "harvest":
        harvest()
    elif args.stage == "index":
        inventory()
        dump(OUT / "base.json", read(OUT / "inventory.json"))
        extract()
        finalize_inventory()
    elif args.stage == "scan":
        scan()
    elif args.stage == "replay":
        scan(True)
        replay_check()
    elif args.stage == "contact":
        contact(novel())
    else:
        review(args.ids or novel())
