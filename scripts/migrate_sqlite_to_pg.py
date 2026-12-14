"""Import one read-only SQLite snapshot. Run the enrichment commands after import."""

import argparse
import hashlib
import html
import itertools
import json
import re
import sqlite3
from pathlib import Path

from audit_db import ROOT, connect
from psycopg.types.json import Jsonb


def venue_rules():
    # Read the two literal match tables directly so Rust stays authoritative.
    src = (ROOT / "crates/core/src/lib.rs").read_text()
    aliases, tiers = {}, {}
    for fn, mapping in (("canonicalize_journal", aliases), ("classify_venue_tier", tiers)):
        body = src.split(f"pub fn {fn}(", 1)[1].split("\n}", 1)[0]
        pattern = r'((?:"[^"]+"\s*\|\s*)*"[^"]+")\s*=>\s*\{?\s*(?:"([^"]+)"|VenueTier::(\w+))'
        for choices, label, tier in re.findall(pattern, body):
            value = label or re.sub(r"(?<!^)([A-Z])", r"_\1", tier).lower()
            mapping.update(dict.fromkeys(re.findall('"([^"]+)"', choices), value))
    if (
        aliases.get("nat commun") != "Nature Communications"
        or tiers.get("Nature Communications") != "leading_specialty"
    ):
        raise ValueError("Check Rust journal mapping syntax")
    return aliases, tiers


ALIASES, TIERS = venue_rules()
EXTRA = {
    "cancer med": "Cancer Medicine",
    "j med internet res": "Journal of Medical Internet Research",
    "onco targets ther": "OncoTargets and Therapy",
    "oncotargets and therapy": "OncoTargets and Therapy",
    "j am heart assoc": "Journal of the American Heart Association",
    "journal of the american heart association: cardiovascular and cerebrovascular disease": "Journal of the American Heart Association",
    "breast cancer res": "Breast Cancer Research",
    "breast cancer research : bcr": "Breast Cancer Research",
    "cardiovasc diabetol": "Cardiovascular Diabetology",
    "cancer cell int": "Cancer Cell International",
    "bmc anesthesiol": "BMC Anesthesiology",
    "bmc cardiovasc disord": "BMC Cardiovascular Disorders",
    "bmc complement med ther": "BMC Complementary Medicine and Therapies",
    "br j cancer": "British Journal of Cancer",
    "cancer sci": "Cancer Science",
    "cell death discov": "Cell Death Discovery",
    "drug des devel ther": "Drug Design, Development and Therapy",
    "front immunol": "Frontiers in Immunology",
    "front oncol": "Frontiers in Oncology",
    "mar drugs": "Marine Drugs",
    "med sci monit": "Medical Science Monitor",
    "medical science monitor : international medical journal of experimental and clinical research": "Medical Science Monitor",
    "medicine (baltimore)": "Medicine",
    "mol neurodegener": "Molecular Neurodegeneration",
    "molecular therapy. nucleic acids": "Molecular Therapy - Nucleic Acids",
    "oncol rep": "Oncology Reports",
    "commun biol": "Communications Biology",
    "nat aging": "Nature Aging",
}
FIELDS = {
    "oncology": r"cancer|oncol|carcin|tumou?r|metasta|glioma|glioblast|leuk[ae]+mia|lymphoma|melanoma|sarcoma|neoplas|myeloma",
    "critical_care_sepsis": r"sepsis|septic|intensive care|critical care|critically ill|\bicu\b|ventilat|ards\b",
    "psychiatry_psychology": r"psych|depress|anxiety|mental health|suicid|schizophren|bipolar",
    "neuroscience": r"alzheimer|neuro|neural circuit|optogenetic|astroglia|hypothalam|brain|parkinson|dementia|hippocamp|synap|seizure|cortical|cogniti|epilep",
    "stem_cells_regenerative": r"stem cell|regenerati|mesenchymal|pluripotent|hucmsc",
    "cardiology_metabolic": r"cardi|heart|coronary|metaboli|obes|diabet|insulin|adipos|hypertens|nutrition|myocard|atrial",
    "immunology_infectious": r"immun|infect|virus|viral|vaccin|sars|covid|hiv\b|inflamm|macrophage|colitis|bacter|pathogen|antibod",
    "materials_chemistry": r"material|chemistry|alloy|titanium|optical physical|hydrogel|battery-powered|photovoltaic|adsorp|cataly|electrode|photocurrent|crystal|perovskite|nanopartic|polymer|hydrogen|nanostruct",
    "molecular_cell_biology": r"semaphorin|receptor|autophagy|cell|molecul|protein|gene\b|rna\b|dna\b|enzyme|chromatin|transcript|genom|mitochond",
    "clinical_medicine": r"clinic|medicin|diagnos|ototoxicity|endoscopic|chronic wound|patient|trial|randomi[sz]|surg|an[ae]+sth|therap|hospital|treatment|nurs|disease|pharmacol|meta-analysis",
}


