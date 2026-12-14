"""Offline candidate generation. No detector promotes its own results to audit hits."""

import gzip
import hashlib
import itertools
import json
import math
import multiprocessing as mp
import re
import sqlite3
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from xml.etree import ElementTree as ET

import cv2 as cv
import numpy as np
import pymupdf as pdf
import requests

from tools.scanners.plot_vector_bar_scatter_clone_scanner import S3, fetch

OUT = Path("data/sweeps/pdf_bar_forest_delivery_w24")
PMC = re.compile(r"PMC\d+")
FIG = re.compile(r"^\s*fig(?:ure)?\.?\s*(\d+)\b", re.IGNORECASE)
cv.setNumThreads(1)
pdf.TOOLS.mupdf_display_errors(False)
pdf.TOOLS.mupdf_display_warnings(False)


def save(name, data):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, indent=1, allow_nan=False))
    tmp.replace(path)


def load(name):
    return json.loads((OUT / name).read_text())


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def eutils(api, **params):
    key = "api/" + api + digest(json.dumps(params).encode())[:16] + ".json"
    if not (OUT / key).exists():
        time.sleep(0.6)
        result = json.loads(
            fetch(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + api + ".fcgi",
                db="pubmed",
                retmode="json",
                **params,
            )
        )
        save(key, {"params": params, "result": result})
    return load(key)["result"]


def graphics(xml):
    for fig in xml.iter("fig"):
        match = FIG.match(
            "".join(fig.find("label").itertext())
            if fig.find("label") is not None
            else ""
        )
        names = {
            Path(g.get("{http://www.w3.org/1999/xlink}href", "")).name
            for g in fig.findall("graphic") + fig.findall("alternatives/graphic")
        }
        if (
            match
            and not re.search(
                r"supplement|appendix", fig.findtext("label") or "", re.IGNORECASE
            )
            and len(names) == 1
            and "" not in names
        ):
            yield int(match[1]), names.pop()


def known_ids():
    with sqlite3.connect("file:audit.db?mode=ro", uri=True) as db:
        return {
            str(v).upper()
            for row in db.execute(
                "select id,pmcid,doi from papers union select paper_id,null,doi from scanner_hits"
            )
            for v in row
            if v
        }


def acquire(pmc, doi):
    prefix = S3 + pmc + ".1/"
    base = prefix + pmc + ".1"
    xml = fetch(base + ".xml")
    tree = ET.fromstring(xml)
    if (
        doi.lower()
        != (
            tree.findtext('.//article-meta/article-id[@pub-id-type="doi"]') or ""
        ).lower()
    ):
        return
    names = [
        n if n.lower().endswith((".jpg", ".jpeg")) else n + ".jpg"
        for _, n in graphics(tree)
    ]
    if not names or len(names) > 25:
        return
    time.sleep(1.05)
    cr = json.loads(fetch("https://api.crossref.org/works/" + doi))["message"]
    if cr["is-referenced-by-count"] < 50 or cr["DOI"].lower() != doi.lower():
        return
    blob = fetch(base + ".pdf")
    with pdf.open(stream=blob, filetype="pdf") as doc:
        if doc.page_count < 2 or doc.needs_pass:
            return
    with ThreadPoolExecutor(4) as pool:
        images = dict(zip(names, pool.map(fetch, [prefix + n for n in names])))
    if any(cv.imdecode(np.frombuffer(b, np.uint8), 0) is None for b in images.values()):
        return
    folder = OUT / "fresh" / pmc
    (folder / "figures").mkdir(parents=True, exist_ok=True)
    for name, b in images.items():
        (folder / "figures" / name).write_bytes(b)
    (folder / (pmc + ".xml")).write_bytes(xml)
    (folder / (pmc + ".pdf")).write_bytes(blob)
    save("fresh/" + pmc + "/crossref.json", cr)
    return {
        "pmcid": pmc,
        "doi": doi,
        "citations": cr["is-referenced-by-count"],
        "url": base + ".pdf",
        "figures": len(images),
    }


