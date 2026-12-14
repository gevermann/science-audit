"""SQLite storage layer for the Academic Research Audit Workbench."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = Path(os.environ.get("AUDIT_DB_PATH", ROOT_DIR / "audit.db"))

SEVERITY_LEVELS = ("critical", "high", "medium", "low", "inconsequential")
SEVERITY_RANK = {level: idx for idx, level in enumerate(SEVERITY_LEVELS)}

VERDICTS = ("confirmed", "downgraded", "dismissed", "needs_human")
CONCLUSION_IMPACTS = (
    "invalidates_main_claim",
    "weakens_key_result",
    "secondary_result_only",
    "cosmetic_or_typo",
    "not_an_error",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_connection(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=15000;")
    return conn


@contextmanager
def db_session(db_path: Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    with db_session(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS papers (
                id TEXT PRIMARY KEY,
                doi TEXT,
                pmcid TEXT,
                title TEXT NOT NULL,
                authors_json TEXT DEFAULT '[]',
                journal TEXT,
                year INTEGER,
                citations INTEGER DEFAULT 0,
                field TEXT,
                source TEXT NOT NULL,
                url TEXT,
                status TEXT NOT NULL DEFAULT 'queued',
                local_dir TEXT,
                xml_path TEXT,
                assets_json TEXT DEFAULT '{}',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS findings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
                auditor_agent TEXT NOT NULL,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                evidence_json TEXT DEFAULT '{}',
                initial_severity TEXT NOT NULL,
                initial_confidence REAL NOT NULL,
                verification_script TEXT DEFAULT '',
                verification_output TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending_review',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                finding_id INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
                reviewer_agent TEXT NOT NULL,
                verdict TEXT NOT NULL,
                final_severity TEXT NOT NULL,
                final_confidence REAL NOT NULL,
                conclusion_impact TEXT NOT NULL,
                steelman_defense TEXT NOT NULL,
                rebuttal_and_verification TEXT NOT NULL,
                rationale TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
                agent_role TEXT NOT NULL,
                agent_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'running',
                summary TEXT DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT
            );

            CREATE TABLE IF NOT EXISTS sweep_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scanner_name TEXT NOT NULL,
                corpus_description TEXT NOT NULL,
                papers_scanned INTEGER DEFAULT 0,
                items_scanned INTEGER DEFAULT 0,
                raw_hits INTEGER DEFAULT 0,
                high_precision_hits INTEGER DEFAULT 0,
                duration_sec REAL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'running',
                metrics_json TEXT DEFAULT '{}',
                started_at TEXT NOT NULL,
                finished_at TEXT
            );

            CREATE TABLE IF NOT EXISTS scanner_hits (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sweep_id INTEGER REFERENCES sweep_runs(id) ON DELETE SET NULL,
                scanner_name TEXT NOT NULL,
                detector_type TEXT NOT NULL,
                paper_id TEXT NOT NULL,
                doi TEXT,
                title TEXT,
                journal TEXT,
                year INTEGER,
                score REAL DEFAULT 0.0,
                p_value REAL,
                summary TEXT NOT NULL,
                evidence_json TEXT DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'new',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS detector_ideas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name TEXT NOT NULL,
                domain TEXT NOT NULL,
                name TEXT NOT NULL,
                mechanism TEXT NOT NULL,
                required_aux_features_json TEXT DEFAULT '[]',
                expected_hit_rate TEXT DEFAULT '',
                expected_fp_risk TEXT DEFAULT 'low',
                est_compute_ms_per_paper REAL DEFAULT 0.0,
                priority_score REAL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'proposed',
                spec_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS detector_benchmarks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                detector_name TEXT NOT NULL,
                stage TEXT NOT NULL,
                papers_evaluated INTEGER DEFAULT 0,
                items_evaluated INTEGER DEFAULT 0,
                total_seconds REAL DEFAULT 0.0,
                ms_per_paper REAL DEFAULT 0.0,
                raw_hits INTEGER DEFAULT 0,
                verified_hits INTEGER DEFAULT 0,
                confirmed_after_review INTEGER DEFAULT 0,
                hit_rate_pct REAL DEFAULT 0.0,
                aux_dependencies_json TEXT DEFAULT '[]',
                notes TEXT DEFAULT '',
                recorded_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_findings_paper ON findings(paper_id);
            CREATE INDEX IF NOT EXISTS idx_reviews_finding ON reviews(finding_id);
            CREATE INDEX IF NOT EXISTS idx_runs_paper ON audit_runs(paper_id);
            CREATE INDEX IF NOT EXISTS idx_hits_scanner ON scanner_hits(scanner_name);
            CREATE INDEX IF NOT EXISTS idx_hits_paper ON scanner_hits(paper_id);
            CREATE INDEX IF NOT EXISTS idx_ideas_status ON detector_ideas(status);
            """
        )


