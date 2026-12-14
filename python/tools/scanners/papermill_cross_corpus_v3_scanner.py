"""Wave 15 cross-publication image registration. Run as a module from project root."""

import argparse
import hashlib
import json
import re
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from itertools import zip_longest
from pathlib import Path
from urllib.parse import quote

import cv2 as cv
import numpy as np
import requests
from lxml import etree

from tools.scanners import lab_image_reuse_scanner as lab
from tools.scanners import papermill_image_index_v2_scanner as v2

v1 = v2.v1
OUT = Path("data/sweeps/papermill_v3_w15")
FRESH = OUT / "fresh_papers"
DERIVED = re.compile(
    r"normalized|match-|self_|pair_|overlay|diff|checke?r|crop|render|annotat|thumb|contact|artifact|montage|preview|heatmap|screen|review_sheet|composite|mask|warp|aligned|registered|audit",
    re.IGNORECASE,
)
RASTER = re.compile(r"\.(?:jpe?g|png|tiff?|webp|gif)$", re.IGNORECASE)


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(path)


def read(path):
    return json.loads(path.read_bytes())


# Publisher stems matched to unique JATS graphics / supplementary-material
# hrefs in cached Wave 7 oncology, Wave 12 meta and Wave 16 eLife records.
PUBLISHER_STEMS = {
    "cddis2014263x": "PMC4611735",
    "13046_2018_814_MOESM": "PMC6044044",
    "12943_2019_957_MOESM": "PMC6381672",
    "pone.0053311.g002": "PMC3540096",
    "elife-30935-fig": "PMC5811213",
    "elife-56825-fig": "PMC7406352",
    "elife-61173-fig": "PMC8341987",
}


def original(p, loose):
    if not RASTER.search(p.name) or DERIVED.search(str(p)):
        return None
    if p.parent.name in {
        "onco_reagent_oligo_w7",
        "retracted_meta_impact_w12",
        "neuro_stemcell_xlsx_w16",
    }:
        for stem, paper in PUBLISHER_STEMS.items():
            if p.stem.startswith(stem):
                return paper
    if str(p) in loose:
        return loose[str(p)]
    if re.fullmatch(
        r"PMC[0-9]+(?:_image[0-9]+[.](?:png|tiff?)|-(?:MOL2-.*[.]tiff|[0-9_]+MOESM[0-9]+_ESM[.]jpg))",
        p.name,
    ):
        return v1.PMCID.match(p.name)[0]
    if not (
        set(p.parts)
        & {"figures", "all_figs", "supp_figures", "supplements", "appendix"}
        or p.parent.name.endswith("-embedded")
        or (
            v1.PMCID.fullmatch(p.parent.name)
            and (
                p.parent.parent.name in {"fresh", "fresh_papers", "extra"}
                or (
                    p.parent.parent.name == "papers"
                    and (
                        p.parts[1] == "sweeps"
                        or re.match(
                            r"gr\d+[ab]?\.|\d+_.*_(Fig|MOESM|Sch)|a2[.]png|Image_\d+[.]JPEG|.+-g\d+[.]|jmir_.+_fig\d+[.]|cddis\d+x\d+[.]|cc\d+-\d+[.]|TSWJ\d+-|pone[.]\d+[.][gst]\d+[.]|mdx\d+(?:f|_suppl)|\d+-\d+X-\d+-",
                            p.name,
                        )
                    )
                )
            )
        )
    ):
        return None
    # A review folder can nest the other paper's sources below the case PMCID.
    ids = v1.PMCID.findall(str(p.parent))
    return ids[-1] if ids else None


def inventory():
    loose = read(v1.OUT / "loose.json")
    seen = set()
    for base in ("data/papers", "data/sweeps"):
        for path in sorted(Path(base).rglob("*")):
            if OUT in path.parents and FRESH not in path.parents:
                continue
            p = original(path, loose)
            if not p or (
                FRESH in path.parents and not (path.parent / "manifest.json").exists()
            ):
                continue
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            if (p, sha) not in seen:
                seen.add((p, sha))
                yield v1.Raster(p, str(path), sha)


