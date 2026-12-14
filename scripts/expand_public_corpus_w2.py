# /// script
# requires-python = ">=3.12"
# dependencies = ["duckdb>=1.4", "requests>=2.31", "psycopg[binary]>=3.2"]
# ///
"""Run uv run scripts/expand_public_corpus_w2.py [--apply] from the project root.

Build a fixed Wave 2 from the public NIH S3 inventory and live PMC IDs.
Diagnostic matches take precedence. PubMed signals predict impact and do not
prove that a trial, regulator or guideline cited a paper. Only --apply writes
to PostgreSQL. Once loaded, subsequent runs only report the existing wave.
The snapshot under data_tmp/corpus_expansion_w2 can be removed after commit.
"""

import argparse
import hashlib
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import NamedTuple

import build_grade_s_universe as base
from audit_db import ROOT, connect

CACHE = ROOT / "data_tmp/corpus_expansion_w2"
VENUES = (set(base.VENUES) - {"Nat Aging", "Cell Rep", "BMC Med"}) | {
    "BMJ",
    "Nat Chem Biol",
    "Nat Struct Mol Biol",
    "Nat Biomed Eng",
    "Nat Methods",
    "Dev Cell",
    "Cell Host Microbe",
    "Cell Rep Med",
    "Lancet Oncol",
    "Lancet Neurol",
    "Lancet Infect Dis",
    "Lancet Digit Health",
    "JAMA Oncol",
    "JAMA Cardiol",
    "JAMA Neurol",
    "J Am Coll Cardiol",
    "Ann Oncol",
    "Sci Immunol",
    "NPJ Digit Med",
    "Clin Chem",
    "Radiology",
    "Intensive Care Med",
}


def flagship(db):
    pmids = [
        p
        for (p,) in db.execute(
            """
        SELECT DISTINCT pmid FROM ids JOIN inventory USING(pmcid)
        WHERE journal IN (SELECT unnest(?)) AND pmid IS NOT NULL
        """,
            [sorted(VENUES)],
        ).fetchall()
    ]
    return {
        str(p["pmid"]): p["citation_count"]
        for p in base.icite(pmids, "pmid,citation_count")
        if (p.get("citation_count") or 0) >= 50
    }


DIAGNOSTIC = """(
    "diagnostic accuracy"[tiab] OR "diagnostic performance"[tiab]
    OR "clinical validation"[tiab] OR "biomarker validation"[tiab]
    OR "clinical prediction model*"[tiab]
    OR ("sensitivity and specificity"[tiab] AND (diagnos*[tiab] OR screening[tiab]))
    OR ("positive predictive value"[tiab] AND "negative predictive value"[tiab])
    OR (("ROC curve"[tiab] OR "receiver operating characteristic"[tiab])
        AND (diagnos*[tiab] OR biomarker*[tiab]))
    OR (("510(k)"[tiab] OR "premarket approval"[tiab])
        AND (diagnos*[tiab] OR validation[tiab] OR "in vitro"[tiab]))
) AND pubmed_pmc[filter]"""
SIGNAL = """(clinical trial[pt] OR guideline[pt] OR trial[ti] OR guideline*[ti]
    OR "clinical trial"[tiab] OR "FDA"[tiab] OR "510(k)"[tiab]
    OR "Food and Drug Administration"[tiab] OR "premarket approval"[tiab])"""


def pubmed(query, start, end):
    # Split publication dates to stay within PubMed's 9,999-result ceiling.
    term = " ".join(f"{query} AND {start:%Y/%m/%d}:{end:%Y/%m/%d}[dp]".split())
    path = CACHE / (hashlib.sha256(term.encode()).hexdigest() + ".json")
    if path.exists():
        return set(json.loads(path.read_text()))
    for attempt in range(5):
        time.sleep(0.35 * 2**attempt)
        response = base.client().get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            params={"db": "pubmed", "term": term, "retmax": 9999, "retmode": "json"},
            timeout=60,
        )
        response.raise_for_status()
        result = response.json()["esearchresult"]
        if "count" in result:
            break
    else:
        raise ValueError(result.get("ERROR", "PubMed search failed"))
    if result.get("errorlist") or result.get("warninglist", {}).get(
        "quotedphrasesnotfound"
    ):
        raise ValueError((result.get("errorlist"), result.get("warninglist")))
    if int(result["count"]) > 9999 and start < end:
        middle = start + (end - start) // 2
        pmids = pubmed(query, start, middle) | pubmed(
            query, middle + timedelta(days=1), end
        )
    else:
        pmids = set(result["idlist"])
        if len(pmids) != int(result["count"]):
            raise ValueError("Incomplete PubMed diagnostic search")
    path.write_text(json.dumps(sorted(pmids)))
    return pmids


