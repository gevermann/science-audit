"""Run .venv/bin/python -m tools.scanners.vector_km_scatter_scanner {collect,test,scan,publish}.

All geometric matches are review leads. Neither shared source data nor a
misread plot establishes fabrication. Only publish explicit human adjudications.
"""

import argparse
import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations, pairwise
from xml.etree import ElementTree

import numpy as np
import pymupdf as fitz
import requests
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree

from tools import db
from tools.ingest import PMC_S3_BASE

ROOT = db.ROOT_DIR / "data/sweeps/vector_km_scatter"
CACHE = ROOT.parent / "registry_xray"
NAME = "vector_km_scatter_scanner"
QUERY = (
    "OPEN_ACCESS:y AND IN_PMC:y AND SRC:MED AND CITED:[200 TO *] AND "
    '(TITLE_ABS:"overall survival" OR TITLE_ABS:"progression-free survival") AND '
    "(TITLE:cancer OR TITLE:carcinoma OR TITLE:melanoma OR TITLE:lymphoma OR TITLE:leukemia) "
    'AND (PUB_TYPE:"Clinical Trial" OR TITLE:"phase 3" OR TITLE:"phase 2")'
)


def save(name, data):
    (ROOT / name).write_text(json.dumps(data, indent=2, ensure_ascii=False))


def load(name):
    return json.loads((ROOT / name).read_text())


def fetch(p):
    pmc = p["pmcid"]
    try:
        r = requests.get(PMC_S3_BASE, params={"list-type": 2, "prefix": pmc + "."}, timeout=30)
        r.raise_for_status()
        keys = [
            k.text
            for k in ElementTree.fromstring(r.content).findall(".//{*}Key")
            if re.fullmatch(rf"({pmc}\.\d+)/\1\.pdf", k.text)
        ]
        if not keys:
            raise ValueError("no versioned PDF object")
        key = max(keys, key=lambda k: int(k.split(".")[1].split("/")[0]))
        pdf = ROOT / "pdf" / (pmc + ".pdf")
        if not pdf.exists():
            r = requests.get(PMC_S3_BASE + "/" + key, timeout=60)
            r.raise_for_status()
            with fitz.open(stream=r.content, filetype="pdf") as doc:
                if not len(doc) or doc.needs_pass:
                    raise ValueError("inaccessible PDF")
            pdf.write_bytes(r.content)
        return {
            "pmcid": pmc,
            "title": p["title"],
            "doi": p.get("doi"),
            "year": int(p["pubYear"]),
            "journal": p.get("journalTitle"),
            "citations": int(p["citedByCount"]),
            "key": key,
            "source": "fresh",
            "size": pdf.stat().st_size,
        }
    except (ValueError, requests.RequestException, ElementTree.ParseError, fitz.FileDataError) as exc:
        return {"pmcid": pmc, "error": str(exc)}


def collect():
    (ROOT / "pdf").mkdir(exist_ok=True, parents=True)
    start = time.monotonic()
    if not (ROOT / "search.json").exists():
        r = requests.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": QUERY, "format": "json", "pageSize": 250},
            timeout=90,
        )
        r.raise_for_status()
        save("search.json", r.json())
    cached = [
        dict(p, source="registry_xray")
        for p in json.loads((CACHE / "pdf_papers.json").read_text())
        if (CACHE / "pdf" / (p["pmcid"] + ".pdf")).exists()
        and not re.search(r"^(correction|erratum|.*retraction)", p["title"], re.IGNORECASE)
        and re.search(
            r"cancer|carcinoma|lymphoma|leukemia|sarcoma|melanoma|glioma|glioblastoma",
            p["title"],
            re.IGNORECASE,
        )
    ][:70]
    existing = {f.stem for f in ROOT.parent.rglob("PMC*.pdf") if ROOT not in f.parents}
    rows = {
        p["pmcid"]: p
        for p in load("search.json")["resultList"]["result"]
        if p.get("pmcid")
        and p["pmcid"] not in existing
        and p["isOpenAccess"] == "Y"
        and int(p["citedByCount"]) >= 200
    }
    queue = sorted(rows.values(), key=lambda p: -int(p["citedByCount"]))
    fresh, failures = [], []
    with ThreadPoolExecutor(8) as pool:
        while len(fresh) < 80 and queue:
            size = min(16, 80 - len(fresh))
            for row in pool.map(fetch, queue[:size]):
                (failures if "error" in row else fresh).append(row)
            del queue[:size]
            print(len(fresh), "downloaded,", len(failures), "failed", flush=True)
    save(
        "collection.json",
        {
            "cached": len(cached),
            "fresh": len(fresh),
            "failures": failures,
            "elapsed": time.monotonic() - start,
        },
    )
    if len(fresh) < 60 or len(cached + fresh) < 100:
        raise RuntimeError("Insufficient eligible papers")
    save("papers.json", cached + fresh)


