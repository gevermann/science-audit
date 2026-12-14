"""Cloud Run task. No network or scanner work is done inside a database transaction."""

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import cv2 as cv
import numpy as np
import psycopg
from PIL import Image
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .detectors import (
    blot_splice_forensics,
    clinical_diag_forensics,
    facs_colony_forensics,
    source_data_forensics,
    visual_sift_forensics,
)
from .fetch import BOOKS, FIGURES, XML, FetchError, Package
from .review import captions, leads

FILTERS = {
    "all": "TRUE",
    "S_only": "predicted_grade='S'",
    "nih_author_manuscript": "corpus_source='nih_author_manuscript'",
}


def connect():
    # The instance allows 50 connections. Limit each connection to a short
    # transaction and stagger retries when many Cloud Run tasks start at once.
    for attempt in range(8):
        try:
            return psycopg.connect(
                os.environ["DATABASE_URL"],
                connect_timeout=8,
                autocommit=True,
                row_factory=dict_row,
            )
        except psycopg.OperationalError:
            if attempt == 7:
                raise
            time.sleep(random.uniform(0.1, min(5, 0.25 * 2**attempt)))


def claim(db, job, count, corpus):
    with db.transaction():
        return db.execute(
            f"""
        UPDATE grade_s_candidates SET scan_status='claimed',batch_job_id=%s,claimed_at=now(),updated_at=now()
        WHERE pmcid IN (SELECT pmcid FROM grade_s_candidates WHERE scan_status='pending'
        AND {FILTERS[corpus]} ORDER BY priority_score DESC,citations DESC,pmcid
        FOR UPDATE SKIP LOCKED LIMIT %s)
        RETURNING *""",
            (job, count),
        ).fetchall()


def finish(db, paper, hits, error):
    state = "failed" if error else "flagged" if hits else "scanned_clean"
    ids = []
    with db.transaction():
        result = db.execute(
            """UPDATE grade_s_candidates SET scan_status=%s,findings_proposed=%s,
            error_message=%s,scanned_at=now(),updated_at=now()
            WHERE pmcid=%s AND scan_status='claimed' AND batch_job_id=%s AND claimed_at=%s""",
            (
                state,
                len(hits),
                error,
                paper["pmcid"],
                paper["batch_job_id"],
                paper["claimed_at"],
            ),
        )
        if result.rowcount != 1:
            raise RuntimeError("lost claim")
        if hits:
            db.execute("SELECT pg_advisory_xact_lock(99001)")
            next_id = db.execute(
                "SELECT COALESCE(MAX(id),0)+1 AS id FROM scanner_hits"
            ).fetchone()["id"]
            for hit in hits:
                fingerprint = hashlib.sha256(
                    json.dumps(hit, sort_keys=True).encode()
                ).hexdigest()
                name = "batch_v3/" + hit["rule"]
                if db.execute(
                    """SELECT id FROM scanner_hits WHERE paper_id=%s AND scanner_name=%s
                      AND evidence_json->>'fingerprint'=%s""",
                    (paper["pmcid"], name, fingerprint),
                ).fetchone():
                    continue
                evidence = dict(
                    hit,
                    fingerprint=fingerprint,
                    job=paper["batch_job_id"],
                    grade=paper["predicted_grade"],
                )
                db.execute(
                    """INSERT INTO scanner_hits (id,paper_id,scanner_name,score,status,summary,evidence_json)
                 VALUES (%s,%s,%s,%s,'new',%s,%s)""",
                    (
                        next_id,
                        paper["pmcid"],
                        name,
                        hit.get("score", 0.95),
                        "Review " + hit["rule"].replace("_", " "),
                        Jsonb(evidence),
                    ),
                )
                ids.append(next_id)
                next_id += 1
    return state, ids


def rust(root, *, fast=False):
    out = root / "rust.jsonl"
    subprocess.run(
        [
            "science-audit-scanners",
            "--threads",
            "4",
            "--gencode",
            os.environ["GENCODE"],
            "scan",
            "--modules",
            "stats,reagent" if fast else "all",
            "--input",
            str(root),
            "--out",
            str(out),
        ],
        check=True,
        timeout=180,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return [
        row
        for line in out.read_text().splitlines()
        if (row := json.loads(line))["tier"] == "high"
    ]


def convert(v):
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, np.generic):
        return v.item()
    raise TypeError(type(v).__name__)


def fast_mode():
    return os.getenv("BATCH_FAST_CLINICAL_ONLY", "0") == "1"