def upsert_paper(paper: dict[str, Any], db_path: Path = DEFAULT_DB_PATH) -> str:
    now = utc_now()
    paper_id = paper["id"]
    with db_session(db_path) as conn:
        existing = conn.execute(
            "SELECT id, created_at FROM papers WHERE id = ?", (paper_id,)
        ).fetchone()
        authors_json = (
            paper["authors_json"]
            if isinstance(paper.get("authors_json"), str)
            else json.dumps(paper.get("authors", []))
        )
        assets_json = (
            paper["assets_json"]
            if isinstance(paper.get("assets_json"), str)
            else json.dumps(paper.get("assets", {}))
        )
        if existing:
            conn.execute(
                """
                UPDATE papers SET
                    doi = COALESCE(?, doi),
                    pmcid = COALESCE(?, pmcid),
                    title = COALESCE(?, title),
                    authors_json = ?,
                    journal = COALESCE(?, journal),
                    year = COALESCE(?, year),
                    citations = COALESCE(?, citations),
                    field = COALESCE(?, field),
                    source = COALESCE(?, source),
                    url = COALESCE(?, url),
                    status = COALESCE(?, status),
                    local_dir = COALESCE(?, local_dir),
                    xml_path = COALESCE(?, xml_path),
                    assets_json = ?,
                    notes = COALESCE(?, notes),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    paper.get("doi"),
                    paper.get("pmcid"),
                    paper.get("title"),
                    authors_json,
                    paper.get("journal"),
                    paper.get("year"),
                    paper.get("citations"),
                    paper.get("field"),
                    paper.get("source"),
                    paper.get("url"),
                    paper.get("status"),
                    paper.get("local_dir"),
                    paper.get("xml_path"),
                    assets_json,
                    paper.get("notes"),
                    now,
                    paper_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO papers (
                    id, doi, pmcid, title, authors_json, journal, year, citations,
                    field, source, url, status, local_dir, xml_path, assets_json,
                    notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    paper_id,
                    paper.get("doi"),
                    paper.get("pmcid"),
                    paper["title"],
                    authors_json,
                    paper.get("journal"),
                    paper.get("year"),
                    paper.get("citations", 0),
                    paper.get("field"),
                    paper.get("source", "pmc_oa"),
                    paper.get("url"),
                    paper.get("status", "queued"),
                    paper.get("local_dir"),
                    paper.get("xml_path"),
                    assets_json,
                    paper.get("notes", ""),
                    now,
                    now,
                ),
            )
    return paper_id


def update_paper_status(
    paper_id: str, status: str, notes: str | None = None, db_path: Path = DEFAULT_DB_PATH
) -> None:
    now = utc_now()
    with db_session(db_path) as conn:
        if notes is not None:
            conn.execute(
                "UPDATE papers SET status = ?, notes = ?, updated_at = ? WHERE id = ?",
                (status, notes, now, paper_id),
            )
        else:
            conn.execute(
                "UPDATE papers SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, paper_id),
            )


def add_finding(
    paper_id: str,
    auditor_agent: str,
    category: str,
    title: str,
    summary: str,
    initial_severity: str,
    initial_confidence: float,
    evidence: dict[str, Any] | None = None,
    verification_script: str = "",
    verification_output: str = "",
    db_path: Path = DEFAULT_DB_PATH,
) -> int:
    if initial_severity not in SEVERITY_LEVELS:
        raise ValueError(f"Invalid severity: {initial_severity}. Must be one of {SEVERITY_LEVELS}")
    if not (0.0 <= initial_confidence <= 1.0):
        raise ValueError("initial_confidence must be in [0.0, 1.0]")
    now = utc_now()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO findings (
                paper_id, auditor_agent, category, title, summary, evidence_json,
                initial_severity, initial_confidence, verification_script,
                verification_output, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?, ?)
            """,
            (
                paper_id,
                auditor_agent,
                category,
                title,
                summary,
                json.dumps(evidence or {}),
                initial_severity,
                float(initial_confidence),
                verification_script,
                verification_output,
                now,
                now,
            ),
        )
        return int(cur.lastrowid)


