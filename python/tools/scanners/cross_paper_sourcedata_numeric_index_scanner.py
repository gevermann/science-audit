"""Cross-paper source data. See the sweep README for reproducible commands.
Streaming ZIP + Expat with ElementTree for OOXML relationship tables.
Only the parent process combines immutable per-workbook posting lists.
"""

import csv
import ctypes as ct
import json
import os
import posixpath
import re
import shutil
import struct
import subprocess
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from multiprocessing import Pool
from pathlib import Path
from xml.etree import ElementTree as ET

OUT = (
    Path(__file__).resolve().parents[2] / "data/sweeps/cross_paper_sourcedata_index_w28"
)


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, sort_keys=True, indent=1))
    tmp.replace(path)


def build():
    src = OUT / "engine.cpp"
    lib = OUT / "engine.so"
    if not lib.exists() or src.stat().st_mtime_ns > lib.stat().st_mtime_ns:
        tmp = lib.with_suffix(f".{os.getpid()}.tmp")
        subprocess.run(
            ["g++", "-O3", "-shared", "-fPIC", str(src), "-lexpat", "-o", str(tmp)],
            check=True,
        )
        tmp.replace(lib)
    return lib


@cache
def engine():
    e = ct.CDLL(str(build()))
    p, s, i = ct.c_void_p, ct.c_char_p, ct.c_int
    for name, args, res in [
        ("create", [s, i], p),
        ("begin_sheet", [p, i, s], None),
        ("field", [p, i, i, s], None),
        ("numeric_row", [p, i, i, p, i], None),
        ("parse", [p, s, i], i),
        ("close_book", [p, p], None),
    ]:
        fn = getattr(e, name)
        fn.argtypes = args
        fn.restype = res
    return e


def props(z):
    if "docProps/core.xml" not in z.namelist():
        return {}
    root = ET.fromstring(z.read("docProps/core.xml"))
    return {
        n.tag.split("}")[-1]: n.text
        for n in root
        if n.text
        and n.tag.split("}")[-1] in ("creator", "lastModifiedBy", "created", "modified")
    }


def sheets(z):
    rel = {
        e.get("Id"): posixpath.normpath(posixpath.join("xl", e.get("Target"))).lstrip(
            "/"
        )
        for e in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        if e.get("Type", "").endswith("/worksheet")
    }
    for n in ET.fromstring(z.read("xl/workbook.xml")).findall(".//{*}sheet"):
        k = next(v for a, v in n.attrib.items() if a.endswith("}id"))
        if k in rel:
            yield n.get("name"), rel[k]


def rows(path, fmt):
    if fmt == "xls":
        import xlrd

        with xlrd.open_workbook(str(path), on_demand=True) as wb:
            for i, name in enumerate(wb.sheet_names()):
                ws = wb.sheet_by_index(i)
                yield name, (ws.row_values(j) for j in range(ws.nrows))
                wb.unload_sheet(i)
    elif fmt == "xlsx":
        import openpyxl

        with path.open("rb") as f:
            wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
            try:
                for ws in wb.worksheets:
                    ws.reset_dimensions()
                    yield ws.title, ws.values
            finally:
                wb.close()
    else:
        csv.field_size_limit(16 << 20)
        with path.open("rb") as f:
            b = f.read(16384)
        enc = "utf-16" if b.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        sample = b.decode(enc, errors="replace")
        sep = max([",", "\t", ";"], key=sample.count)
        with path.open(encoding=enc, errors="replace", newline="") as f:
            yield path.stem, csv.reader(f, delimiter=sep)