def plot_boxes(paths):
    """Join axes at the lower left, including separate paths and boxed panels."""
    horizontal, vertical, boxes = set(), set(), set()
    for path in paths:
        r = path["rect"]
        if max(r.width, r.height) < 32:
            continue
        for item in path["items"]:
            kind, a = item[:2]
            if kind == "qu":
                kind, a = "re", a.rect
            if kind == "re" and a.width >= 48 and a.height >= 32:
                boxes.add(tuple(a))
            if kind != "l":
                continue
            b = item[2]
            if abs(a.y - b.y) < 0.15 and abs(a.x - b.x) >= 48:
                horizontal.add((min(a.x, b.x), a.y, max(a.x, b.x)))
            if abs(a.x - b.x) < 0.15 and abs(a.y - b.y) >= 32:
                vertical.add((a.x, min(a.y, b.y), max(a.y, b.y)))
    for x, y, right in horizontal:
        for left, top, bottom in vertical:
            if abs(x - left) < 2 and abs(bottom - y) < 2:
                boxes.add((left, top, right, y))
    return sorted(boxes, key=lambda b: ((b[2] - b[0]) * (b[3] - b[1]), b))


def markers(path):
    """Split compound PDF paths at pen lifts. Keep compact closed symbols."""

    def symbol(r, kind):
        if (
            0.4 <= min(r.width, r.height)
            and max(r.width, r.height) <= 11
            and 0.32 <= r.width / r.height <= 3.1
        ):
            yield (
                (kind, round(r.width * 4), round(r.height * 4)),
                (round((r.x0 + r.x1) / 2, 3), round((r.y0 + r.y1) / 2, 3)),
            )

    def polygon(points):
        if 3 <= len(points) <= 25 and (
            path["fill"] is not None or path["closePath"] or points[0] == points[-1]
        ):
            x, y = zip(*points)
            yield from symbol(fitz.Rect(min(x), min(y), max(x), max(y)), "path")

    points = []
    for item in path["items"]:
        if points and (item[0] not in ("l", "c") or points[-1] != item[1]):
            yield from polygon(points)
            points = []
        if item[0] == "re":
            yield from symbol(item[1], "rect")
        elif item[0] == "qu":
            yield from symbol(item[1].rect, "quad")
        elif item[0] in ("l", "c"):
            if not points:
                points.append(item[1])
            points.extend(item[2:])
    yield from polygon(points)


def discrete(axis):
    # Reject stacks and regularly quantized coordinates, even with missing ticks.
    values = np.sort(axis)
    gaps = np.diff(values)
    steps = gaps[gaps > 0.015]
    if len(steps) < max(9, len(axis) * 0.55):
        return True
    # Swimmer lanes often have sub-point typesetting jitter. Detect a
    # recurring fundamental spacing even when some lanes have no marker.
    unit = np.median(steps[steps <= np.percentile(steps, 60)])
    if unit >= 0.5 and np.mean(abs(steps / unit - np.rint(steps / unit)) < 0.1) >= 0.95:
        return True
    unit = steps.min()
    if unit < 0.1:
        return False
    indices = np.rint((values - values[0]) / unit)
    return np.max(np.abs(values - np.polyval(np.polyfit(indices, values, 1), indices))) < 0.015


def whiten(points):
    centered = points - points.mean(axis=0)
    eig, vectors = np.linalg.eigh(centered.T @ centered / len(points))
    if eig[0] <= eig[1] * 1e-7:
        return None
    return (centered @ vectors / np.sqrt(eig)) @ vectors.T