def add_review(
    finding_id: int,
    reviewer_agent: str,
    verdict: str,
    final_severity: str,
    final_confidence: float,
    conclusion_impact: str,
    steelman_defense: str,
    rebuttal_and_verification: str,
    rationale: str,
    db_path: Path = DEFAULT_DB_PATH,
) -> int:
    if verdict not in VERDICTS:
        raise ValueError(f"Invalid verdict: {verdict}. Must be one of {VERDICTS}")
    if final_severity not in SEVERITY_LEVELS:
        raise ValueError(f"Invalid final_severity: {final_severity}")
    if conclusion_impact not in CONCLUSION_IMPACTS:
        raise ValueError(f"Invalid conclusion_impact: {conclusion_impact}")
    if not (0.0 <= final_confidence <= 1.0):
        raise ValueError("final_confidence must be in [0.0, 1.0]")
    now = utc_now()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO reviews (
                finding_id, reviewer_agent, verdict, final_severity, final_confidence,
                conclusion_impact, steelman_defense, rebuttal_and_verification,
                rationale, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                finding_id,
                reviewer_agent,
                verdict,
                final_severity,
                float(final_confidence),
                conclusion_impact,
                steelman_defense,
                rebuttal_and_verification,
                rationale,
                now,
            ),
        )
        conn.execute(
            "UPDATE findings SET status = ?, updated_at = ? WHERE id = ?",
            (verdict, now, finding_id),
        )
        return int(cur.lastrowid)


