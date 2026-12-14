"""Audit reported human oligo assignments in PMC tables. No assay design or efficacy inference.

Run with .venv/bin/python -B -m tools.scanners.oligo_blast_scanner {build,scan,publish}.
See data/sweeps/oligo_blast/README.md for review and sampling details.
"""

import argparse
import csv
import gzip
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from time import perf_counter

from tools import db
from tools.corpus_prep import CACHE, DATA, SWEEPS, xml_root
from tools.scanners.tabhash_impossibility_scanner import clean, grid

NAME = "oligo_blast_scanner"
OUT = SWEEPS / "oligo_blast"
REF = DATA / "reference"
FASTA = REF / "gencode.v47.transcripts.fa.gz"
HGNC = REF / "hgnc_complete_set.txt"
INDEX = REF / "human_v47.tsv"
sys.path.insert(0, str(REF / "lib"))


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def key(label):
    return re.sub(
        r"[\s‐‑–−-]",
        "",
        label.upper().replace("Β", "B").replace("Α", "A").replace("Γ", "G"),
    )


class Symbols:
    def __init__(self):
        self.names = defaultdict(set)
        self.ensembl = {}
        self.groups = {}
        with HGNC.open() as f:
            for row in csv.DictReader(f, delimiter="\t"):
                if row["status"] != "Approved":
                    continue
                symbol = row["symbol"]
                if row["ensembl_gene_id"]:
                    self.ensembl[row["ensembl_gene_id"]] = symbol
                self.groups[symbol] = set(row["gene_group_id"].split("|")) - {""}
                for k in ("symbol", "alias_symbol", "prev_symbol"):
                    for name in row[k].split("|"):
                        if name:
                            self.names[key(name)].add(symbol)
        self.names["BACTIN"].add("ACTB")
        self.names["BETAACTIN"].add("ACTB")

    def resolve(self, label):
        options = self.names.get(key(label), set())
        return next(iter(options)) if len(options) == 1 else None


def build():
    """Preserve transcript boundaries and retain unresolved loci as uniqueness vetoes."""
    start = perf_counter()
    symbols = Symbols()
    counts = Counter()
    mapped = set()
    with INDEX.with_suffix(".tmp").open("w") as f:
        for entry in gzip.decompress(FASTA.read_bytes()).split(b">")[1:]:
            header, seq = entry.split(b"\n", 1)
            info = header.decode().split("|")
            ensg = info[1].split(".")[0]
            gene = symbols.ensembl.get(ensg) or symbols.resolve(info[5])
            seq = seq.replace(b"\n", b"").decode().upper()
            assert len(seq) == int(info[6])
            if gene:
                mapped.add(gene)
            else:
                counts["unresolved_transcripts"] += 1
            counts["transcripts"] += 1
            counts["bases"] += len(seq)
            counts[info[7]] += 1
            f.write(f"{gene or '?' + ensg}\t{info[0]}\t{seq}\n")
    INDEX.with_suffix(".tmp").replace(INDEX)
    manifest = {
        "counts": counts,
        "mapped_symbols": len(mapped),
        "approved": len(symbols.groups),
        "unique_names": sum(len(v) == 1 for v in symbols.names.values()),
        "sources": [
            "https://ftp.ebi.ac.uk/pub/databases/gencode/Gencode_human/release_47/"
            + FASTA.name,
            "https://storage.googleapis.com/public-download-files/hgnc/tsv/tsv/"
            + HGNC.name,
        ],
        "sha256": {p.name: digest(p) for p in (FASTA, HGNC, INDEX)},
        "seconds": perf_counter() - start,
    }
    save(REF / "human_v47.json", manifest)
    print(manifest)


@dataclass(frozen=True)
class Claim:
    pmcid: str
    table: str
    row: int
    column: int
    label: str
    gene: str
    role: str
    sequence: str
    human: str