def clouds(paths, boxes):
    grouped = defaultdict(set)
    for path in paths:
        for key, center in markers(path):
            grouped[key].add(center)
    for group in grouped.values():
        if len(group) < 25:
            continue
        for box in boxes:
            l, t, r, b = box
            inside = {p for p in group if l - 0.1 <= p[0] <= r + 0.1 and t - 0.1 <= p[1] <= b + 0.1}
            # Never pool several sparse panels into their enclosing frame.
            group.difference_update(inside)
            if len(inside) < 25:
                continue
            points = np.array(sorted(inside))
            if any(discrete(a) for a in points.T) or whiten(points) is None:
                continue
            yield {"box": box, "points": points.tolist()}


def cloud_match(a, b):
    """Whitening leaves an orthogonal transform. Seed ICP by matching extrema."""

    # The ordered eigenvalues of the radially weighted second moment survive
    # arbitrary affine maps after whitening, unlike raw covariance eigenvalues.
    def spectrum(x):
        return np.linalg.eigvalsh((x.T * np.linalg.norm(x, axis=1)) @ x / len(x))

    if not np.allclose(spectrum(a), spectrum(b), rtol=0.01, atol=0.005):
        return None
    radii = np.linalg.norm(b, axis=1)
    u = a[np.argmax(np.linalg.norm(a, axis=1))]
    tree = cKDTree(b)
    for v in b[np.abs(radii - np.linalg.norm(u)) < 0.01]:
        for sign in (1, -1):

            def basis(p):
                return np.array([p, [-p[1], p[0]]]) / np.linalg.norm(p)

            q = basis(u).T @ np.diag([1, sign]) @ basis(v)
            for _ in range(8):
                _, ix = tree.query(a @ q)
                left, _, right = np.linalg.svd(a.T @ b[ix])
                new = left @ right
                if np.max(np.abs(new - q)) < 1e-10:
                    break
                q = new
            dist, ix = tree.query(a @ q)
            error = np.sqrt(np.mean(dist**2) / 2)
            if error < 1e-3 and len(set(ix)) == len(a):
                return float(error)
    return None


SURVIVAL = re.compile(
    r"kaplan[\s–—−-]*meier|overall\s+survival|progression[\s–—−-]*free\s+survival", re.IGNORECASE
)
WEIGHTED = re.compile(
    r"\b(?:weighted|iptw\w*|ipcw\w*|adjusted|weighting|left.truncat\w*|delayed entry)\b", re.IGNORECASE
)
RISK = re.compile(r"\bat\s+risk\b", re.IGNORECASE)


def staircase(path):
    items = path["items"]
    if path["type"] == "f" or len(items) < 6 or any(i[0] != "l" for i in items):
        return
    if any((a[2] - b[1]).norm() > 0.035 for a, b in pairwise(items)):
        return
    points = np.array([items[0][1], *(i[2] for i in items)])
    if points[0, 0] > points[-1, 0]:
        points = points[::-1]
    d = np.diff(points, axis=0)
    if (d < -0.015).any() or (np.min(np.abs(d), axis=1) > 0.015).any():
        return
    # Coalesce consecutive vertical strokes at a tied event time.
    drops = []
    for (x, y), (dx, dy) in zip(points[1:], d):
        if dy > 0.015:
            if drops and x - drops[-1][0] <= 0.015:
                drops.pop()
            drops.append((float(x), float(y)))
    if len(drops) >= 3:
        return points[0], drops