def discover():
    if not (OUT / "prior.json").exists():
        save(
            "prior.json",
            sorted(
                known_ids()
                | {
                    s
                    for p in Path("data").rglob("*")
                    if OUT not in p.parents
                    for s in PMC.findall(p.name.upper())
                }
            ),
        )
    prior = set(load("prior.json")) | known_ids()
    rows = load("fresh.json") if (OUT / "fresh.json").exists() else []
    for r in rows:
        prior.update((r["pmcid"], r["doi"].upper()))
    for topic, terms in [
        (
            "clinical",
            '"meta-analysis"[ti] AND (mortality[ti] OR survival[ti] OR risk[ti] OR treatment[ti]) AND ("BMJ"[jour] OR "BMC Med"[jour] OR "PLoS Med"[jour] OR "Crit Care"[jour] OR "JAMA Netw Open"[jour])',
        ),
        (
            "oncology",
            '(cancer[ti] OR carcinoma[ti] OR tumor[ti]) AND ("Nat Commun"[jour] OR "Mol Cancer"[jour] OR "Sci Adv"[jour]) NOT review[pt]',
        ),
    ]:
        count = sum(r["topic"] == topic for r in rows)
        query = (
            terms
            + ' AND "pubmed pmc"[sb] AND 2013:2021[dp] NOT retracted publication[pt]'
        )
        ids = eutils("esearch", term=query, sort="relevance", retmax=800)[
            "esearchresult"
        ]["idlist"]
        print(topic, len(ids), flush=True)
        for start in range(0, len(ids), 60):
            if count >= 30:
                break
            batch = ids[start : start + 60]
            meta = eutils("esummary", id=",".join(batch))["result"]
            candidates = {}
            for uid in batch:
                a = {v["idtype"]: v["value"] for v in meta[uid].get("articleids", [])}
                if (
                    a.get("pmc")
                    and a.get("doi")
                    and a["pmc"] not in prior
                    and a["doi"].upper() not in prior
                ):
                    candidates[uid] = (a["pmc"], a["doi"])
            cited = {}
            for j in range(0, len(candidates), 20):
                for lnk in eutils(
                    "elink",
                    dbfrom="pubmed",
                    linkname="pubmed_pubmed_citedin",
                    id=list(candidates)[j : j + 20],
                )["linksets"]:
                    cited[lnk["ids"][0]] = sum(
                        len(d["links"]) for d in lnk.get("linksetdbs", [])
                    )
            for uid in sorted(candidates, key=lambda i: -cited.get(i, 0)):
                pmc, doi = candidates[uid]
                if cited.get(uid, 0) < 20 or pmc in prior or doi.upper() in prior:
                    continue
                try:
                    row = acquire(pmc, doi)
                    if row:
                        rows.append(
                            dict(row, pmid=uid, title=meta[uid]["title"], topic=topic)
                        )
                        prior.update([pmc, doi.upper()])
                        save("fresh.json", rows)
                        count += 1
                        print(topic, count, pmc, row["citations"], flush=True)
                except (
                    requests.RequestException,
                    KeyError,
                    ValueError,
                    RuntimeError,
                    ET.ParseError,
                ) as exc:
                    print(pmc, exc, flush=True)
                if count >= 30:
                    break


def inventory():
    files = {}
    for p in sorted(Path("data").rglob("*.pdf")):
        if OUT in p.parents:
            continue
        m = re.fullmatch(r"(?:notice_)?(PMC\d+)(?:\.\d+)?\.pdf", p.name)
        if m:
            pid = m[1]
        elif p.name in ("paper.pdf", "article.pdf") and PMC.fullmatch(p.parent.name):
            pid = p.parent.name
        elif p.name in ("corr.pdf", "cc3902.pdf"):
            pid = p.stem
        else:
            continue
        files.setdefault(digest(p.read_bytes()), {"pid": pid, "paths": []})[
            "paths"
        ].append(str(p))
    save("inventory.json", files)
    return files


def geometry(paths):
    rectangles, diamonds, vertical, horizontal = set(), set(), set(), set()
    for path in paths:
        items = path["items"]
        filled = "f" in path["type"]
        if filled and path.get("fill") and min(path["fill"]) > 0.98:
            filled = False
        for item in items:
            op = item[0]
            if op == "re":
                x, y, u, v = item[1]
                if 1.3 <= u - x <= 60 and v - y > 1.3:
                    rectangles.add((x, y, u, v, filled))
                elif u - x <= 1.2 and v - y > 1:
                    vertical.add(((x + u) / 2, y, v))
                elif v - y <= 1.2 and u - x > 1:
                    horizontal.add(((y + v) / 2, x, u))
            elif op == "l":
                (x, y), (u, v) = item[1:]
                if abs(x - u) < 0.1 and abs(y - v) > 0.5:
                    vertical.add((x, min(y, v), max(y, v)))
                elif abs(y - v) < 0.1 and abs(x - u) > 0.5:
                    horizontal.add((y, min(x, u), max(x, u)))
        if 1 <= len(items) <= 4 and all(i[0] in ("l", "qu") for i in items):
            x, y, u, v = path["rect"]
            if u - x < 1.3 or v - y < 1.3:
                continue
            pts = {tuple(pt) for i in items for pt in (i[1:] if i[0] == "l" else i[1])}
            if len(pts) != 4:
                continue
            if all(
                min(abs(a - x), abs(a - u)) < 0.15
                and min(abs(b - y), abs(b - v)) < 0.15
                for a, b in pts
            ):
                if u - x <= 60:
                    rectangles.add((x, y, u, v, filled))
            elif all(
                abs(a - (x + u) / 2) < 0.3 or abs(b - (y + v) / 2) < 0.3 for a, b in pts
            ):
                diamonds.add((x, y, u, v))
    return [sorted(s) for s in (rectangles, diamonds, vertical, horizontal)]


def extract(entry):
    key, row = entry
    target = OUT / "geometry" / (key + ".json.gz")
    if target.exists():
        return
    pages = []
    with pdf.open(row["paths"][0]) as doc:
        for page in doc:
            # get_cdrawings is the tuple-valued backend of Page.get_drawings.
            rect, diam, vert, horiz = geometry(page.get_cdrawings())
            if len(rect) < 4 or not vert:
                continue
            words = [tuple(w[:5]) for w in page.get_text("words")]
            pages.append((page.number + 1, [rect, diam, vert, horiz], words))
        result = {"n": len(doc), "pages": pages}
    tmp = target.with_suffix(".tmp")
    tmp.write_bytes(
        gzip.compress(json.dumps(result).encode(), compresslevel=1, mtime=0)
    )
    tmp.replace(target)


def batch(fn, items, workers=6):
    start = time.monotonic()
    with mp.Pool(workers, maxtasksperchild=60) as pool:
        for i, _ in enumerate(pool.imap_unordered(fn, items), 1):
            if i % 200 == 0 or i == len(items):
                print(i, len(items), round(time.monotonic() - start, 2), flush=True)
    return time.monotonic() - start


