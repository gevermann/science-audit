"""Audit published JATS assignments against the frozen human v47 release.

Run as a module. Only human transcription claims are in scope. Coordinates
refer to the spliced transcript, one-based inclusive. No efficacy inference.
"""

import argparse
import csv
import json
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass

from tools.scanners.corpus_oligo_cellline_reagent_scanner import (
    DATA,
    digest,
    excluded,
    identify,
    now,
    parse,
    raw_xml,
)
from tools.scanners.oligo_blast_scanner import (
    FASTA,
    HGNC,
    INDEX,
    Symbols,
    compatible,
    gene_label,
    key,
    printed_strands,
    role_of,
)
from tools.scanners.oligo_blast_scanner import digest as file_hash
from tools.scanners.tabhash_impossibility_scanner import grid

OUT = DATA / "sweeps/gencode_seek_blastn_w22"
NAME = "gencode_seek_blastn_w22"


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, indent=1) + "\n"


def save(name, value):
    (OUT / name).write_text(encode(value))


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
    papers = {}
    counts = Counter()
    with ProcessPoolExecutor(5) as pool:
        for status, item in pool.map(identify, files, chunksize=24):
            counts[status] += 1
            if item:
                prev = papers.get(item["id"])
                if not prev or (item["version"], item["size"]) > (
                    prev["version"],
                    prev["size"],
                ):
                    papers[item["id"]] = item
    save("inventory.json", papers)
    save("excluded.json", sorted(excluded()))
    save(
        "inventory_counts.json",
        {
            "files": counts,
            "articles": len(papers),
            "seconds": time.perf_counter() - start,
        },
    )
    print(read("inventory_counts.json"))


HUMAN = re.compile(
    r"\b(?:humans?|homo sapiens|HEK[- ]?293T?|HeLa|MCF[- ]?7|A549|HCT[- ]?116|HepG2|U2OS|MDA-MB-231|PC-3)\b",
    re.IGNORECASE,
)
OTHER = re.compile(
    r"\b(?:mice|mouse|mus musculus|murine|rats?|rattus|zebrafish|fish|bovine|rabbit|porcine|canine|hamster|drosophila|yeast|fungal|bacteri\w+|viral|virus\w*|SARS\w*|HIV|HBV|HCV|HPV|mmu|rno)\b",
    re.IGNORECASE,
)
BLOCK = re.compile(
    r"\b(?:q?ChIP\w*|promoters?|genom\w*|gDNA|genotyping|methyl\w*|bisul\w*|clon\w*|CRISPR|sgRNA|introns?|mutagen\w*|plasmid\w*|vector\w*|reporters?|divergent|circRNA\w*|miRNA\w*|mimic\w*)\b",
    re.IGNORECASE,
)
QPCR = re.compile(
    r"\b(?:RT[- ]?q?PCR|qRT[- ]?PCR|qPCR|real[- ]?time PCR|quantitative PCR|mRNA|cDNA)\b",
    re.IGNORECASE,
)
RNA = re.compile(r"\b(si|sh)[- ]?RNAs?\b", re.IGNORECASE)
CTRL = re.compile(
    r"\b(?:scrambl\w*|negative[- ]?control|non[- ]?target\w*|NC\d*)\b", re.IGNORECASE
)
SEQ = re.compile(
    r"(?<![a-z])(?:[acgtu][\s\u200b\u00ad-]*){17,}[acgtu](?![a-z])", re.IGNORECASE
)
DIR = re.compile(r"5\s*['′’‘´ʹ]?\s*(?:[→> -]|to)*3\s*['′’‘´ʹ]", re.IGNORECASE)
BACK = re.compile(r"3\s*['′’‘´ʹ]?\s*(?:[→> -]|to)*5\s*['′’‘´ʹ]", re.IGNORECASE)
DASH = str.maketrans({x: "-" for x in "–‐‑−—"})
PREFIX = re.compile(r"5\s*['′’‘´ʹ][- ]*$")
SUFFIX = re.compile(r"^[- ]*3\s*['′’‘´ʹ]")
# Only explicitly delimited 5' additions. Never infer a tail from a shared motif.
TAIL = re.compile(r"^(?:GAATTC|GGATCC|AAGCTT|CTCGAG|GCGGCCGC|TCTAGA)-", re.IGNORECASE)