def prepare(stage):
    files = list(inventory())
    dump(OUT / (stage + ".json"), [r.__dict__ for r in files])
    print(len(files), len({r.paper for r in files}), flush=True)
    stats = v2.prepare(files, OUT / "features", 5)
    dump(OUT / (stage + "_stats.json"), stats)


SEEDS = dict(
    zip(
        [
            "5691198",
            "5689614",
            "5767073",
            "4859961",
            "4884997",
            "6435535",
            "6865000",
            "5059856",
            "5267379",
        ],
        [
            "KLF5",
            "PVT1",
            "HAGLROS",
            "SBF2-AS1",
            "miR-326",
            "CYTOR",
            "PCGEM1",
            "RBM24",
            "FBXW7",
        ],
        strict=True,
    )
)
EXCLUDE = re.compile(
    r"\b(erratum|corrigendum|correction|retraction|retracted|republished|reprint|expression of concern|review|meta-analysis)\b",
    re.IGNORECASE,
)
CANCER = re.compile(
    r"cancer|carcinoma|glioma|tumou?r|melanoma|sarcoma|glioblastoma|leukemia|lymphoma|neoplasm|myeloma|neuroblastoma",
    re.IGNORECASE,
)


def ncbi(endpoint, **params):
    path = (
        OUT
        / "ncbi"
        / (
            endpoint
            + hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
            + ".json"
        )
    )
    if not path.exists():
        time.sleep(0.45)
        response = lab.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + endpoint + ".fcgi",
            db="pmc",
            retmode="json",
            **params,
        )
        data = response.json()
        if "error" in data:
            raise ValueError(data["error"])
        dump(path, {"url": response.url, "data": data})
    return read(path)["data"]


def discover():
    path = OUT / "excluded.json"
    if not path.exists():
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            seen = {
                p
                for (p,) in db.execute(
                    "select pmcid from papers union select pmcid from mission_queue union select paper_id from scanner_hits union select paper_id from findings"
                )
                if p
            }
        seen.update(
            m[0]
            for f in Path("data").rglob("*")
            if OUT not in f.parents and (m := v1.PMCID.search(f.name))
        )
        seen.update(r["paper"] for r in read(OUT / "cached.json"))
        dump(path, sorted(seen))
    seen = set(read(path))
    pools = {}
    for seed, gene in SEEDS.items():
        links = ncbi("elink", dbfrom="pmc", id=seed, linkname="pmc_pmc_citedby")[
            "linksets"
        ][0].get("linksetdbs", [])
        citing = {uid for group in links for uid in group["links"]}
        term = f'"{gene}"[Title/Abstract] AND (cancer[Title] OR carcinoma[Title] OR glioma[Title]) AND (invasion OR migration OR proliferation) AND 2014:2022[dp] AND open access[filter] NOT review[pt]'
        ids = ncbi("esearch", term=term, retmax=2000)["esearchresult"]["idlist"]
        pools[seed] = sorted(
            [u for u in ids if "PMC" + u not in seen],
            key=lambda u: (u not in citing, int(u)),
        )
        print(seed, len(pools[seed]), flush=True)
    dump(OUT / "pools.json", pools)
    return list(
        dict.fromkeys(u for row in zip_longest(*pools.values()) for u in row if u)
    )


def eligible(summary):
    uid = summary["uid"]
    doi = next(
        (i["value"] for i in summary["articleids"] if i["idtype"] == "doi"), None
    )
    if (
        not doi
        or not CANCER.search(summary["title"])
        or EXCLUDE.search(summary["title"])
    ):
        return None
    path = OUT / "crossref" / ("PMC" + uid + ".json")
    if not path.exists():
        try:
            time.sleep(0.55)
            res = lab.get("https://api.crossref.org/works/" + quote(doi))
            msg = res.json()["message"]
            if msg["DOI"].lower() != doi.lower():
                raise ValueError(doi)
            dump(
                path,
                {
                    "url": res.url,
                    "doi": doi,
                    "citations": msg["is-referenced-by-count"],
                    "date": res.headers.get("Date"),
                    "title": summary["title"],
                    "paper": "PMC" + uid,
                },
            )
        except (requests.RequestException, ValueError) as exc:
            print(str(exc)[:120], flush=True)
            return None
    r = read(path)
    return r if r["citations"] >= 20 else None