def diagnostics(db):
    start, end = date(2015, 1, 1), date(2025, 12, 31)
    pmids = pubmed(DIAGNOSTIC, start, end)
    signals = pubmed(f"{DIAGNOSTIC} AND {SIGNAL}", start, end)
    rows = db.execute(
        """
        SELECT DISTINCT pmid FROM ids JOIN inventory USING(pmcid)
        WHERE pmid IN (SELECT unnest(?))""",
        [sorted(pmids)],
    ).fetchall()
    print(
        "Diagnostic PubMed hits, signal hits, inventory matches",
        len(pmids),
        len(signals),
        len(rows),
    )
    return {
        str(p["pmid"]): (p["citation_count"], str(p["pmid"]) in signals)
        for p in base.icite([p for (p,) in rows], "pmid,citation_count")
        if p.get("citation_count") is not None
    }


LIMITS = {"diagnostic": (40_000, 40_000), "flagship": (50_000, 80_000)}
WAVE = "public_biomedical_w2"
CLINICAL = re.compile(
    r"Clin|Imag|Radiol|Diagn|Labor|Pathol|Med|Artif Intell|Machine Learn|Oncol|Ultrasound|Cardiol",
    re.IGNORECASE,
)


def index_existing(db):
    with connect() as conn:
        existing = conn.execute("""
            SELECT pmcid,lower(doi) doi FROM grade_s_candidates
            UNION ALL SELECT pmcid,lower(doi) FROM papers
        """).fetchall()
    db.execute(
        "CREATE TEMP TABLE seen AS SELECT unnest(?) pmcid, unnest(?) doi",
        [[r["pmcid"] for r in existing], [r["doi"] for r in existing]],
    )
    print("Excluded database records", len(existing))


class Candidate(NamedTuple):
    score: float
    citations: int
    pmcid: str
    pmid: str
    doi: str | None
    journal: str
    year: int | None
    version: int
    grade: str
    signal: bool


def shortlist(db, counts, cohort):
    rows = db.execute(
        """
        SELECT pmcid, pmid, doi, journal, yr, ver FROM ids JOIN inventory USING(pmcid)
        ANTI JOIN seen USING(pmcid)
        ANTI JOIN seen s USING(doi)
        WHERE pmid IN (SELECT unnest(?))
        QUALIFY count(*) OVER (PARTITION BY pmid)=1
        """,
        [sorted(counts)],
    ).fetchall()
    ranked = []
    for pmcid, pmid, doi, journal, year, ver in rows:
        if cohort == "diagnostic":
            citations, signal = counts[pmid]
            clinical = bool(CLINICAL.search(journal or "")) or journal in VENUES
            grade = "S" if signal or citations >= 30 else "A"
            bonus = 10 * math.log10(1 + citations) + 4 * clinical + 6 * signal
            if grade == "S":
                score = min(95, 75 + bonus / 2)
            else:
                score = min(74, 55 + bonus)
        else:
            if journal not in VENUES:
                continue
            citations, signal = counts[pmid], False
            grade = "A"
            _, score = base.rank({}, citations, True, False)
        ranked.append(
            Candidate(
                round(score, 6),
                citations,
                pmcid,
                pmid,
                doi,
                journal or "",
                year,
                ver,
                grade,
                signal,
            )
        )
    ranked.sort(reverse=True)
    print(cohort, "shortlist", len(ranked))
    return ranked


def make_row(paper, article, cohort):
    manuscript = article["is_manuscript"]
    score = paper.score
    if (
        cohort == "flagship"
        and manuscript
        and paper.citations >= 300
        and paper.journal in ("Nature", "Science", "Cell")
    ):
        _, score = base.rank({}, paper.citations, True, True)
    flagship_venue = paper.journal in VENUES
    key = base.xml_key(paper.pmcid, paper.version)
    signals = {
        "wave": WAVE,
        "cohort": cohort,
        "flagship": flagship_venue,
        "flagship_150": flagship_venue and paper.citations >= 150,
        "citation_source": "NIH iCite",
        "manuscript_id": article["mid"],
        "license_code": article["license_code"],
        "pmc_openaccess": article["is_pmc_openaccess"],
    }
    if cohort == "diagnostic":
        signals["pubmed_fda_guideline_or_trial"] = paper.signal
    urls = {
        "xml": base.S3 + key,
        "metadata": f"{base.S3}metadata/{paper.pmcid}.{paper.version}.json",
        "pmc": f"https://pmc.ncbi.nlm.nih.gov/articles/{paper.pmcid}/",
    }
    return (
        paper.pmcid,
        paper.pmid,
        paper.doi,
        article["title"] or "",
        paper.journal,
        paper.year,
        paper.citations,
        "nih_author_manuscript" if manuscript else "pmc_oa",
        base.BUCKET,
        key,
        json.dumps(urls),
        "[]",
        "[]",
        "[]",
        "[]",
        paper.grade,
        score,
        json.dumps(signals),
    )