class Registry(Symbols):
    def __init__(self):
        super().__init__()
        self.names["ECADHERIN"].add("CDH1")
        self.types = {}
        self.labels = {}
        with HGNC.open() as f:
            for r in csv.DictReader(f, delimiter="\t"):
                if r["status"] != "Approved":
                    continue
                g = r["symbol"]
                self.types[g] = r["locus_type"]
                self.labels[g] = {
                    k: r[k]
                    for k in (
                        "hgnc_id",
                        "ensembl_gene_id",
                        "alias_symbol",
                        "prev_symbol",
                        "name",
                        "locus_type",
                        "gene_group_id",
                    )
                }

    def eligible(self, g):
        return (
            self.types.get(g) in {"gene with protein product", "RNA, long non-coding"}
            and "readthrough" not in self.labels[g]["name"].lower()
        )

    def unrelated(self, x, y):
        if x == y or self.groups[x] & self.groups[y]:
            return False
        for a, b in [(x, y), (y, x)]:
            if (
                re.sub(r"\d+$", "", a) == re.sub(r"\d+$", "", b)
                or a in self.names[key(b)]
                or b.startswith(a + "-")
                or a in self.labels[b]["name"].split()
            ):
                return False
        return True


@dataclass(frozen=True)
class Entry:
    paper: str
    path: str
    row: int
    col: int
    label: str
    gene: str
    assay: str
    role: str
    sequence: str
    explicit: bool
    species: str


def txt(node):
    return (
        ""
        if node is None
        else " ".join("".join(node.itertext()).translate(DASH).split())
    )


def claim(pid, path, i, j, label, role, cell, m, context, human, symbols):
    if (
        BACK.search(context + " " + cell)
        or OTHER.search(context)
        or BLOCK.search(context)
        or (
            re.search(r"3\s*[′’'ʹ]\s*-?\s*$", cell[: m.start()])
            and re.match(r"^[- ]*5", cell[m.end() :])
        )
    ):
        return
    scope = HUMAN.search(context)
    if not (scope or human):
        return
    s = TAIL.sub("", m[0])
    seq = re.sub("[^ACGTU]", "", s.upper()).replace("U", "T")
    if not 18 <= len(seq) <= 35 or len(set(seq)) < 3:
        return
    rna = RNA.search(label) or RNA.search(context)
    if role and "primer" in label.lower():
        rna = None
    if rna:
        assay = rna[1].lower() + "RNA"
    elif QPCR.search(context) and (role or "primer" in context.lower()):
        assay = "RT-PCR"
    else:
        return
    if CTRL.search(label) and rna:
        gene = "control"
    else:
        gene, _ = gene_label(label, symbols)
        if not gene or not symbols.eligible(gene):
            return
    explicit = bool(
        DIR.search(context)
        or (PREFIX.search(cell[: m.start()]) and SUFFIX.search(cell[m.end() :]))
    )
    return Entry(
        pid,
        path,
        i,
        j,
        label,
        gene,
        assay,
        role,
        seq,
        explicit,
        scope[0] if scope else human,
    )