def prepare():
    (OUT / "geometry").mkdir(parents=True, exist_ok=True)
    files = load("inventory.json") if (OUT / "inventory.json").exists() else inventory()
    print(len(files), flush=True)
    elapsed = batch(extract, list(files.items()))
    save("extraction.json", {"seconds": elapsed})


def panels(number, geo, words):
    rectangles, _, vertical, horizontal = geo
    stems = defaultdict(list)
    caps = defaultdict(list)
    for x, y, v in vertical:
        stems[round(x)].append((x, y, v))
    for y, x, u in horizontal:
        caps[round(y)].append((y, x, u))
    groups = defaultdict(dict)
    tops = set()
    for x, y, u, v, _ in rectangles:
        center = (x + u) / 2
        width = u - x
        if not (2 <= width <= 55 and 3 <= v - y <= 330):
            continue
        tops.add((round(center), round(v), round(width)))
        for k in range(round(center) - 1, round(center) + 2):
            for cx, a, b in stems[k]:
                if (
                    abs(cx - center) > 0.55
                    or not 1 < y - a < min(80, v - y)
                    or not (abs(b - y) < 0.65 or abs((b + a) / 2 - y) < 0.65)
                ):
                    continue
                if not any(
                    abs(q - a) < 0.65
                    and abs((l + r) / 2 - cx) < 0.65
                    and 1 < r - l < 1.25 * width
                    for j in range(round(a) - 1, round(a) + 2)
                    for q, l, r in caps[j]
                ):
                    continue
                groups[round(v * 2), round(width * 2)][round(center, 1)] = (
                    x,
                    y,
                    u,
                    v,
                    y - a,
                )
    for series in groups.values():
        bars = sorted(series.values())
        if len(bars) < 4:
            continue
        gaps = np.diff([b[0] for b in bars])
        for a in np.split(
            np.asarray(bars), np.where(gaps > np.median(gaps) * 2.1)[0] + 1
        ):
            if len(a) < 4:
                continue
            x, y, u, v, err = a.T
            h = v - y
            if (
                min(np.diff(x)) < 0.85 * np.median(u - x)
                or np.ptp(h) < 8
                or np.ptp(err) < 1.2
                or len(set(h.round(1))) < 4
                or len(set(err.round(1))) < 3
            ):
                continue
            if any(
                (round((l + r) / 2), round(t), round(r - l)) in tops
                for l, t, r, _, _ in a
            ):
                continue
            box = [
                float(x.min()),
                float((y - err).min()),
                float(u.max()),
                float(v.max()),
            ]
            labels = [
                (abs(l - box[0]) + abs(b - box[1]), s)
                for l, t, r, b, s, *_ in words
                if box[0] - 42 < l < box[0] + 10
                and box[1] - 75 < b < box[1] + 10
                and re.fullmatch(r"\(?[a-zA-Z][.)]?", s)
            ]
            # A shared column heading may span two rows of assay plots.
            # Significance annotations are not condition names.
            headings = [
                (box[1] - b, s)
                for l, t, r, b, s, *_ in words
                if box[0] < (l + r) / 2 < box[2]
                and box[1] - 110 < b < box[1]
                and re.search("[A-Za-z]{2,}", s)
                and not re.search(
                    r"^(?:p[<=>]|ctrl$|control$|ns$|nM$|μM$)", s, re.IGNORECASE
                )
            ]
            legend = " ".join(
                s
                for l, t, r, b, s, *_ in words
                if box[0] - 5 < l < box[2]
                and box[3] < t < box[3] + 38
                and re.search(r"[A-Za-z]{2,}", s)
            )
            label = min(labels)[1] if labels else min(headings, default=(0, ""))[1]
            if legend and re.search(
                r"steps|bouts|minutes|hours|group|dose|treatment", legend, re.IGNORECASE
            ):
                label = legend
            yield {
                "page": number,
                "box": box,
                "label": label,
                "h": h.tolist(),
                "e": err.tolist(),
            }


def clones(series):
    for a, b in itertools.combinations(series, 2):
        if (
            not a["label"]
            or not b["label"]
            or a["label"] == b["label"]
            or len(a["h"]) != len(b["h"])
        ):
            continue
        errors = []
        for field in ("h", "e"):
            p, q = [np.asarray(z[field]) for z in (a, b)]
            errors.append(float(np.sqrt(np.mean((p / max(p) - q / max(q)) ** 2))))
        ratio = [np.array(z["e"]) / z["h"] for z in (a, b)]
        errors.append(float(np.sqrt(np.mean((ratio[0] - ratio[1]) ** 2))))
        if max(errors) < 0.005:
            yield {"detector": "D1", "left": a, "right": b, "rmse": errors}


NUM = r"[-+]?\d*\.\d+|[-+]?\d+"
CI = re.compile(
    rf"(?<![\d.])({NUM})\s*[\[(]\s*({NUM})\s*(?:,|;|to|–|-)\s*({NUM})\s*[\])]",
    re.IGNORECASE,
)
MEASURE = re.compile(
    r"\b(OR|RR|HR|SMD|MD|odds ratio|risk ratio|hazard ratio|mean difference)\b",
    re.IGNORECASE,
)