def extract(path, book, dst, slow=False):
    e = engine()
    ctx = e.create(os.fsencode(dst), book)
    if not ctx:
        raise OSError(dst)
    names = []
    meta = {}
    fmt = None
    counts = (ct.c_uint64 * 4)()
    try:
        with path.open("rb") as f:
            magic = f.read(8)
        fmt = (
            "xlsx"
            if magic.startswith(b"PK")
            else "xls"
            if magic.startswith(
                (b"\xd0\xcf", b"\x09\x00", b"\x09\x02", b"\x09\x04", b"\x09\x08")
            )
            else "text"
        )
        if (
            fmt == "xlsx"
            and path.suffix.lower() in (".csv", ".tsv")
            and "xl/workbook.xml" not in zipfile.ZipFile(path).namelist()
        ):
            # Large gene-by-cell matrices sometimes arrive as a ZIP with a .csv suffix.
            import numpy as np

            fmt = "zipped-text"
            with zipfile.ZipFile(path) as z:
                for name in z.namelist():
                    if name.startswith("__MACOSX") or not name.lower().endswith(
                        (".csv", ".tsv")
                    ):
                        continue
                    e.begin_sheet(ctx, len(names), name.encode())
                    names.append(name)
                    sep = "," if name.lower().endswith(".csv") else "\t"
                    with z.open(name) as f:
                        for r, line in enumerate(f, 1):
                            label, _, tail = line.partition(sep.encode())
                            if (
                                tail
                                and not re.search(rb"[^0-9eE.,+\-\r\n\t]", tail)
                                and (sep + sep).encode() not in tail
                            ):
                                a = np.fromstring(tail, sep=sep)
                                if a.size == tail.count(sep.encode()) + 1:
                                    e.field(ctx, r, 1, label.strip(b'"'))
                                    e.numeric_row(ctx, r, 2, a.ctypes.data, a.size)
                                    continue
                            for c, t in enumerate(
                                next(
                                    csv.reader(
                                        [line.decode(errors="replace")], delimiter=sep
                                    )
                                ),
                                1,
                            ):
                                if t:
                                    e.field(ctx, r, c, t.encode())
            if not names:
                raise ValueError("missing delimited file")
        elif fmt == "xlsx" and not slow:
            with zipfile.ZipFile(path) as z:
                meta = props(z)

                def stream(index, name, member):
                    e.begin_sheet(ctx, index, name.encode())
                    with z.open(member) as f:
                        while True:
                            part = f.read(1 << 19)
                            if not e.parse(ctx, part, len(part)):
                                raise ValueError(f"Invalid XML in {member}")
                            if not part:
                                break

                if "xl/sharedStrings.xml" in z.namelist():
                    stream(-1, "", "xl/sharedStrings.xml")
                for name, member in sheets(z):
                    stream(len(names), name, member)
                    names.append(name)
                if not names:
                    raise ValueError("No worksheets")
        else:
            for name, table in rows(path, fmt):
                e.begin_sheet(ctx, len(names), name.encode())
                names.append(name)
                for r, row in enumerate(table, 1):
                    for c, value in enumerate(row, 1):
                        if value is not None and value != "":
                            e.field(ctx, r, c, str(value).strip().encode())
    except Exception:
        e.close_book(ctx, None)
        if fmt == "xlsx" and not slow:
            return extract(path, book, dst, True)
        raise
    e.close_book(ctx, counts)
    if dst.stat().st_size != 24 * counts[3]:
        raise OSError("short write")
    return {
        "sheets": names,
        "props": meta,
        "cells": counts[0],
        "series": counts[1],
        "blocks": counts[2],
        "postings": counts[3],
        "parser": "openpyxl" if slow else fmt,
    }


def dense_matrix(book, dst, workers=5):
    """Read a complete gene-by-cell table with an independently checked ZIP32 size.
    The uncompressed size in the original central directory wrapped at 2**32.
    The CRC is verified by ZipExtFile as it streams the corrected member.
    """
    spec = book["matrix"]
    exe = dst.with_suffix(".matrix")
    subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-fopenmp",
            "-O3",
            OUT / "matrix.cpp",
            "-lexpat",
            "-o",
            exe,
        ],
        check=True,
    )
    nr, nc = spec["rows"], spec["columns"]
    args = [exe, str(nr), str(nc), str(book["book"]), str(workers), dst]
    with zipfile.ZipFile(book["path"]) as z:
        info = z.infolist()[0]
        if info.CRC != spec["crc"] or info.file_size != spec["size"] % 2**32:
            raise ValueError("matrix member mismatch")
        info.file_size = spec["size"]
        with (
            z.open(info) as f,
            subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE
            ) as proc,
        ):
            shutil.copyfileobj(f, proc.stdin, 1 << 20)
            proc.stdin.close()
            lines = proc.stdout.read().splitlines()
            if proc.wait() or len(lines) != workers:
                raise ValueError("incomplete matrix")
    stats = [list(map(int, line.split())) for line in lines]
    series, blocks, postings = [sum(row[i] for row in stats) for i in (1, 2, 3)]
    with dst.open("wb") as out:
        for k in range(workers):
            part = Path(f"{dst}.{k}")
            with part.open("rb") as f:
                shutil.copyfileobj(f, out, 1 << 20)
            part.unlink()
    if dst.stat().st_size != 24 * postings:
        raise OSError("incomplete matrix postings")
    Path(f"{dst}.data").unlink()
    exe.unlink()
    return {
        "sheets": [info.filename],
        "parser": "zip32-matrix",
        "cells": nr * nc,
        "series": series,
        "blocks": blocks,
        "postings": postings,
        "props": {},
    }


