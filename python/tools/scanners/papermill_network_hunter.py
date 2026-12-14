"""Wave 12 discovery, incremental v2 retrieval and review-only graph analysis.

Run from the project root as a module. Only adjudicated observations belong
in the graph. Byline matches describe strings, not identity or intent.
"""

import argparse
import fcntl
import hashlib
import json
import re
import shutil
import sqlite3
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from itertools import zip_longest
from pathlib import Path
from urllib.parse import quote

import numpy as np
import requests
from lxml import etree

from tools.scanners import lab_image_reuse_scanner as lab
from tools.scanners import papermill_image_index_v2_scanner as v2

v1 = v2.v1
OUT = Path("data/sweeps/papermill_network_w12")
INDEX = Path("data/corpus_cache/papermill_v2_index")
SEEDS = ("30487160", "31832017")


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def read(path):
    return json.loads(path.read_bytes())


def ncbi(endpoint, **args):
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + endpoint + ".fcgi"
    args.update(retmode="json")
    path = (
        OUT
        / "ncbi"
        / (
            hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()
            + ".json"
        )
    )
    if not path.exists():
        for delay in (1, 3, 8, 20):
            time.sleep(0.4)
            try:
                response = requests.get(url, params=args, timeout=35)
                response.raise_for_status()
                data = response.json()
                if "error" in data:
                    raise ValueError(data["error"])
                save(path, {"url": response.url, "data": data})
                break
            except (ValueError, requests.RequestException) as e:
                if delay == 20:
                    raise
                print(str(e)[:130], flush=True)
                time.sleep(delay)
    return read(path)["data"]


def search(term):
    result = ncbi(
        "esearch", db="pmc", term=f"({term}) AND open access[filter]", retmax=9999
    )["esearchresult"]
    if "errorlist" in result:
        print(result["errorlist"])
    return ["PMC" + p for p in result["idlist"]]


def similar(pmid):
    links = ncbi(
        "elink", dbfrom="pubmed", db="pubmed", linkname="pubmed_pubmed", id=pmid
    )["linksets"][0]["linksetdbs"][0]["links"]
    ids = []
    for start in range(0, len(links), 90):
        linked = ncbi(
            "elink",
            dbfrom="pubmed",
            db="pmc",
            linkname="pubmed_pmc",
            id=",".join(links[start : start + 90]),
        )
        for group in linked["linksets"][0].get("linksetdbs", []):
            ids.extend(group["links"])
    return [
        p
        for i in range(0, len(ids), 70)
        for p in search(" OR ".join(x + "[uid]" for x in ids[i : i + 70]))
    ]


def discover():
    path = OUT / "excluded.json"
    if not path.exists():
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            seen = {
                p
                for (p,) in db.execute(
                    "select pmcid from mission_queue union select pmcid from papers union select paper_id from scanner_hits union select paper_id from findings"
                )
                if p
            }
        seen.update(
            m[0]
            for f in Path("data").rglob("*")
            if OUT not in f.parents and (m := v1.PMCID.search(f.name))
        )
        save(path, sorted(seen))
    seen = set(read(path))
    assay = '(Transwell OR migration OR invasion OR immunohistochemistry OR "colony formation") AND (cancer OR carcinoma OR tumor)'
    template = '(lncRNA OR miRNA OR microRNA OR "long noncoding RNA") AND Transwell'
    sources = {}
    for pmid in SEEDS:
        sources["similar-" + pmid] = similar(pmid)
    for journal, year in [("Biosci Rep", 2018), ("Cancer Cell Int", 2019)]:
        q = f'"{journal}"[jour] AND {year - 1}:{year + 1}[dp] AND {assay}'
        sources[journal] = search(q + " AND " + template) + search(q)
    for school, authors in [
        ("China Three Gorges University", ["Zhang Jun", "Li Wenqi"]),
        ("Jinzhou Medical University", ["Zhang Qian", "Zheng Jindan", "Liu Lili"]),
    ]:
        names = " OR ".join(f'"{a}"[au]' for a in authors)
        aff = f'"{school}"[ad]'
        sources[school] = (
            search(f"{aff} AND ({names})")
            + search(f"{aff} AND {assay} AND {template}")
            + search(f"{aff} AND {assay}")
            + search(aff)
        )
    pools = {
        k: list(dict.fromkeys(p for p in ids if p not in seen))
        for k, ids in sources.items()
    }
    save(OUT / "pools.json", pools)
    print({k: len(x) for k, x in pools.items()}, flush=True)
    return list(
        dict.fromkeys(p for group in zip_longest(*pools.values()) for p in group if p)
    )