def printed_rows(words):
    lines = defaultdict(list)
    for l, t, r, b, s, *_ in sorted(words, key=lambda w: w[1] + w[3]):
        mid = (b + t) / 2
        key = next(reversed(lines), -1e4)
        lines[key if mid - key < 2 else mid].append((l, s))
    headers = []
    records = []
    for y, line in lines.items():
        line.sort()
        text = " ".join(s for _, s in line).replace("−", "-")
        if "95" in text and re.search(
            r"\bCI\b|confidence interval", text, re.IGNORECASE
        ):
            for m in MEASURE.finditer(text):
                headers.append((y, m[1].upper()))
        matches = list(CI.finditer(text))
        if len(matches) != 1:
            continue
        m = matches[0]
        est, lo, hi = map(float, m.groups())
        if lo < est < hi:
            offset = len(text[: m.start()].split())
            records.append(
                (y, line[min(offset, len(line) - 1)][0], [lo, est, hi], text)
            )
    return headers, records


def fit_plot(rows, null, log):
    """Robust origin-constrained fit, then refit excluding entire discordant rows."""
    studies = [r for r in rows if not r["pooled"]]
    if len(studies) < 4 or (log and any(r["ci"][0] <= 0 for r in rows)):
        return
    values = np.array([r["ci"] for r in studies])
    if log:
        values = np.log(values)
    actual = np.array([r["x"] for r in studies]) - null
    informative = np.abs(values) > 0.00001
    if not informative.any():
        return
    scale = np.median(actual[informative] / values[informative])
    if scale <= 0:
        return
    good = np.max(abs(actual - values * scale), axis=1) < 1.25
    if good.sum() < 4 or good.mean() < 0.65 or np.ptp(actual[good, 1]) < 8:
        return
    a = actual[good].ravel()
    z = values[good].ravel()
    scale = float(a @ z / (z @ z))
    r2 = float(1 - np.sum((a - z * scale) ** 2) / np.sum((a - a.mean()) ** 2))
    if r2 <= 0.999:
        return
    mismatches = []
    for row in rows:
        expected = null + scale * (np.log(row["ci"]) if log else np.array(row["ci"]))
        residual = abs(expected - row["x"])
        limit = max(5, scale * math.log(1.15) if log else np.ptp(a) * 0.08)
        # Marker positions remain testable on plain uncapped lines.
        # Endpoints only qualify with positive evidence that both caps were drawn.
        if (max(residual) if row["closed"] else residual[1]) > limit:
            mismatches.append(dict(row, expected=expected.tolist()))
    return {
        "null": null,
        "log": log,
        "scale": scale,
        "r2": r2,
        "inliers": int(good.sum()),
        "rows": len(rows),
        "mismatches": mismatches,
    }


def forests(number, geo, words):
    rects, diamonds, vertical, horizontal = geo
    headers, records = printed_rows(words)
    if not headers or len(records) < 4:
        return
    squares = [
        ((l + r) / 2, (t + b) / 2)
        for l, t, r, b, filled in rects
        if filled and 1.3 < r - l <= 18 and 0.8 < (b - t) / (r - l) < 1.25
    ]
    used = set()
    for null, top, bottom in vertical:
        if bottom - top < 34:
            continue
        nearby = [h for h in headers if top - 60 < h[0] < top + 12]
        if not nearby:
            continue
        measure = max(nearby)[1]
        rows = []
        for y, x, ci, text in records:
            if not top - 2 <= y <= bottom + 2:
                continue
            shapes = [
                ([l, (l + r) / 2, r], True, True)
                for l, t, r, b in diamonds
                if r - l > 1.6 * (b - t)
                and abs((t + b) / 2 - y) < 2.5
                and l < null + 220
                and r > null - 220
            ]
            for cx, cy in squares:
                if abs(cy - y) > 2.5 or abs(cx - null) > 220:
                    continue
                for hy, l, r in horizontal:
                    if abs(hy - cy) > 0.55 or not l < cx < r:
                        continue
                    # Both end caps must be visible. This also excludes one-sided truncation.
                    closed = all(
                        any(
                            abs(vx - edge) < 0.65
                            and t < hy - 0.45
                            and b > hy + 0.45
                            and b - t < 14
                            for vx, t, b in vertical
                        )
                        for edge in (l, r)
                    )
                    shapes.append(([l, cx, r], False, closed))
            if len(shapes) == 1:
                coords, pooled, closed = shapes[0]
                rows.append(
                    {
                        "y": y,
                        "column": x,
                        "ci": ci,
                        "text": text,
                        "x": coords,
                        "pooled": pooled,
                        "closed": closed,
                    }
                )
        if len(rows) < 4 or np.ptp([r["column"] for r in rows]) > 18:
            continue
        key = tuple(r["y"] for r in rows)
        fit = fit_plot(rows, null, measure not in ("MD", "SMD", "MEAN DIFFERENCE"))
        if fit and key not in used:
            used.add(key)
            yield dict(fit, page=number, measure=measure)


def analyze(entry):
    key, row = entry
    obj = json.loads(
        gzip.decompress((OUT / "geometry" / (key + ".json.gz")).read_bytes())
    )
    series = []
    plots = []
    for page, geo, words in obj["pages"]:
        series.extend(panels(page, geo, words))
        plots.extend(forests(page, geo, words))
    if series:
        # PDF drawing operators also include off-page objects in clipped forms.
        with pdf.open(row["paths"][0]) as doc:
            visible = {
                n: doc[n - 1].rect * doc[n - 1].derotation_matrix
                for n in {s["page"] for s in series}
            }
        series = [s for s in series if visible[s["page"]].contains(pdf.Rect(s["box"]))]
    hits = list(clones(series)) + [
        dict(f, detector="D2") for f in plots if f["mismatches"]
    ]
    return {
        "key": key,
        "pid": row["pid"],
        "pages": obj["n"],
        "panels": series,
        "forests": plots,
        "hits": hits,
    }