def job(args):
    b, d = args
    i = b["book"]
    dst = d / f"{i}.bin"
    receipt = d / f"{i}.json"
    if receipt.exists() and dst.exists():
        a = json.loads(receipt.read_text())
        if a["sha"] == b["sha"] and dst.stat().st_size == 24 * a["postings"]:
            return a
    tmp = dst.with_suffix(".part")
    try:
        a = dense_matrix(b, tmp) if "matrix" in b else extract(Path(b["path"]), i, tmp)
        a.update(book=i, sha=b["sha"])
        tmp.replace(dst)
        save(receipt, a)
        return a
    except Exception as ex:  # noqa: BLE001 - report malformed third-party input per file
        tmp.unlink(missing_ok=True)
        return {"book": i, "error": repr(ex)}


def index(books, d, workers):
    if len(books) > 65535:
        raise ValueError("book index overflow")
    build()
    d.mkdir(exist_ok=True, parents=True)
    start = time.monotonic()
    report = []
    with Pool(workers, maxtasksperchild=100) as pool:
        for a in pool.imap_unordered(job, ((b, d) for b in books)):
            report.append(a)
            if "error" in a:
                print(a, flush=True)
            if len(report) % 250 == 0:
                print(len(report), round(time.monotonic() - start, 2), flush=True)
    report.sort(key=lambda x: x["book"])
    save(d / "report.json", report)
    print(
        {
            k: sum(a.get(k, 0) for a in report)
            for k in ["cells", "series", "blocks", "postings"]
        },
        len(report),
        time.monotonic() - start,
        flush=True,
    )
    return report


RECORD = struct.Struct("=QIIHHHcc")


def reduce_index(books, d, workers=4):
    """Partition by high hash bits. Sorting within a bucket gives deterministic runs."""
    exe = OUT / "reduce"
    source = OUT / "reduce.cpp"
    if not exe.exists() or source.stat().st_mtime_ns > exe.stat().st_mtime_ns:
        tmp = OUT / f"reduce-{os.getpid()}"
        subprocess.run(["g++", "-O3", str(source), "-o", str(tmp)], check=True)
        tmp.replace(exe)
    ids = d / "pmcs"
    assert all(b["book"] == i for i, b in enumerate(books))
    ids.write_bytes(b"".join(struct.pack("=I", int(b["pmcid"][3:])) for b in books))
    paths = []
    for b in books:
        receipt = d / f"{b['book']}.json"
        if not receipt.exists():
            continue
        rec = json.loads(receipt.read_text())
        file = d / f"{b['book']}.bin"
        if rec["sha"] != b["sha"] or file.stat().st_size != 24 * rec["postings"]:
            raise ValueError(f"Stale postings: {file}")
        paths.append(str(file) + "\n")
    paths = "".join(paths)
    subprocess.run([exe, "-1", d], input=paths.encode(), check=True)

    def part(k):
        file = d / f"{k}.idx"
        with file.open("rb") as f, (d / f"{k}.matches").open("wb") as out:
            subprocess.run([exe, str(k), ids], stdin=f, stdout=out, check=True)
        file.unlink()

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(part, range(128)))
    return aggregate(d)


def aggregate(d):
    groups = {}
    for k in range(128):
        with (d / f"{k}.matches").open("rb") as f:
            while raw := f.read(48 * 32768):
                stream = RECORD.iter_unpack(raw)
                for a, b in zip(stream, stream, strict=True):
                    pair = a[5], b[5]
                    stats = groups.setdefault(
                        pair, {"counts": Counter(), "examples": {}}
                    )
                    kind = a[6].decode()
                    stats["counts"][kind] += 1
                    prev = stats["examples"].get(kind)
                    if prev and prev[0]["length"] >= a[2]:
                        continue
                    stats["examples"][kind] = [
                        {
                            "key": str(x[0]),
                            "row": x[1],
                            "length": x[2],
                            "col": x[3],
                            "sheet": x[4],
                            "book": x[5],
                            "direction": x[7].decode(),
                        }
                        for x in [a, b]
                    ]
    out = [dict(pair=k, **v) for k, v in sorted(groups.items())]
    save(d / "pairs.json", out)
    return out