def text_rows(page):
    spans = []
    data = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
    for block in data["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                text = s["text"].strip()
                if not text:
                    continue
                l, t, r, b = s["bbox"]
                if re.fullmatch(r"\d+(?:\s+\d+)+", text):
                    for x, _, end, _, word, *_ in page.get_text(
                        "words", clip=fitz.Rect(l, t, r, b) + (-0.2, -0.2, 0.2, 0.2)
                    ):
                        spans.append((s["origin"][1], (x + end) / 2, word))
                else:
                    spans.append((s["origin"][1], (l + r) / 2, text))
    rows = []
    for y, x, text in sorted(spans):
        if not rows or y - rows[-1][0] > 1.4:
            rows.append((y, []))
        rows[-1][1].append((x, text))
    return [(y, sorted(cells)) for y, cells in rows]


def risk_rows(box, rows):
    l, _, r, b = box
    header = None
    ticks = []
    for y, cells in rows:
        if not b - 1 < y < b + 105:
            continue
        line = " ".join(s for x, s in cells if l - 95 <= x <= l + (r - l) * 0.5)
        if RISK.search(line):
            header = y
        numbers = []
        for x, s in cells:
            match = re.fullmatch(r"(\d+)(?:\s*\(\d+\))?", s)
            if match and l - 4 <= x <= r + 4:
                numbers.append((x, int(match[1])))
        if len(numbers) < 2 or abs(numbers[0][0] - l) > 4:
            continue
        xs, counts = map(np.array, zip(*numbers))
        if counts[0] == 0 and np.all(np.diff(counts) > 0) and y - b <= 22:
            ticks = xs
        if (
            header is None
            or y - header > 48
            or counts[0] < 1
            or np.any(np.diff(counts) > 0)
            or np.min(np.diff(xs)) < 6
        ):
            continue
        if len(ticks) and any(min(abs(ticks - x)) > 2.5 for x in xs):
            continue
        if not len(ticks) and np.ptp(np.diff(xs)) > 2.5:
            continue
        yield {"y": y, "xs": xs.tolist(), "counts": counts.tolist()}


def violations(curve, row):
    # At a boundary, choose the side of each drop most favorable to feasibility.
    x, s = np.array(curve["steps"]).T
    issues = []
    tolerance = max(1.5, abs(x[0] - row["xs"][0]))
    for i, (n, m) in enumerate(zip(row["counts"], row["counts"][1:])):
        a, b = row["xs"][i : i + 2]
        if not m or b > curve["end"] + 1.5:
            continue
        start = s[np.searchsorted(x, a + tolerance, side="right") - 1]
        end = s[max(0, np.searchsorted(x, b - tolerance) - 1)]
        if start > 0 and end / start < m / n - 0.04:
            issues.append({"column": i, "survival_ratio": float(end / start), "risk_ratio": m / n})
    return issues


def km_panels(paths, boxes, rows, excluded):
    panels = defaultdict(list)
    for path in paths:
        if path["rect"].width < 30:
            continue
        stair = staircase(path)
        if stair is None:
            continue
        (x, y), drops = stair
        for box in boxes:
            l, t, r, b = box
            if (
                abs(x - l) > 4
                or not t - 2 <= y <= t + 0.12 * (b - t)
                or drops[-1][1] > b + 0.5
                or path["rect"].x1 > r + 0.1 * (r - l)
            ):
                continue
            # S=1 at the initial plateau. Reject a labeled truncated y-axis.
            labels = [
                s.strip("%")
                for base, cells in rows
                if b - 2 <= base <= b + 5
                for cx, s in cells
                if l - 18 <= cx <= l - 3 and re.fullmatch(r"\d+(?:[.]\d+)?%?", s)
            ]
            if any(float(s) > 0 for s in labels):
                continue
            steps = [(float(x), 1.0)] + [(a, max(0.0, float((b - v) / (b - y)))) for a, v in drops]
            if any(
                np.allclose(c["steps"], steps, atol=0.005, rtol=0)
                for c in panels[box]
                if len(c["steps"]) == len(steps)
            ):
                break
            panels[box].append({"steps": steps, "end": path["rect"].x1})
            break
    for box, curves in panels.items():
        risks = list(risk_rows(box, rows))
        panel = {"box": box, "curves": curves, "risks": risks, "excluded": excluded, "checked": 0}
        if not excluded and len(curves) == len(risks):
            # Test all possible row mappings. A feasible perfect matching clears
            # the panel even if the ordering of arms differs from drawing order.
            matrix = [[violations(c, row) for row in risks] for c in curves]
            costs = np.array([[len(v) for v in line] for line in matrix])
            ii, jj = linear_sum_assignment(costs)
            panel["checked"] = sum(
                1
                for i, j in zip(ii, jj)
                for x, n in zip(risks[j]["xs"][1:], risks[j]["counts"][1:])
                if n and x <= curves[i]["end"] + 1.5
            )
            if costs[ii, jj].sum():
                panel["conflicts"] = matrix
        yield panel


def extract(path):
    out = {"clouds": [], "panels": [], "pages": 0, "survival_pages": 0}
    with fitz.open(path) as doc:
        for page in doc:
            paths = page.get_drawings()
            out["pages"] += 1
            if not paths:
                continue
            boxes = plot_boxes(paths)
            if not boxes:
                continue
            for cloud in clouds(paths, boxes):
                out["clouds"].append(dict(page=page.number + 1, **cloud))
            text = page.get_text()
            if SURVIVAL.search(text):
                out["survival_pages"] += 1
                rows = text_rows(page)
                for panel in km_panels(paths, boxes, rows, bool(WEIGHTED.search(text))):
                    out["panels"].append(dict(page=page.number + 1, **panel))
    return out


def comparisons(papers):
    groups = defaultdict(list)
    for pmc, p in papers.items():
        for field in ("clouds", "panels"):
            for i, panel in enumerate(p[field]):
                ref = [pmc, field, i]
                if field == "clouds":
                    a = whiten(np.array(panel["points"]))
                    groups["V1", len(a)].append((ref, a))
                else:
                    if "conflicts" in panel:
                        yield {"type": "V2-risk", "refs": [ref]}
                    for j, curve in enumerate(panel["curves"]):
                        s = np.array(curve["steps"])[:, 1]
                        if len(s) >= 9 and np.all(s[:-1] > 0):
                            ratios = s[1:] / s[:-1]
                            groups["V2-clone", len(ratios)].append((ref + [j], ratios))
    for (kind, n), group in groups.items():
        for (ra, a), (rb, b) in combinations(group, 2):
            if ra[:3] == rb[:3]:
                continue
            if ra[0] == rb[0]:
                pa, pb = [papers[k][field][i] for k, field, i, *_ in (ra, rb)]
                if pa["page"] == pb["page"] and np.allclose(pa["box"], pb["box"], atol=2):
                    continue
            if kind == "V1":
                error = cloud_match(a, b)
                if error is None:
                    continue
            else:
                error = float(np.max(abs(a - b)))
                if error > 1e-4:
                    continue
            yield {"type": kind, "refs": [ra, rb], "n": n, "error": error}


def pdf_path(p):
    folder = ROOT if p["source"] == "fresh" else CACHE
    return folder / "pdf" / (p["pmcid"] + ".pdf")


def scan():
    start = time.monotonic()
    started = db.utc_now()
    papers = load("papers.json")
    results = {}
    for i, p in enumerate(papers, 1):
        results[p["pmcid"]] = extract(pdf_path(p))
        if i % 10 == 0:
            print(i, round(time.monotonic() - start, 2), flush=True)
    leads = list(comparisons(results))
    panels = [panel for d in results.values() for panel in d["panels"]]
    clouds_found = [c for d in results.values() for c in d["clouds"]]
    metrics = {
        "seconds": time.monotonic() - start,
        "pdfs": len(results),
        "sources": Counter(p["source"] for p in papers),
        "pages": sum(d["pages"] for d in results.values()),
        "clouds": len(clouds_found),
        "points": sum(len(c["points"]) for c in clouds_found),
        "cloud_papers": sum(bool(d["clouds"]) for d in results.values()),
        "km_papers": sum(bool(d["panels"]) for d in results.values()),
        "panels": len(panels),
        "curves": sum(len(p["curves"]) for p in panels),
        "clone_eligible": sum(len(c["steps"]) >= 9 for p in panels for c in p["curves"]),
        "panels_with_rows": sum(bool(p["risks"]) for p in panels),
        "panels_checked": sum(bool(p["checked"]) for p in panels),
        "intervals": sum(p["checked"] for p in panels),
        "candidates": Counter(x["type"] for x in leads),
    }
    metrics["started_at"] = started
    save("features.json", results)
    save("candidates.json", leads)
    save("metrics.json", metrics)
    print(metrics)


def draw_cloud(doc, points, style):
    page = doc.new_page()
    page.draw_rect((30, 30, 550, 400))
    shape = page.new_shape()
    for x, y in points:
        if style == 0:
            shape.draw_circle((x, y), 1.5)
        elif style == 1:
            shape.draw_rect((x - 1, y - 1, x + 1, y + 1))
        else:
            shape.draw_polyline([(x - 2, y), (x, y - 2), (x + 2, y), (x, y + 2), (x - 2, y)])
    shape.finish(fill=[(1, 0, 0), (0, 1, 0), (0, 0, 1)][style], color=None)
    shape.commit()


def draw_km(doc, s, counts, label="", width=320, height=200):
    p = doc.new_page()
    p.insert_text((35, 34), label + " Kaplan-Meier overall survival")
    l, t = 85, 70
    b = t + height
    p.draw_polyline([(l, t), (l, b), (l + width, b)])
    line = [(l, t)]
    for i, value in enumerate(s):
        x = l + width * (i + 0.5) / len(s)
        line.extend([(x, line[-1][1]), (x, b - height * value)])
    p.draw_polyline(line + [(l + width, line[-1][1])], color=(0, 0, 1))
    p.insert_text((22, b + 32), "Number at risk", fontsize=8)
    for i, n in enumerate(counts):
        x = l + i * width / (len(counts) - 1)
        for y, v in [(b + 12, i), (b + 46, n)]:
            p.insert_text((x - fitz.get_text_length(str(v), fontsize=9) / 2, y), str(v), fontsize=9)


def test():
    start = time.monotonic()
    rng = np.random.default_rng(919)
    root = ROOT / "synthetic"
    root.mkdir(exist_ok=True, parents=True)
    results = {}

    def check(doc, name):
        path = root / (name + ".pdf")
        doc.save(path)
        doc.close()
        results[name] = extract(path)

    a, b, control = fitz.open(), fitz.open(), fitz.open()
    sizes = [25, 48, 80, 120]
    for n in sizes:
        cloud = rng.uniform(-1, 1, (n, 2))
        draw_cloud(a, cloud * [180, 130] + [240, 181], 0)
        draw_cloud(a, cloud * [118, 65] + [312, 270], 1)
        draw_cloud(b, cloud @ [[37, 108], [172, -23]] + [282, 215], 2)
        for style in range(3):
            draw_cloud(control, rng.uniform(-1, 1, (n, 2)) * [190, 105] + [267, 190], style)
    grid = np.indices((7, 7)).reshape(2, -1).T * 31 + 55
    for style in [0, 1]:
        draw_cloud(control, grid, style)
        draw_cloud(control, grid[:24], style)
        draw_cloud(control, rng.integers(0, 50, (100, 2)) * 4 + 60, style)
    # Two 20-point panels share one outer figure frame. Neither is eligible.
    page = control.new_page()
    page.draw_rect((10, 10, 580, 220))
    for left in [25, 300]:
        page.draw_rect((left, 25, left + 245, 205))
        for pt in rng.uniform([left + 5, 30], [left + 239, 202], size=(20, 2)):
            page.draw_circle(pt, 1.5)
    lanes = np.column_stack((rng.uniform(55, 390, 40), np.arange(40) * 6 + 60 + rng.uniform(-0.12, 0.12, 40)))
    draw_cloud(control, lanes, 1)
    check(a, "source")
    check(b, "cross")
    check(control, "independent")
    assert len(results["independent"]["clouds"]) == 12
    assert [len(p["points"]) for p in results["cross"]["clouds"]] == sizes

    a, b, control = fitz.open(), fitz.open(), fitz.open()
    for i in range(4):
        s = 1 - np.cumsum(rng.integers(10, 55, size=12)) / 1000
        counts = [1000] + [round(v * 1000) for v in s[2::3]]
        draw_km(a, s, counts)
        draw_km(b, s, counts, width=417, height=137)
        # The first interval reports fewer losses than the curve requires.
        draw_km(a, 1 - np.cumsum(rng.uniform(0.03, 0.065, 12)), [1000, 995, 640, 280, 25])
        draw_km(control, 1 - np.cumsum(rng.integers(10, 31, 12)) / 1000, [1000, 850, 620, 410, 150])
        draw_km(
            control,
            1 - np.cumsum(rng.uniform(0.03, 0.065, 12)),
            [1000, 995, 640, 280, 25],
            ["IPTW", "Weighted", "Adjusted", "Inverse probability weighting"][i],
        )
    check(a, "trial")
    check(b, "other")
    check(control, "clean")
    assert sum(p["checked"] for p in results["clean"]["panels"]) == 16
    assert len(results["clean"]["panels"]) == 8
    assert sum(p["checked"] for p in results["trial"]["panels"]) == 32
    leads = list(comparisons(results))
    expected = set()
    for i in range(4):
        for x, y in combinations([("source", 2 * i), ("source", 2 * i + 1), ("cross", i)], 2):
            expected.add(("V1", x, y))
        expected.add(("V2-clone", ("trial", 2 * i), ("other", i)))
        expected.add(("V2-risk", ("trial", 2 * i + 1)))
    got = {(h["type"], *((ref[0], ref[2]) for ref in h["refs"])) for h in leads}
    assert got == expected and len(got) == len(leads), (expected - got, got - expected)
    summary = {
        "seconds": time.monotonic() - start,
        "pdfs": len(results),
        "pages": sum(p["pages"] for p in results.values()),
        "detected": Counter(h["type"] for h in leads),
        "false_positives": 0,
        "independent_clouds": 12,
        "discrete_or_small": 8,
        "clean_arms": 4,
        "excluded_arms": 4,
    }
    save("tests.json", summary)
    print(summary)


def overlays():
    results = load("features.json")
    metadata = {p["pmcid"]: p for p in load("papers.json")}
    (ROOT / "overlays").mkdir(exist_ok=True)
    for i, h in enumerate(load("candidates.json")):
        for j, (pmc, field, k, *arm) in enumerate(h["refs"]):
            panel = results[pmc][field][k]
            with fitz.open(pdf_path(metadata[pmc])) as doc:
                page = doc[panel["page"] - 1]
                box = fitz.Rect(panel["box"])
                page.draw_rect(box, color=(1, 0.2, 0), width=0.7)
                if field == "clouds":
                    shape = page.new_shape()
                    for pt in panel["points"]:
                        shape.draw_circle(pt, 2.6)
                    shape.finish(color=(1, 0.1, 0.1), width=0.55)
                    shape.commit()
                else:
                    for a, c in enumerate(panel["curves"]):
                        if arm and a != arm[0]:
                            continue
                        for path in page.get_drawings():
                            if abs(path["rect"].x1 - c["end"]) > 0.05:
                                continue
                            stair = staircase(path)
                            if (
                                stair is not None
                                and len(stair[1]) + 1 == len(c["steps"])
                                and np.allclose(
                                    [x for x, _ in stair[1]], [x for x, _ in c["steps"][1:]], atol=0.02
                                )
                            ):
                                page.draw_polyline(
                                    [path["items"][0][1], *[v[2] for v in path["items"]]],
                                    color=(1, 0.2, 0),
                                    width=1.6,
                                    stroke_opacity=0.55,
                                )
                                break
                    for row in panel["risks"]:
                        page.draw_rect(
                            (row["xs"][0] - 8, row["y"] - 7, row["xs"][-1] + 8, row["y"] + 2),
                            color=(0, 0.5, 0.8),
                            width=0.6,
                        )
                    if "conflicts" in panel:
                        # Shade only intervals impossible for this row under every curve.
                        for idx, row in enumerate(panel["risks"]):
                            common = set.intersection(
                                *[{v["column"] for v in line[idx]} for line in panel["conflicts"]]
                            )
                            for col in common:
                                a, b = row["xs"][col : col + 2]
                                page.draw_rect(
                                    (a, box.y0, b, box.y1),
                                    color=(0.65, 0, 0.6),
                                    width=0.5,
                                    fill=(1, 0.7, 0),
                                    fill_opacity=0.18,
                                )
                                page.draw_rect(
                                    (a - 4, row["y"] - 7, b + 4, row["y"] + 2),
                                    color=(0.65, 0, 0.6),
                                    width=0.7,
                                )
                clip = box + (-105, -55, 90, 130)
                page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), clip=clip).save(
                    ROOT / f"overlays/{i}-{j}-{pmc}.png"
                )