def asset_index(files, base):
    pids = {v["pid"] for v in files.values()}
    xmls = defaultdict(list)
    images = defaultdict(list)
    for p in sorted(base.rglob("*")):
        if base != OUT / "fresh" and OUT in p.parents:
            continue
        if p.suffix.lower() in (".jpg", ".jpeg", ".png"):
            images[p.stem].append(p)
        elif re.fullmatch(
            r"(?:PMC\d+(?:\.\d+)?|article|fulltext)\.xml(?:\.gz)?", p.name
        ):
            matches = PMC.findall(str(p))
            if matches and matches[-1] in pids:
                xmls[matches[-1]].append(p)
    found = defaultdict(dict)
    for pid, paths in xmls.items():
        for path in paths:
            try:
                raw = path.read_bytes()
                tree = ET.fromstring(
                    gzip.decompress(raw) if path.suffix == ".gz" else raw
                )
            except (OSError, ET.ParseError):
                continue
            for label, name in graphics(tree):
                for im in images.get(Path(name).stem, []):
                    matches = PMC.findall(str(im))
                    if matches and matches[-1] != pid:
                        continue
                    if not matches and (len(im.stem) < 10 or len(images[im.stem]) > 1):
                        continue
                    key = (label, digest(im.read_bytes()))
                    found[pid].setdefault(
                        key,
                        {
                            "label": label,
                            "image": str(im),
                            "xml": str(path),
                            "sha": key[1],
                        },
                    )
    return {pid: list(rows.values()) for pid, rows in found.items()}


def placements(doc, labels):
    locations = defaultdict(list)
    for page in doc:
        captions = []
        for x, y, u, b, text, *_ in page.get_text("blocks"):
            m = FIG.match(text)
            if (
                m
                and int(m[1]) in labels
                and not re.match(
                    r"\s+(shows?|illustrates?|depicts?|presents?|summarizes?)\b",
                    text[m.end() :],
                    re.IGNORECASE,
                )
            ):
                captions.append((int(m[1]), x, y, u, text[:600]))
        if not captions:
            continue
        images = [pdf.Rect(im["bbox"]) for im in page.get_image_info()]
        for n, x, y, u, text in captions:
            for box in images:
                gap = y - box.y1
                overlap = min(u, box.x1) - max(x, box.x0)
                if (
                    -3 <= gap < 65
                    and min(box.width, box.height) >= 65
                    and overlap > 0.45 * min(u - x, box.width)
                ):
                    locations[n].append(
                        {"page": page.number + 1, "box": list(box), "caption": text}
                    )
    return locations