def candidates(db):
    index_existing(db)
    diagnostic = diagnostics(db)
    flagship_counts = flagship(db)
    for pmid in diagnostic:
        flagship_counts.pop(pmid, None)
    seen_ids, seen_dois = set(), set()
    for cohort, counts in [("diagnostic", diagnostic), ("flagship", flagship_counts)]:
        minimum, maximum = LIMITS[cohort]
        ranked = shortlist(db, counts, cohort)
        # Leave headroom for withdrawals, non-public records and duplicate DOIs.
        pool = ranked[: maximum + 2000]
        metadata = base.records([(p.pmcid, p.version) for p in pool])
        accepted = 0
        for p in pool:
            article = metadata[f"{p.pmcid}.{p.version}"]
            if not article or p.pmcid in seen_ids or (p.doi and p.doi in seen_dois):
                continue
            seen_ids.add(p.pmcid)
            seen_dois.add(p.doi)
            yield make_row(p, article, cohort)
            accepted += 1
            if accepted == maximum:
                break
        if accepted < minimum:
            raise ValueError(f"Only {accepted} verified {cohort} papers")
        print("Verified", cohort, accepted)


def verify_xml(row):
    response = base.client().get(base.S3 + row["s3_key"], timeout=45)
    response.raise_for_status()
    article = ET.fromstring(response.content)
    pmcids = {
        (x.text or "").strip().removeprefix("PMC")
        for x in article.findall("./front/article-meta/article-id")
        if x.get("pub-id-type") in ("pmcid", "pmc", "pmcaid")
    }
    if response.status_code != 200 or row["pmcid"][3:] not in pmcids:
        raise ValueError(f"XML mismatch for {row['pmcid']}")
    return (row["cohort"], row["pmcid"], response.status_code)


def queue_counts(conn):
    return conn.execute("""
        SELECT predicted_grade, corpus_source, scan_status, count(*) AS n
        FROM grade_s_candidates GROUP BY 1,2,3 ORDER BY 1,2,3
    """).fetchall()


def wave_exists(conn):
    sql = "SELECT 1 FROM grade_s_candidates WHERE impact_signals->>'wave'=%s LIMIT 1"
    return conn.execute(sql, (WAVE,)).fetchone() is not None


def load(rows):
    cols = ",".join(base.COLUMNS)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"CREATE TEMP TABLE incoming ON COMMIT DROP AS SELECT {cols} FROM grade_s_candidates WITH NO DATA"
        )
        with cur.copy(f"COPY incoming ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute("SELECT pg_advisory_xact_lock(99001)")
        if wave_exists(conn):
            raise ValueError("Wave 2 already present")
        print("Before", json.dumps(queue_counts(conn)))
        cur.execute(f"""
            INSERT INTO grade_s_candidates ({cols}, scan_status)
            SELECT {cols}, 'pending' FROM incoming i
            WHERE NOT EXISTS (SELECT FROM papers p WHERE p.pmcid=i.pmcid)
            ON CONFLICT (pmcid) DO NOTHING
        """)
        if cur.rowcount != len(rows):
            raise ValueError(
                "Queue changed during harvest. Rerun to refresh exclusions."
            )
        sample = conn.execute(
            """
            SELECT cohort,pmcid,s3_key FROM (
                SELECT impact_signals->>'cohort' AS cohort, pmcid, s3_key,
                       row_number() OVER (PARTITION BY impact_signals->>'cohort' ORDER BY random()) n
                FROM grade_s_candidates WHERE impact_signals->>'wave'=%s
            ) s WHERE n<=10
        """,
            (WAVE,),
        ).fetchall()
        if any(sum(r["cohort"] == cohort for r in sample) != 10 for cohort in LIMITS):
            raise ValueError("Incomplete XML sample")
        with ThreadPoolExecutor(6) as pool:
            print("XML matches", json.dumps(list(pool.map(verify_xml, sample))))
        cur.execute("""
            UPDATE grade_s_candidates SET scan_status='pending', claimed_at=NULL,
                batch_job_id=NULL, updated_at=now()
            WHERE predicted_grade='A' AND scan_status='claimed'
              AND claimed_at < now() - interval '30 minutes'
        """)
        print("Requeued stale Grade A claims", cur.rowcount)
    print("Committed")


def report(conn):
    print("Queue", json.dumps(queue_counts(conn)))
    wave = conn.execute(
        """
        SELECT impact_signals->>'cohort' AS cohort, predicted_grade, corpus_source,
               scan_status, count(*) AS n, min(citations) AS min_cites,
               min(priority_score) AS min_score, max(priority_score) AS max_score
        FROM grade_s_candidates WHERE impact_signals->>'wave'=%s
        GROUP BY 1,2,3,4 ORDER BY 1,2,3,4
    """,
        (WAVE,),
    ).fetchall()
    journals = conn.execute(
        """
        SELECT journal, count(*) AS n FROM grade_s_candidates
        WHERE impact_signals->>'wave'=%s GROUP BY journal ORDER BY n DESC, journal LIMIT 15
    """,
        (WAVE,),
    ).fetchall()
    print("Wave", json.dumps(wave))
    print("Top journals", json.dumps(journals))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with connect() as conn:
        if wave_exists(conn):
            report(conn)
            return
    base.CACHE = CACHE
    CACHE.mkdir(parents=True, exist_ok=True)
    with base.duckdb.connect(str(CACHE / "pmc.duckdb")) as db:
        db.execute("SET threads=6")
        base.build_index(db)
        rows = list(candidates(db))
    if args.apply:
        load(rows)
        with connect() as conn:
            report(conn)


if __name__ == "__main__":
    main()