ACCESSION = re.compile(
    r"\b(?:GSE\d+|GSM\d+|SR[APRX]\d+|PRJ(?:NA|EB|DB)\d+|phs\d+|E-MTAB-\d+|TCGA(?:-[A-Z0-9]{2,8})?|SEA[- ]?AD|Schaefer[ -]?200|GSA[- ]?human|CR[AP]\d+|UKBB|UK Biobank|GTEx|ENCODE|dbGaP)\b",
    re.IGNORECASE,
)


def plain(n):
    return " ".join("".join(n.itertext()).split()) if n is not None else ""


def metadata(raw):
    root = ET.fromstring(raw)
    m = root.find(".//article-meta")
    if m is None:
        raise ValueError("no article metadata")
    ids = {a.get("pub-id-type"): plain(a).lower() for a in m.findall("article-id")}
    authors = sorted(
        {
            plain(x).casefold()
            for x in m.findall('.//contrib[@contrib-type="author"]/name')
            if plain(x)
        }
    )
    refs = {plain(x).lower() for x in root.findall(".//ref//pub-id")}
    refs.update(
        x.lower()
        for x in re.findall(
            r"PMC\d+|10\.\d{4,9}/[\w./-]+",
            plain(root.find("back/ref-list")),
            re.IGNORECASE,
        )
    )
    text = plain(root.find("body"))
    title = plain(m.find(".//article-title"))
    fig = {
        plain(x.find("label")): plain(x.find("caption")) for x in root.findall(".//fig")
    }
    return {
        "title": title,
        "authors": authors,
        "affiliations": sorted({plain(x) for x in m.findall(".//aff") if plain(x)}),
        "doi": ids.get("doi", ""),
        "pmid": ids.get("pmid", ""),
        "pmcid": (ids.get("pmcid") or ids.get("pmc", "")).upper().removeprefix("PMC"),
        "year": plain(m.find(".//pub-date/year")),
        "refs": sorted(refs),
        "accessions": sorted(
            {x.upper() for x in ACCESSION.findall(text + " " + title)}
        ),
        "captions": fig,
        "reuse": [
            x[:500]
            for x in re.split(r"(?<=[.?!])\s+", text)
            if re.search(
                r"re-?analy[sz]|data (?:were |was )?(?:obtained|downloaded|adapted|taken|reused|retrieved) from|previously published data",
                x,
                re.IGNORECASE,
            )
        ][:15],
    }


LABEL = re.compile(
    r"\b(gene|protein|drug|dose|organ|disease|cohort|genotype|cell line|tissue|treatment|mouse strain)\s*[:=]\s*([\w.+/-]+(?:\s*(?:µM|nM|mg/kg))?)",
    re.IGNORECASE,
)


def provenance(a, b, headers, props=({}, {})):
    def cites(x, y):
        pmc = str(y.get("pmcid", "")).lower().removeprefix("pmc")
        return bool(
            set(x.get("refs", []))
            & ({y.get("doi", "").lower(), y.get("pmid", ""), "pmc" + pmc, pmc} - {""})
        )

    def labels(s):
        return {(k.casefold(), v.casefold()) for k, v in LABEL.findall(s)}

    la, lb = map(labels, headers)
    conflict = any(k == j and v != w for k, v in la - lb for j, w in lb - la)
    auth = sorted(set(a.get("authors", [])) & set(b.get("authors", [])))
    aff = sorted(set(a.get("affiliations", [])) & set(b.get("affiliations", [])))
    relation = (
        "shared-author"
        if auth
        else "shared-affiliation"
        if aff
        else "no-author-overlap"
        if a.get("authors") and b.get("authors")
        else "unknown"
    )

    def data_ids(m, h):
        return {
            x.upper().replace("SEA-AD", "SEAAD")
            for x in (*m.get("accessions", []), *ACCESSION.findall(h))
        }

    shared = sorted(data_ids(a, headers[0]) & data_ids(b, headers[1]))
    links = [cites(a, b), cites(b, a)]
    cited_reuse = any(ok and x.get("reuse") for ok, x in zip(links, [a, b]))
    collisions = {k: v for k, v in props[0].items() if v and v == props[1].get(k)}
    ms = [
        k
        for k, v in collisions.items()
        if k in ("created", "modified") and re.search(r"\.\d{3,}(?:Z|[+-])", v)
    ]
    # Generic platforms alone do not identify a common cohort.
    specific = set(shared) - {"ENCODE", "DBGAP", "TCGA", "GSA HUMAN"}
    suppressed = bool(specific or cited_reuse) and not conflict
    return {
        "relation": relation,
        "authors": auth,
        "affiliations": aff,
        "public": shared,
        "citation": links,
        "cited_reuse": cited_reuse,
        "incompatible_labels": conflict,
        "collisions": collisions,
        "millisecond": ms,
        "suppressed": suppressed,
    }


