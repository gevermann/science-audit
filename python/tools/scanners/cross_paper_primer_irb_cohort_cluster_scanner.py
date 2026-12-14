"""Cross-publication screening of reported claims. Matches require source review."""

import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations

from tools.scanners import corpus_gencode_seek_blastn_v2_scanner as human
from tools.scanners import crosspaper_tabhash_v2_ethics_scanner as prior
from tools.scanners.corpus_oligo_cellline_reagent_scanner import (
    DATA,
    ROOT,
    digest,
    identify,
    now,
    parse,
    raw_xml,
)

OUT = DATA / "sweeps/cross_paper_primer_irb_w32"
DB = ROOT / "audit.db"


def save(name, data):
    (OUT / name).write_text(
        json.dumps(data, sort_keys=True, ensure_ascii=False, indent=1) + "\n"
    )


def read(name):
    return json.loads((OUT / name).read_bytes())


def known(db):
    return {
        str(v).upper()
        for row in db.execute(
            "SELECT id,pmcid FROM papers UNION ALL SELECT paper_id,NULL FROM scanner_hits"
        )
        for v in row
        if v
    }


def inventory():
    start = time.perf_counter()
    files = sorted(
        str(p.relative_to(DATA))
        for base in ("papers", "sweeps")
        for p in (DATA / base).rglob("*")
        if re.search(r"\.n?xml(?:\.gz)?$", p.name, re.IGNORECASE)
        and p.is_file()
        and OUT not in p.parents
    )
    counts = Counter()
    papers = {}
    with ProcessPoolExecutor(6) as pool:
        for status, p in pool.map(identify, files, chunksize=32):
            counts[status] += 1
            if not p:
                continue
            pid = p["pmcid"]
            if not re.fullmatch("PMC[0-9]+", pid):
                counts["missing_pmcid"] += 1
                continue
            if pid not in papers or (p["version"], p["size"]) > (
                papers[pid]["version"],
                papers[pid]["size"],
            ):
                papers[pid] = p
    save("cached.json", papers)
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as db:
        save("known.json", sorted(known(db)))
    stats = {
        "files": counts,
        "cached": len(papers),
        "seconds": time.perf_counter() - start,
    }
    save("inventory_counts.json", stats)
    print(stats)


# Preserve printed digits, including trailing zeros. A token has a single cell origin.
NUM = r"[-+]?\d+(?:\.\d+)?"
CI = re.compile(
    rf"({NUM})\s*[\[(]\s*({NUM})\s*(?:-|,|;|to)\s*({NUM})\s*[\])]", re.IGNORECASE
)
BOUNDS = re.compile(
    rf"[\[(]?\s*({NUM})\s*(?:-|,|;|to)\s*({NUM})\s*[\])]?", re.IGNORECASE
)
SD = re.compile(rf"({NUM})\s*±\s*({NUM})")
REG = re.compile(
    r"\b(?:a?HRs?|a?ORs?|RRs?|hazard ratios?|odds ratios?|relative risks?|regression|estimates?)\b",
    re.IGNORECASE,
)
PUBLIC = re.compile("|".join(x.pattern for x in prior.PUBLIC.values()), re.IGNORECASE)
DISEASE = re.compile(
    r"\b(lung|breast|pancreatic|liver|gastric|colorectal|prostate|ovarian|cervical|bladder|esophageal|renal|thyroid|colon|hepatocellular|endometrial) (?:cancer|carcinoma|adenocarcinoma)|\b(stroke|leukemia|glioblastoma|melanoma|diabetes|osteoporosis|hepatitis [bc]|tuberculosis|schizophrenia|parkinson.s disease|alzheimer.s disease)\b",
    re.IGNORECASE,
)
SIZE = re.compile(
    r"\b(?:total of |included |enrolled |recruited )(\d{2,6}) (?:consecutive |eligible )?(?:patients|subjects|participants)\b",
    re.IGNORECASE,
)
DRUG = re.compile(
    r"\b(?:treated with|received|randomized to) ([a-z]+(?:mab|nib|statin|pril|platin|cycline|olol|mycin|taxel))\b",
    re.IGNORECASE,
)
ASSAY = re.compile(
    r"primer|PCR|siRNA|shRNA|oligonucleotid|miR[-N]|interfering RNA|sequence|antisense",
    re.IGNORECASE,
)
PROSE = re.compile(
    r"(?:\b(?:si|sh)(?:RNA)?[- ]?|\bhsa-)?(?:miR-?\d+[a-z]?(?:-[35]p)?|[A-Za-zα-ω][A-Za-z0-9α-ω]*(?:-[a-zA-Z0-9]+)*)",
    re.IGNORECASE,
)