def pair_images(doc, row):
    a = cv.imread(row["image"], cv.IMREAD_GRAYSCALE)
    if a is None or min(a.shape) < 128:
        return
    box = pdf.Rect(row["box"])
    if abs(math.log((a.shape[1] / a.shape[0]) / (box.width / box.height))) > 0.12:
        return
    factor = min(1.0, 720 / max(a.shape))
    a = cv.resize(a, None, fx=factor, fy=factor, interpolation=cv.INTER_AREA)
    scale = min(4.0, max(1.5, a.shape[1] / box.width))
    page = doc[row["page"] - 1]
    pix = page.get_pixmap(
        clip=box * page.rotation_matrix,
        matrix=pdf.Matrix(scale, scale),
        colorspace=pdf.csGRAY,
        annots=False,
    )
    if min(pix.width, pix.height) < 80:
        return
    b = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    if page.rotation:
        b = np.rot90(b, page.rotation // 90)
    return a, cv.resize(b, a.shape[::-1], interpolation=cv.INTER_AREA)


def divergence(a, b):
    """Local, displacement-tolerant comparison. Require adjacent discordant tiles
    and matching textured anchors in the same figure. Unregistered pairs abstain.
    """
    h, w = a.shape
    side = max(26, min(h, w) // 8)
    pad = max(8, side // 4)
    a, b = [cv.GaussianBlur(im, (7, 7), 1.45) for im in (a, b)]
    anchors = []
    changed = []
    for y in range(0, h - side + 1, side):
        for x in range(0, w - side + 1, side):
            tile = a[y : y + side, x : x + side]
            other = b[y : y + side, x : x + side]
            if min(cv.meanStdDev(t)[1].item() for t in (tile, other)) < 13:
                continue
            roi = b[max(0, y - pad) : y + side + pad, max(0, x - pad) : x + side + pad]
            score = float(cv.matchTemplate(roi, tile, cv.TM_CCOEFF_NORMED).max())
            if score < 0.32 and (
                x < pad or y < pad or x + side + pad > w or y + side + pad > h
            ):
                # The full tile can extend beyond the cropped figure. Test the common interior.
                inset = side // 5
                score = float(
                    cv.matchTemplate(
                        roi, tile[inset:-inset, inset:-inset], cv.TM_CCOEFF_NORMED
                    ).max()
                )
            if score > 0.88:
                anchors.append((x, y))
            if score < 0.32 and max(np.mean(t > 244) for t in (tile, other)) < 0.7:
                changed.append((x, y))
    adjacent = [
        (x, y)
        for x, y in changed
        if any(
            (x + i, y + j) in changed
            for i, j in ((side, 0), (-side, 0), (0, side), (0, -side))
        )
    ]
    return {
        "anchors": len(anchors),
        "changed": adjacent,
        "side": side,
        "hit": len(anchors) >= 4 and len(adjacent) >= 2,
    }


def delivery(doc, assets):
    boxes = placements(doc, {a["label"] for a in assets})
    for asset in assets:
        locations = boxes[asset["label"]]
        if len(locations) != 1:
            continue
        row = dict(asset, **locations[0])
        pair = pair_images(doc, row)
        if pair is None:
            continue
        a, b = pair
        score = float(cv.matchTemplate(a, b, cv.TM_CCOEFF_NORMED).item())
        result = divergence(a, b)
        yield dict(row, score=score, **result)


def delivery_job(item):
    key, row, assets = item
    with pdf.open(row["paths"][0]) as doc:
        pairs = list(delivery(doc, assets))
    return {"key": key, "pid": row["pid"], "pairs": pairs}


def run_delivery(group, files, assets):
    jobs = [
        (k, v, assets[v["pid"]]) for k, v in sorted(files.items()) if v["pid"] in assets
    ]
    start = time.monotonic()
    results = []
    with mp.Pool(4, maxtasksperchild=50) as pool:
        for i, result in enumerate(pool.imap(delivery_job, jobs), 1):
            results.append(result)
            if i % 100 == 0:
                print(i, len(jobs), round(time.monotonic() - start, 2), flush=True)
    save(group + "_delivery.json", results)
    return time.monotonic() - start


def fresh_inventory():
    prior = set(load("prior.json")) | known_ids()
    entries = {}
    for row in load("fresh.json"):
        pid = row["pmcid"]
        assert pid not in prior and row["doi"].upper() not in prior
        prior.update((pid, row["doi"].upper()))
        assert row["citations"] >= 50
        path = OUT / "fresh" / pid / (pid + ".pdf")
        entries[digest(path.read_bytes())] = {"pid": pid, "paths": [str(path)]}
    assert len(entries) == 60
    save("new.json", entries)
    return entries


def measure_delivery():
    files = fresh_inventory()
    assets = asset_index(files, OUT / "fresh")
    save("new_main.json", assets)
    save("cached_main.json", asset_index(load("inventory.json"), Path("data")))
    times = {}
    for group, docs, figs in [
        ("new", files, assets),
        ("cached", load("inventory.json"), load("cached_main.json")),
    ]:
        times[group] = run_delivery(group, docs, figs)
        print(group, times[group], flush=True)
        save("delivery_times.json", times)


def vector_run(group, files):
    start = time.monotonic()
    with mp.Pool(4) as pool:
        rows = pool.map(analyze, sorted(files.items()), chunksize=8)
    save(group + "_vector.json", rows)
    return time.monotonic() - start


def new_vectors():
    files = load("new.json")
    elapsed = batch(extract, list(files.items()), 3)
    save("new_times.json", {"extract": elapsed, "analysis": vector_run("new", files)})


def register(a, b):
    cv.setRNGSeed(181)
    sift = cv.SIFT_create(nfeatures=1400)
    (ka, da), (kb, db) = [sift.detectAndCompute(im, None) for im in (a, b)]
    if min(len(ka), len(kb)) < 12:
        return
    pairs = cv.BFMatcher().knnMatch(da, db, k=2)
    matches = [
        (ka[m.queryIdx].pt, kb[m.trainIdx].pt)
        for m, n in pairs
        if m.distance < 0.68 * n.distance
    ]
    if len(matches) < 12:
        return
    src, dst = np.float32(matches).transpose(1, 0, 2).copy()
    mat, mask = cv.estimateAffine2D(src, dst, ransacReprojThreshold=2)
    if (
        mat is None
        or mask.sum() < 12
        or np.max(abs(mat[:, :2] - np.eye(2))) > 0.17
        or np.max(abs(mat[:, 2])) > max(a.shape) * 0.18
    ):
        return
    if np.min(np.ptp(src[mask.ravel() > 0], axis=0) / a.shape[::-1]) < 0.16:
        return
    aligned = cv.warpAffine(
        b,
        mat,
        a.shape[::-1],
        flags=cv.INTER_LINEAR | cv.WARP_INVERSE_MAP,
        borderValue=255,
    )
    return aligned, mat, int(mask.sum())


def confirm(pair, a, b):
    fit = register(a, b)
    if fit is None:
        return
    aligned, mat, inliers = fit
    side = pair["side"]
    # A plausible translation, crop, or modest change in magnification vetoes a tile.
    aa, bb = [cv.GaussianBlur(im, (5, 5), 1.2) for im in (a, aligned)]
    bad = []
    for x, y in pair["changed"]:
        corners = np.array([[x, y, 1], [x + side, y + side, 1]]) @ mat.T
        if np.any(corners < 0) or np.any(corners > a.shape[::-1]):
            continue
        margin = side // 2
        roi = bb[
            max(0, y - margin) : y + side + margin,
            max(0, x - margin) : x + side + margin,
        ]
        tile = aa[y : y + side, x : x + side]
        if cv.meanStdDev(bb[y : y + side, x : x + side])[1].item() < 11:
            continue
        best = max(
            float(
                cv.matchTemplate(
                    roi, cv.resize(tile, None, fx=f, fy=f), cv.TM_CCOEFF_NORMED
                ).max()
            )
            for f in (0.92, 1.0, 1.08)
        )
        if best < 0.38:
            bad.append([x, y, round(best, 5)])
    if any(
        abs(x - u) + abs(y - v) == side
        for (x, y, _), (u, v, _) in itertools.combinations(bad, 2)
    ):
        return dict(
            pair, detector="D3", matrix=mat.tolist(), inliers=inliers, discordant=bad
        )


def review_pairs(entry):
    group, row, path = entry
    results = []
    with pdf.open(path) as doc:
        for pair in row["pairs"]:
            if not pair["hit"]:
                continue
            a, b = pair_images(doc, pair)
            result = confirm(pair, a, b)
            if result:
                results.append(
                    dict(result, pid=row["pid"], key=row["key"], group=group)
                )
    return results


def filter_delivery(group):
    files = load("new.json" if group == "new" else "inventory.json")
    jobs = [
        (group, row, files[row["key"]]["paths"][0])
        for row in load(group + "_pairs.json")
        if any(p["hit"] for p in row["pairs"])
    ]
    with mp.Pool(4) as pool:
        hits = list(itertools.chain.from_iterable(pool.map(review_pairs, jobs)))
    return hits


def notices(pid, xml):
    tree = ET.parse(xml)
    pmid = tree.findtext('.//article-meta/article-id[@pub-id-type="pmid"]')
    doi = tree.findtext('.//article-meta/article-id[@pub-id-type="doi"]')
    folder = OUT / "notices" / pid
    folder.mkdir(parents=True, exist_ok=True)
    time.sleep(0.6)
    raw = fetch(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        db="pubmed",
        id=pmid,
        retmode="xml",
    )
    (folder / "pubmed.xml").write_bytes(raw)
    pm = ET.fromstring(raw)
    assert pm.findtext(".//MedlineCitation/PMID") == pmid
    cr = json.loads(fetch("https://api.crossref.org/works/" + doi))["message"]
    assert cr["DOI"].lower() == doi.lower()
    save("notices/" + pid + "/crossref.json", cr)
    time.sleep(1.05)
    updates = json.loads(
        fetch("https://api.crossref.org/works", filter="updates:" + doi, rows=20)
    )["message"]
    save("notices/" + pid + "/updates.json", updates)
    title = " ".join("".join(tree.find(".//article-title").itertext()).split())
    query = '"' + title.replace('"', "") + '"[ti] NOT ' + pmid + "[uid]"
    others = eutils("esearch", term=query, retmax=30)["esearchresult"]
    result = {
        "doi": doi,
        "pmid": pmid,
        "pmcid": pid,
        "citations": cr["is-referenced-by-count"],
        "title": title,
        "related": [x.attrib for x in tree.findall(".//related-article")],
        "pubmed": [
            (x.attrib, "".join(x.itertext())) for x in pm.iter("CommentsCorrections")
        ],
        "types": [x.text for x in pm.iter("PublicationType")],
        "updates": updates["total-results"],
        "crossref": {k: cr.get(k) for k in ["updated-by", "update-to", "relation"]},
        "other_titles": others["idlist"],
    }
    save("notices/" + pid + "/check.json", result)
    print(result, flush=True)


def delivery_overlay(hit):
    folder = OUT / "review"
    folder.mkdir(exist_ok=True)
    path = load("new.json" if hit["group"] == "new" else "inventory.json")[hit["key"]][
        "paths"
    ][0]
    with pdf.open(path) as doc:
        a, b = pair_images(doc, hit)
    canvas = cv.cvtColor(np.hstack((a, b)), cv.COLOR_GRAY2BGR)
    for x, y, _ in hit["discordant"]:
        s = hit["side"]
        pts = np.float64([[x, y, 1], [x + s, y, 1], [x + s, y + s, 1], [x, y + s, 1]])
        for shape in (pts[:, :2], pts @ np.array(hit["matrix"]).T + [a.shape[1], 0]):
            cv.polylines(canvas, [np.int32(shape)], True, (20, 60, 245), 1)
    name = folder / f"{hit['pid']}-fig{hit['label']}.png"
    cv.imwrite(str(name), canvas)
    return str(name)


def locate(page, asset, caption):
    """Locate a composite or vector figure by matching ORB points above its caption."""
    a = cv.imread(asset["image"], 0)
    if a is None or min(a.shape) < 128 or page.rotation:
        return
    x, y, u, _, text = caption[:5]
    if y < 95:
        return
    scale = min(1.0, 600 / max(a.shape))
    a = cv.resize(a, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    clip = pdf.Rect(0, 0, page.rect.width, y)
    pix = page.get_pixmap(clip=clip, colorspace=pdf.csGRAY, annots=False)
    b = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, -1)
    cv.setRNGSeed(181)
    orb = cv.ORB_create(nfeatures=1150, edgeThreshold=10)
    (ka, da), (kb, db) = [orb.detectAndCompute(im, None) for im in (a, b)]
    if min(len(ka), len(kb)) < 15:
        return
    pairs = cv.BFMatcher(cv.NORM_HAMMING).knnMatch(da, db, k=2)
    matches = [
        (ka[m.queryIdx].pt, kb[m.trainIdx].pt)
        for m, n in pairs
        if m.distance < 0.74 * n.distance
    ]
    if len(matches) < 12:
        return
    src, dst = np.float32(matches).transpose(1, 0, 2).copy()
    mat, mask = cv.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2.5)
    if mat is None or mask.sum() < 12 or abs(mat[0, 1]) > 0.015 or mat[0, 0] <= 0:
        return
    if np.min(np.ptp(src[mask.ravel() > 0], axis=0) / a.shape[::-1]) < 0.23:
        return
    l, t = mat[:, 2]
    r, v = mat @ np.array([a.shape[1], a.shape[0], 1])
    if (
        min(l, t) < -6
        or r > page.rect.width + 6
        or not -10 < y - v < 70
        or min(u, r) <= max(x, l)
    ):
        return
    return {
        "page": page.number + 1,
        "box": [float(z) for z in (l, t, r, v)],
        "caption": text[:600],
        "orb": int(mask.sum()),
    }


def composite_job(job):
    row, path, assets = job
    with pdf.open(path) as doc:
        labels = {r["label"] for r in assets}
        captions = defaultdict(list)
        for p in doc:
            for cap in p.get_text("blocks"):
                m = FIG.match(cap[4])
                if m and int(m[1]) in labels:
                    captions[int(m[1])].append((p.number, cap))
        for asset in assets:
            matches = []
            for i, cap in captions[asset["label"]]:
                place = locate(doc[i], asset, cap)
                if place:
                    matches.append(place)
            if len(matches) != 1:
                continue
            pair = dict(asset, **matches[0])
            planes = pair_images(doc, pair)
            if planes:
                a, b = planes
                row["pairs"].append(
                    dict(
                        pair,
                        score=float(cv.matchTemplate(a, b, cv.TM_CCOEFF_NORMED).item()),
                        **divergence(a, b),
                    )
                )
    return row


def complete_pairs(group):
    files = load("new.json" if group == "new" else "inventory.json")
    assets = load(group + "_main.json")
    previous = {r["key"]: r["pairs"] for r in load(group + "_delivery.json")}
    jobs = []
    done = []
    start = time.monotonic()
    for k, doc in sorted(files.items()):
        pid = doc["pid"]
        if pid not in assets:
            continue
        index = {(r["label"], r["sha"]): r for r in assets[pid]}
        main = [r for r in previous.get(k, []) if (r["label"], r["sha"]) in index]
        for r in main:
            del index[r["label"], r["sha"]]
        row = {"key": k, "pid": pid, "pairs": main}
        if index:
            jobs.append((row, doc["paths"][0], list(index.values())))
        else:
            done.append(row)
    with mp.Pool(6, maxtasksperchild=30) as pool:
        for i, row in enumerate(pool.imap_unordered(composite_job, jobs), 1):
            done.append(row)
            if i % 100 == 0:
                print(i, len(jobs), time.monotonic() - start, flush=True)
    save(group + "_pairs.json", sorted(done, key=lambda r: r["key"]))
    print(
        group, sum(len(r["pairs"]) for r in done), time.monotonic() - start, flush=True
    )
    return time.monotonic() - start


def replay_pairs(job):
    row, path = job
    if not row["pairs"]:
        return 0
    with pdf.open(path) as doc:
        for pair in row["pairs"]:
            assert digest(Path(pair["image"]).read_bytes()) == pair["sha"]
            a, b = pair_images(doc, pair)
            result = divergence(a, b)
            assert result["anchors"] == pair["anchors"]
            assert [list(p) for p in result["changed"]] == pair["changed"]
            assert result["hit"] == pair["hit"]
    return len(row["pairs"])


def replay():
    """Re-evaluate every frozen vector primitive set and every matched raster pair."""
    start = time.monotonic()
    report = {}
    hits = []
    for group, name in [("new", "new.json"), ("cached", "inventory.json")]:
        files = load(name)
        with mp.Pool(6, maxtasksperchild=70) as pool:
            vectors = pool.map(analyze, sorted(files.items()), chunksize=6)
            assert vectors == load(group + "_vector.json")
            print(group, len(vectors), "vector records reproduced", flush=True)
            jobs = [
                (row, files[row["key"]]["paths"][0])
                for row in load(group + "_pairs.json")
            ]
            pairs = sum(pool.map(replay_pairs, jobs))
            print(group, pairs, "pairs reproduced", flush=True)
        hits.extend(filter_delivery(group))
        report[group] = {"vectors": len(vectors), "pairs": pairs}
    assert hits == load("final_delivery.json")
    report["seconds"] = time.monotonic() - start
    save("replay.json", report)


def sweep():
    prepare()
    measure_delivery()
    new_vectors()
    save(
        "vector_times.json",
        {
            "cached": vector_run("cached", load("inventory.json")),
            "new": load("new_times.json")["analysis"],
        },
    )
    save("composite_times.json", {g: complete_pairs(g) for g in ("new", "cached")})
    start = time.monotonic()
    hits = filter_delivery("new") + filter_delivery("cached")
    save("final_delivery.json", hits)
    save("filter_times.json", time.monotonic() - start)
    for h in hits:
        delivery_overlay(h)


if __name__ == "__main__":
    actions = {"discover": discover, "sweep": sweep, "replay": replay}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        raise SystemExit(
            "Use discover, sweep or replay from the repository root via python -m tools.scanners.pdf_bar_forest_delivery_forensics_scanner"
        )
    OUT.mkdir(parents=True, exist_ok=True)
    actions[sys.argv[1]]()