def fetch(p):
    folder = OUT / "papers" / p
    manifest = folder / "manifest.json"
    if manifest.exists():
        return read(manifest)
    try:
        with requests.Session() as s:

            def get(key="", **params):
                for attempt in range(4):
                    response = s.get(
                        lab.PMC_S3_BASE + quote(key), params=params, timeout=30
                    )
                    if response.status_code not in (429, 500, 502, 503, 504):
                        break
                    time.sleep(2**attempt)
                response.raise_for_status()
                return response.content

            listing = etree.fromstring(get(**{"list-type": 2, "prefix": p + "."}))
            if listing.findtext("{*}IsTruncated") == "true":
                return "truncated"
            keys = [e.text for e in listing.findall(".//{*}Key")]
            versions = [k for k in keys if re.fullmatch(rf"({p}\.\d+)/\1\.xml", k)]
            if not versions:
                return "no JATS"
            key = max(versions, key=lambda k: int(k.split(".")[1].split("/")[0]))
            xml = get("/" + key)
            root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False))
            if root.get("article-type") != "research-article":
                return "non-research"
            if (
                root.findtext('front/article-meta/article-id[@pub-id-type="pmcid"]')
                != p
            ):
                return "id mismatch"
            figs = lab.graphics(
                root, [k for k in keys if k.startswith(key.split("/")[0] + "/")]
            )
            if not figs:
                return "no figures"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / Path(key).name).write_bytes(xml)
            files = []
            for k in figs:
                path = folder / Path(k).name
                if not path.exists():
                    path.write_bytes(get("/" + k))
                files.append(
                    {
                        "paper": p,
                        "path": str(path),
                        "sha": hashlib.sha256(path.read_bytes()).hexdigest(),
                    }
                )
            meta = v1.metadata(v1.Raster(**files[0]))
            meta.pop("figures")
            result = dict(**meta, files=files, labels=figs)
            save(manifest, result)
            return result
    except (requests.RequestException, etree.XMLSyntaxError) as ex:
        return str(ex)


def harvest(limit=250):
    order = discover()
    pools = read(OUT / "pools.json")
    papers = {}
    skips = {}
    with ThreadPoolExecutor(10) as pool:
        while len(papers) < limit and order:
            n = min(20, limit - len(papers))
            batch, order = order[:n], order[n:]
            for p, r in zip(batch, pool.map(fetch, batch)):
                if isinstance(r, str):
                    skips[p] = r
                else:
                    papers[p] = dict(
                        sources=[k for k, ids in pools.items() if p in ids], **r
                    )
            save(OUT / "harvest.json", {"papers": papers, "skips": skips})
            print(len(papers), len(skips), list(skips.values())[-1:], flush=True)
            if not papers and len(skips) >= 20:
                raise RuntimeError("check download errors")
    save(OUT / "inventory.json", [f for r in papers.values() for f in r["files"]])


TABLES = 16


