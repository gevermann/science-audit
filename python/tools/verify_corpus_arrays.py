"""Replay raw worksheet cells against the cache and time warm reads.

Run .venv/bin/python -B -m tools.verify_corpus_arrays PMC13816937 PMC13771035
"""

import argparse
import math
import posixpath
import statistics
import struct
import time
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import numpy as np

from tools import corpus_prep as cache


def verify_book(book):
    # Separate XML reader and address parser from the production extractor.
    columns = {(c["sheet"], c["col"]): c for c in book["numeric_columns"]}
    assert len(columns) == len(book["numeric_columns"]) == book["total_numeric_columns"]
    assert not book["truncated"]
    remaining = {}
    for key, col in columns.items():
        assert col["rows"].dtype == np.uint32 and col["values"].dtype == np.float64
        assert len(col["rows"]) == len(col["values"]) == col["count"]
        remaining[key] = iter(zip(col["rows"], col["values"], strict=True))
    count = 0
    with ZipFile(cache.DATA / book["path"]) as source:
        links = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
        targets = {r.attrib["Id"]: r.attrib["Target"] for r in links if r.attrib["Type"].endswith("/worksheet")}
        workbook = ET.fromstring(source.read("xl/workbook.xml"))
        for sheet in workbook.findall("{*}sheets/{*}sheet"):
            rid = next(v for k, v in sheet.items() if k.endswith("}id"))
            if rid not in targets:
                continue
            name = sheet.attrib["name"]
            path = posixpath.normpath(posixpath.join("/xl", targets[rid])).lstrip("/")
            with source.open(path) as stream:
                for _, cell in ET.iterparse(stream):
                    if cell.tag.endswith("}row"):
                        cell.clear()
                    if not cell.tag.endswith("}c") or cell.get("t", "n") != "n":
                        continue
                    raw = cell.findtext("{*}v")
                    if not raw:
                        continue
                    value = float(raw)
                    if not math.isfinite(value):
                        continue
                    ref = cell.attrib["r"]
                    letter = ref.rstrip("0123456789")
                    row = int(ref[len(letter):])
                    item = next(remaining[name, letter], None)
                    if item is None or row != item[0] or struct.pack("d", value) != struct.pack("d", item[1]):
                        raise ValueError((name, ref, value, item))
                    count += 1
    assert all(next(it, None) is None for it in remaining.values())
    assert count == book["total_numeric_cells"]
    return count


def verify(pid):
    bundle = cache.load_bundle(pid, as_arrays=True)
    books = bundle["xlsx_extracts"]
    assert books and "arrays_sha256" in bundle
    cells = sum(verify_book(book) for book in books)
    cols = sum(len(book["numeric_columns"]) for book in books)
    timings = []
    for _ in range(11):
        start = time.perf_counter_ns()
        cache.load_bundle(pid, as_arrays=True)
        timings.append((time.perf_counter_ns() - start) / 1e6)
    print(f"{pid} {len(books)} books, {cols:,} columns, {cells:,} cells verified, "
          f"{cache.array_path(pid).stat().st_size:,} bytes NPZ, "
          f"{statistics.median(timings):.1f} ms median of 11 warm bundle loads", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pmcid", nargs="+")
    for pid in parser.parse_args().pmcid:
        verify(pid)