def extract(pid, root, symbols):
    body = root.find("body")

    # Require a species witness in methods/body, never in citations or the abstract.
    def prose(p):
        return (
            " ".join(
                "".join(p.xpath(".//text()[not(ancestor::table-wrap)]"))
                .translate(DASH)
                .split()
            )
            if p.find(".//table-wrap") is not None
            else txt(p)
        )

    paragraphs = [
        (p, prose(p))
        for p in body.iter("p")
        if not any(a.tag == "table-wrap" for a in p.iterancestors())
    ]
    text = " ".join(t for _, t in paragraphs)
    sample = re.compile(
        r"\b(?:human(?: [\w-]+){0,6} (?:cell\w*|tissue\w*|samples?|specimens?|plasma|serum|blood|fibroblasts?|patients?)|Homo sapiens|HEK[- ]?293T?|HeLa|MCF[- ]?7|A549|HCT[- ]?116|HepG2|U2OS|MDA-MB-231|PC-3)\b",
        re.IGNORECASE,
    )
    hm = sample.search(text)
    specimens = re.sub(
        r"\b(?:bovine (?:serum|albumin)|(?:rabbit|mouse|rat) (?:monoclonal|polyclonal|anti[- ]\w*|IgG)|anti[- ](?:rabbit|mouse|rat))\b",
        "",
        text,
        flags=re.IGNORECASE,
    )
    human = hm[0] if hm and not OTHER.search(specimens) else ""
    for table in root.iter("table-wrap"):
        caption = txt(table.find("caption"))
        if not SEQ.search(txt(table)) and not any(
            SEQ.search(txt(td)) for td in table.iter("td")
        ):
            continue
        for t in table.iter("table"):
            path = t.getroottree().getpath(t)
            heads, rows = grid(t)
            heads = [h.translate(DASH) for h in heads]
            base = caption + " " + " ".join(heads)
            if "primer" in base.lower() or QPCR.search(base):
                refs = [
                    prose(x.getparent())
                    for x in body.iter("xref")
                    if x.get("rid") and x.get("rid") == table.get("id")
                ]
                for ref in refs:
                    if QPCR.search(ref):
                        if OTHER.search(ref) or BLOCK.search(
                            re.sub(r"(?i)\bmiRNAs?\b", "", ref)
                        ):
                            base += " " + ref
                        else:
                            base += " " + QPCR.search(ref)[0]
                            if HUMAN.search(ref):
                                base += " " + HUMAN.search(ref)[0]
            prev = ""
            for i, row in enumerate(rows, 1):
                row = [x.translate(DASH) for x in row]
                if len(row) < 2:
                    continue
                label = row[0] or (prev if role_of(" ".join(row)) == "R" else "")
                prev = row[0]
                for j, cell in enumerate(row[1:], 1):
                    for m in SEQ.finditer(cell):
                        role = (
                            role_of(re.split(r"3[′’\x27]", cell[: m.start()])[-1])
                            or role_of(heads[j])
                            or role_of(" ".join(row[:j]))
                        )
                        item = claim(
                            pid,
                            path,
                            i,
                            j + 1,
                            label,
                            role,
                            cell,
                            m,
                            base + " " + " ".join(row),
                            human,
                            symbols,
                        )
                        if item:
                            yield item
    for p, t in paragraphs:
        if not SEQ.search(t) or OTHER.search(t):
            continue
        local_human = HUMAN.search(t)
        title = txt(p.getparent().find("title"))
        if RNA.search(t):
            title = re.sub(r"(?i)\bmiRNAs?\b", "", title)
        if BLOCK.search(title) or OTHER.search(title):
            continue
        path = p.getroottree().getpath(p)
        for i, part in enumerate(
            re.split(
                r"(?<=[.!?])\s+|;\s+(?!(?:reverse|antisense|R)\b)|,? and (?=si[A-Z])", t
            ),
            1,
        ):
            part = re.sub(r"\b(si|sh)([A-Z][A-Za-z0-9]*)[-#]\d+\b", r"\1RNA \2", part)
            matches = list(SEQ.finditer(part))
            if not matches or len(matches) > 2:
                continue
            names = [
                n
                for n in re.findall(r"\b[A-Za-z][\w-]*\b", SEQ.sub(" ", part))
                if len(n) >= 2
                and (sum(c.isupper() for c in n) >= 2 or re.fullmatch(r"p\d+", n))
                and gene_label(n, symbols)[0]
            ]
            if len(set(names)) == 1 and not CTRL.search(part):
                label = names[0]
                if (
                    not RNA.search(part)
                    and label.startswith(("si", "sh"))
                    and len(label) > 3
                ):
                    part_assay = label[:2] + "RNA"
                else:
                    part_assay = ""
            elif (
                not names
                and CTRL.search(part)
                and len(matches) == 1
                and not re.search(r"\bp\d+\b", part)
            ):
                label = CTRL.search(part)[0]
                part_assay = ""
            else:
                continue
            start = 0
            for j, m in enumerate(matches, 1):
                prefix = part[start : m.start()]
                role = role_of(prefix) or (
                    {"fp": "F", "rp": "R"}.get(x[0].lower(), "")
                    if (x := re.search(r"\b(?:fp|rp)\b", prefix, re.IGNORECASE))
                    else ""
                )
                trailing = re.match(
                    r"[- ]*3[′’'ʹ]?\s*\((forward|reverse|sense|antisense)\)",
                    part[m.end() :],
                    re.IGNORECASE,
                )
                if trailing:
                    role = role_of(trailing[1])
                start = m.end()
                item = claim(
                    pid,
                    path + "#sentence" + str(i),
                    i,
                    j,
                    label,
                    role,
                    part,
                    m,
                    title + " " + part + " " + part_assay,
                    local_human[0] if local_human else human,
                    symbols,
                )
                if item:
                    yield item