def parse(xml):
    return etree.fromstring(
        xml, etree.XMLParser(resolve_entities=False, no_network=True)
    )


def fetch(row):
    p = row["paper"]
    folder = FRESH / p
    manifest = folder / "manifest.json"
    if manifest.exists():
        return read(manifest)
    try:
        with requests.Session() as s:

            def get(key="", **params):
                res = s.get(lab.PMC_S3_BASE + quote(key), params=params, timeout=35)
                res.raise_for_status()
                return res.content

            listing = parse(get(**{"list-type": 2, "prefix": p + "."}))
            keys = [e.text for e in listing.findall(".//{*}Key")]
            versions = [k for k in keys if re.fullmatch(rf"({p}\.\d+)/\1\.xml", k)]
            if not versions:
                return "no XML"
            key = max(versions, key=lambda k: int(k.split(".")[1].split("/")[0]))
            xml = get("/" + key)
            root = parse(xml)
            if (
                root.get("article-type") != "research-article"
                or root.findtext('front/article-meta/article-id[@pub-id-type="pmcid"]')
                != p
                or root.findtext(
                    'front/article-meta/article-id[@pub-id-type="doi"]', ""
                ).lower()
                != row["doi"].lower()
            ):
                return "type or ID"
            figs = lab.graphics(
                root, [k for k in keys if k.startswith(key.split("/")[0] + "/")]
            )
            if not figs:
                return "no main figures"
            files = {Path(k).name: get("/" + k) for k in figs}
            folder.mkdir(exist_ok=True, parents=True)
            (folder / Path(key).name).write_bytes(xml)
            for name, data in files.items():
                (folder / name).write_bytes(data)
            result = dict(**row, xml=key, graphics=figs)
            dump(manifest, result)
            return result
    except (requests.RequestException, etree.XMLSyntaxError) as exc:
        return str(exc)


def harvest():
    order = discover()
    state = OUT / "harvest.json"
    prior = read(state) if state.exists() else {"papers": {}, "skipped": {}}
    papers, skipped = prior["papers"], prior["skipped"]
    if len(papers) == 100:
        return
    pending = [u for u in order if "PMC" + u not in papers and "PMC" + u not in skipped]
    cached = [u for u in pending if (OUT / "crossref" / ("PMC" + u + ".json")).exists()]
    known = set(cached)
    uncached = [u for u in pending if u not in known]
    batches = [
        ids[i : i + size]
        for ids, size in ((cached, 45), (uncached, 12))
        for i in range(0, len(ids), size)
    ]
    with ThreadPoolExecutor(2) as cr, ThreadPoolExecutor(7) as aws:
        for i, batch_ids in enumerate(batches):
            data = ncbi("esummary", id=",".join(batch_ids))["result"]
            queue = [r for r in cr.map(eligible, [data[u] for u in data["uids"]]) if r]
            while queue and len(papers) < 100:
                batch = queue[: 100 - len(papers)]
                queue = queue[len(batch) :]
                for row, result in zip(batch, aws.map(fetch, batch), strict=True):
                    (papers if isinstance(result, dict) else skipped)[row["paper"]] = (
                        result
                    )
            dump(OUT / "harvest.json", {"papers": papers, "skipped": skipped})
            print(i, len(papers), len(skipped), list(skipped.values())[-1:], flush=True)
            if len(papers) == 100:
                return
    raise RuntimeError("candidate pool exhausted")


def build(files, folder, workers=4):
    """Build a standalone index. IDs increase in input order."""
    start = time.monotonic()
    folder.mkdir(parents=True, exist_ok=True)
    dump(folder / "files.json", [r.__dict__ for r in files])
    with ThreadPoolExecutor(workers) as pool:
        parts = list(pool.map(v2.indexed, [(r, folder / "features") for r in files]))
    sizes = [len(x) for x, d in parts]
    stats = {
        "figures": len(files),
        "papers": len({r.paper for r in files}),
        "descriptors": sum(sizes),
        "textured_figures": sum(n > 0 for n in sizes),
        "textured_papers": len({r.paper for r, n in zip(files, sizes) if n}),
    }
    print(stats, flush=True)
    np.save(folder / "xy.npy", np.vstack([x for x, d in parts]))
    np.save(
        folder / "owner.npy", np.repeat(np.arange(len(files), dtype=np.int32), sizes)
    )
    desc = np.vstack([d for x, d in parts])
    del parts
    np.save(folder / "desc.npy", desc)
    if len(desc):
        # Reflected hyperplane pairs store the two queries canonically with
        # one parity bit. This is equivalent to querying both orientations.
        keys, sig = v2.binary_index(desc, 16)
        np.save(folder / "sig.npy", sig)
        ids = np.arange(len(desc), dtype=np.uint64)

        def sort(k):
            packed = (keys[k].astype(np.uint64) << 32) | ids
            packed.sort()
            np.save(folder / f"post{k}.npy", packed)

        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(sort, range(len(keys))))
    stats["build_sec"] = time.monotonic() - start
    dump(folder / "stats.json", stats)
    return stats