# Separate v2.binary_index training from coding so later batches use
# exactly the initial whitening and reflected projections.
def train(descriptors, tables=TABLES):
    rng = np.random.default_rng(112)
    sample = np.float32(descriptors[:: max(1, len(descriptors) // 50000)])
    sample = np.vstack((sample, v1.reflected(sample)))
    mean = sample.mean(0)
    # Partial whitening reduces collisions between common gradient directions.
    vals, basis = np.linalg.eigh(np.cov(sample.T))
    weights = (basis * (vals + 12) ** -0.32) @ basis.T
    plane = np.float32(weights @ rng.standard_normal((128, 12 * tables + 32)))
    perm = v1.reflected(np.arange(128))[0]
    paired = np.ascontiguousarray(np.hstack((plane, plane[perm])))
    return mean, paired


def encode(descriptors, mean, paired, tables=TABLES):
    keys = np.empty((tables, len(descriptors)), np.uint32)
    signature = np.empty(len(descriptors), np.uint64)
    for lo in range(0, len(descriptors), 32768):
        sl = slice(lo, lo + 32768)
        z = (np.float32(descriptors[sl]) - mean) @ paired > 0
        a, b = np.split(z, 2, axis=1)
        signature[sl] = (
            np.packbits(np.hstack((a[:, -32:], b[:, -32:])), axis=1)
            .view("uint64")
            .ravel()
        )

        def blocks(bits):
            packed = (
                np.packbits(bits[:, :-32], axis=1)
                .reshape(-1, tables // 2, 3)
                .astype(np.uint32)
            )
            x, y, w = packed.transpose(2, 0, 1)
            return np.stack(((x << 4) | (y >> 4), ((y & 15) << 8) | w), axis=2).reshape(
                -1, tables
            )

        u, w = blocks(a), blocks(b)
        keys[:, sl] = ((np.minimum(u, w) << 13) | (np.maximum(u, w) << 1) | (u > w)).T
    return keys, signature


def rasters(path):
    return [v1.Raster(**r) for r in read(path)]


def baseline():
    return rasters(v2.OUT / "inventory.json") + rasters(v2.OUT / "late.json")


class Index:
    """Append-only arrays, immutable sorted posting runs, atomic manifest.

    Each descriptor ID indexes the same row in all four arrays. A writer
    resumes at the published length even after an interrupted append.
    """

    def __init__(self, path=INDEX):
        self.path = path
        self.features = path / "features"
        self.features.mkdir(parents=True, exist_ok=True)
        self.manifest = path / "manifest.json"
        self.reload()

    def reload(self):
        self.runs = read(self.manifest) if self.manifest.exists() else []
        self.files = [v1.Raster(**f) for r in self.runs for f in r["files"]]
        self.n = sum(r["descriptors"] for r in self.runs)

    def append(self, files, workers=4, cache=None):
        with (self.path / "writer").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.reload()
            seen = {(r.paper, r.sha) for r in self.files}
            batch = []
            start = time.monotonic()
            for r in files:
                if (r.paper, r.sha) in seen:
                    continue
                if hashlib.sha256(Path(r.path).read_bytes()).hexdigest() != r.sha:
                    raise ValueError(r.path)
                seen.add((r.paper, r.sha))
                batch.append(r)
                target = self.features / (r.sha + ".npz")
                if cache and not target.exists() and (cache / target.name).exists():
                    shutil.copyfile(cache / target.name, target)
            if not batch:
                return None
            prep = v2.prepare(batch, self.features, workers)
            mark = time.monotonic()
            with ThreadPoolExecutor(workers) as pool:
                pairs = list(pool.map(v2.indexed, [(r, self.features) for r in batch]))
            sizes = [len(x) for x, d in pairs]
            xy, desc = map(np.vstack, zip(*pairs))
            del pairs
            owner = np.repeat(
                np.arange(len(self.files), len(self.files) + len(batch), dtype="i4"),
                sizes,
            )
            if self.n + len(desc) >= 2**31:
                raise OverflowError("v2 descriptor id limit")
            if len(desc):
                model = self.path / "planes.npz"
                if not self.n:
                    mean, paired = train(desc)
                    np.savez(model, mean=mean, paired=paired)
                with np.load(model) as params:
                    keys, sig = encode(desc, params["mean"], params["paired"])
                for name, data in [
                    ("xy", xy),
                    ("desc", desc),
                    ("owner", owner),
                    ("sig", sig),
                ]:
                    path = self.path / name
                    with path.open("r+b" if path.exists() else "wb") as f:
                        f.seek(self.n * data[0].nbytes)
                        data.tofile(f)

                def write(k):
                    packed = (keys[k].astype("uint64") << 32) | np.arange(
                        self.n, self.n + len(desc), dtype="uint64"
                    )
                    packed.sort()
                    np.save(self.path / f"{len(self.runs)}-{k}.npy", packed)

                with ThreadPoolExecutor(workers) as pool:
                    list(pool.map(write, range(TABLES)))
            run = {
                "files": [r.__dict__ for r in batch],
                "descriptors": len(desc),
                "textured": sum(bool(x) for x in sizes),
                "preparation": prep,
                "index_sec": time.monotonic() - mark,
                "total_sec": time.monotonic() - start,
            }
            save(self.manifest, self.runs + [run])
            self.reload()
            return len(self.runs) - 1

    def stats(self):
        return {
            "papers": len({f.paper for f in self.files}),
            "figures": len(self.files),
            "descriptors": self.n,
            "runs": [{k: v for k, v in r.items() if k != "files"} for r in self.runs],
        }

    def query(self, run, workers=4):
        """Probe one run against every run, including itself, once per pair."""
        if not 0 <= run < len(self.runs):
            raise ValueError("select a committed run")
        if not self.runs[run]["descriptors"]:
            return []

        def array(name, dtype, width=1):
            shape = (self.n, width) if width > 1 else (self.n,)
            return np.memmap(self.path / name, dtype, mode="r", shape=shape)

        xy = array("xy", "f4", 4)
        desc = array("desc", "u1", 128)
        owner = array("owner", "i4")
        sig = array("sig", "u8")

        def table(k):
            shards = {
                i: np.load(self.path / f"{i}-{k}.npy", mmap_mode="r")
                for i, r in enumerate(self.runs)
                if r["descriptors"]
            }
            return probe(shards, run, sig, desc, owner)

        with ThreadPoolExecutor(workers) as pool:
            matches = np.unique(np.concatenate(list(pool.map(table, range(TABLES)))))
        # As in v2, discard descriptor hubs, here across the queried pairs.
        a, b = np.uint32(matches >> 32), np.uint32(matches) >> 1
        freq = np.bincount(np.concatenate((a, b)), minlength=self.n)
        return v2.vote(matches[(freq[a] <= 8) & (freq[b] <= 8)], xy, owner, self.files)

    def screen(self, run, directory, workers=4):
        start = time.monotonic()
        candidates = self.query(run, workers)
        elapsed = time.monotonic() - start
        print("query", len(candidates), elapsed, flush=True)
        save(
            directory / "candidates.json",
            [[i, j, f, x.tolist(), y.tolist()] for i, j, f, x, y in candidates],
        )
        hits = verify(self, candidates, directory, workers)
        stats = self.stats()
        stats.update(
            run=run,
            candidates=len(candidates),
            query_sec=elapsed,
            registered=len(hits),
            elapsed=time.monotonic() - start,
        )
        result = v1.enrich({"stats": stats, "hits": hits})
        with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
            known = v1.known_pairs(db)
        for h in hits:
            h["previously_logged"] = (
                tuple(sorted(r["paper"] for r in h["papers"])) in known
            )
        save(directory / "screen.json", result)
        return result


def verify(index, candidates, directory, workers):
    jobs = [
        (index.files[i], index.files[j], f, x, y, index.features, directory)
        for i, j, f, x, y in candidates
    ]
    with ProcessPoolExecutor(workers) as pool:
        return [h for batch in pool.map(v2.verify, jobs, chunksize=4) for h in batch]


def probe(shards, run, sig, desc, owner):
    """Sorted packed keys carry one parity bit and a global 32-bit row.
    Count the complete bucket before expanding only query-touching pairs.
    """
    result = [np.empty(0, "u8")]
    q = shards[run]
    for start in range(0, len(q), 262144):
        rows = q[start : start + 262144]
        groups = (rows >> 33) << 33
        bounds = []
        sizes = np.zeros(len(rows), dtype="i8")
        for i, s in shards.items():
            lo = s.searchsorted(groups)
            count = s.searchsorted(groups + (1 << 33)) - lo
            sizes += count
            bounds.append((i, s, lo, count))
        for i, s, lo, count in bounds:
            count[sizes > 13] = 0
            pos = np.repeat(np.arange(len(rows)), count)
            if not len(pos):
                continue
            offsets = np.arange(len(pos)) + (lo + count - count.cumsum())[pos]
            u, v = rows[pos], s[offsets]
            a, b = np.uint32(u), np.uint32(v)
            keep = owner[a] != owner[b]
            if i == run:
                keep &= a < b
            flip = ((u[keep] ^ v[keep]) >> 32) & 1
            a, b = a[keep], b[keep]
            other = sig[b]
            good = (
                np.bitwise_count(
                    sig[a] ^ np.where(flip, (other << 32) | (other >> 32), other)
                )
                <= 17
            )
            a, b, flip = a[good], b[good], flip[good].astype(bool)
            for low in range(0, len(a), 32768):
                sl = slice(low, low + 32768)
                l, r, f = a[sl], b[sl], flip[sl]
                d = desc[l]
                d[f] = v1.reflected(d[f])
                diff = np.float32(d) - desc[r]
                ok = np.einsum("ij,ij->i", diff, diff) < (255 * 0.285) ** 2
                result.append(
                    (np.minimum(l, r)[ok].astype("u8") << 32)
                    | (np.maximum(l, r)[ok].astype("u8") << 1)
                    | f[ok]
                )
    return np.concatenate(result)


def components(edges, papers):
    """Keep each reviewed field as a separate observation on its paper pair."""
    graph = defaultdict(set)
    reported = {}
    for edge in edges:
        a, b = edge["pmcid_A"], edge["pmcid_B"]
        if a == b:
            raise ValueError("within-paper record")
        if edge.get("author_overlap") is not None:
            key = tuple(sorted((a, b)))
            count = edge["author_overlap"]
            if reported.setdefault(key, count) != count:
                raise ValueError(f"conflicting overlap for {key}")
        graph[a].add(b)
        graph[b].add(a)
    remaining = set(graph)
    result = []
    while remaining:
        pending = [min(remaining)]
        component = set()
        while pending:
            a = pending.pop()
            if a in component:
                continue
            component.add(a)
            pending.extend(graph[a] - component)
        remaining -= component
        ids = sorted(component)

        def matrix(field, ids=ids):
            def cell(a, b):
                x, y = papers.get(a, {}), papers.get(b, {})
                if field == "authors":
                    overlap = v1.relationship(x, y)["author_overlap"]
                    given = reported.get(tuple(sorted((a, b))), overlap)
                    if overlap is not None and given != overlap:
                        raise ValueError(f"bylines disagree for {a}, {b}")
                    return given
                if not x.get(field) or not y.get(field):
                    return None
                return str(x[field]) == str(y[field])

            return [[cell(a, b) for b in ids] for a in ids]

        observations = [e for e in edges if e["pmcid_A"] in component]
        result.append(
            {
                "papers": ids,
                "author_overlap": matrix("authors"),
                "same_journal": matrix("journal"),
                "same_year": matrix("year"),
                "observations": observations,
            }
        )
    return result


def historical():
    """Import reviewed fields only, in source/target order of the v2 overlays."""
    hits = read(v2.OUT / "screen.json")["hits"]
    labels = {
        "260": ["4D HCT-15 invasion", "1G ShRNA"],
        "261": ["6a U87 control", "4A U87 control"],
        "270": ["1H MKN28 invasion", "2I Mock invasion"],
        "306": ["1H MKN28 invasion", "2J Mock invasion"],
        "348": ["1g U251 PABPC1(-)NC", "6b U87 Agomir-627 + NR2C2(+)"],
        "349": ["6F JCPyV Ki-67", "5E PTEN Ki-67"],
    }
    edges = []
    papers = {}

    def add(ref, h, panel_labels, ncc, margin):
        a, b = [p["paper"] for p in h["papers"]]
        for p in h["papers"]:
            papers[p["paper"]] = {
                k: p[k]
                for k in (
                    "authors",
                    "journal",
                    "year",
                    "title",
                    "doi",
                    "xml",
                    "institutions",
                )
            }
        edges.append(
            {
                "reference": ref,
                "pmcid_A": a,
                "pmcid_B": b,
                "panel_labels": panel_labels,
                "author_overlap": h["author_overlap"],
                "classification": h["classification"],
                "measurement": "independent crop" if ref == "425" else "v2 affine",
                "figures": [p.get("figures", []) for p in h["papers"]],
                "ncc": ncc,
                "margin": margin,
                "overlay_path": h["overlay_path"],
            }
        )

    for ref, indices in read(v2.OUT / "gate.json")["live"].items():
        h = hits[indices[0]]
        add(ref, h, labels[ref], h["ncc"], h["delta"])
    for r in read(v2.OUT / "independent.json"):
        add(
            "425",
            hits[r["index"]],
            [r["source_label"], r["target_label"]],
            r["ncc"],
            r["margin"],
        )
    return edges, papers


def graph_report(directory, edges, papers):
    """Export overlap matrices and a local overlay gallery."""
    import html
    import os

    clusters = components(edges, papers)
    save(directory / "clusters.json", {"metadata": papers, "clusters": clusters})
    body = ['<!doctype html><meta charset="utf-8"><title>Reviewed fields</title>']
    for c in clusters:
        body.append("<h2>" + html.escape(" · ".join(c["papers"])) + "</h2>")
        for e in c["observations"]:
            path = html.escape(
                os.path.relpath(e["overlay_path"], directory), quote=True
            )
            title = html.escape(" / ".join(e["panel_labels"]))
            body.append(
                f'<p>{title} · NCC {e["ncc"]:.4f} · margin {e["margin"]:.4f}</p><img loading="lazy" style="max-width:100%" alt="{title}" src="{path}">'
            )
    (directory / "clusters.html").write_text("\n".join(body))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["harvest", "base", "append", "query", "graph"]
    )
    parser.add_argument("--index", type=Path, default=INDEX)
    parser.add_argument("--inventory", type=Path, default=OUT / "inventory.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--run", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--reviewed",
        type=Path,
        help="JSON with edges and papers to add to historical review",
    )
    args = parser.parse_args()
    if args.action == "harvest":
        return harvest()
    if args.action == "graph":
        edges, papers = historical()
        if args.reviewed:
            extra = read(args.reviewed)
            edges.extend(extra["edges"])
            papers.update(extra["papers"])
        return graph_report(args.output or OUT, edges, papers)
    index = Index(args.index)
    if args.action == "query":
        with (index.path / "writer").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            index.reload()
        run = args.run if args.run is not None else len(index.runs) - 1
        if not 0 <= run < len(index.runs):
            parser.error("select a committed run")
        output = args.output or OUT / "runs" / str(time.time_ns())
        print(output, index.screen(run, output, args.workers)["stats"])
    else:
        if args.action == "base":
            run = index.append(baseline(), args.workers, v2.OUT / "features")
        else:
            run = index.append(rasters(args.inventory), args.workers)
        print("added run", run, index.stats())


if __name__ == "__main__":
    main()