def one_paper(p):
    raw = raw_xml(p["xml"])
    if digest(raw) != p["sha256"]:
        raise ValueError(p["xml"])
    root = parse(raw)
    # Fast reject on flattened text, retaining spaced runs across XML markup.
    text = "".join(root.itertext()).translate(DASH)
    if not re.search(
        r"[ACGTU]{18}",
        "".join(text.upper().split())
        .replace("-", "")
        .replace("\u200b", "")
        .replace("\u00ad", ""),
    ):
        return []
    return list(extract(p["id"], root, REGISTRY))


def collect(papers, symbols):
    global REGISTRY
    REGISTRY = symbols
    with ProcessPoolExecutor(5) as pool:
        return [
            c
            for batch in pool.map(one_paper, papers.values(), chunksize=20)
            for c in batch
        ]


@dataclass(frozen=True, order=True)
class Site:
    gene: str
    transcript: str
    start: int
    end: int
    strand: str


def match(entries, lines):
    """Index both readings of each distinct printed entry. Keep every exact site."""
    words = defaultdict(list)
    exact = defaultdict(list)
    reference = defaultdict(list)
    wanted = {c.gene for c in entries}
    for c in {e.sequence: e for e in entries}.values():
        for sign, s in zip("+-", printed_strands(c)):
            words[s].append((c.sequence, sign))
    if not words:
        return exact, reference
    import ahocorasick

    ac = ahocorasick.Automaton()
    for s, hits in words.items():
        ac.add_word(s, hits)
    ac.make_automaton()
    for line in lines:
        g, tid, seq = line.rstrip().split("\t")
        if g in wanted:
            reference[g].append(seq)
        for end, hits in ac.iter(seq):
            for s, sign in hits:
                exact[s].append(Site(g, tid, end + 2 - len(s), end + 1, sign))
    return exact, reference


def pair_problem(a, b, gene, symbols):
    ga, gb = {s.gene for s in a}, {s.gene for s in b}
    if len(ga) != 1 or len(gb) != 1 or not all(symbols.eligible(g) for g in ga | gb):
        return
    shared = [(x, y) for x in a for y in b if x.transcript == y.transcript]
    if ga != gb and not shared and symbols.unrelated(next(iter(ga)), next(iter(gb))):
        return "cross_gene"
    if ga != {gene} or gb != {gene} or not shared:
        return
    if all(x.strand == y.strand for x, y in shared):
        return "same_strand"
    # Swapped roles may still face inward. Abstain on overlap or mixed geometries.
    if all(x.strand == "+" and y.strand == "-" and x.start > y.end for x, y in shared):
        return "outward"


def evidence(c):
    d = asdict(c)
    d["length"] = len(c.sequence)
    d["sha256"] = digest(d.pop("sequence").encode())
    return d