def probe(packed, sig, desc, owner):
    """Probe exact and adjacent keys in a single sorted pass.

    The bit just above parity is the low bit of the larger 12-bit
    projection. Adjacent bins with that bit toggled share a super-bucket.
    Limit exact and combined buckets independently so adding a probe never
    evicts a sparse exact match. Never cross a boundary by wrapping.
    """
    key = np.uint32(packed >> 33)
    ids = np.uint32(packed)
    parity = np.uint8(packed >> 32) & 1

    def sparse(k):
        edges = np.flatnonzero(np.r_[True, k[1:] != k[:-1], True])
        sizes = np.diff(edges)
        return np.repeat(sizes <= 13, sizes)

    exact = sparse(key)
    adjacent = sparse(key >> 1)
    for step in range(1, min(len(key), 13)):
        delta = key[:-step] ^ key[step:]
        at = np.flatnonzero(
            ((delta == 0) & exact[:-step]) | ((delta == 1) & adjacent[:-step])
        )
        if not len(at):
            break
        a, b = ids[at], ids[at + step]
        flip = parity[at] ^ parity[at + step]
        z = sig[b]
        h = np.bitwise_count(sig[a] ^ np.where(flip, (z << 32) | (z >> 32), z))
        keep = (h <= 17) & (owner[a] != owner[b])
        a, b, flip = a[keep], b[keep], flip[keep]
        for lo in range(0, len(a), 32768):
            sl = slice(lo, lo + 32768)
            i, j, f = a[sl], b[sl], flip[sl].astype(bool)
            d = desc[i]
            d[f] = v1.reflected(d[f])
            diff = np.float32(d) - desc[j]
            ok = np.einsum("ij,ij->i", diff, diff) < (255 * 0.285) ** 2
            i, j = i[ok], j[ok]
            yield (
                (np.minimum(i, j).astype(np.uint64) << 32)
                | (np.maximum(i, j).astype(np.uint64) << 1)
                | f[ok]
            )


def query(folder, workers=3):
    start = time.monotonic()
    files = [v1.Raster(**r) for r in read(folder / "files.json")]

    def load(name):
        return np.load(folder / (name + ".npy"), mmap_mode="r")

    xy, desc, owner = map(load, ["xy", "desc", "owner"])
    if not len(desc):
        return [], {
            "matches": 0,
            "candidates": 0,
            "query_sec": time.monotonic() - start,
        }
    sig = load("sig")

    def table(k):
        rows = list(probe(load("post" + str(k)), sig, desc, owner))
        print(
            "table",
            k,
            sum(map(len, rows)),
            round(time.monotonic() - start, 2),
            flush=True,
        )
        return np.concatenate(rows) if rows else np.empty(0, np.uint64)

    with ThreadPoolExecutor(workers) as pool:
        matches = np.unique(np.concatenate(list(pool.map(table, range(16)))))
    a, b = np.uint32(matches >> 32), np.uint32(matches) >> 1
    freq = np.bincount(np.concatenate((a, b)), minlength=len(desc))
    matches = matches[(freq[a] <= 8) & (freq[b] <= 8)]
    jobs = v2.vote(matches, xy, owner, files)
    return jobs, {
        "matches": len(matches),
        "candidates": len(jobs),
        "query_sec": time.monotonic() - start,
    }


