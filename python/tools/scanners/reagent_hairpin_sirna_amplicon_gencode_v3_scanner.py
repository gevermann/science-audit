"""Wave 33 retrospective audit of printed human transcript assignments.

Run via python -m tools.scanners.reagent_hairpin_sirna_amplicon_gencode_v3_scanner.
Coordinates are 1-based inclusive in spliced v47 transcripts. A match does
not establish knockdown, amplification, sample expression or author intent.
"""

import argparse
import json
import re
import sqlite3
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from types import SimpleNamespace

from tools.scanners import corpus_gencode_seek_blastn_v2_scanner as v2
from tools.scanners import corpus_oligo_cellline_reagent_scanner as corpus
from tools.scanners.cross_paper_primer_irb_cohort_cluster_scanner import DB, known

NAME = "reagent_hairpin_amplicon_v3_w33"
OUT = corpus.DATA / "sweeps" / NAME


def save(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(v2.encode(obj))


def read(name):
    return json.loads((OUT / name).read_bytes())


def inventory():
    start = time.perf_counter()
    files = sorted(
        str(p.relative_to(corpus.DATA))
        for base in ("papers", "sweeps")
        for p in (corpus.DATA / base).rglob("*")
        if re.search(r"\.n?xml(?:\.gz)?$", p.name, re.IGNORECASE)
        and OUT not in p.parents
        and p.is_file()
    )
    counts = Counter()
    papers = {}
    with ProcessPoolExecutor(5) as pool:
        for status, p in pool.map(corpus.identify, files, chunksize=32):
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
    save("inventory.json", stats)
    print(stats)


HUMAN = re.compile(
    r"\b(?:human(?: [\w-]+){0,6} (?:cells?|cell lines?|tissues?|samples?|specimens?|plasma|serum|blood|fibroblasts?|patients?|tumors?|cancer|carcinoma|neurons?|macrophages?|endothelial|epithelial)|Homo sapiens|(?:HEK[- ]?)?293T|HEK[- ]?293|HeLa|MCF[- ]?7|A549|HCT[- ]?116|HepG2|U2OS|MDA-MB-231|PC-3|SH-SY5Y|HUVECs?|Huh-?7|Capan-2|SW480|H1299|U87MG|Hep3B|DU145|HCC827|HT-29|THP-1|K562|SKOV3|U251)\b",
    re.IGNORECASE,
)
ANIMAL = re.compile(
    r"\b(?:rats?|mice|mouse|murine|rattus|mmu|rno|zebrafish|drosophila|porcine|canine|chicken|hamster|CHO|RAW[- ]?264|NIH[- ]?3T3|PC12|4T1|H9c2)\b",
    re.IGNORECASE,
)
OLIGO = re.compile(
    r"(?<![a-z])(?:[acgtu][\s\u200b\u00ad-]*){17,}[acgtu](?:[- ]?dT[- ]?dT)?(?![a-z])",
    re.IGNORECASE,
)
CTRL = re.compile(
    r"\b(?:(?:si|sh)(?:RNA)?[- ]?)?(?:NC\d*|ctrl|scr(?:ambl\w*)?|non[- ]?target\w*|negative[- ]?control|control[- ]?(?:si|sh)RNA)\b",
    re.IGNORECASE,
)
VECTOR = re.compile(
    r"(?:luciferase|(?:e|r)?gfp|lac-?z|\bluc\b|(?:si|sh)(?:RNA)?-?luc\b|vector[- ]?control|backbone)",
    re.IGNORECASE,
)
TAG = re.compile(r"\b(si|sh)(?:RNAs?\b|RNA[-#]|[-#]?[A-Z][A-Za-z0-9-]+)")
TOKEN = re.compile(
    r"(?<!\w)[a-zA-Zα-ωΑ-Ω][a-zA-Z0-9α-ωΑ-Ω]*(?:-[a-zA-Z0-9α-ωΑ-Ω]+)*(?:#\d+)?"
)
SKIP = re.compile(
    r"^(?:PCR|RT-?q?PCR|qRT-?PCR|qPCR|RNA|DNA|cDNA|DNAse|NC|siRNAs?|shRNAs?|F|R|REV|FWD|RT|FP|RP|mRNA|S|AS|MRNA|ACT|CATALOG|SD|NM|OR|AND|ID|RNAi)$",
    re.IGNORECASE,
)
QPCR = re.compile(
    r"\b(?:q?RT[- ]?q?PCR|qPCR|real[- ]?time|quantitative (?:reverse transcription )?PCR|cDNA)\b",
    re.IGNORECASE,
)
BLOCK = re.compile(
    r"\b(?:q?ChIP\w*|promoters?|genomic DNA|gDNA|genotyping|methylation|bisulfite|cloning|CRISPR|sgRNA|introns?|mutagen\w*|divergent|circRNA\w*)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Claim:
    paper: str
    path: str
    label: str
    gene: str
    kind: str
    printed: tuple[str, ...]
    words: tuple[str, ...]
    human: str
    context: str


def rc(seq):
    return seq.translate(str.maketrans("ACGT", "TGCA"))[::-1]


def normalize(word):
    return re.sub(
        "[^ACGTU]", "", re.sub(r"dT[- ]?dT$", "", word, flags=re.IGNORECASE).upper()
    ).replace("U", "T")


def hairpin(seq):
    """Require both printed arms and a unique, perfectly inverted stem."""
    stems = set()
    # TTCAAGAGA contains TCAAGAG. Match the complete printed motif once.
    for m in re.finditer("CTCGAG|TTCAAGAGA|TCAAGAG", seq):
        for n in range(19, 24):
            start = m.start() - n
            end = m.end() + n
            if start < 0 or seq[:start] not in ("", "CCGG", "GATCC", "TCGAG"):
                continue
            arm = seq[start : m.start()]
            if seq[m.end() : end] == rc(arm) and re.fullmatch(
                r"(?:T{3,7}[AGCT]{0,5})?", seq[end:]
            ):
                stems.add(arm)
    return next(iter(stems)) if len(stems) == 1 else None


def label_gene(label, reg):
    choices = {}
    for token in TOKEN.findall(label):
        if re.fullmatch(
            r"(?:si|sh)?(?:YAP|SMA|ARF|D1|B7|[FR]-5|CO|ORF|NA|II|IV|β|AMPK|PI3K|THP-1|AGS|RAD54|Vin|PKN|ROD1)(?:#\d+)?",
            token,
            re.IGNORECASE,
        ):
            # Context-dependent abbreviations (e.g. cyclin D1 or shVin).
            continue
        if SKIP.fullmatch(token) or not (
            sum(c.isupper() for c in token) >= 2 or re.search(r"\d|[α-ωΑ-Ω]", token)
        ):
            continue
        name = re.sub(r"^(?:si|sh)(?:RNA)?-?(?=[A-Z0-9])", "", token)
        name = re.sub(
            r"(?i)-(?:F|R|forward|reverse|rev|fwd|siRNA|shRNA|si|sh)(?:-?\d+)?$",
            "",
            name,
        )
        name = re.sub(r"#\d+$", "", name)
        name = re.sub(r"(?i)-specific$", "", name)
        if TAG.match(token) and re.search(r"-\d+$", name):
            base = re.sub(r"-\d+$", "", name)
            if reg.resolve(base) and reg.resolve(name) not in (None, reg.resolve(base)):
                return None
        if SKIP.fullmatch(name):
            continue
        gene = reg.resolve(name)
        if not gene and not reg.names.get(v2.key(name)) and TAG.match(token):
            gene = reg.resolve(re.sub(r"-\d+$", "", name))
        if gene and reg.eligible(gene):
            choices[gene] = token
    if len(choices) == 1:
        return next(iter(choices.items()))


def role(s):
    return v2.role_of(s) or {"FP": "F", "RP": "R"}.get(s.strip(" :").upper(), "")


def kind_is_duplex(tag, seq):
    return tag[1].lower() == "si" and len(seq) >= 21


def parse_group(pid, path, text, scope, witness, reg, columns=()):
    if (
        ANIMAL.search(text + " " + scope)
        or BLOCK.search(text + " " + scope)
        or v2.BACK.search(text + " " + scope)
    ):
        return
    matches = list(OLIGO.finditer(text))
    if not 1 <= len(matches) <= 2:
        return
    if any(re.search(r"3\s*['′’ʹ]\s*-?\s*$", text[: m.start()]) for m in matches):
        return
    raw = tuple(m[0] for m in matches)
    seqs = tuple(map(normalize, raw))
    if any(len(set(s)) < 3 for s in seqs):
        return
    label = OLIGO.sub(" ", text)
    tag = TAG.search(label) or v2.RNA.search(label) or v2.RNA.search(scope)
    control = CTRL.search(label)
    before = text[: matches[0].start()]
    claim = label_gene(before, reg)
    # A later label cannot supply a missing attribution to an earlier strand.
    if label_gene(label, reg) is None and claim:
        return
    if tag and len(matches) == 2:
        middle = text[matches[0].end() : matches[1].start()]
        if label_gene(middle, reg) or CTRL.search(middle) or TAG.search(middle):
            return
        if not (
            re.search(r"anti[- ]?sense|reverse|RNAi#2|#2|\bR\b", middle, re.IGNORECASE)
            or " | " in text
            or re.search(r"forward|sense", before, re.IGNORECASE)
        ):
            return
    if control:
        if (
            not tag
            or claim
            or VECTOR.search(label + " " + scope)
            or not CTRL.search(before)
        ):
            return
        if re.search(
            r"\b(?:and|or|including|targeting)\b",
            before[CTRL.search(before).end() :],
            re.IGNORECASE,
        ):
            return
        if (
            len(matches) == 2
            and " | " not in text
            and not re.search("antisense|reverse", text, re.IGNORECASE)
        ):
            return
        gene, token = "control", control[0]
    elif claim:
        gene, token = claim
        if (
            re.search(r"\b(?:respectively|both)\b", text, re.IGNORECASE)
            and len(matches) > 1
        ):
            return
    else:
        return
    common = (pid, path, token, gene)
    if tag and not re.search(r"\bprimers?\b", label, re.IGNORECASE):
        for m, seq in zip(matches, seqs):
            if 45 <= len(seq) <= 70 and tag[1].lower() == "sh":
                stem = hairpin(seq)
                if not stem:
                    continue
                kind = "hairpin"
            elif 19 <= len(seq) <= 25:
                stem = seq
                if (
                    kind_is_duplex(tag, seq)
                    and seq.endswith("TT")
                    and not re.search(r"dT[- ]?dT$", m[0], re.IGNORECASE)
                ):
                    stem = seq[:-2]
                kind = tag[1].lower() + "RNA"
            else:
                continue
            yield Claim(*common, kind, (m[0],), (stem,), witness, text)
    elif (
        len(matches) == 2
        and all(18 <= len(s) <= 32 for s in seqs)
        and not v2.BLOCK.search(label + " " + scope)
    ):
        if not (
            QPCR.search(scope + " " + label)
            or re.search("primer", scope + " " + label, re.IGNORECASE)
        ):
            return
        roles = []
        prev = 0
        for i, m in enumerate(matches):
            before = text[prev : m.start()]
            after = text[m.end() :]
            suffix = re.match(
                r"[- ]*3[′’'ʹ]?\s*\((forward|reverse|sense|antisense)\)",
                after,
                re.IGNORECASE,
            )
            roles.append(
                role(suffix[1])
                if suffix
                else (role(before) or (columns[i] if columns else ""))
            )
            prev = m.end()
        if sorted(roles) != ["F", "R"]:
            return
        if roles[0] == "R":
            raw, seqs = raw[::-1], seqs[::-1]
        yield Claim(*common, "pair", raw, seqs, witness, text)


NONLETTERS = bytes(i for i in range(256) if not 65 <= i <= 90)


def extract(pid, root, reg):
    body = root.find("body")
    flat = (
        corpus.etree.tostring(root, method="text", encoding="utf-8")
        .upper()
        .translate(None, NONLETTERS)
    )
    if not re.search(rb"[ACGTU]{18}", flat):
        return
    paragraphs = []
    for p in body.iter("p"):
        if any(a.tag == "table-wrap" for a in p.iterancestors()):
            continue
        text = (
            v2.txt(p)
            if p.find(".//table-wrap") is None
            else " ".join(p.xpath(".//text()[not(ancestor::table-wrap)]")).translate(
                v2.DASH
            )
        )
        paragraphs.append((p, text))
    sample = HUMAN.search(" ".join(t for _, t in paragraphs))
    if not sample:
        return
    witness = sample[0]
    for table in root.iter("table"):
        if not any(OLIGO.search(v2.txt(c)) for c in table.iter("td")):
            continue
        path = table.getroottree().getpath(table)
        wrap = next(table.iterancestors("table-wrap"), None)
        caption = v2.txt(wrap.find("caption")) if wrap is not None else ""
        heads, rows = v2.grid(table)
        scope = caption + " " + " ".join(heads)
        prev = None
        for i, row in enumerate(rows, 1):
            text = " | ".join(row).translate(v2.DASH)
            cols = [role(h) for h, c in zip(heads, row) for _ in OLIGO.finditer(c)]
            if len(cols) == 1 and not (TAG.search(text) or v2.RNA.search(scope)):
                r = role(OLIGO.sub(" ", text)) or cols[0]
                if r == "F":
                    prev = (text, i)
                    continue
                if r == "R" and prev and i == prev[1] + 1:
                    text = prev[0] + " | " + text
                    cols = ["F", "R"]
                else:
                    continue
            prev = None
            yield from parse_group(
                pid, f"{path}#row{i}", text, scope, witness, reg, cols
            )
    for p, text in paragraphs:
        if not OLIGO.search(text):
            continue
        title = v2.txt(p.getparent().find("title"))
        path = p.getroottree().getpath(p)
        for i, sentence in enumerate(re.split(r"(?<=[.!?])\s+", text), 1):
            scope = title
            for pattern in (v2.RNA, QPCR, re.compile("primers?", re.IGNORECASE)):
                if m := pattern.search(sentence):
                    scope += " " + m[0]
            for j, part in enumerate(
                re.split(
                    r";\s*(?!(?i:reverse|antisense|R)\b)|(?:, |,? (?:and|or) )(?=(?:si|sh)[-A-Z]|(?:a |the )?(?i:negative control|non-targeting|scrambled|control (?:si|sh)RNA))",
                    sentence,
                ),
                1,
            ):
                yield from parse_group(
                    pid, f"{path}#s{i}.{j}", part, scope, witness, reg
                )


def load_root(p):
    raw = corpus.raw_xml(p["xml"])
    if corpus.digest(raw) != p["sha256"]:
        raise ValueError(p["xml"])
    return corpus.parse(raw)


def initialize():
    global registry
    registry = v2.Registry()


def one(p):
    return list(extract(p["pmcid"], load_root(p), registry))


def collect(papers, name):
    start = time.perf_counter()
    with ProcessPoolExecutor(5, initializer=initialize) as pool:
        claims = [
            c for batch in pool.map(one, papers.values(), chunksize=24) for c in batch
        ]
    save(name + ".json", [asdict(c) for c in claims])
    elapsed = time.perf_counter() - start
    stats = {
        "seconds": elapsed,
        "xmls_per_second": len(papers) / elapsed,
        "papers": len(papers),
        "with_claims": len({c.paper for c in claims}),
        "kinds": Counter(c.kind for c in claims),
        "controls": sum(c.gene == "control" for c in claims),
    }
    save(name + "_metrics.json", stats)
    print(stats, flush=True)
    return claims


def classify(claims, exact, reference, reg):
    for c in claims:
        sites = [exact[w] for w in c.words]
        if not all(sites):
            continue
        if c.kind == "pair":
            products = []
            for f in sites[0]:
                for r in sites[1]:
                    if (
                        f.transcript != r.transcript
                        or f.strand == r.strand
                        or f.gene != r.gene
                    ):
                        continue
                    left, right = (f, r) if f.strand == "+" else (r, f)
                    length = right.end - left.start + 1
                    if left.end < right.start and 50 <= length <= 600:
                        products.append((f, r, length))
            genes = {f.gene for f, r, n in products}
            rule = "R1"
        else:
            genes = {s.gene for s in sites[0]}
            rule = "R3" if c.gene == "control" else "R2"
        if len(genes) != 1:
            continue
        actual = next(iter(genes))
        if not reg.eligible(actual):
            continue
        if rule == "R3":
            if reg.types[actual] != "gene with protein product":
                continue
        else:
            records = reference.get(c.gene)
            if (
                not records
                or actual == c.gene
                or c.gene in reg.names.get(v2.key(actual), ())
            ):
                continue
            if c.kind != "pair" and (
                actual.startswith(c.gene + "-") or c.gene.startswith(actual + "-")
            ):
                continue
            if any(
                v2.compatible(SimpleNamespace(sequence=w), records) for w in c.words
            ):
                continue
        if rule == "R1":
            proof = [
                {"forward": asdict(f), "reverse": asdict(r), "bp": n}
                for f, r, n in sorted(products)
            ]
        else:
            proof = [asdict(s) for s in sorted(sites[0])]
        yield {"claim": asdict(c), "rule": rule, "actual": actual, "proof": proof}


def audit(claims, reg):
    words = [SimpleNamespace(sequence=w, gene=c.gene) for c in claims for w in c.words]
    with v2.INDEX.open() as lines:
        exact, reference = v2.match(words, lines)
    return list(classify(claims, exact, reference, reg))


def candidates(claims, name):
    start = time.perf_counter()
    excluded = set(read("known.json"))
    eligible = [c for c in claims if c.paper not in excluded]
    hits = audit(eligible, v2.Registry())
    save(name + ".json", hits)
    stats = {
        "seconds": time.perf_counter() - start,
        "eligible": len(eligible),
        "claims": len(claims),
        "counts": Counter(h["rule"] for h in hits),
        "papers": len({h["claim"]["paper"] for h in hits}),
    }
    save(name + "_metrics.json", stats)
    print(stats, flush=True)


def scan(prefix):
    start = time.perf_counter()
    stamp = corpus.now()
    papers = read("cached.json") | read("fresh.json")
    assert len(papers) == len(read("cached.json")) + 80
    claims = collect(papers, prefix + "claims")
    candidates(claims, prefix + "candidates")
    secs = time.perf_counter() - start
    metrics = {
        "started": stamp,
        "seconds": secs,
        "end_to_end_xmls_per_second": len(papers) / secs,
        "extracted": read(prefix + "claims_metrics.json"),
        "matched": read(prefix + "candidates_metrics.json"),
        "sha256": {
            k: v2.file_hash(OUT / (prefix + k + ".json"))
            for k in ("claims", "candidates")
        },
    }
    save(prefix + "run.json", metrics)
    if prefix:
        assert metrics["sha256"] == read("run.json")["sha256"]
    print(metrics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inventory", "scan", "replay"))
    action = parser.parse_args().action
    if action == "inventory":
        inventory()
    else:
        scan("replay_" if action == "replay" else "")