HUMAN = re.compile(r"\b(humans?|homo sapiens|hsa)\b", re.IGNORECASE)
ANIMAL = re.compile(
    r"\b(mouse|mice|murine|rats?|rattus|mus musculus|zebrafish|mmu|rno|rabbit|bovine|porcine)\b",
    re.IGNORECASE,
)
SEQ = re.compile(
    r"(?<![a-z])(?:[acgtu][\s\u200b\u00ad-]*){17,34}[acgtu](?![a-z])", re.IGNORECASE
)
DIRECTION = re.compile(
    r"(?<![a-z0-9])(forward|reverse|fwd|rev|anti[- ]?sense|sense|F|R)(?![a-z])",
    re.IGNORECASE,
)
RNA = re.compile(r"\b(si|sh)[- ]?RNA\b", re.IGNORECASE)
EXCLUDE = re.compile(
    r"\b(?:scramble\w*|controls?|NC\d*|negative|non[- ]?target\w*|mimics?|inhibitor|mutant|promoter|ChIP|vector|plasmid|cloning|methylation|divergent)\b",
    re.IGNORECASE,
)
REV = re.compile(r"3\s*['′’‘´]\s*(?:[-→–‐> ]|to)*\s*5", re.IGNORECASE)
CONTROLS = {"CAACAAGATGAAGAGCACCAA", "TTCTCCGAACGTGTCACGT", "CCTAAGGTTAAGTCGCCCTCG"}


def role_of(text):
    m = DIRECTION.findall(text)
    if len(m) != 1:
        return ""
    return "F" if m[0].lower().startswith(("f", "s")) else "R"


def gene_label(label, symbols):
    text = HUMAN.sub("", label).strip(" ()")
    text = re.sub(r"^(?:lncRNA|mRNA|siRNA|shRNA|si|sh)[- ]*(?=[A-Z0-9])", "", text)
    text = re.sub(
        r"(?i)[\s‐‑–−-]+(?:forward|reverse|fwd|rev|F|R|sense|anti[- ]?sense)(?: primers?)?$",
        "",
        text,
    )
    text = re.sub(
        r"(?i)\s*(?:[- ](?:si|sh)(?:RNA)?[- ]?\d*|\s+(?:siRNA|shRNA)|#\d+)$", "", text
    )
    gene = symbols.resolve(text)
    if gene is None and re.match(r"^h[- ]?[A-Z]", text):
        return symbols.resolve(text[1:].strip("- ")), True
    if gene is None and re.match(r"^m[- ]?[A-Z]", text):
        return None, False
    return gene, False


def parse_table(pid, table_id, note, headers, rows, human_context, symbols):
    context = note + " " + " ".join(headers)
    if re.search(
        r"\b(?:q?ChIP|promoter|methylation|genotyping|cloning)\b", note, re.IGNORECASE
    ):
        return
    if EXCLUDE.search(note.split(". ")[0]) and not re.search(
        "primer|qPCR", note, re.IGNORECASE
    ):
        return
    previous = ""
    for i, row in enumerate(rows, 1):
        if len(row) < 2:
            continue
        label = row[0].strip()
        prior = previous
        previous = label
        if not label and prior and role_of(" ".join(row)) == "R":
            label = prior
        if not label or EXCLUDE.search(label) or ANIMAL.search(label):
            continue
        gene, prefix = gene_label(label, symbols)
        if not gene and RNA.search(context + " " + label):
            gene = symbols.resolve(
                re.sub(r"[‐-]\d+$", "", re.sub(r"^(?:si|sh)(?:RNA)?[‐-]?", "", label))
            )
        if not gene:
            continue
        human = (
            "label"
            if HUMAN.search(label) or prefix
            else "table"
            if HUMAN.search(context) and not ANIMAL.search(context)
            else human_context
        )
        if ANIMAL.search(context) and human != "label":
            human = ""
        if not human:
            continue
        for j, cell in enumerate(row[1:], 1):
            if REV.search(headers[j] + " " + cell):
                continue
            matches = list(SEQ.finditer(cell))
            for k, m in enumerate(matches):
                before = cell[matches[k - 1].end() if k else 0 : m.start()]
                role = role_of(before) or role_of(headers[j]) or role_of(label)
                if not role and j > 1:
                    role = role_of(row[j - 1])
                if (
                    not role
                    and len(matches) == 2
                    and re.search(r"forward\s*/\s*reverse", headers[j], re.IGNORECASE)
                ):
                    role = ("F", "R")[k]
                rna = RNA.search(label) or RNA.search(headers[j]) or RNA.search(context)
                if rna and not re.search("primer|PCR", headers[j], re.IGNORECASE):
                    role = rna[1].lower() + "RNA"
                if not role:
                    continue
                sequence = re.sub("[^ACGTU]", "", m[0].upper())
                yield Claim(pid, table_id, i, j + 1, label, gene, role, sequence, human)