def discipline(row, journal):
    for text in (row["title"], row["field"] or "", journal):
        for field, pattern in FIELDS.items():
            if re.search(pattern, text.replace("_", " "), re.IGNORECASE):
                return field
    return "other"


# IDs refer to the reviewed v1 snapshot. An incidental PMCID in the evidence
# (e.g. a related citation) is not evidence of a cross-publication match.
CROSS = {
    260,
    692,
    693,
    694,
    757,
    758,
    1146,
    1147,
    2188,
    2189,
    2191,
    2193,
    2195,
    2279,
    2283,
    2284,
    2289,
    2349,
    2351,
    2784,
    2785,
    2786,
    2944,
    3128,
    3129,
    3130,
}
REPEATS = {
    35,
    51,
    52,
    53,
    93,
    94,
    195,
    228,
    365,
    478,
    511,
    534,
    583,
    587,
    659,
    701,
    809,
    810,
    867,
    868,
    869,
    946,
    965,
    1043,
    1109,
    1112,
    1157,
    1162,
    1189,
    1221,
    1279,
    1281,
    1347,
    1383,
    1390,
    1393,
    1467,
    1553,
    1555,
    1568,
    1575,
    1629,
    1631,
    2063,
    2082,
    2083,
    2198,
    2199,
    2212,
    2233,
    2306,
}


def issue(row):
    i, cat, title = row["id"], row["category"], row["title"].lower()
    if cat.startswith("cell_line"):
        return "legacy_cell_line"
    if cat.startswith("retracted") or i == 1133:
        return "retracted_source_dependency"
    if cat.startswith(("reagent", "oligo")):
        return "wrong_target_reagent"
    if cat in ("image_reuse", "image_similarity", "flow_cytometry") and i not in REPEATS:
        return "cross_paper_image_reuse" if i in CROSS else "unexplained_image_duplication"
    if i in REPEATS or cat.startswith(
        ("vector", "signal_clone", "data_duplication", "duplicate_data", "replicate_")
    ):
        return "vector_or_data_duplication"
    if (
        cat in ("variance_identity", "mass_balance", "derived_outcome")
        or re.search(
            r"impossible|cannot|incompatib|bound|infeasible|outside|exceed|below the .*minimum|fail.*feasibility",
            title,
        )
        or i
        in {
            34,
            361,
            372,
            388,
            414,
            465,
            470,
            553,
            688,
            797,
            804,
            1062,
            1258,
            1305,
            1360,
            1441,
            1442,
            2886,
            2930,
        }
    ):
        return "impossible_statistics"
    if cat in (
        "methods",
        "methodology",
        "trial_design",
        "study_design",
        "data_availability",
        "outcome_switching",
        "cross_reference",
    ) and i not in (39, 95, 787):
        return "other"
    return "miscalculation_or_reporting"