def chains(folder):
    positions = defaultdict(list)
    for i in range(128):
        buf = (folder / f"{i}.matches").read_bytes()
        stream = RECORD.iter_unpack(buf)
        for a, b in zip(stream, stream, strict=True):
            if a[6] not in (b"1", b"B"):
                continue

            def axis(x):
                return (
                    (x[5], x[4], x[7], x[3], x[1])
                    if x[7] != b"R"
                    else (x[5], x[4], x[7], x[1], x[3])
                )

            u, v = axis(a), axis(b)
            positions[u[:-1], v[:-1], u[-1] - v[-1]].append(u[-1])
    best = {}
    for (x, y, offset), seq in positions.items():
        if len(seq) < 2:
            continue
        p = (x[0], y[0])
        if len(seq) + 5 < best.get(p, {}).get("length", 0):
            continue
        prev = -1
        for k in sorted(seq):
            if k != prev + 1:
                start = k
            prev = k
            n = k - start + (4 if x[2] == b"B" else 6)
            if n > best.get(p, {}).get("length", 0):

                def loc(t, coord):
                    b, s, dr, c = t
                    return [
                        b,
                        s,
                        dr.decode(),
                        coord if dr != b"R" else c,
                        c if dr != b"R" else coord,
                    ]

                best[p] = {
                    "pair": p,
                    "length": n,
                    "a": loc(x, start),
                    "b": loc(y, start - offset),
                }
    return sorted(best.values(), key=lambda r: -r["length"])


def triage(folder, books, metadata_dir):
    """Annotate every pair, keeping top prior matches available for manual review."""
    pairs = json.loads((folder / "pairs.json").read_text())
    indexed = {
        r["book"]: r
        for r in json.loads((folder / "report.json").read_text())
        if "error" not in r
    }
    runs = chains(folder)
    save(folder / "chains.json", runs)
    spans = {tuple(r["pair"]): r["length"] for r in runs}

    @cache
    def paper(p):
        md = json.loads((metadata_dir / f"{p}.json").read_text())
        return {k: v for k, v in md.items() if k != "captions"}

    out = []
    for row in pairs:
        i, j = row["pair"]
        ids = [books[x]["pmcid"] for x in (i, j)]
        examples = row["examples"]
        hdr = [
            " | ".join(
                sorted(
                    {
                        indexed[loc["book"]]["sheets"][loc["sheet"]]
                        for ex in examples.values()
                        for loc in [ex[side]]
                    }
                )
            )
            for side in (0, 1)
        ]
        info = provenance(
            *(paper(p) for p in ids), hdr, [indexed[x]["props"] for x in (i, j)]
        )
        span = spans.get((i, j), 0)
        full = max(
            (ex[0]["length"] for k, ex in examples.items() if k in ("2", "3")),
            default=0,
        )
        out.append(
            dict(row, pmcids=ids, headers=hdr, provenance=info, span=span, full=full)
        )
    save(folder / "annotated.json", out)
    return out


def main():
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=["extract", "match", "triage"])
    cli.add_argument("--directory", type=Path, default=OUT)
    cli.add_argument("--workers", type=int, default=4)
    args = cli.parse_args()
    books = json.loads((args.directory / "books.json").read_text())
    dest = args.directory / "index"
    if args.stage == "extract":
        return index(
            [b for b in books if Path(b["path"]).stat().st_size], dest, args.workers
        )
    if args.stage == "match":
        return reduce_index(books, dest, args.workers)
    return triage(dest, books, args.directory / "meta")


if __name__ == "__main__":
    main()