def sources():
    with sqlite3.connect(f"file:{CACHE}/manifest.db?mode=ro", uri=True) as c:
        cached = {row[0] for row in c.execute("SELECT pmcid FROM papers")}
    for pid in sorted(cached):
        bundle = json.loads(
            gzip.decompress((CACHE / "bundles" / (pid + ".json.gz")).read_bytes())
        )
        file = bundle["xml_path"]
        if file:
            yield pid, DATA / file, "cache", None
        else:
            yield (
                pid,
                SWEEPS / "reagent_cellline/backfill" / (pid + ".xml.gz"),
                "backfill",
                None,
            )
    for cohort in ("ad", "oncology"):
        for row in json.loads((OUT / (cohort + "-selection.json")).read_bytes())[
            "selected"
        ]:
            pid = row["pmcid"]
            if pid in cached:
                raise ValueError(f"Duplicate {pid}")
            cached.add(pid)
            yield pid, OUT / "xml" / (pid + ".xml.gz"), cohort, row["citedByCount"]


def extract(symbols):
    claims = []
    papers = {}
    for pid, path, cohort, cites in sources():
        raw = path.read_bytes()
        if path.suffix == ".gz":
            raw = gzip.decompress(raw)
        root = xml_root(raw)
        front = root.find("front/article-meta")
        ids = front.xpath('article-id[starts-with(@pub-id-type,"pmc")]/text()')
        if pid not in ("PMC" + x.removeprefix("PMC") for x in ids):
            raise ValueError(f"PMCID mismatch {pid}")
        year = clean(front.find("pub-date/year"))
        p = papers[pid] = {
            "cohort": cohort,
            "citations": cites,
            "path": str(path.relative_to(DATA)),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "title": clean(front.find("title-group/article-title")),
            "doi": clean(front.find('article-id[@pub-id-type="doi"]')),
            "year": int(year) if year.isdecimal() else None,
            "journal": clean(
                root.find("front/journal-meta/journal-title-group/journal-title")
            ),
            "tables": 0,
            "claims": 0,
        }
        if root.get("article-type") != "research-article" or root.xpath(
            '//related-article[contains(@related-article-type,"retract")]'
        ):
            p["excluded"] = "article type or retraction link"
            continue
        body = root.find("body")
        if body is None:
            p["excluded"] = "no body"
            continue
        tables = [
            t
            for t in root.iter("table")
            if re.search(
                r"(?:[acgtu][\s‐-]*){18}", " ".join(t.itertext()), re.IGNORECASE
            )
        ]
        p["tables"] = len(tables)
        if not tables:
            continue
        text = " ".join(body.itertext())
        human = (
            "mixed"
            if HUMAN.search(text) and ANIMAL.search(text)
            else "article"
            if HUMAN.search(text)
            else ""
        )
        for t in tables:
            wrap = next(t.iterancestors("table-wrap"), None)
            if wrap is None:
                continue
            h, rows = grid(t)
            table_id = root.getroottree().getpath(t)
            note = clean(wrap.find("caption"))
            found = list(parse_table(pid, table_id, note, h, rows, human, symbols))
            claims.extend(found)
            p["claims"] += len(found)
    return papers, claims


def printed_strands(claim):
    seq = claim.sequence.replace("U", "T")
    return seq, seq.translate(str.maketrans("ACTG", "TGAC"))[::-1]


def compare(claims, transcripts):
    """Index the finite set of published strings, then read each human transcript once."""
    import ahocorasick

    keys = defaultdict(list)
    for s, c in {x.sequence: x for x in claims}.items():
        for orientation, word in enumerate(printed_strands(c)):
            keys[word].append((s, orientation))
    exact = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    reported = defaultdict(list)
    genes = {c.gene for c in claims}
    if not keys:
        return exact, reported
    ac = ahocorasick.Automaton()
    for word, values in keys.items():
        ac.add_word(word, values)
    ac.make_automaton()
    for line in transcripts:
        gene, tid, seq = line.rstrip().split("\t")
        if gene in genes:
            reported[gene].append(seq)
        for _, values in ac.iter(seq):
            for s, orientation in values:
                exact[s][gene][orientation].add(tid)
    return exact, reported