def publish():
    stats, tests = load("metrics.json"), load("tests.json")
    papers = {p["pmcid"]: p for p in load("papers.json")}
    features, leads, review = load("features.json"), load("candidates.json"), load("reviewed.json")
    with db.db_session() as conn:
        if conn.execute("SELECT id FROM sweep_runs WHERE scanner_name=?", (NAME,)).fetchone():
            raise RuntimeError("Scanner already logged. Refusing duplicate publication.")
    if review["features_sha256"] != hashlib.sha256((ROOT / "features.json").read_bytes()).hexdigest():
        raise ValueError("The evidence has changed since review")
    hits = []
    for i, (h, decision) in enumerate(zip(leads, review["decisions"], strict=True)):
        if decision["refs"] != h["refs"]:
            raise ValueError("Review does not correspond to this candidate")
        if not decision["verified"]:
            continue
        sources = []
        for j, (pmc, field, k, *_) in enumerate(h["refs"]):
            p = papers[pmc]
            overlay = ROOT / f"overlays/{i}-{j}-{pmc}.png"
            if not overlay.exists():
                raise ValueError("Missing overlay")
            sources.append(
                {
                    "pmcid": pmc,
                    "source": PMC_S3_BASE + "/" + p["key"],
                    "sha256": hashlib.sha256(pdf_path(p).read_bytes()).hexdigest(),
                    "overlay": str(overlay.relative_to(db.ROOT_DIR)),
                    "panel": features[pmc][field][k],
                }
            )
        p = papers[h["refs"][0][0]]
        hits.append(
            dict(
                scanner_name=NAME,
                detector_type=h["type"],
                paper_id=p["pmcid"],
                summary=decision["summary"],
                status="under_review",
                evidence={"candidate": h, "review": decision, "sources": sources},
                **{k: p[k] for k in ("title", "doi", "year", "journal")},
            )
        )
    items = stats["clouds"] + stats["curves"]
    sweep = db.log_sweep_run(
        scanner_name=NAME,
        corpus_description=(
            "PMC OA oncology. 70 registry_xray PDFs plus 80 fresh highly cited oncology trials from PMC S3. "
            "Enriched convenience sample. Review confirms figure-level inconsistencies only."
        ),
        papers_scanned=stats["pdfs"],
        items_scanned=items,
        raw_hits=len(leads),
        high_precision_hits=len(hits),
        duration_sec=stats["seconds"],
        metrics=dict(
            **stats,
            query=QUERY,
            unit="extracted cloud or staircase",
            review="data/sweeps/vector_km_scatter/reviewed.json",
            tests=tests,
        ),
    )
    dependencies = ["PyMuPDF", "NumPy", "SciPy"]
    live = db.add_detector_benchmark(
        NAME,
        "live",
        stats["pdfs"],
        items,
        stats["seconds"],
        raw_hits=len(leads),
        verified_hits=len(hits),
        confirmed_after_review=len(hits),
        aux_dependencies=dependencies,
        notes=f"Sweep {sweep}. Extraction and matching only. Reviewed PDF inconsistencies, no inference of misconduct.",
    )
    count = sum(tests["detected"].values())
    synthetic = db.add_detector_benchmark(
        NAME,
        "synthetic",
        tests["pdfs"],
        tests["pages"],
        tests["seconds"],
        raw_hits=count,
        verified_hits=count,
        aux_dependencies=dependencies,
        notes="Items are PDF pages. Hits are planted pairs or incompatible panels. " + json.dumps(tests),
    )
    receipt = {
        "sweep": sweep,
        "benchmarks": [live, synthetic],
        "hits": [db.add_scanner_hit(sweep_id=sweep, **h) for h in hits],
    }
    save("receipt.json", receipt)
    print(receipt)


if __name__ == "__main__":
    actions = {"collect": collect, "test": test, "scan": scan, "overlays": overlays, "publish": publish}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=actions)
    actions[parser.parse_args().action]()
