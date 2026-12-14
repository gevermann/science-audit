"""Offline JATS screen. Output describes matches only, never adjudications."""

import argparse
import gzip
import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations

from tools.scanners.corpus_oligo_cellline_reagent_scanner import (
    DATA,
    ROOT,
    digest,
    identify,
    now,
    parse,
    raw_xml,
)

OUT = DATA / "sweeps/crosspaper_tabhash_v2_w23"


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def save(name, obj):
    (OUT / name).write_text(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=1) + "\n"
    )


def read(name):
    return json.loads((OUT / name).read_bytes())


def inventory():
    start = time.perf_counter()
    files = sorted(
        str(p.relative_to(DATA))
        for p in DATA.rglob("*")
        if re.search(r"\.n?xml(?:\.gz)?$", p.name, re.IGNORECASE)
        and OUT not in p.parents
        and p.is_file()
    )
    counts = Counter()
    papers = {}
    with ProcessPoolExecutor(4) as pool:
        for status, p in pool.map(identify, files, chunksize=32):
            counts[status] += 1
            if p and (
                p["id"] not in papers
                or (p["version"], p["size"])
                > (papers[p["id"]]["version"], papers[p["id"]]["size"])
            ):
                papers[p["id"]] = p
    save("inventory.json", papers)
    save(
        "inventory_counts.json",
        {
            "counts": counts,
            "articles": len(papers),
            "seconds": time.perf_counter() - start,
        },
    )
    print(read("inventory_counts.json"), flush=True)