def convert(table, row, reviews):
    if table in ("audit_runs", "focus_areas", "mission_queue"):
        key = {"focus_areas": "slug", "mission_queue": "pmcid"}.get(table, "id")
        return {key: row[key], "record": Jsonb(row)}
    if table == "papers":
        raw = row["journal"] or ""
        name = html.unescape(raw).strip() or "Unknown Journal"
        journal = ALIASES.get(name.lower(), EXTRA.get(name.lower(), name))
        extra = {
            "pmcid": row["id"],
            "authors": Jsonb(json.loads(row["authors_json"] or "[]")),
            "journal_raw": raw,
            "journal_canonical": journal,
            "venue_tier": TIERS.get(journal, "standard"),
            "field_canonical": discipline(row, journal),
            "citations": row["citations"] or 0,
        }
        keep = "doi title year url status notes created_at updated_at"
        for k in ("journal", "authors_json"):
            row.pop(k)
    elif table == "findings":
        review = reviews.get(row["id"])
        kind = issue(row)
        extra = {
            "category_raw": row.pop("category"),
            "category_canonical": kind,
            "issue_type": kind,
            "effective_verdict": review["verdict"] if review else "under_review",
            "effective_severity": review["final_severity"] if review else row["initial_severity"],
            "verification_sha256": hashlib.sha256(row["verification_script"].encode()).hexdigest(),
        }
        keep = "id paper_id auditor_agent title summary initial_severity initial_confidence verification_script verification_output created_at updated_at"
    elif table == "reviews":
        extra = {}
        keep = "id finding_id reviewer_agent verdict final_severity rationale created_at"
    elif table == "scanner_hits":
        extra = {}
        keep = "id paper_id scanner_name score status summary created_at"
    elif table == "sweep_runs":
        extra = {
            "notes": row.pop("corpus_description"),
            "created_at": row.pop("started_at"),
            "metrics_json": Jsonb(json.loads(row.pop("metrics_json") or "{}")),
        }
        keep = "id scanner_name papers_scanned"
    elif table == "detector_ideas":
        extra = {"description": row.pop("mechanism")}
        keep = "id name status created_at"
    elif table == "detector_benchmarks":
        extra = {"scanner_name": row.pop("detector_name"), "created_at": row.pop("recorded_at")}
        keep = "id"
    if table == "findings":
        row["review_severity"] = extra["effective_severity"]
        row["review_id"] = review["id"] if review else None
    if "evidence_json" in row:
        extra["evidence_json"] = Jsonb(json.loads(row.pop("evidence_json") or "{}"))
    result = {k: row.pop(k) for k in keep.split()}
    metadata = {
        "reviews": "counter_checks_json",
        "detector_ideas": "metadata_json",
        "detector_benchmarks": "metrics_json",
    }.get(table, "source_metadata")
    return {**result, **extra, metadata: Jsonb(row)}


def migrate(source):
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as db, connect() as pg:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        reviews = {
            r["finding_id"]: r
            for r in db.execute("""
            SELECT r.* FROM reviews r JOIN findings f ON f.id=r.finding_id
            WHERE r.reviewer_agent<>f.auditor_agent ORDER BY r.created_at,r.id""")
        }
        for migration in sorted((ROOT / "migrations").glob("*.sql")):
            pg.execute(migration.read_text())
        for table in (
            "papers",
            "findings",
            "reviews",
            "scanner_hits",
            "sweep_runs",
            "detector_ideas",
            "detector_benchmarks",
            "audit_runs",
            "focus_areas",
            "mission_queue",
        ):
            rows = db.execute(f"SELECT * FROM {table}")
            first = rows.fetchone()
            if first is None:
                continue
            key = {"papers": "pmcid", "mission_queue": "pmcid", "focus_areas": "slug"}.get(table, "id")
            columns = list(convert(table, dict(first), reviews))
            names = ",".join(columns)
            pg.execute(
                f"CREATE TEMP TABLE stage_{table} ON COMMIT DROP AS SELECT {names} FROM {table} WITH NO DATA"
            )
            with pg.cursor().copy(f"COPY stage_{table} ({names}) FROM STDIN") as copy:
                for r in itertools.chain([first], rows):
                    copy.write_row(tuple(convert(table, dict(r), reviews).values()))
            updates = []
            for k in columns:
                if k == key:
                    continue
                expr = f"excluded.{k}"
                if table == "papers" and k == "citations":
                    expr = "CASE WHEN papers.notice_details ? 'crossref_checked_at' THEN papers.citations ELSE excluded.citations END"
                if table == "findings" and k == "effective_severity":
                    # Preserve a v2 decision only while the reviewed evidence is unchanged.
                    expr = """CASE WHEN findings.lay_title IS NOT NULL
                      AND findings.verification_sha256 = excluded.verification_sha256
                      AND findings.effective_verdict=excluded.effective_verdict
                      AND EXISTS (SELECT 1 FROM reviews r
                          WHERE r.id=(excluded.source_metadata->>'review_id')::bigint
                          AND r.finding_id=findings.id AND r.verdict=excluded.effective_verdict
                          AND r.final_severity=excluded.effective_severity)
                      THEN findings.effective_severity ELSE excluded.effective_severity END"""
                if k == "updated_at":
                    expr = f"greatest({table}.updated_at,excluded.updated_at)"
                updates.append(f"{k}={expr}")
            count = pg.execute(
                f"INSERT INTO {table} ({names}) SELECT {names} FROM stage_{table} "
                f"ON CONFLICT ({key}) DO UPDATE SET {','.join(updates)}"
            ).rowcount
            assert count == db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            print(table, count, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite", type=Path)
    migrate(parser.parse_args().sqlite)