def scan(root):
    fast = fast_mode()
    files = sorted(f for f in root.iterdir() if not fast or f.suffix.lower() in XML)
    images = {}
    pixels = 0
    for f in files:
        if f.suffix.lower() in FIGURES:
            with Image.open(f) as im:
                pixels += im.width * im.height
                if pixels > 320_000_000 or im.width * im.height > 40_000_000:
                    raise ValueError("pixel budget")
            image = cv.imread(str(f))
            if image is None:
                raise ValueError("unreadable figure")
            if min(image.shape[:2]) >= 12:
                images[f.name] = image
    hits = rust(root, fast=fast)
    for f in files:
        if f.suffix.lower() in BOOKS:
            hits.extend(source_data_forensics.scan(f))
        if f.suffix.lower() in XML | {".pdf"}:
            hits.extend(clinical_diag_forensics.scan(f))
    if not fast:
        for engine in (
            blot_splice_forensics,
            visual_sift_forensics,
            facs_colony_forensics,
        ):
            hits.extend(engine.scan(images))
    labels = (
        captions(f.read_bytes() for f in files if f.suffix.lower() in XML)
        if hits and not fast
        else {}
    )
    return json.loads(
        json.dumps(list(leads(hits, labels)), default=convert, allow_nan=False)
    )


def process(paper):
    pmc = paper["pmcid"]
    if not re.fullmatch(r"PMC\d+", pmc):
        raise ValueError("invalid identifier")
    root = Path("/tmp/work") / pmc
    root.mkdir(parents=True, exist_ok=False)
    try:
        provider = Package(root).fetch(paper, xml_only=fast_mode())
        extensions = [f.suffix.lower() for f in root.iterdir()]
        assets = {
            "xml": sum(x in XML for x in extensions),
            "pdf": extensions.count(".pdf"),
            "figures": sum(x in FIGURES for x in extensions),
            "workbooks": sum(x in BOOKS for x in extensions),
        }
        return scan(root), provider, assets
    finally:
        shutil.rmtree(root)


def main():
    cv.setNumThreads(1)
    env = os.environ
    index = int(env.get("CLOUD_RUN_TASK_INDEX", 0))
    tasks = int(env.get("CLOUD_RUN_TASK_COUNT", 1))
    job = env.get("BATCH_JOB_ID") or env.get("CLOUD_RUN_EXECUTION") or str(uuid.uuid4())
    limit = int(env.get("BATCH_MAX_PAPERS", 50))
    corpus = env.get("BATCH_CORPUS_FILTER", "all")
    start = time.monotonic()
    count = failed = 0

    def log(**fields):
        print(json.dumps(dict(job=job, task=index, tasks=tasks, **fields)), flush=True)

    # Requeue leases beyond the job's one-hour task deadline. The timestamp
    # fence in finish() prevents late results overwriting a new claim.
    if index == 0:
        with connect() as db:
            db.execute("""UPDATE grade_s_candidates SET scan_status='pending',
                batch_job_id=NULL,claimed_at=NULL,updated_at=now()
                WHERE scan_status='claimed' AND claimed_at < now()-interval '65 minutes'""")
    while count < limit:
        with connect() as db:
            batch = claim(db, job, min(10, limit - count), corpus)
        if not batch:
            break
        for paper in batch:
            t = time.monotonic()
            error = provider = assets = None
            hits = []
            try:
                hits, provider, assets = process(paper)
            except Exception as exc:  # noqa: BLE001 -- isolate malformed public inputs
                failed += 1
                import traceback

                frame = traceback.extract_tb(exc.__traceback__)[-1]
                error = (
                    f"{type(exc).__name__} {Path(frame.filename).name}:{frame.lineno}"
                )
                if (
                    isinstance(exc, subprocess.CalledProcessError)
                    and b"page operation limit" in exc.stderr
                ):
                    error = "Rust PDF page operation limit"
                if isinstance(exc, FetchError):
                    error += " " + str(exc)
            with connect() as db:
                state, ids = finish(db, paper, hits, error)
            count += 1
            log(
                pmcid=paper["pmcid"],
                state=state,
                ids=ids,
                error=error,
                source=provider,
                assets=assets,
                seconds=round(time.monotonic() - t, 3),
            )
    log(done=count, failed=failed, seconds=round(time.monotonic() - start, 3))
    if count and failed == count:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except psycopg.Error as exc:
        print(
            json.dumps({"error": type(exc).__name__, "sqlstate": exc.sqlstate}),
            flush=True,
        )
        raise SystemExit(1) from None