def clean(node):
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def grid(table):
    # One origin per cell. Keep physical row indices, including header rows.
    spans = {}
    rows = []
    for i, tr in enumerate(table.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr"), 1):
        row = []
        j = 1
        for cell in tr.xpath("./td|./th"):
            while spans.get(j, 0) >= i:
                j += 1
            h, w = (
                max(1, min(500, int(v))) if v.isdecimal() else 1
                for v in (cell.get("rowspan", "1"), cell.get("colspan", "1"))
            )
            if h > 1:
                for k in range(j, j + w):
                    spans[k] = i + h - 1
            s = clean(cell)
            if len(cell) and re.search(r"\d", s):
                s = "".join(
                    cell.xpath(".//text()[not(ancestor::xref or ancestor::sup)]")
                ).strip()
            row.append([j, w, s])
            j += w
        rows.append([tr.getparent().tag == "thead" or tr.find("td") is None, row])
    return rows


ETHICS = re.compile(
    r"\b(?:ethic\w*|IRB\w*|IACUC\w*|institutional review|animal care|approved by|protocol (?:no|number))",
    re.IGNORECASE,
)
DATASETS = {
    "TCGA": r"TCGA|the cancer genome atlas",
    "NHANES": r"NHANES|national health and nutrition examination survey",
    "MIMIC": r"(?-i:MIMIC)(?:-?I{2,3}|-?IV)?|medical information mart for intensive care",
    "UKB": r"UK\s*biobank|UKB",
    "SEER": r"SEER|surveillance,? epidemiology,? and end results",
    "GEO": r"GEO|gene expression omnibus|GSE\d+",
    "UCI": r"UCI|university of california,? irvine",
    "Cleveland": "Cleveland",
    "ADNI": r"ADNI|Alzheimer.s disease neuroimaging initiative",
    "Framingham": "Framingham",
    "BraTS": "BraTS",
}
PUBLIC = {
    k: re.compile(r"\b(?:" + v + r")\b", re.IGNORECASE) for k, v in DATASETS.items()
}
ACRONYM = re.compile(
    r"\b([A-Z][A-Z0-9-]{2,20})\s+(?:[Tt]rial|[Ss]tudy|[Cc]ohort|[Rr]egistry)\b|\b(?:trial|study|cohort|registry)\s*\(([A-Z][A-Z0-9-]{2,20})\)"
)
REGISTRY = re.compile(
    r"\b(?:(?:NCT|ISRCTN)\s*[-:]?\s*\d{8}|IRCT\d{14}N\d+|ACTRN\d{14}|ChiCTR[\w-]{6,})\b",
    re.IGNORECASE,
)
NOTICE = re.compile(
    r"erratum|corrigendum|retract|correction|reprint|expression of concern",
    re.IGNORECASE,
)


def features(root, p):
    front = root.find("front")
    title = clean(front.find(".//article-title"))
    authors = set()
    for contrib in front.findall(".//contrib[@contrib-type='author']"):
        surname = clean(contrib.find(".//surname"))
        if surname:
            authors.add(
                (surname + " " + clean(contrib.find(".//given-names"))[:1]).casefold()
            )
        for z in contrib.findall(".//contrib-id[@contrib-id-type='orcid']"):
            authors.add(clean(z).split("/")[-1])
    affs = [clean(z) for z in front.findall(".//aff")]
    refs = {
        clean(z).lower()
        for z in root.xpath(".//ref//pub-id|.//ref//article-title|.//ref//ext-link")
    }
    refs.update(re.findall(r"10\.\d{4,9}/[^\s<>\"']+", " ".join(refs)))
    paras = [
        clean(z)
        for z in root.xpath(
            "front//abstract//p|body//p[not(ancestor::table-wrap)]|back/sec//p|back/fn-group//p|front//author-notes//p"
        )
    ]
    text = " ".join(
        [
            title,
            *paras,
            *[
                clean(z)
                for z in root.xpath(
                    ".//table-wrap/caption|front//article-meta//related-article|front//article-meta//clinical-trial"
                )
            ],
        ]
    )
    trials = {re.sub(r"\W", "", m.upper()) for m in REGISTRY.findall(text)}
    trials.update(
        a or b
        for a, b in ACRONYM.findall(text)
        if (a or b) not in {"RCT", "MRI", "DNA", "RNA", "USA", "PCR"}
    )
    datasets = [k for k, pattern in PUBLIC.items() if pattern.search(text)]
    ethics = [s for s in paras if ETHICS.search(s) and re.search(r"\d", s)]
    tables = []
    for t in root.iter("{*}table"):
        if t.tag != "table":
            for element in t.iter():
                if isinstance(element.tag, str):
                    element.tag = element.tag.split("}")[-1]
        parent = next(t.iterancestors("table-wrap"), t.getparent())
        tables.append(
            [
                parent.get("id", ""),
                clean(parent.find("label")) + " " + clean(parent.find("caption")),
                grid(t),
            ]
        )
    return {
        "id": p["id"],
        "doi": p["doi"],
        "pmid": p["pmid"],
        "title": title,
        "authors": sorted(authors - {""}),
        "affs": affs,
        "refs": sorted(refs - {""}),
        "trials": sorted(trials),
        "datasets": datasets,
        "ethics": ethics,
        "tables": tables,
        "notice": bool(NOTICE.search(p["kind"] + " " + title)),
        "meta": bool(
            re.search(
                r"meta[- ]?analys|systematic review|network meta", title, re.IGNORECASE
            )
        ),
        "umbrella": bool(
            re.search(
                r"\b(?:bio[- ]?bank\w*|umbrella protocol|multiple studies|multi-study|tissue bank|population registry)\b",
                text,
                re.IGNORECASE,
            )
        ),
    }


def extract(p):
    raw = raw_xml(p["xml"])
    if digest(raw) != p["sha256"]:
        raise ValueError("Source changed: " + p["id"])
    return encode(features(parse(raw), p)) + "\n"


def prepare(replay=False):
    start = time.perf_counter()
    papers = read("inventory.json")
    dest = OUT / ("replay.gz" if replay else "features.gz")
    with ProcessPoolExecutor(5) as pool, gzip.open(dest, "wt", compresslevel=1) as f:
        for line in pool.map(extract, papers.values(), chunksize=12):
            f.write(line)
    return time.perf_counter() - start


NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
PAIR = re.compile(rf"({NUMBER})\s*(?:±|\+/-|[(\[])\s*({NUMBER})\s*[)\]]?")
INTERVAL = re.compile(
    rf"({NUMBER})\s*[(\[]\s*({NUMBER})\s*(?:-|,|;|to)\s*({NUMBER})\s*[)\]]",
    re.IGNORECASE,
)
SINGLE = re.compile(rf"({NUMBER})\s*%?")
GRID = re.compile(
    r"\b(?:doses?|dosage|concentrations?|dilution|standard curve|calibrat\w*|reference (?:range|interval|values?)|normal (?:range|values?)|cut[- ]?off|threshold|p[- ]?values?|significance level|mg/kg|mmol/l)\b",
    re.IGNORECASE,
)
STUDIES = re.compile(r"et al\b|\b(?:19|20)\d\d\b", re.IGNORECASE)
ROLES = re.compile(
    r"\b(?:(?:external |internal )?validation|validating|training|train|test(?:ing)?|derivation|development|discovery|replication|confirmation|hold[- ]?out|(?:cent(?:er|re)|site|cohort|disease|year|hospital|population|dataset|arm|group)(?:[\s:-]+(?:[a-z]|\d{1,4}|ii+)|\d{1,4})|(?:breast|lung|gastric|liver|colorectal|prostate|ovarian|cervical) cancer)\b",
    re.IGNORECASE,
)
DASH = str.maketrans("−–—‐‑", "-----")


def numeric(text):
    s = text.translate(DASH).strip(" *†‡§#")
    m = INTERVAL.fullmatch(s) or PAIR.fullmatch(s) or SINGLE.fullmatch(s)
    if not m or "." not in s:
        return
    values = m.groups()
    nums = tuple(map(float, values))
    if any(2010 <= abs(v) <= 2026 for v in nums):
        return
    if len(nums) > 1:
        # An integer count followed by a parenthesized percentage often
        # lacks a percent sign. Do not interpret this as mean (SD).
        if len(nums) == 2 and "." not in values[0] and ("(" in s or "[" in s):
            return
        if (len(nums) == 2 and nums[1] <= 0) or (len(nums) == 3 and nums[1] >= nums[2]):
            return
        if any(v != int(v) for v in nums) and len(set(nums)) > 1:
            return nums
    elif (
        len(values[0].lstrip("+-").replace(".", "").lstrip("0")) >= 3
        and abs(nums[0])
        not in {0, 1, 100, 0.05, 0.01, 0.001, 0.005, 0.025, 0.1, 0.5, 0.95, 0.99, 0.999}
        and not nums[0].is_integer()
    ):
        return nums


def roles(text):
    return sorted({" ".join(x.lower().split()) for x in ROLES.findall(text)})


def measurements(table):
    _key, caption, rows = table
    heads = defaultdict(list)
    section = []
    cells = []
    study_rows = 0
    for i, (header, row) in enumerate(rows, 1):
        if header:
            for j, width, text in row:
                for k in range(j, j + width):
                    heads[k].append(text)
            continue
        if not row:
            continue
        label = row[0][2]
        if STUDIES.search(label):
            study_rows += 1
        data = [
            (j, numeric(text))
            for j, w, text in row
            if "." in text
            and not (
                re.search(r"%\s*\(n\)", " ".join(heads[j]), re.IGNORECASE)
                and re.search(r"\(\d+\)$", text)
            )
        ]
        if len(row) == 1 or (not any(v for _, v in data) and roles(label)):
            section = roles(label) or section
        for j, v in data:
            if not v:
                continue
            h = " ".join(heads[j])
            if GRID.search(h) or GRID.search(label) or re.fullmatch(r"\s*[pP]\s*", h):
                continue
            r = roles(h) or roles(label) or section or roles(caption)
            cells.append((i, j, v, tuple(r)))
    return cells, (
        study_rows >= 2
        and any(
            re.search("author|study|year|reference", x, re.IGNORECASE)
            for hs in heads.values()
            for x in hs
        )
    ) or bool(
        re.search(
            r"studies included|included studies|meta-analysis|primary studies|standard curve|calibration|reference ranges",
            caption,
            re.IGNORECASE,
        )
    )


def shared(a, b):
    if a["notice"] or b["notice"]:
        return "notice"
    if (
        a["doi"]
        and a["doi"] == b["doi"]
        or a["title"]
        and a["title"].lower() == b["title"].lower()
    ):
        return "same work"
    if a["meta"] or b["meta"]:
        return "review"
    for k in ("datasets", "trials"):
        if set(a[k]).intersection(b[k]):
            return k
    for x, y in ((a, b), (b, a)):
        if set(
            filter(None, [x["doi"], x["pmid"], x["id"].lower(), x["title"].lower()])
        ) & set(y["refs"]):
            return "citation"


def overlap(a, b):
    if not a["authors"] or not b["authors"]:
        return "unknown"
    return (
        "shared_author"
        if set(a["authors"]).intersection(b["authors"])
        else "zero_author_overlap"
    )


def incompatible(r, s):
    if len(r) != 1 or len(s) != 1 or r == s:
        return False
    a, b = r[0], s[0]
    for synonyms in (
        {"training", "train", "derivation", "discovery", "development"},
        {
            "validation",
            "validating",
            "internal validation",
            "external validation",
            "test",
            "testing",
            "confirmation",
            "replication",
            "hold-out",
            "holdout",
        },
    ):
        if {a, b} <= synonyms:
            return {a, b} == {"internal validation", "external validation"}
    axes = (
        "center",
        "centre",
        "site",
        "cohort",
        "disease",
        "year",
        "hospital",
        "population",
        "dataset",
        "arm",
        "group",
    )
    for term in axes:
        if a.startswith(term) or b.startswith(term):
            return a.startswith(term) and b.startswith(term)
    return a.endswith(" cancer") == b.endswith(" cancer")


def compare(left, right, within=False, same=False):
    # A translation preserves both row and column offsets. Count distinct
    # signatures, never repeated cells, merged labels or CI components.
    by_value = defaultdict(list)
    for i, j, v, r in right:
        by_value[v].append((i, j, r))
    aligned = defaultdict(dict)
    tuples = {}
    for i, j, v, r in left:
        for k, l, s in by_value.get(v, ()):
            if same and (i, j) >= (k, l):
                continue
            if within and not incompatible(r, s):
                continue
            key = (r, s) if within else ()
            evidence = [i, j, k, l, v, r, s]
            if len(v) > 1:
                if within:
                    key += (k - i, l - j)
                tuples.setdefault(key, {}).setdefault(v, evidence)
            else:
                aligned[key + (k - i, l - j)].setdefault(v, evidence)
    for mode, groups, minimum in (
        ("tuple", tuples, 5),
        ("decimal", aligned, 8 if within else 10),
    ):
        for matches in groups.values():
            if len(matches) >= minimum:
                yield mode, list(matches.values())


def fingerprints(cells):
    # Ordered two-cell shingles include relative coordinates, allowing shifts.
    decimals = []
    for i, j, v, _ in cells:
        if len(v) > 1:
            yield v
        else:
            decimals.append((i, j, v[0]))
    for pos, (i, j, v) in enumerate(decimals):
        for k, l, w in decimals[pos + 1 : pos + 4]:
            if w != v:
                yield (k - i, l - j, v, w)


CODE = re.compile(r"(?<![\w/-])[A-Za-z0-9]+(?:[./_-][A-Za-z0-9]+)*(?![\w/-])")
GENERIC = re.compile(
    r"^(?:IORG|FWA|NCT|ISRCTN|ChiCTR|ACTRN|UMIN|DRKS|EUCTR|ISBN|ISSN|DOI|PMID|PMC|GSE|PRJ|SYXK|SCXK|NSFC|Helsinki|ARRIVE|CONSORT|COVID|SARS|ICH|STROBE|ICMJE|ISO|GB/T|10\.\d{4}|2010/63|EU2010|[A-Z]{1,2}\d{2}CA)",
    re.IGNORECASE,
)
ANCHOR = re.compile(
    r"(?:(?:approval|permission|permit|license|protocol|ethics?|reference|application|authorization|decision|project|registration|file|committee|board|iacu[c]|irb|code|number|no\.?|id)\s*(?:(?:number|no\.?|code|id|ref\.?|was|is)\s*)?|[#(])[:#.,\s(\[]*$",
    re.IGNORECASE,
)
STOP = {
    "the",
    "and",
    "for",
    "with",
    "health",
    "general",
    "cancer",
    "center",
    "institute",
    "university",
    "hospital",
    "hospitals",
    "research",
    "medical",
    "animal",
    "school",
    "medicine",
    "affiliated",
    "people's",
    "teaching",
    "china",
    "department",
    "national",
    "clinical",
    "ethics",
    "committee",
    "institutional",
    "review",
    "board",
    "college",
    "approved",
    "approval",
    "centre",
    "laboratory",
    "care",
    "science",
    "sciences",
    "first",
    "second",
    "third",
    "clinic",
}


def approvals(paras):
    for para in paras:
        para = para.translate(DASH)
        for sentence in re.split(r"(?<!No\.)(?<!no\.)(?<=[.!?;])\s+", para):
            if not ETHICS.search(sentence):
                continue
            for m in CODE.finditer(sentence):
                code = m[0]
                flat = re.sub(r"\W|_", "", code)
                if not (6 <= len(flat) <= 40 and any(c.isdigit() for c in flat)):
                    continue
                before = sentence[: m.start()]
                if re.match(r"\([A-Za-z0-9]+\)[A-Za-z0-9-]", sentence[m.end() :]):
                    continue  # never truncate an embedded parenthetic suffix
                if GENERIC.search(code) or re.search(
                    r"stock|catalog|jax\b|grant|funding|funded|guideline|directive|statute|regulation|registration|clinicaltrials|trial id|https?://|doi\b|isbn|issn",
                    before[-70:],
                    re.IGNORECASE,
                ):
                    continue
                if not (
                    ANCHOR.search(before)
                    or re.match(r"^(?:IRB|IACUC|REC)[-./\d]", code, re.IGNORECASE)
                ):
                    continue
                if re.fullmatch(r"(?:19|20)\d\d[./-]\d\d?[./-]\d\d?", code):
                    continue
                yield code.upper(), sentence


def sites(strings):
    return {
        w
        for s in strings
        if re.search(
            "hospital|university|institute|centre|clinic|center", s, re.IGNORECASE
        )
        for w in re.findall(r"[^\W\d_]{3,}", s.casefold())
        if w not in STOP
    }


def species(s):
    groups = []
    if re.search(
        r"\b(?:human participants?|human subjects?|patients?|human research|informed consent|human studies)\b",
        s,
        re.IGNORECASE,
    ):
        groups.append("human")
    if re.search(
        r"\b(?:IACUC|animal\w*|mice|murine|rats?|mouse|zebrafish)\b", s, re.IGNORECASE
    ):
        groups.append("animal")
    return groups


def disease(s):
    return set(
        re.findall(
            r"\b(?:(?:lung|breast|pancreatic|liver|gastric|colorectal|prostate|ovarian|cervical|bladder) cancer|leukemia|glioblastoma|melanoma|alzheimer.s disease|parkinson.s disease|multiple sclerosis|tuberculosis|hepatitis [bc]|schizophrenia|rheumatoid arthritis)\b",
            s.lower(),
        )
    )


def conflict(a, b, x, y):
    if a["umbrella"] or b["umbrella"] or shared(a, b):
        return
    sx, sy = species(x), species(y)
    if len(sx) == len(sy) == 1 and sx != sy:
        return "human vs animal approval context"
    dx, dy = disease(x), disease(y)
    if len(dx) == len(dy) == 1 and dx != dy:
        return "distinct named approval populations"
    if overlap(a, b) == "zero_author_overlap":
        u, v = sites(a["affs"]), sites(b["affs"])
        if u and v and u.isdisjoint(v) and not sites([x]).intersection(sites([y])):
            return "disjoint named affiliations"


def logged():
    with sqlite3.connect(f"file:{ROOT}/audit.db?mode=ro", uri=True) as db:
        rows = db.execute("""select paper_id, '',doi from scanner_hits union
            select p.id,p.pmcid,p.doi from papers p join findings f on f.paper_id=p.id""")
        return sorted(
            {
                s.lower().strip().removeprefix("https://doi.org/")
                for row in rows
                for s in row
                if s
            }
        )


def screen(records, exclude):
    meta = {}
    tables = {}
    index = defaultdict(list)
    protocols = defaultdict(dict)
    stats = Counter()
    hits = []

    def record(kind, a, b, **evidence):
        stats[kind + "_raw"] += 1
        if any(p["id"].lower() in exclude or p["doi"] in exclude for p in [a, b]):
            stats[kind + "_logged"] += 1
            return
        stats[kind + "_novel"] += 1
        hits.append(
            dict(
                detector=kind,
                papers=[a["id"], b["id"]],
                authors=overlap(a, b),
                **evidence,
            )
        )

    for item in records:
        p = item.copy()
        pid = p["id"]
        meta[pid] = p
        stats["papers"] += 1
        for code, context in approvals(p.pop("ethics")):
            protocols[code][pid] = context
        local = []
        for n, t in enumerate(p.pop("tables"), 1):
            stats["tables"] += 1
            cells, studies = measurements(t)
            stats["tuples"] += sum(len(c[2]) > 1 for c in cells)
            stats["measurements"] += len(cells)
            if studies or p["notice"] or p["meta"]:
                stats["context_excluded_tables"] += 1
                continue
            if len(cells) < 5:
                continue
            if any(c[3] for c in cells):
                for m, other in [*local, (n, cells)]:
                    for mode, coords in compare(other, cells, True, m == n):
                        record("TH2", p, p, tables=[m, n], mode=mode, cells=coords)
                local.append((n, cells))
            if len(cells) < 10 and sum(len(c[2]) > 1 for c in cells) < 5:
                continue
            key = (pid, n)
            tables[key] = cells
            for f in sorted(set(fingerprints(cells))):
                index[f].append(key)
    stats["indexed_tables"] = len(tables)
    stats["signatures"] = len(index)
    pairs = set()
    for keys in index.values():
        if len(keys) > 64:
            stats["common_signatures"] += 1
            continue
        for lkey, rkey in combinations(keys, 2):
            if lkey[0] != rkey[0]:
                pairs.add((lkey, rkey))
    stats["seed_pairs"] = len(pairs)
    for left, right in sorted(pairs):
        a, b = meta[left[0]], meta[right[0]]
        for mode, coords in compare(tables[left], tables[right]):
            if mode == "tuple":
                # Unordered matches need rare evidence. A directly translated
                # block can also establish structure for lower-precision values.
                rare = [c for c in coords if len(index[c[4]]) <= 4]
                translations = Counter((k - i, l - j) for i, j, k, l, *_ in coords)
                # When order is lost, an isolated handful of rounded values
                # among hundreds of metrics is weak evidence. Require a
                # substantial fraction of the smaller table or fine precision.
                precise = sum(any(x != round(x, 2) for x in c[4]) for c in rare)
                substantial = 5 * len(rare) >= min(
                    len(tables[left]), len(tables[right])
                )
                if max(translations.values()) < 5 and not (
                    len(rare) >= 5 and (precise >= 5 or substantial)
                ):
                    stats["low_information_tuple_sets"] += 1
                    continue
            guard = shared(a, b)
            if guard:
                stats["excluded_" + guard] += 1
                continue
            record("TH1", a, b, tables=[left[1], right[1]], mode=mode, cells=coords)
    stats["protocols"] = len(protocols)
    stats["paper_protocol_edges"] = sum(map(len, protocols.values()))
    for code, group in sorted(protocols.items()):
        for (pid, x), (qid, y) in combinations(group.items(), 2):
            stats["approval_pairs"] += 1
            a, b = meta[pid], meta[qid]
            reason = conflict(a, b, x, y)
            if reason:
                record("TH3", a, b, code=code, reason=reason, contexts=[x, y])
    return {"stats": stats, "hits": hits}


def scan(replay=False):
    start = time.perf_counter()
    if not replay:
        save("excluded.json", logged())
    with gzip.open(OUT / ("replay.gz" if replay else "features.gz"), "rt") as f:
        result = screen((json.loads(line) for line in f), set(read("excluded.json")))
    elapsed = time.perf_counter() - start
    print(result["stats"], elapsed, flush=True)
    if replay and encode(result) != encode(read("results.json")):
        raise ValueError("replay mismatch")
    save("replay.json" if replay else "results.json", result)
    return elapsed


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--replay", action="store_true")
    args = cli.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    started = now()
    if not args.replay:
        inventory()
    prep = prepare(args.replay)
    compare_time = scan(args.replay)
    save(
        "replay_time.json" if args.replay else "timing.json",
        {
            "started": started,
            "finished": now(),
            "extraction": prep,
            "matching": compare_time,
        },
    )