def symbol(text, registry):
    s = text.strip(" :()'").translate(human.DASH)
    s = re.sub(
        r"^(?:hsa-|human |mouse |rat )|(?:[- ](?:primers?|mimic|inhibitor))$",
        "",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"(?i)^(miR-?\d+[a-z]?)-[35]p$", r"\1", s)
    return human.gene_label(s, registry)[0]


def claims(root, registry):
    """Only report an attribution when a local label has a unique HGNC resolution."""

    def one(label, gene, place, row, col, match, role):
        seq = re.sub("[^ACGTU]", "", match[0].upper()).replace("U", "T")
        if gene and 18 <= len(seq) <= 35:
            yield {
                "label": label,
                "gene": gene,
                "path": place,
                "row": row,
                "col": col,
                "sequence": seq,
                "role": role,
            }

    for table in root.iter("table"):
        if not any(human.SEQ.search(human.txt(c)) for c in table.iter("td")):
            continue
        path = table.getroottree().getpath(table)
        headers, rows = human.grid(table)
        previous = None
        for i, row in enumerate(rows, 1):
            labels = [
                (s, symbol(s, registry))
                for s in row
                if s and len(s) < 55 and not human.SEQ.search(s)
            ]
            labels = [
                v
                for v in labels
                if v[1]
                and v[0].lower()
                not in {"forward", "reverse", "sense", "antisense", "f", "r"}
            ]
            label = labels[0] if len({g for _, g in labels}) == 1 else None
            if not labels and previous and human.role_of(" ".join(row)) == "R":
                label = previous
            previous = label
            for j, cell in enumerate(row):
                for match in human.SEQ.finditer(cell):
                    local = cell[: match.start()].strip(" 5′’':-")
                    pair = label or (local, symbol(local, registry))
                    if not pair[1]:
                        pair = (headers[j], symbol(headers[j], registry))
                    yield from one(
                        *pair,
                        path,
                        i,
                        j + 1,
                        match,
                        human.role_of(" ".join([headers[j], row[0], local])),
                    )
    for p in root.iterfind("body//p"):
        if next(p.iterancestors("table-wrap"), None) is not None:
            continue
        s = (
            human.txt(p)
            if p.find(".//table-wrap") is None
            else " ".join(p.xpath(".//text()[not(ancestor::table-wrap)]"))
        )
        if not ASSAY.search(s):
            continue
        prev = 0
        pair = None
        for match in human.SEQ.finditer(s):
            before = s[max(prev, match.start() - 105) : match.start()]
            found = []
            for m in PROSE.finditer(before):
                word = m[0]
                if word.lower() in {
                    "for",
                    "and",
                    "the",
                    "was",
                    "as",
                    "are",
                    "from",
                    "forward",
                    "reverse",
                    "sense",
                    "antisense",
                    "primer",
                    "primers",
                    "sequence",
                    "of",
                    "to",
                    "or",
                    "in",
                    "at",
                    "by",
                    "is",
                    "were",
                }:
                    continue
                if (word.islower() and not re.search(r"\d", word)) or len(word) < 2:
                    continue
                g = symbol(word, registry)
                if g:
                    found.append((word, g))
            if found:
                pair = found[-1]
            elif len(before) > 50 or re.search(r"[.;]\s+[A-Z]", before):
                pair = None
            if pair:
                yield from one(
                    *pair,
                    p.getroottree().getpath(p),
                    0,
                    match.start() + 1,
                    match,
                    human.role_of(before),
                )
            prev = match.end()


def measurements(rows, note):
    head = note + " " + " ".join(c for h, row in rows if h for _, _, c in row)
    regression = REG.search(head) and re.search(
        r"\bCI|confidence|95\s*%", head, re.IGNORECASE
    )
    dispersion = not re.search(
        r"standard error|\bSEM\b|mean\s*±\s*SE\b", head, re.IGNORECASE
    )
    for i, (header, row) in enumerate(rows, 1):
        if header:
            continue
        cells = {
            j: s.translate(prior.DASH).strip(" *†‡§#") for j, w, s in row if w == 1
        }
        for j, s in cells.items():
            if "." not in s or len(s) > 100:
                continue
            values = None
            if dispersion and "±" in s and (m := SD.fullmatch(s)):
                if float(m[2]) > 0:
                    values = m.groups()
            elif regression:
                if m := CI.fullmatch(s):
                    values = m.groups()
                elif re.fullmatch(NUM, s):
                    nxt = cells.get(j + 1, "")
                    if m := BOUNDS.fullmatch(nxt):
                        values = (s, *m.groups())
                    elif (
                        re.search(r"lower", head, re.IGNORECASE)
                        and re.search(r"upper", head, re.IGNORECASE)
                        and all(
                            re.fullmatch(NUM, cells.get(k, "")) for k in (j + 1, j + 2)
                        )
                    ):
                        values = (s, nxt, cells[j + 2])
                if values and not float(values[1]) < float(values[0]) < float(
                    values[2]
                ):
                    values = None
            if (
                values
                and all("." in x for x in values)
                and sum(len(x.split(".")[1]) for x in values) >= len(values) + 1
            ):
                yield [i, j, values]


