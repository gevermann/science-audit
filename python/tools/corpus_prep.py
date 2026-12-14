"""Offline PMC feature store. Run .venv/bin/python -B -m tools.corpus_prep build-local.

iter_cached_papers() streams complete bundles. For selection, query manifest.db's
papers table or use iter_cached_papers(require='xlsx'). load_bundle('PMC...') does
no SQL or source I/O. XML row/col indices are zero-based within the body. Excel
columns use letters and sparse one-based row numbers. PDF pages are one-based,
boxes in unrotated PDF points. Missing assets have empty lists.
Workbook vectors include every finite numeric cell, including cached formula
results. Version 2 stores them in arrays/<PMCID>.npz. Each column's offset
and count select matching slices of uint32 rows and float64 values across
all workbooks. Readers return lists by default or NumPy views with as_arrays=True.
Manifest bundle_bytes includes the sidecar. Rebuild version 1 with build-local.
d is the maximum decimal precision of the stored floats, independent of display
format. Style fractures and calc-chain reversals are candidates for review.
PDF needs_ocr flags fewer than 50 normalized characters per page on average.
PDF images are placed XObjects only, excluding inline images. White boxes
are geometric candidates with a higher paint order than the text or image.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import posixpath
import random
import re
import sqlite3
import sys
from array import array
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import closing
from html import unescape
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter_ns
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CACHE = DATA / "corpus_cache"
SWEEPS = DATA / "sweeps"
VERSION = 2
PMCID = re.compile(r"PMC[0-9]+")
STAGES = {"xml": "xml_parse_ms", "xlsx": "xlsx_extract_ms", "pdf": "pdf_extract_ms"}
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(ROOT))


def bundle_path(pmcid: str) -> Path:
    if not PMCID.fullmatch(pmcid):
        raise ValueError(f"Invalid PMCID: {pmcid!r}")
    return CACHE / "bundles" / f"{pmcid}.json.gz"


def array_path(pmcid: str) -> Path:
    return CACHE / "arrays" / f"{pmcid}.npz"


def encode_columns(books):
    """Move the vectors into two packed arrays, leaving slice metadata in JSON."""
    import numpy as np

    rows, values = [], []
    offset = 0
    for book in books:
        for col in book["numeric_columns"]:
            rows.append(np.asarray(col.pop("rows"), dtype=np.uint32))
            values.append(np.asarray(col.pop("values"), dtype=np.float64))
            count = len(values[-1])
            col.update(offset=offset, count=count)
            offset += count
    if not offset:
        return b""
    buffer = BytesIO()
    np.savez_compressed(buffer, rows=np.concatenate(rows), values=np.concatenate(values))
    return buffer.getvalue()


def load_bundle(pmcid: str, *, as_arrays: bool = False) -> dict:
    """Return a fully decoded bundle, raising FileNotFoundError on a miss."""
    bundle = json.loads(gzip.decompress(bundle_path(pmcid).read_bytes()))
    if "arrays_sha256" in bundle:
        import numpy as np

        raw = array_path(pmcid).read_bytes()
        # A reader racing a rebuild must never attach another generation's data.
        if hashlib.sha256(raw).hexdigest() != bundle["arrays_sha256"]:
            raise ValueError(f"Mismatched workbook sidecar: {pmcid}")
        with np.load(BytesIO(raw), allow_pickle=False) as packed:
            rows, values = packed["rows"], packed["values"]
        for book in bundle["xlsx_extracts"]:
            for col in book["numeric_columns"]:
                start = col["offset"]
                span = slice(start, start + col["count"])
                col["rows"] = rows[span] if as_arrays else rows[span].tolist()
                col["values"] = values[span] if as_arrays else values[span].tolist()
    return bundle


def iter_cached_papers(require: str | None = None, *, as_arrays: bool = False) -> Iterator[dict]:
    if require is not None and require not in STAGES:
        raise ValueError("require must be xml, xlsx or pdf")
    if not (CACHE / "manifest.db").exists():
        return
    where = f" WHERE {require}_files > 0" if require else ""
    with closing(sqlite3.connect(CACHE / "manifest.db")) as conn:
        ids = conn.execute("SELECT pmcid FROM papers" + where + " ORDER BY pmcid").fetchall()
    for (pid,) in ids:
        yield load_bundle(pid, as_arrays=as_arrays)


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def xml_root(raw):
    from lxml import etree as ET

    return ET.fromstring(
        raw, ET.XMLParser(resolve_entities=False, no_network=True, remove_comments=True, remove_pis=True)
    )


OLIGO = re.compile(r"(?<![a-z])[ACGTU]{17,35}(?![a-z])", re.IGNORECASE)
IRB = re.compile(
    r"\b(?:IRB|IACUC|ethics? (?:approval|committee)|institutional review board|"
    r"(?:approval|protocol) (?:ID|number|no\.?))[^.;\n]{0,100}",
    re.IGNORECASE,
)


def entities(text, methods):
    return {
        "nct_ids": sorted(set(re.findall(r"NCT[0-9]{8}(?![0-9])", text.upper()))),
        "geo_sra_ids": sorted(set(re.findall(r"\b(?:GSE|PRJNA|SRR)\d+\b", text.upper()))),
        "irb_candidates": sorted({m.strip() for m in IRB.findall(text) if re.search(r"\d", m)}),
        "oligo_sequences": sorted({s.upper() for s in OLIGO.findall(methods)}),
    }


def xml_table(pid, key, wrap, node):
    # Keep rowspan, rounding and parenthesized-SD handling identical to TabHash.
    from tools.scanners import tabhash_impossibility_scanner as tab

    headers, rows = tab.grid(node)
    note = " ".join(tab.clean(wrap.find(tag)) for tag in ("caption", "table-wrap-foot"))
    table = tab.Table(pid, key, tab.clean(wrap.find("label")), note, headers, rows)
    pairs = tab.measurements(table)
    means, columns = [], []
    sizes = set(map(int, tab.SIZE.findall(table.context)))
    for j, header in enumerate(headers):
        indices, values = [], []
        for i, row in enumerate(rows):
            cell = row[j]
            sizes.update(map(int, tab.SIZE.findall(cell)))
            if (i, j) in pairs:
                x, y = map(float, pairs[i, j])
                local = header + " " + row[0]
                context = local if tab.SD.search(local) or tab.SEM.search(local) else note
                kind = "se" if tab.SEM.search(context) and not tab.SD.search(context) else "sd"
                means.append(dict(row=i, col=j, mean=x, **{kind: y}))
            elif m := tab.PLAIN.fullmatch(cell):
                x = float(m[1])
                if re.fullmatch(r"n|sample size", header, re.IGNORECASE) and x.is_integer() and x > 0:
                    sizes.add(int(x))
            else:
                continue
            if math.isfinite(x):
                indices.append(i)
                values.append(x)
        if values:
            columns.append({"col": j, "rows": indices, "values": values})
    return {
        "key": key,
        "label": table.label,
        "note": note,
        "headers": headers,
        "rows": rows,
        "header_n": [tab.size(h) for h in headers],
        "sample_sizes": sorted(sizes),
        "mean_sd": [p for p in means if "sd" in p],
        "mean_se": [p for p in means if "se" in p],
        "numeric_columns": columns,
    }


def parse_xml(pid, raw):
    from tools.scanners.tabhash_impossibility_scanner import clean

    root = xml_root(raw)
    for el in root.iter("*"):
        if el.tag.startswith("{"):
            el.tag = el.tag.split("}", 1)[1]
    front = root.find("front/article-meta")
    if front is None:
        raise ValueError("No JATS article-meta")
    authors = []
    for author in front.findall('.//contrib[@contrib-type="author"]'):
        name = " ".join(clean(author.find(".//" + tag)) for tag in ("given-names", "surname")).strip()
        name = name or clean(author.find("collab")) or clean(author.find("string-name"))
        if name:
            authors.append(name)
    year = clean(front.find("pub-date/year"))
    meta = {
        "title": clean(front.find("title-group/article-title")),
        "journal": clean(root.find("front/journal-meta//journal-title")),
        "year": int(year) if year.isdecimal() else None,
        "article_type": root.get("article-type"),
        "doi": clean(front.find('article-id[@pub-id-type="doi"]')),
        "authors": authors,
        "abstract": clean(front.find("abstract")),
    }
    tables = []
    for i, wrap in enumerate(root.iter("table-wrap"), 1):
        for j, node in enumerate(wrap.iter("table"), 1):
            if next(node.iterancestors("table-wrap")) == wrap:
                key = f"{pid}/{wrap.get('id') or i}/{i}.{j}"
                tables.append(xml_table(pid, key, wrap, node))
    methods = [
        clean(sec)
        for sec in root.iter("sec")
        if re.search(
            r"method|materials|experimental|protocol",
            sec.get("sec-type", "") + " " + clean(sec.find("title")),
            re.IGNORECASE,
        )
    ]
    methods.extend(cell for t in tables for row in [t["headers"], *t["rows"]] for cell in row)
    text = " ".join(root.itertext())
    links = " ".join(root.xpath("//@*[local-name()='href']"))
    return dict(metadata=meta, xml_tables=tables, **entities(text + " " + links, "\n".join(methods)))


ADDRESS = re.compile(r"([A-Z]+)(\d+)")
RANDOM = re.compile(r"\bRAND(?:ARRAY|BETWEEN)?\s*\(", re.IGNORECASE)


def elements(book, part, tag):
    from lxml import etree as ET

    with book.open(part) as src:
        for _, el in ET.iterparse(
            src, tag="{*}" + tag, events=("end",), resolve_entities=False, no_network=True
        ):
            yield el
            el.clear()
            parent = el.getparent()
            while el.getprevious() is not None:
                del parent[0]


def calc_chain(book):
    part = "xl/calcChain.xml"
    last, examples = {}, []
    count = anomalies = 0
    if part in book.namelist():
        sid = "1"
        for cell in elements(book, part, "c"):
            count += 1
            sid = cell.get("i", sid)
            match = ADDRESS.fullmatch(cell.get("r", ""))
            if match:
                col, row = match[1], int(match[2])
                previous = last.get((sid, col))
                if previous is not None and row <= previous:
                    anomalies += 1
                    if len(examples) < 50:
                        examples.append([sid, col, previous, row])
                last[sid, col] = row
    return {
        "present": part in book.namelist(),
        "entries": count,
        "anomalies": anomalies,
        "examples": examples,
    }


def precision(x):
    mantissa, _, exponent = repr(x).partition("e")
    return max(0, len(mantissa.partition(".")[2].rstrip("0")) - int(exponent or 0))


def extract_xlsx(path):
    """Keep cached numeric results of formulas. Never execute a workbook."""
    with ZipFile(path) as book:
        if sum(z.file_size for z in book.infolist()) > 512 * 1024**2:
            raise ValueError("Workbook expands beyond 512 MiB")
        props = {}
        if "docProps/core.xml" in book.namelist():
            core = xml_root(book.read("docProps/core.xml"))
            for field in ("creator", "lastModifiedBy", "created", "modified"):
                props[field] = core.findtext("{*}" + field)
        rels = {
            r.get("Id"): posixpath.normpath(posixpath.join("xl", r.get("Target"))).lstrip("/")
            for r in xml_root(book.read("xl/_rels/workbook.xml.rels"))
            if r.get("Target")
        }
        columns, hidden, sheets, examples = [], {}, [], []
        formulas = stochastic = numeric_cells = fractures = 0
        for sheet in xml_root(book.read("xl/workbook.xml")).findall("{*}sheets/{*}sheet"):
            name = sheet.get("name")
            sheets.append(name)
            if sheet.get("state", "visible") != "visible":
                hidden[name] = sheet.get("state")
            part = rels[next(v for k, v in sheet.items() if k.endswith("}id"))]
            if "/worksheets/" not in part:
                continue
            selected, history, shared = {}, {}, set()
            for row in elements(book, part, "row"):
                for cell in row:
                    ref = cell.get("r", "")
                    value = None
                    for child in cell:
                        if child.tag.endswith("}v"):
                            value = child.text
                        elif child.tag.endswith("}f"):
                            formulas += 1
                            formula = child.text or ""
                            si = child.get("si")
                            if RANDOM.search(re.sub(r'"(?:[^"]|"")*"', "", formula)) or si in shared:
                                stochastic += 1
                                if si is not None:
                                    shared.add(si)
                                if len(examples) < 50:
                                    examples.append({"sheet": name, "cell": ref, "formula": formula})
                    if not value or cell.get("t", "n") != "n" or not (m := ADDRESS.fullmatch(ref)):
                        continue
                    try:
                        x = float(value)
                    except ValueError:
                        continue
                    if not math.isfinite(x):
                        continue
                    col, index, style = m[1], int(m[2]), cell.get("s", "0")
                    numeric_cells += 1
                    if col not in selected:
                        selected[col] = dict(sheet=name, col=col, rows=array("I"), values=array("d"))
                        columns.append(selected[col])
                    # Isolated style-index changes in consecutive numeric triples (A B A).
                    prev, a, b = history.get(col, (0, None, None))
                    if prev + 1 != index:
                        a = b = None
                    if a == style and b != style:
                        fractures += 1
                    history[col] = index, b, style
                    selected[col]["rows"].append(index)
                    selected[col]["values"].append(x)
            for column in selected.values():
                column["d"] = max(map(precision, column["values"]))
        return {
            "core": props,
            "sheets": sheets,
            "hidden_sheets": hidden,
            "formula_count": formulas,
            "stochastic_count": stochastic,
            "stochastic_examples": examples,
            "style_fractures": fractures,
            "calc_chain": calc_chain(book),
            "numeric_columns": columns,
            "total_numeric_columns": len(columns),
            "total_numeric_cells": numeric_cells,
            "truncated": False,
        }


def image_features(doc, xref):
    """Hash the original PDF stream, measure entropy in bits per grayscale pixel."""
    import pymupdf as fitz
    from PIL import Image

    pix = fitz.Pixmap(doc, xref)
    if pix.colorspace:
        if pix.alpha:
            pix = fitz.Pixmap(pix, 0)
        if pix.n != 1:
            pix = fitz.Pixmap(fitz.csGRAY, pix)
    gray = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    return {
        "sha256": hashlib.sha256(doc.xref_stream_raw(xref)).hexdigest(),
        "entropy": round(gray.entropy(), 5),
    }


def page_graphics(page):
    """Count path primitives and find white rectangles painted over earlier content."""
    import pymupdf as fitz

    counts = Counter()
    whites = []
    for draw in page.get_cdrawings():
        items = draw["items"]
        counts.update(item[0] for item in items)
        fill = draw.get("fill")
        if (
            len(items) == 1
            and items[0][0] == "re"
            and fill
            and min(fill) >= 0.95
            and draw["fill_opacity"] >= 0.99
        ):
            rect = fitz.Rect(items[0][1])
            if not rect.is_empty:
                whites.append((draw["seqno"], rect))
    overlays = []
    if whites:
        images = [
            (i, fitz.Rect(box)) for i, (kind, box) in enumerate(page.get_bboxlog()) if kind == "fill-image"
        ]
        spans = [s for s in page.get_texttrace() if s["type"] != 3 and s["opacity"]]
        for seq, box in whites:
            image = any(i < seq and box.intersects(b) for i, b in images)
            text = any(
                s["seqno"] < seq
                and box.intersects(s["bbox"])
                and any(c[0] != 32 and box.intersects(c[3]) for c in s["chars"])
                for s in spans
            )
            if image or text:
                overlays.append(
                    {
                        "page": page.number + 1,
                        "bbox": list(box),
                        "seqno": seq,
                        "over_image": image,
                        "over_text": text,
                    }
                )
    # Control points included. Rectangles and quads contribute four corners each.
    points = 2 * counts["l"] + 4 * (counts["c"] + counts["re"] + counts["qu"])
    return {
        "lines": counts["l"],
        "curves": counts["c"],
        "rectangles": counts["re"],
        "quads": counts["qu"],
        "points": points,
    }, overlays


def extract_pdf(path):
    import pymupdf as fitz

    objects, placements, overlays, pages, texts = {}, [], [], [], []
    with fitz.open(path) as doc:
        for page in doc:
            text = " ".join(page.get_text("text").split())
            texts.append(text)
            graphics, boxes = page_graphics(page)
            overlays.extend(boxes)
            pages.append(dict(page=page.number + 1, text_length=len(text), **graphics))
            for info in page.get_image_info(xrefs=True):
                xref = info["xref"]
                if not xref:  # inline images have no XObject stream
                    continue
                if xref not in objects:
                    objects[xref] = image_features(doc, xref)
                placements.append(
                    dict(
                        page=page.number + 1,
                        xref=xref,
                        bbox=info["bbox"],
                        transform=info["transform"],
                        width=info["width"],
                        height=info["height"],
                        **objects[xref],
                    )
                )
    length = sum(map(len, texts))
    return dict(
        page_count=len(pages),
        pages=pages,
        text_length=length,
        needs_ocr=length < 50 * len(pages),
        images=placements,
        xobject_count=len(objects),
        white_boxes=overlays,
        white_box_count=len(overlays),
        **entities("\n".join(texts), ""),
    )


def sweep_metadata():
    rows = defaultdict(dict)
    for folder, file, key in [
        ("registry_xray", "pdf_papers.json", None),
        ("registry_xray", "nct_papers.json", None),
        ("prng_ooxml", "manifest.json", "books"),
        ("tabhash", "manifest.json", "papers"),
    ]:
        path = SWEEPS / folder / file
        if not path.exists():
            continue
        data = json.loads(path.read_bytes())
        if key:
            data = data[key]
        for item in data.values() if isinstance(data, dict) else data:
            pid = item["pmcid"]
            authors = item.get("authors") or item.get("authorString") or []
            if isinstance(authors, str):
                authors = authors.split(", ")
            year = item.get("year") or item.get("pubYear")
            meta = {
                "doi": item.get("doi"),
                "title": re.sub("<[^>]+>", "", unescape(item.get("title") or "")),
                "journal": item.get("journal") or item.get("journalTitle"),
                "year": int(year) if year else None,
                "authors": authors,
                "article_type": item.get("pubType") or "; ".join(item.get("types", [])),
                "abstract": item.get("abstract"),
            }
            rows[pid].update({k: v for k, v in meta.items() if v})
    return rows


def inventory():
    papers = defaultdict(list)
    for root in (
        DATA / "papers",
        SWEEPS / "prng_ooxml",
        SWEEPS / "tabhash",
        SWEEPS / "registry_xray",
        CACHE / "sources",
    ):
        for path in root.rglob("*"):
            kind = "xml" if path.name.lower().endswith(".xml.gz") else path.suffix.lower()[1:]
            if kind not in STAGES or not path.is_file():
                continue
            pid = PMCID.search(str(path.relative_to(root)))
            if pid:
                stat = path.stat()
                papers[pid[0]].append((kind, str(path.relative_to(DATA)), stat.st_size, stat.st_mtime_ns))
    return {pid: sorted(files) for pid, files in papers.items()}


def source_hash(path):
    if path.suffix == ".gz":
        raw = gzip.decompress(path.read_bytes())
        return hashlib.sha256(raw).hexdigest(), raw
    if path.suffix.lower() == ".xml":
        raw = path.read_bytes()
        return hashlib.sha256(raw).hexdigest(), raw
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest(), None


def atomic_write(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(data)
    os.replace(temp.name, path)


def prepare(pid, files, meta, signature, reuse):
    old = load_bundle(pid, as_arrays=True) if reuse else {}
    previous = {
        entry["sha256"]: entry
        for entry in [*old.get("xlsx_extracts", []), *old.get("pdf_extracts", [])]
        if not entry.get("truncated")
    }
    results = {k: {} for k in STAGES}
    elapsed, extracted = Counter(), Counter()
    for kind, filename, size, mtime in files:
        path = DATA / filename
        start = perf_counter_ns()
        digest, raw = source_hash(path)
        if digest in results[kind]:
            continue
        if kind == "xml" and old.get("xml_sha256") == digest:
            entry = {key: old[key] for key in ("xml_tables", "xml_metadata", "xml_entities", "xml_parse_ms")}
        elif kind == "xml":
            features = parse_xml(pid, raw)
            entry = {
                "xml_tables": features.pop("xml_tables"),
                "xml_metadata": features.pop("metadata"),
                "xml_entities": features,
            }
        elif digest in previous:
            entry = previous[digest]
        else:
            entry = extract_pdf(path) if kind == "pdf" else extract_xlsx(path)
        if STAGES[kind] not in entry:
            duration = perf_counter_ns() - start
            elapsed[kind] += duration
            entry[STAGES[kind]] = duration / 1e6
            if kind == "xml":
                extracted[kind] += len(entry["xml_tables"])
            elif kind == "xlsx":
                extracted[kind] += len(entry["numeric_columns"])
            else:
                extracted[kind] += entry["xobject_count"]
        stat = path.stat()
        if (stat.st_size, stat.st_mtime_ns) != (size, mtime):
            raise RuntimeError(f"Input changed during extraction: {filename}")
        results[kind][digest] = dict(entry, path=filename, sha256=digest)
    if len(results["xml"]) > 1:
        raise ValueError("Multiple distinct JATS versions for one PMCID")
    xml = next(iter(results["xml"].values()), {})
    pdfs, books = list(results["pdf"].values()), list(results["xlsx"].values())
    metadata = {
        "doi": None,
        "title": None,
        "journal": None,
        "year": None,
        "authors": [],
        "article_type": None,
        "abstract": None,
    }
    metadata.update(meta)
    metadata.update({k: v for k, v in xml.get("xml_metadata", {}).items() if v})
    ids = entities((metadata["title"] or "") + " " + (metadata["abstract"] or ""), "")
    for field, values in ids.items():
        ids[field] = sorted(
            set(values).union(xml.get("xml_entities", {}).get(field, []), *(pdf[field] for pdf in pdfs))
        )
    timing = {key: sum(x[key] for x in results[kind].values()) for kind, key in STAGES.items()}
    tables = xml.get("xml_tables", [])
    bundle = dict(
        version=VERSION,
        pmcid=pid,
        **metadata,
        **ids,
        **timing,
        xml_sha256=xml.get("sha256"),
        xml_path=xml.get("path"),
        xml_metadata=xml.get("xml_metadata"),
        xml_entities=xml.get("xml_entities", {}),
        xml_tables=tables,
        xlsx_extracts=books,
        pdf_extracts=pdfs,
    )
    arrays = encode_columns(books) if books else b""
    if arrays:
        bundle["arrays_sha256"] = hashlib.sha256(arrays).hexdigest()
    encoded = gzip.compress(compact(bundle).encode(), compresslevel=2, mtime=0)
    if arrays:
        atomic_write(array_path(pid), arrays)
    atomic_write(bundle_path(pid), encoded)
    if not arrays:
        array_path(pid).unlink(missing_ok=True)
    row = dict(
        pmcid=pid,
        signature=signature,
        version=VERSION,
        bundle_bytes=len(encoded) + len(arrays),
        **{k: metadata[k] for k in ("doi", "title", "journal", "year", "article_type")},
        nct_ids=compact(ids["nct_ids"]),
        geo_sra_ids=compact(ids["geo_sra_ids"]),
        xml_files=int(bool(xml)),
        xlsx_files=len(books),
        pdf_files=len(pdfs),
        xml_tables=len(tables),
        xlsx_columns=sum(len(b["numeric_columns"]) for b in books),
        pdf_xobjects=sum(p["xobject_count"] for p in pdfs),
        pdf_placements=sum(len(p["images"]) for p in pdfs),
        ocr_needed=sum(p["needs_ocr"] for p in pdfs),
        **timing,
    )
    return row, elapsed, extracted


SCHEMA = """CREATE TABLE IF NOT EXISTS papers (
    pmcid TEXT PRIMARY KEY, signature TEXT, version INTEGER, bundle_bytes INTEGER,
    doi TEXT, title TEXT, journal TEXT, year INTEGER, article_type TEXT,
    nct_ids TEXT, geo_sra_ids TEXT, xml_files INTEGER, xlsx_files INTEGER, pdf_files INTEGER,
    xml_tables INTEGER, xlsx_columns INTEGER, pdf_xobjects INTEGER, pdf_placements INTEGER,
    ocr_needed INTEGER, xml_parse_ms REAL, xlsx_extract_ms REAL, pdf_extract_ms REAL
)"""


def build(papers, workers, force=False):
    (CACHE / "bundles").mkdir(parents=True, exist_ok=True)
    (CACHE / "arrays").mkdir(parents=True, exist_ok=True)
    metadata = sweep_metadata()
    totals, counts, items = Counter(), Counter(), Counter()
    errors = {}
    start = perf_counter_ns()
    with closing(sqlite3.connect(CACHE / "manifest.db", timeout=30)) as conn:
        conn.execute(SCHEMA)
        known = {r[0]: r[1:] for r in conn.execute("SELECT pmcid,signature,version,bundle_bytes FROM papers")}
        with ProcessPoolExecutor(max_workers=workers) as pool:
            jobs = {}
            for pid, files in sorted(papers.items(), key=lambda p: -sum(f[2] for f in p[1])):
                signature = hashlib.sha256(compact([files, metadata[pid]]).encode()).hexdigest()
                prev, version, size = known.get(pid, (None, None, None))
                reuse = not force and version in (1, VERSION) and bundle_path(pid).is_file()
                if reuse:
                    stored = bundle_path(pid).stat().st_size
                    if array_path(pid).is_file():
                        stored += array_path(pid).stat().st_size
                    reuse = stored == size
                if reuse and version == VERSION and prev == signature:
                    continue
                jobs[pool.submit(prepare, pid, files, metadata[pid], signature, reuse)] = pid
            print(f"{len(papers)} papers, {len(jobs)} pending", flush=True)
            for n, job in enumerate(as_completed(jobs), 1):
                if (exc := job.exception()) is not None:
                    errors[jobs[job]] = repr(exc)
                    print(jobs[job], repr(exc), file=sys.stderr, flush=True)
                    continue
                row, elapsed, extracted = job.result()
                conn.execute(
                    f"INSERT OR REPLACE INTO papers ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                    tuple(row.values()),
                )
                totals.update(elapsed)
                counts.update(elapsed.keys())
                items.update(extracted)
                if n % 25 == 0:
                    conn.commit()
                if n % 250 == 0:
                    print(f"{n}/{len(jobs)} after {(perf_counter_ns() - start) / 1e9:.1f}s", flush=True)
            conn.commit()
    print(
        compact(
            {
                "wall_seconds": (perf_counter_ns() - start) / 1e9,
                "workers": workers,
                "errors": errors,
                "stage_ns": totals,
                "papers": counts,
                "items": items,
            }
        ),
        flush=True,
    )
    return totals, counts, items, errors


def log_benchmarks(totals, counts, items):
    from tools.db import add_detector_benchmark

    for kind, metric in STAGES.items():
        if counts[kind]:
            add_detector_benchmark(
                detector_name=f"aux_cache_{kind}",
                stage=metric.removesuffix("_ms"),
                papers_evaluated=counts[kind],
                items_evaluated=items[kind],
                total_seconds=totals[kind] / 1e9,
                notes="Sum of per-paper worker wall times, including source read and hashing. "
                "Excludes bundle serialization and reused assets. Items count tables, "
                "cached numeric columns or distinct image XObjects per document.",
            )


def stats():
    db = CACHE / "manifest.db"
    if not db.exists():
        return {"papers": 0}
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        result = dict(
            conn.execute("""
            SELECT count(*) papers, sum(xml_files) xml_files, sum(xlsx_files) xlsx_files,
                   sum(pdf_files) pdf_files, sum(xml_tables) xml_tables,
                   sum(xlsx_columns) xlsx_columns, sum(pdf_xobjects) pdf_xobjects,
                   sum(pdf_placements) pdf_placements, sum(ocr_needed) ocr_needed,
                   sum(bundle_bytes) bundle_bytes,
                   avg(CASE WHEN xml_files THEN xml_parse_ms END) xml_parse_ms,
                   avg(CASE WHEN xlsx_files THEN xlsx_extract_ms END) xlsx_extract_ms,
                   avg(CASE WHEN pdf_files THEN pdf_extract_ms END) pdf_extract_ms
            FROM papers""").fetchone()
        )
        ids = [row[0] for row in conn.execute("SELECT pmcid FROM papers ORDER BY pmcid")]
    result["cache_bytes"] = db.stat().st_size + (result["bundle_bytes"] or 0)
    result["allocated_bytes"] = sum(p.stat().st_blocks * 512 for p in CACHE.rglob("*") if p.is_file())
    sample = random.Random(42).sample(ids, min(100, len(ids)))
    start = perf_counter_ns()
    for pid in sample:
        if load_bundle(pid)["pmcid"] != pid:
            raise ValueError(f"Mismatched bundle: {pid}")
    result.update(reloaded=len(sample), reload_ms=(perf_counter_ns() - start) / 1e6)
    return result


def fetch(query, limit):
    """Fetch only missing PMC source files into cache/sources, never data/papers."""
    from urllib.parse import quote

    from tools import ingest

    known = inventory()
    selected = set()
    cursor = "*"
    while len(selected) < limit:
        response = ingest.SESSION.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={
                "query": f"({query}) AND OPEN_ACCESS:y AND IN_PMC:y",
                "format": "json",
                "cursorMark": cursor,
                "pageSize": min(100, limit - len(selected)),
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        rows = data["resultList"]["result"]
        selected.update(p["pmcid"] for p in rows if PMCID.fullmatch(p.get("pmcid") or ""))
        if not rows or data.get("nextCursorMark") in (None, cursor):
            break
        cursor = data["nextCursorMark"]
    manifest = SWEEPS / "prng_ooxml/manifest.json"
    books = (
        {p["pmcid"]: p["key"] for p in json.loads(manifest.read_bytes())["books"] if "key" in p}
        if manifest.exists()
        else {}
    )
    for pid in sorted(selected):
        folder = CACHE / "sources" / pid
        if (folder / "complete.json").exists():
            cached = json.loads((folder / "complete.json").read_bytes())
            if all((DATA / p).is_file() for p in cached):
                continue
        version, objects = ingest.list_pmc_s3_objects(pid)
        if not version:
            print(f"{pid}: no PMC OA objects", file=sys.stderr)
            continue
        existing = {}
        for kind, relative, *_ in known.get(pid, []):
            name = Path(relative).name.removesuffix(".gz")
            if name == pid + ".xlsx" and pid in books:
                name = Path(books[pid]).name
            elif name == pid + "." + kind:
                name = version + "." + kind
            existing[name] = relative
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for obj in objects:
            key = obj["key"]
            name = Path(key).name
            if name not in (version + ".xml", version + ".pdf") and not name.lower().endswith(".xlsx"):
                continue
            if name in existing:
                paths.append(existing[name])
                continue
            if obj["size"] > 64 * 1024**2:
                print(f"{pid}: skipping {name} above 64 MiB", file=sys.stderr)
                continue
            response = ingest.SESSION.get(f"{ingest.PMC_S3_BASE}/{quote(key)}", timeout=90)
            response.raise_for_status()
            if len(response.content) != obj["size"]:
                raise ValueError(f"Incomplete download for {key}")
            atomic_write(folder / name, response.content)
            paths.append(str((folder / name).relative_to(DATA)))
        if paths:
            atomic_write(folder / "complete.json", compact(paths).encode())
    return {pid: files for pid, files in inventory().items() if pid in selected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats", help="Summarize the manifest and time up to 100 full bundle decodes")
    local = commands.add_parser("build-local", help="Index local PMC papers and sweeps without network I/O")
    remote = commands.add_parser("fetch-and-cache", help="Search Europe PMC and fill missing OA assets")
    remote.add_argument("--query", required=True)
    remote.add_argument("--limit", type=int, default=10)
    for sub in (local, remote):
        sub.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
        sub.add_argument("--force", action="store_true", help="Re-extract even unchanged papers")
    args = parser.parse_args()
    if args.command != "stats":
        if args.workers < 1 or getattr(args, "limit", 1) < 1:
            parser.error("limit and workers must be positive")
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
        papers = inventory() if args.command == "build-local" else fetch(args.query, args.limit)
        totals, counts, items, errors = build(papers, args.workers, args.force)
        log_benchmarks(totals, counts, items)
        if errors:
            raise SystemExit(f"{len(errors)} paper(s) failed. See errors above.")
    print(json.dumps(stats(), indent=2))


if __name__ == "__main__":
    main()