def classify(entries, exact, reference, symbols):
    found = []
    pairs = defaultdict(list)
    wrong = set()

    def record(rule, reason, claims):
        found.append(
            {
                "rule": rule,
                "reason": reason,
                "paper": claims[0].paper,
                "claims": [
                    dict(
                        evidence(c),
                        sites=[asdict(s) for s in sorted(exact[c.sequence])],
                    )
                    for c in claims
                ],
            }
        )

    for c in entries:
        if c.gene != "control" and not reference.get(c.gene):
            continue
        if c.role and c.assay == "RT-PCR":
            pairs[c.paper, c.path, c.gene].append(c)
        genes = {s.gene for s in exact[c.sequence]}
        if len(c.sequence) < 19 or len(genes) != 1 or c.gene in genes:
            continue
        y = next(iter(genes))
        if not symbols.eligible(y):
            continue
        if c.gene == "control":
            if symbols.types[y] == "gene with protein product":
                record("SB1", "control", [c])
        elif symbols.unrelated(c.gene, y) and not compatible(c, reference[c.gene]):
            record("SB1", "assignment", [c])
            wrong.add(c)
    for (_, _, gene), items in pairs.items():
        if sorted(c.role for c in items) != ["F", "R"] or not all(
            c.explicit for c in items
        ):
            continue
        f, r = sorted(items, key=lambda c: c.role)
        reason = pair_problem(exact[f.sequence], exact[r.sequence], gene, symbols)
        if reason == "cross_gene" and not all(
            c in wrong or any(s.gene == gene for s in exact[c.sequence]) for c in items
        ):
            continue
        if reason:
            record("SB2", reason, [f, r])
    return found


def shared(records):
    papers = defaultdict(set)
    for h in records:
        for c in h["claims"]:
            if h["reason"] == "cross_gene" and c["sites"][0]["gene"] == c["gene"]:
                continue
            papers[c["sha256"]].add(h["paper"])
    return {k: sorted(v) for k, v in papers.items() if len(v) > 1}


def run(replay=False):
    started = now()
    t = time.perf_counter()
    hashes = {p.name: file_hash(p) for p in (FASTA, HGNC, INDEX)}
    if hashes != json.loads(INDEX.with_suffix(".json").read_bytes())["sha256"]:
        raise ValueError("Reference release changed")
    papers = read("inventory.json")
    prior = set(read("excluded.json"))
    symbols = Registry()
    entries = collect(papers, symbols)
    elapsed = time.perf_counter() - t
    print(len(entries), elapsed, flush=True)
    with INDEX.open() as f:
        exact, reference = match(entries, f)
    found = classify(entries, exact, reference, symbols)
    novel = [
        h
        for h in found
        if h["paper"] not in prior and papers[h["paper"]]["doi"] not in prior
    ]
    metrics = {
        "articles": len(papers),
        "entries": len(entries),
        "distinct": len({e.sequence for e in entries}),
        "with_entries": len({c.paper for c in entries}),
        "assays": Counter(c.assay for c in entries),
        "exact": sum(bool(exact[c.sequence]) for c in entries),
        "raw": Counter(h["reason"] for h in found),
        "novel": Counter(h["reason"] for h in novel),
        "novel_papers": len({h["paper"] for h in novel}),
        "hashes": hashes,
        "shared": len(shared(found)),
    }
    products = {
        "metrics": metrics,
        "screen": [evidence(c) for c in entries],
        "raw": found,
        "novel": novel,
        "shared_raw": shared(found),
    }
    for name, v in products.items():
        if replay:
            if read(name + ".json") != v:
                raise ValueError(name)
        else:
            save(name + ".json", v)
    timings = {
        "started": started,
        "finished": now(),
        "extract_seconds": elapsed,
        "seconds": time.perf_counter() - t,
        "sha256": {name: file_hash(OUT / (name + ".json")) for name in products},
    }
    save("replay.json" if replay else "run.json", timings)
    print(metrics, timings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["inventory", "run", "replay"])
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    if args.action == "inventory":
        inventory()
    else:
        run(args.action == "replay")