def registered(job):
    hits = v2.verify(job)
    for hit in hits:
        path = Path(hit["overlay_path"])
        x, y, w, h = hit["target_box"]
        a, b = [v1.read(r["path"]) for r in hit["papers"]]
        m = np.array(hit["matrix"])
        m[:, 2] -= [x, y]
        warp = cv.warpAffine(a, m, (w, h), flags=cv.INTER_CUBIC)
        target = b[y : y + h, x : x + w]
        iy, ix = np.indices(target.shape)
        checker = np.where((ix // 12 + iy // 12) % 2, warp, target)
        diff = cv.absdiff(warp, target)
        strip = np.hstack([checker, diff])
        scale = min(1320 / strip.shape[1], 400 / h)
        strip = cv.resize(strip, None, fx=scale, fy=scale)
        row = np.full((strip.shape[0] + 38, 1320), 245, np.uint8)
        left = (1320 - strip.shape[1]) // 2
        row[38:, left : left + strip.shape[1]] = strip
        cv.putText(
            row,
            "12 px checkerboard   |   absolute grayscale difference",
            (250, 26),
            cv.FONT_HERSHEY_SIMPLEX,
            0.75,
            0,
            1,
            cv.LINE_AA,
        )
        if not cv.imwrite(
            str(path),
            np.vstack((cv.imread(str(path)), cv.cvtColor(row, cv.COLOR_GRAY2BGR))),
        ):
            raise OSError(path)
    return hits


def scan(folder, output, workers=4):
    files = [v1.Raster(**r) for r in read(folder / "files.json")]
    jobs, stats = query(folder, min(workers, 3))
    print(stats, flush=True)
    start = time.monotonic()
    dump(
        output / "candidates.json",
        [(i, j, f, x.tolist(), y.tolist()) for i, j, f, x, y in jobs],
    )
    todo = [
        (files[i], files[j], f, x, y, folder / "features", output)
        for i, j, f, x, y in jobs
    ]
    with ProcessPoolExecutor(workers) as pool:
        hits = [h for group in pool.map(registered, todo, chunksize=5) for h in group]
    stats.update(registrations=len(hits), verify_sec=time.monotonic() - start)
    dump(output / "registrations.json", hits)
    dump(output / "timing.json", stats)
    return hits


def historical():
    ref = read(Path("data/sweeps/papermill_network_w12/historical.json"))
    return {
        key: [ref["hits"][i] for i in indices] for key, indices in ref["gate"].items()
    }


def recover(hits):
    """Require matching papers, figure hashes and spatial agreement on both sides."""

    def boxes(h):
        return {
            (p["paper"], p["sha"]): np.array(h[key])
            for p, key in zip(h["papers"], ("source_box", "target_box"))
        }

    def matches(ref, h):
        expected, actual = boxes(ref), boxes(h)
        if expected.keys() != actual.keys():
            return False
        for k, (x, y, w, height) in expected.items():
            a, b, c, d = actual[k]
            if not (x <= a + c / 2 <= x + w and y <= b + d / 2 <= y + height):
                return False
        return True

    return {
        k: [[i for i, h in enumerate(hits) if matches(r, h)] for r in refs]
        for k, refs in historical().items()
    }


def metadata(p):
    meta = v1.metadata(v1.Raster(**p))
    if not meta:
        return dict(**p, surnames=[], complete=False)
    root = parse(Path(meta["xml"]).read_bytes())
    authors = root.xpath(
        './front/article-meta/contrib-group/contrib[@contrib-type="author"]'
    )
    surnames = [v1.text(a.find(".//surname")).casefold() for a in authors]
    return dict(
        **p,
        **meta,
        surnames=sorted(set(filter(None, surnames))),
        complete=bool(authors) and all(surnames),
        article_type=root.get("article-type"),
        related=root.xpath(
            "./front/article-meta/related-article/@related-article-type"
        ),
    )


def classify(a, b):
    def names(p):
        return {re.sub(r"[\W_]+", "", s.casefold()) for s in p.get("authors", []) if s}

    surnames = sorted(set(a["surnames"]) & set(b["surnames"]))
    full = sorted(names(a) & names(b))
    if surnames or full:
        status = "partial_or_shared_author"
    elif a["complete"] and b["complete"]:
        status = "zero_author_overlap"
    else:
        status = "unknown"
    notice = any(
        p.get("article_type") in ("correction", "retraction", "erratum", "reprint")
        or re.search(
            r"^(?:publisher |author )?(?:correction|erratum|corrigendum|reprint|retraction)\b",
            p.get("title", ""),
            re.IGNORECASE,
        )
        or set(p.get("related", []))
        & {"corrected-article", "reprinted-article", "retracted-article"}
        for p in (a, b)
    )
    same = bool(a.get("doi")) and a["doi"].casefold() == (b.get("doi") or "").casefold()
    return {
        "author_status": status,
        "shared_surnames": surnames,
        "shared_full_names": full,
        "notice_or_same_doi": notice or same,
    }


def screen():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        known = v1.known_pairs(db)
    hits = read(OUT / "registrations.json")
    for h in hits:
        a, b = h["papers"] = list(map(metadata, h["papers"]))
        h.update(
            classify(a, b),
            previously_logged=tuple(sorted([a["paper"], b["paper"]])) in known,
        )
    dump(OUT / "screen.json", hits)
    dump(OUT / "gate.json", recover(hits))


def audit_inventory():
    """Validate freshness, citation threshold, disk coverage and frozen IDs."""
    files = read(OUT / "files.json")
    fresh = read(OUT / "harvest.json")["papers"]
    pools = read(OUT / "pools.json")
    assert len(fresh) == 100 and not set(fresh).intersection(
        read(OUT / "excluded.json")
    )
    assert len({r["doi"].casefold() for r in fresh.values()}) == 100
    assert all(r["citations"] >= 20 for r in fresh.values())
    assert set(fresh) == {r["paper"] for r in files if FRESH in Path(r["path"]).parents}
    aliases = {(r["paper"], r["sha"]) for r in files}
    assert len(aliases) == len(files)
    for p, row in fresh.items():
        path = FRESH / p
        xml = parse((path / Path(row["xml"]).name).read_bytes())
        assert xml.get("article-type") == "research-article"
        assert xml.findtext('front/article-meta/article-id[@pub-id-type="pmcid"]') == p
        assert all(
            (p, hashlib.sha256((path / Path(k).name).read_bytes()).hexdigest())
            in aliases
            for k in row["graphics"]
        )
    prior = read(Path("data/corpus_cache/papermill_v2_index/manifest.json"))
    old = {(r["paper"], r["sha"]) for shard in prior for r in shard["files"]}
    coverage = {
        "previous": len(old),
        "previous_present": len(old & aliases),
        "missing": sorted(old - aliases),
        "fresh_papers": len(fresh),
        "fresh_raw": sum(len(r["graphics"]) for r in fresh.values()),
        "fresh_unique": sum(r["paper"] in fresh for r in files),
        "min_citations": min(r["citations"] for r in fresh.values()),
        "genes": {
            SEEDS[k]: sum(("PMC" + p) in fresh for p in ids) for k, ids in pools.items()
        },
    }
    dump(OUT / "coverage.json", coverage)
    print(coverage, flush=True)


def replay():
    other = OUT / "replay"
    scan(OUT, other)
    for name in ("candidates.json", "registrations.json"):
        a, b = [
            (folder / name).read_text().replace(str(folder / "overlays/"), "overlays")
            for folder in (OUT, other)
        ]
        assert a == b, name
    hits = read(OUT / "registrations.json")
    for h in hits:
        path = Path(h["overlay_path"])
        assert path.read_bytes() == (other / "overlays" / path.name).read_bytes()
    dump(
        other / "verified.json",
        {
            "identical_candidates": True,
            "identical_registration_data": True,
            "identical_overlays": len(hits),
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=["harvest", "index", "scan", "screen", "replay"]
    )
    stage = parser.parse_args().stage
    if stage == "harvest":
        if not (OUT / "cached.json").exists():
            dump(OUT / "cached.json", [r.__dict__ for r in inventory()])
        harvest()
    elif stage == "index":
        prepare("inventory")
        files = [v1.Raster(**r) for r in read(OUT / "inventory.json")]
        build(files, OUT)
        audit_inventory()
    elif stage == "scan":
        scan(OUT, OUT)
        screen()
    elif stage == "screen":
        screen()
    else:
        replay()


if __name__ == "__main__":
    main()