def compatible(claim, records):
    # A match with at most two substitutions preserves at least one of three blocks.
    for word in printed_strands(claim):
        n = len(word)
        for seq in records:
            if "N" in seq:
                return True  # withhold a negative claim on an incomplete reference
            for i in range(3):
                offset = i * n // 3
                part = word[offset : (i + 1) * n // 3]
                pos = seq.find(part, offset)
                while pos != -1:
                    start = pos - offset
                    if (
                        start + n <= len(seq)
                        and sum(a != b for a, b in zip(word, seq[start : start + n]))
                        <= 2
                    ):
                        return True
                    pos = seq.find(part, pos + 1)
    return False


def check(claims, exact, reported, symbols):
    hits = []
    pairs = defaultdict(list)
    for c in claims:
        if c.role in ("F", "R"):
            pairs[c.pmcid, c.table, c.gene].append(c)
        elif printed_strands(c)[0] in CONTROLS:
            hits.append({"rule": "reported_control", "claims": [asdict(c)]})
            continue
        locations = exact[c.sequence]
        if len(locations) != 1 or c.gene in locations or not reported.get(c.gene):
            continue
        actual = next(iter(locations))
        if actual.startswith("?") or symbols.groups[actual] & symbols.groups[c.gene]:
            continue
        if not compatible(c, reported[c.gene]):
            ids = sorted(set.union(*locations[actual].values()))
            hits.append(
                {
                    "rule": "wrong_gene",
                    "claims": [asdict(c)],
                    "actual": actual,
                    "exact_transcripts": ids,
                    "claimed_transcripts": len(reported[c.gene]),
                }
            )
    for pair in pairs.values():
        if len(pair) != 2 or {c.role for c in pair} != {"F", "R"}:
            continue
        a, b = sorted(pair, key=lambda c: c.role)
        evidence = [asdict(a), asdict(b)]
        if printed_strands(a)[0] == printed_strands(b)[0]:
            hits.append({"rule": "identical_pair", "claims": evidence})
            continue
        x, y = (exact[c.sequence].get(c.gene, {}) for c in (a, b))
        if len(x) == 1 and x.keys() == y.keys():
            strand = next(iter(x))
            common = x[strand] & y[strand]
            if common:
                hits.append(
                    {
                        "rule": "same_strand",
                        "claims": evidence,
                        "common_transcripts": sorted(common),
                    }
                )
    return hits


def scan():
    start = perf_counter()
    manifest = json.loads((REF / "human_v47.json").read_bytes())
    for path in (INDEX, HGNC):
        if digest(path) != manifest["sha256"][path.name]:
            raise ValueError("Reference changed. Rebuild before scanning.")
    symbols = Symbols()
    papers, claims = extract(symbols)
    read = perf_counter()
    with INDEX.open() as lines:
        exact, reported = compare(claims, lines)
    matched = perf_counter()
    hits = check(claims, exact, reported, symbols)
    clusters = shared_entries(hits, papers)
    save(OUT / "clusters.json", clusters)
    end = perf_counter()
    metrics = {
        "shared_entries": len(clusters),
        "papers": len(papers),
        "cohorts": Counter(p["cohort"] for p in papers.values()),
        "tables": sum(p["tables"] for p in papers.values()),
        "articles_with_claims": sum(bool(p["claims"]) for p in papers.values()),
        "claims": len(claims),
        "roles": Counter(c.role for c in claims),
        "human_context": Counter(c.human for c in claims),
        "unique_strings": len({c.sequence for c in claims}),
        "claimed_exact": sum(c.gene in exact[c.sequence] for c in claims),
        "missing_reference": sum(c.gene not in reported for c in claims),
        "candidates": Counter(h["rule"] for h in hits),
        "seconds": end - start,
        "extract_seconds": read - start,
        "match_seconds": matched - read,
        "rule_seconds": end - matched,
    }
    save(OUT / "papers.json", papers)
    save(OUT / "claims.json", [asdict(c) for c in claims])
    save(OUT / "candidates.json", hits)
    save(OUT / "metrics.json", metrics)
    print(metrics)


def shared_entries(hits, papers):
    """A direct citation or author overlap vetoes an independent-reuse inference."""
    groups = defaultdict(set)
    for h in hits:
        if h["rule"] == "wrong_gene":
            c = h["claims"][0]
            groups[c["sequence"]].add(c["pmcid"])
    result = []
    for seq, pids in groups.items():
        if len(pids) < 2:
            continue
        authors = set()
        reasons = set()
        for pid in sorted(pids):
            path = DATA / papers[pid]["path"]
            raw = path.read_bytes()
            root = xml_root(gzip.decompress(raw) if path.suffix == ".gz" else raw)
            names = {
                key(clean(t)) for t in root.findall("front/article-meta//contrib/name")
            }
            if not names or authors.intersection(names):
                reasons.add("missing or overlapping author names")
            authors.update(names)
            refs = clean(root.find("back")).casefold()
            for other in pids - {pid}:
                doi = papers[other]["doi"]
                if not doi or doi.casefold() in refs:
                    reasons.add("citation link or missing DOI")
        result.append(
            {
                "papers": sorted(pids),
                "sha256": hashlib.sha256(seq.encode()).hexdigest(),
                "vetoes": sorted(reasons),
                "status": "withheld" if reasons else "requires independence review",
            }
        )
    return result


def publish():
    """Only lift reviewed records from the current candidate set into the audit database."""
    from data.sweeps.oligo_blast.verify import verify

    verify()

    def read(name):
        return json.loads((OUT / (name + ".json")).read_bytes())

    m = read("metrics")
    papers = read("papers")
    hits = read("reviewed")
    ids = {h["claims"][0]["pmcid"] for h in hits}
    m.update(verified_rules=Counter(h["rule"] for h in hits), verified_papers=len(ids))
    raw = sum(m["candidates"].values())
    with db.db_session() as conn:
        if conn.execute(
            "SELECT 1 FROM sweep_runs WHERE scanner_name=?", (NAME,)
        ).fetchone():
            raise ValueError(
                "A sweep is already logged. Check the existing receipt before publishing again."
            )
    sweep = db.log_sweep_run(
        NAME,
        "PMC JATS tables from cache and XML backfill plus citation-ranked oncology and Alzheimer research articles. GENCODE v47 and HGNC.",
        m["papers"],
        m["claims"],
        raw,
        len(hits),
        m["seconds"],
        metrics=m,
    )
    benchmark = db.add_detector_benchmark(
        NAME,
        "local JATS extraction and transcript comparison",
        m["papers"],
        m["claims"],
        m["seconds"],
        raw,
        len(hits),
        aux_dependencies=["HGNC", "GENCODE v47", "pyahocorasick 2.2.0"],
        notes="Counts individual reported roles and pair discrepancies. Excludes downloads, reference build, PDF and secondary review. No human adjudication.",
    )
    records = []
    for h in hits:
        c = h["claims"][0]
        pid = c["pmcid"]
        p = papers[pid]
        summary = (
            f"PDF p. {h['page']}, {c['label']} ({c['role']}) matches only {h['actual']} in GENCODE v47. Minimum {h['minimum_substitutions']} substitutions to {c['gene']}."
            if h["rule"] == "wrong_gene"
            else f"PDF p. {h['page']} prints identical forward and reverse entries for {c['gene']}."
        )
        records.append(
            db.add_scanner_hit(
                NAME,
                h["rule"],
                pid,
                summary,
                sweep_id=sweep,
                doi=p["doi"],
                title=p["title"],
                journal=p["journal"],
                year=p["year"],
                evidence=h,
            )
        )
    receipt = {
        "sweep": sweep,
        "benchmark": benchmark,
        "hits": records,
        "top_two": sorted(ids, key=lambda pid: -papers[pid]["citations"])[:2],
    }
    save(OUT / "receipt.json", receipt)
    print(receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = {"build": build, "scan": scan, "publish": publish}
    parser.add_argument("action", choices=commands)
    commands[parser.parse_args().action]()