def approvals(paras):
    ids = {}
    for code, sentence in prior.approvals(paras):
        flat = re.sub(r"[^A-Z0-9]", "", code)
        if not re.search(
            r"ethic|review board|committee|IRB|IACUC|protocol|animal care|approval",
            sentence,
            re.IGNORECASE,
        ):
            continue
        if re.search(
            r"grant|funded|funding|financial support|declaration of helsinki\s*\(?\d",
            sentence,
            re.IGNORECASE,
        ):
            continue
        if flat.isdigit() and (
            len(flat) < 7 or re.fullmatch(r"(?:19|20)\d\d[01]\d[0-3]\d", flat)
        ):
            continue
        if len(re.findall(r"\d", flat)) < 3:
            continue
        ids.setdefault(flat, sentence)
    for sentence in paras:
        if re.search(
            r"clinicaltrials|trial registration|registered", sentence, re.IGNORECASE
        ):
            for m in prior.REGISTRY.finditer(sentence):
                ids.setdefault(re.sub(r"\W", "", m[0].upper()), sentence)
    return ids


def extract(p, root, registry):
    front = root.find("front")
    title = human.txt(front.find(".//article-title"))
    abstract = human.txt(front.find(".//abstract"))
    authors = set()
    for c in front.iterfind(".//contrib[@contrib-type='author']"):
        if last := human.txt(c.find(".//surname")):
            authors.add(
                (last + " " + human.txt(c.find(".//given-names"))[:1]).casefold()
            )
        authors.update(
            human.txt(z).split("/")[-1]
            for z in c.findall(".//contrib-id[@contrib-id-type='orcid']")
            if human.txt(z)
        )
    paras = [
        human.txt(z)
        for z in root.xpath(
            "front//abstract//p|body//p[not(ancestor::table-wrap)]|back/sec//p|back/fn-group//p|front//author-notes//p"
        )
    ]
    text = title + " " + " ".join(paras)
    ethics = approvals(
        [
            z
            for z in paras
            if re.search(r"\d", z)
            and (prior.ETHICS.search(z) or prior.REGISTRY.search(z))
        ]
    )
    trials = sorted(
        {re.sub(r"\W", "", m[0].upper()) for m in prior.REGISTRY.finditer(text)}
        | {
            a or b
            for a, b in prior.ACRONYM.findall(text)
            if (a or b) not in {"MRI", "DNA", "PCR", "RNA", "RCT", "USA"}
        }
    )
    stat = []
    for t in root.iter("{*}table"):
        if t.tag != "table":
            for e in t.iter():
                if isinstance(e.tag, str):
                    e.tag = e.tag.split("}")[-1]
        wrap = next(t.iterancestors("table-wrap"), t.getparent())
        note = human.txt(wrap.find("caption"))
        if prior.STUDIES.search(note) and "et al" in note.lower():
            continue
        raw = human.txt(t)
        if "±" not in raw and not re.search(
            r"95\s*%|CI|confidence interval", note + raw, re.IGNORECASE
        ):
            continue
        cells = list(measurements(prior.grid(t), note))
        if cells:
            stat.append(
                {"path": t.getroottree().getpath(t), "note": note, "cells": cells}
            )
    sites = prior.sites([human.txt(z) for z in front.iter("aff")]) - {
        "united",
        "states",
        "usa",
        "japan",
        "korea",
        "republic",
        "italy",
        "france",
        "germany",
        "england",
        "university",
        "hospital",
        "people",
        "surgery",
        "oncology",
        "pathology",
        "internal",
        "division",
        "school",
        "key",
        "new",
        "south",
        "north",
    }
    diseases = {a or b for a, b in DISEASE.findall(title.lower())}
    diseases = {
        "liver" if d == "hepatocellular" else "colon" if d == "colorectal" else d
        for d in diseases
    }
    return {
        "id": p["id"],
        "doi": p["doi"],
        "title": title,
        "authors": sorted(authors),
        "sites": sorted(sites),
        "disease": sorted(diseases),
        "sizes": sorted(set(SIZE.findall(abstract))),
        "drugs": sorted(set(DRUG.findall(abstract.lower()))),
        "trials": trials,
        "ethics": ethics,
        "stats": stat,
        "oligos": list(claims(root, registry))
        if human.SEQ.search(text)
        or any(human.SEQ.search(human.txt(t)) for t in root.iter("td"))
        else [],
        "notice": bool(prior.NOTICE.search(title + " " + p["kind"])),
        "public": bool(PUBLIC.search(text)),
        "review": bool(
            re.search("review|meta[- ]?analys", title + p["kind"], re.IGNORECASE)
        ),
        "umbrella": bool(
            re.search(
                r"bio[- ]?bank|umbrella protocol|multiple studies|tissue bank|population registry",
                text,
                re.IGNORECASE,
            )
        ),
    }