def log_run_start(
    paper_id: str, agent_role: str, agent_name: str, db_path: Path = DEFAULT_DB_PATH
) -> int:
    now = utc_now()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO audit_runs (paper_id, agent_role, agent_name, status, started_at)
            VALUES (?, ?, ?, 'running', ?)
            """,
            (paper_id, agent_role, agent_name, now),
        )
        return int(cur.lastrowid)


def log_run_finish(
    run_id: int, status: str, summary: str = "", db_path: Path = DEFAULT_DB_PATH
) -> None:
    now = utc_now()
    with db_session(db_path) as conn:
        conn.execute(
            "UPDATE audit_runs SET status = ?, summary = ?, finished_at = ? WHERE id = ?",
            (status, summary, now, run_id),
        )


def log_sweep_run(
    scanner_name: str,
    corpus_description: str,
    papers_scanned: int = 0,
    items_scanned: int = 0,
    raw_hits: int = 0,
    high_precision_hits: int = 0,
    duration_sec: float = 0.0,
    status: str = "completed",
    metrics: dict[str, Any] | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> int:
    now = utc_now()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO sweep_runs (
                scanner_name, corpus_description, papers_scanned, items_scanned,
                raw_hits, high_precision_hits, duration_sec, status, metrics_json,
                started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                scanner_name,
                corpus_description,
                int(papers_scanned),
                int(items_scanned),
                int(raw_hits),
                int(high_precision_hits),
                float(duration_sec),
                status,
                json.dumps(metrics or {}),
                now,
                now if status == "completed" else None,
            ),
        )
        return int(cur.lastrowid)


def add_scanner_hit(
    scanner_name: str,
    detector_type: str,
    paper_id: str,
    summary: str,
    sweep_id: int | None = None,
    doi: str | None = None,
    title: str | None = None,
    journal: str | None = None,
    year: int | None = None,
    score: float = 0.0,
    p_value: float | None = None,
    evidence: dict[str, Any] | None = None,
    status: str = "new",
    db_path: Path = DEFAULT_DB_PATH,
) -> int:
    now = utc_now()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO scanner_hits (
                sweep_id, scanner_name, detector_type, paper_id, doi, title,
                journal, year, score, p_value, summary, evidence_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sweep_id,
                scanner_name,
                detector_type,
                paper_id,
                doi,
                title,
                journal,
                year,
                float(score),
                float(p_value) if p_value is not None else None,
                summary,
                json.dumps(evidence or {}),
                status,
                now,
            ),
        )
        return int(cur.lastrowid)


def add_detector_idea(
    agent_name: str,
    domain: str,
    name: str,
    mechanism: str,
    required_aux_features: list[str] | None = None,
    expected_hit_rate: str = "",
    expected_fp_risk: str = "low",
    est_compute_ms_per_paper: float = 0.0,
    priority_score: float = 0.0,
    status: str = "proposed",
    spec: dict[str, Any] | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> int:
    now = utc_now()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO detector_ideas (
                agent_name, domain, name, mechanism, required_aux_features_json,
                expected_hit_rate, expected_fp_risk, est_compute_ms_per_paper,
                priority_score, status, spec_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                agent_name,
                domain,
                name,
                mechanism,
                json.dumps(required_aux_features or []),
                expected_hit_rate,
                expected_fp_risk,
                float(est_compute_ms_per_paper),
                float(priority_score),
                status,
                json.dumps(spec or {}),
                now,
            ),
        )
        return int(cur.lastrowid)


def add_detector_benchmark(
    detector_name: str,
    stage: str,
    papers_evaluated: int,
    items_evaluated: int,
    total_seconds: float,
    raw_hits: int = 0,
    verified_hits: int = 0,
    confirmed_after_review: int = 0,
    aux_dependencies: list[str] | None = None,
    notes: str = "",
    db_path: Path = DEFAULT_DB_PATH,
) -> int:
    now = utc_now()
    ms_per_paper = (1000.0 * total_seconds / papers_evaluated) if papers_evaluated > 0 else 0.0
    hit_rate_pct = (100.0 * verified_hits / papers_evaluated) if papers_evaluated > 0 else 0.0
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO detector_benchmarks (
                detector_name, stage, papers_evaluated, items_evaluated,
                total_seconds, ms_per_paper, raw_hits, verified_hits,
                confirmed_after_review, hit_rate_pct, aux_dependencies_json,
                notes, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                detector_name,
                stage,
                int(papers_evaluated),
                int(items_evaluated),
                float(total_seconds),
                round(ms_per_paper, 3),
                int(raw_hits),
                int(verified_hits),
                int(confirmed_after_review),
                round(hit_rate_pct, 4),
                json.dumps(aux_dependencies or []),
                notes,
                now,
            ),
        )
        return int(cur.lastrowid)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    for k in list(d.keys()):
        if k.endswith("_json") and isinstance(d[k], str):
            try:
                d[k[:-5]] = json.loads(d[k])
            except json.JSONDecodeError:
                d[k[:-5]] = {}
    return d


def fetch_dashboard_state(db_path: Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    with db_session(db_path) as conn:
        papers = [_row_to_dict(r) for r in conn.execute("SELECT * FROM papers ORDER BY citations DESC, created_at DESC").fetchall()]
        findings = [_row_to_dict(r) for r in conn.execute("SELECT * FROM findings ORDER BY id DESC").fetchall()]
        reviews = [_row_to_dict(r) for r in conn.execute("SELECT * FROM reviews ORDER BY id DESC").fetchall()]
        runs = [_row_to_dict(r) for r in conn.execute("SELECT * FROM audit_runs ORDER BY id DESC LIMIT 150").fetchall()]
        sweeps = [_row_to_dict(r) for r in conn.execute("SELECT * FROM sweep_runs ORDER BY id DESC LIMIT 50").fetchall()]
        scanner_hits = [_row_to_dict(r) for r in conn.execute("SELECT * FROM scanner_hits ORDER BY score DESC, id DESC LIMIT 300").fetchall()]
        detector_ideas = [_row_to_dict(r) for r in conn.execute("SELECT * FROM detector_ideas ORDER BY priority_score DESC, id DESC LIMIT 100").fetchall()]
        detector_benchmarks = [_row_to_dict(r) for r in conn.execute("SELECT * FROM detector_benchmarks ORDER BY id DESC LIMIT 100").fetchall()]

    reviews_by_finding: dict[int, list[dict[str, Any]]] = {}
    for rev in reviews:
        reviews_by_finding.setdefault(rev["finding_id"], []).append(rev)

    papers_by_id = {p["id"]: p for p in papers}
    findings_by_paper: dict[str, list[dict[str, Any]]] = {}

    enriched_findings = []
    for f in findings:
        f_reviews = reviews_by_finding.get(f["id"], [])
        latest_review = f_reviews[0] if f_reviews else None
        effective_severity = latest_review["final_severity"] if latest_review else f["initial_severity"]
        effective_confidence = latest_review["final_confidence"] if latest_review else f["initial_confidence"]
        effective_verdict = latest_review["verdict"] if latest_review else "pending_review"
        conclusion_impact = latest_review["conclusion_impact"] if latest_review else None
        paper = papers_by_id.get(f["paper_id"], {})

        item = {
            **f,
            "paper_title": paper.get("title", f["paper_id"]),
            "paper_journal": paper.get("journal", ""),
            "paper_year": paper.get("year"),
            "paper_field": paper.get("field", ""),
            "paper_citations": paper.get("citations", 0),
            "paper_doi": paper.get("doi"),
            "paper_url": paper.get("url"),
            "latest_review": latest_review,
            "reviews": f_reviews,
            "effective_severity": effective_severity,
            "effective_confidence": effective_confidence,
            "effective_verdict": effective_verdict,
            "conclusion_impact": conclusion_impact,
        }
        enriched_findings.append(item)
        findings_by_paper.setdefault(f["paper_id"], []).append(item)

    for p in papers:
        p_findings = findings_by_paper.get(p["id"], [])
        p["finding_count"] = len(p_findings)
        p["confirmed_count"] = sum(1 for x in p_findings if x["effective_verdict"] == "confirmed")
        p["downgraded_count"] = sum(1 for x in p_findings if x["effective_verdict"] == "downgraded")
        p["dismissed_count"] = sum(1 for x in p_findings if x["effective_verdict"] == "dismissed")
        p["pending_count"] = sum(1 for x in p_findings if x["effective_verdict"] == "pending_review")
        active = [x for x in p_findings if x["effective_verdict"] != "dismissed"]
        if active:
            top = min(active, key=lambda x: SEVERITY_RANK.get(x["effective_severity"], 99))
            p["max_severity"] = top["effective_severity"]
        else:
            p["max_severity"] = "none"

    summary = {
        "total_papers": len(papers),
        "papers_by_status": {},
        "total_findings": len(enriched_findings),
        "by_verdict": {},
        "by_effective_severity": {s: 0 for s in SEVERITY_LEVELS},
        "actionable_high_signal": sum(
            1
            for f in enriched_findings
            if f["effective_verdict"] in ("confirmed", "downgraded", "needs_human")
            and f["effective_severity"] in ("critical", "high", "medium")
            and f["effective_confidence"] >= 0.7
        ),
    }
    for p in papers:
        summary["papers_by_status"][p["status"]] = summary["papers_by_status"].get(p["status"], 0) + 1
    for f in enriched_findings:
        v = f["effective_verdict"]
        summary["by_verdict"][v] = summary["by_verdict"].get(v, 0) + 1
        if v != "dismissed":
            sev = f["effective_severity"]
            summary["by_effective_severity"][sev] = summary["by_effective_severity"].get(sev, 0) + 1

    summary["total_sweeps"] = len(sweeps)
    summary["total_papers_swept"] = sum(int(sw.get("papers_scanned") or 0) for sw in sweeps)
    summary["total_items_swept"] = sum(int(sw.get("items_scanned") or 0) for sw in sweeps)
    summary["total_scanner_hits"] = len(scanner_hits)
    summary["total_detector_ideas"] = len(detector_ideas)

    return {
        "summary": summary,
        "papers": papers,
        "findings": enriched_findings,
        "runs": runs,
        "sweeps": sweeps,
        "scanner_hits": scanner_hits,
        "detector_ideas": detector_ideas,
        "detector_benchmarks": detector_benchmarks,
    }


if __name__ == "__main__":
    init_db()
    print(f"Initialized audit database at {DEFAULT_DB_PATH}")