def init():
    global registry
    registry = human.Registry()


def process(p):
    raw = raw_xml(p["xml"])
    if digest(raw) != p["sha256"]:
        raise ValueError(p["xml"])
    return extract(p, parse(raw), registry)


def collect(group, replay=False):
    start = time.perf_counter()
    started = now()
    dest = ("replay_" if replay else "") + group
    papers = read(group + ".json")
    with (
        (OUT / (dest + ".jsonl")).open("w") as f,
        ProcessPoolExecutor(7, initializer=init) as pool,
    ):
        for i, r in enumerate(pool.map(process, papers.values(), chunksize=35), 1):
            f.write(prior.encode(r) + "\n")
            if i % 3000 == 0:
                print(i, time.perf_counter() - start, flush=True)
    save(
        dest + "_time.json",
        {
            "started": started,
            "seconds": time.perf_counter() - start,
            "sha256": human.file_hash(OUT / (dest + ".jsonl")),
        },
    )


def canonical(s):
    return min(s, s.translate(str.maketrans("ACTG", "TGAC"))[::-1])


def blocks(t):
    # Keep the relative layout. A repeated cell cannot create multiple witnesses.
    groups = defaultdict(list)
    for i, j, v in t["cells"]:
        for col in (0, j):
            groups[len(v), col].append((i, j, tuple(v)))
    for (size, col), cells in groups.items():
        n = 3 if size == 3 else 6
        for start in range(len(cells) - n + 1):
            w = cells[start : start + n]
            if len({x[2] for x in w}) != n or w[0][0] == w[-1][0]:
                continue
            if w[-1][0] - w[0][0] > n:
                continue
            yield (
                tuple((i - w[0][0], j - w[0][1], v) for i, j, v in w),
                (t["path"], w[0][0], w[0][1]),
            )


def separate(a, b, registry_id=""):
    if (
        a["id"] == b["id"]
        or a["doi"]
        and a["doi"] == b["doi"]
        or a["title"].lower() == b["title"].lower()
    ):
        return
    if any(p["notice"] or p["review"] or p["public"] or p["umbrella"] for p in (a, b)):
        return
    if prior.overlap(a, b) != "zero_author_overlap":
        return
    if set(a["trials"]) & set(b["trials"]) - {registry_id}:
        return
    if not a["sites"] or not b["sites"] or set(a["sites"]) & set(b["sites"]):
        return
    if not registry_id and set(a["ethics"]) & set(b["ethics"]):
        return
    for k in ("disease", "drugs", "sizes"):
        if len(a[k]) == len(b[k]) == 1 and a[k] != b[k]:
            return k
    if registry_id:
        x, y = (p["ethics"][registry_id] for p in (a, b))
        u, v = prior.species(x), prior.species(y)
        if len(u) == len(v) == 1 and u != v:
            return "species"
        if set(a["sizes"]) & set(b["sizes"]) or set(a["disease"]) & set(b["disease"]):
            return
        left, right = prior.sites([x]), prior.sites([y])
        if left and right and left.isdisjoint(right):
            return "issuer"


def screen(records, old_pairs=()):
    papers = {p["id"]: p for p in sorted(records, key=lambda r: r["id"])}
    oligos, irb, stats = defaultdict(dict), defaultdict(list), defaultdict(dict)
    counts = Counter(papers=len(papers))
    for pid, p in papers.items():
        counts.update(
            oligos=len(p["oligos"]), approvals=len(p["ethics"]), tables=len(p["stats"])
        )
        for x in p["oligos"]:
            if x["label"].lower() in {
                "all",
                "next",
                "both",
                "one",
                "this",
                "control",
                "negative",
                "positive",
                "rev",
                "fwd",
                "anti",
                "rna",
                "dna",
                "pcr",
                "cdna",
            }:
                continue
            oligos[canonical(x["sequence"])].setdefault((pid, x["gene"], x["path"]), x)
        for code in p["ethics"]:
            irb[code].append(pid)
        for t in p["stats"]:
            for sig, loc in blocks(t):
                stats[sig].setdefault(pid, loc)
    hits = []
    for seq, claims_by_gene in oligos.items():
        if len({k[1] for k in claims_by_gene}) < 2:
            continue
        for ((a, g, path), x), ((b, h, other), y) in combinations(
            claims_by_gene.items(), 2
        ):
            if g == h or (a == b and (path != other or not x["row"])):
                continue
            hits.append({"kind": "P1", "papers": [a, b], "key": seq, "claims": [x, y]})
    for code, ids in irb.items():
        for a, b in combinations(ids, 2):
            if reason := separate(papers[a], papers[b], code):
                hits.append(
                    {
                        "kind": "P2",
                        "papers": [a, b],
                        "key": code,
                        "reason": reason,
                        "sentences": [papers[k]["ethics"][code] for k in (a, b)],
                    }
                )
    for sig, by_paper in stats.items():
        for a, b in combinations(by_paper, 2):
            if (a, b) in old_pairs:
                continue
            if reason := separate(papers[a], papers[b]):
                hits.append(
                    {
                        "kind": "P3",
                        "papers": [a, b],
                        "reason": reason,
                        "block": sig,
                        "locations": [by_paper[a], by_paper[b]],
                    }
                )
    counts.update(h["kind"] for h in hits)
    counts.update(sequences=len(oligos), codes=len(irb), blocks=len(stats))
    return counts, hits


def resolve(hits, lines):
    """Re-use the v47 exact-search implementation. Never interpret absence as proof."""
    entries = [
        human.Entry("", "", 0, 0, "", x["gene"], "", "", h["key"], False, "")
        for h in hits
        if h["kind"] == "P1"
        for x in h["claims"]
    ]
    sites, reference = human.match(entries, lines)
    result = {}
    for seq in sorted({e.sequence for e in entries}):
        by_gene = {}
        for site in sorted(sites[seq]):
            by_gene.setdefault(
                site.gene,
                {
                    "transcript": site.transcript,
                    "start": site.start,
                    "end": site.end,
                    "strand": site.strand,
                },
            )
        result[seq] = {"loci": by_gene, "sites": len(sites[seq])}
    for h in hits:
        if h["kind"] != "P1":
            continue
        loci = result[h["key"]]["loci"]
        h["support"] = [
            "exact"
            if x["gene"] in loci
            else "absent"
            if x["gene"] in reference
            else "unrepresented"
            for x in h["claims"]
        ]
    return result


def run(replay=False):
    start = time.perf_counter()
    prefix = "replay_" if replay else ""
    records = []
    times = []
    for name in ["cached", "fresh"]:
        file = prefix + name
        times.append(read(file + "_time.json"))
        if replay:
            assert times[-1]["sha256"] == read(name + "_time.json")["sha256"]
        with (OUT / (file + ".jsonl")).open() as f:
            records.extend(json.loads(line) for line in f)
    assert len({p["id"] for p in records}) == len(records)
    pairs = {tuple(sorted(h["papers"])) for h in prior.read("results.json")["hits"]}
    counts, hits = screen(records, pairs)
    manifest = json.loads(human.INDEX.with_suffix(".json").read_bytes())
    for path in (human.INDEX, human.HGNC):
        assert human.file_hash(path) == manifest["sha256"][path.name]
    with human.INDEX.open() as f:
        proof = resolve(hits, f)
    save(
        prefix + "results.json",
        {
            "counts": counts,
            "hits": hits,
            "reference": manifest["sha256"],
            "exact": proof,
        },
    )
    total = time.perf_counter() - start + sum(t["seconds"] for t in times)
    metrics = {
        "seconds": total,
        "per_second": len(records) / total,
        "started": times[0]["started"],
        "finished": now(),
        "sha256": human.file_hash(OUT / (prefix + "results.json")),
    }
    save(prefix + "timing.json", metrics)
    if replay:
        assert metrics["sha256"] == read("timing.json")["sha256"]
    print(counts, metrics)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("stage", choices=["inventory", "scan", "replay"])
    stage = ap.parse_args().stage
    OUT.mkdir(parents=True, exist_ok=True)
    if stage == "inventory":
        inventory()
    else:
        for group in ("cached", "fresh"):
            collect(group, stage == "replay")
        run(stage == "replay")
