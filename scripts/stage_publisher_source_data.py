"""Run a single publisher downloader, separately from any direct-fetch workers."""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT / "python"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)
from batch_scanner import worker
from batch_scanner.fetch import FetchError, Package
from batch_scanner.pacing import HostPacer, RateLimited
from batch_scanner.staged import publish
from scripts.audit_db import connect, get_env

CORPORA = {key: worker.FILTERS[key] for key in (
    "springer_nature", "blast_radius_springer", "blast_radius_non_pmc", "non_pmc", "datacite_repo")}
CORPORA["springer_all"] = "corpus_source IN ('blast_radius_springer','springer_nature')"


def stage(paper, pacer, local_dir, bucket_name):
    pmcid = paper["pmcid"]
    if not worker.valid_identifier(pmcid):
        raise FetchError("invalid identifier")
    with tempfile.TemporaryDirectory(dir=local_dir) as directory:
        root = Path(directory)
        package = Package(root)
        with package.session:
            package.publisher_direct(paper, pacer=pacer)
        return publish(root, pmcid, package.staged_urls, local_dir, bucket_name)


def run(db, args, pacer):
    corpus = CORPORA[args.corpus]
    if not db.execute("SELECT pg_try_advisory_lock(99002) AS locked").fetchone()["locked"]:
        raise SystemExit("publisher downloader already running")
    if args.reset_429:
        result = db.execute(f"""UPDATE grade_s_candidates SET scan_status='pending',
            error_message=NULL,claimed_at=NULL,batch_job_id=NULL,updated_at=now()
            WHERE {corpus} AND scan_status='failed' AND error_message LIKE %s""",
            ("%HTTP 429%",))
        print("requeued", result.rowcount, flush=True)
    deferred = []
    staged = files = empty = 0
    while args.limit is None or staged + len(deferred) < args.limit:
        paper = db.execute(f"""SELECT pmcid,doi,source_urls FROM grade_s_candidates
            WHERE {corpus} AND scan_status='pending' AND NOT (impact_signals ? 'staged_at')
            AND NOT (pmcid = ANY(%s::text[]))
            ORDER BY {worker.FILTERS['blast_radius_springer']} DESC,
                (predicted_grade='S') DESC NULLS LAST,priority_score DESC,citations DESC,pmcid
            LIMIT 1""", (deferred,)).fetchone()
        if not paper:
            break
        try:
            signals = stage(paper, pacer, args.local_dir, args.gcs_bucket)
        except RateLimited as exc:
            print(paper["pmcid"], "pending", str(exc), flush=True)
            deferred.append(paper["pmcid"])
            break
        except FetchError as exc:
            deferred.append(paper["pmcid"])
            print(paper["pmcid"], "pending", str(exc), flush=True)
            continue
        count = signals["staged_files"]
        result = db.execute("""UPDATE grade_s_candidates SET impact_signals=impact_signals || %s,
            scan_status=CASE WHEN %s THEN 'scanned_clean' ELSE scan_status END,
            scanned_at=CASE WHEN %s THEN now() ELSE scanned_at END, updated_at=now()
            WHERE pmcid=%s AND scan_status='pending' AND NOT (impact_signals ? 'staged_at')""",
            (Jsonb(signals), count == 0, count == 0, paper["pmcid"]))
        if result.rowcount != 1:
            raise RuntimeError("candidate claimed concurrently")
        staged += 1
        files += count
        empty += count == 0
        if staged % 10 == 0:
            report(pacer, staged, files, empty, deferred)
    report(pacer, staged, files, empty, deferred)


def report(pacer, staged, files, empty, deferred):
    print(json.dumps(dict(staged=staged, files=files, zero_files=empty, pending=len(deferred),
        http_429=pacer.throttles, intervals={h: round(s.interval, 3) for h,s in pacer.hosts.items()})), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", choices=CORPORA, default="springer_all")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--min-interval", type=float, default=2.5)
    parser.add_argument("--max-interval", type=float, default=30)
    parser.add_argument("--local-dir", type=Path)
    parser.add_argument("--gcs-bucket", default=get_env("GCS_CORPUS_BUCKET"))
    parser.add_argument("--no-gcs", action="store_true")
    parser.add_argument("--reset-429", action="store_true")
    args = parser.parse_args()
    if args.no_gcs:
        args.gcs_bucket = None
    if not args.gcs_bucket and not args.local_dir:
        parser.error("provide --gcs-bucket (or GCS_CORPUS_BUCKET) or --local-dir")
    if args.local_dir:
        args.local_dir.mkdir(parents=True, exist_ok=True)
    if get_env("GCP_PROJECT"):
        os.environ["GCP_PROJECT"] = get_env("GCP_PROJECT")
    with connect() as db:
        db.autocommit = True
        run(db, args, HostPacer(args.min_interval, args.max_interval))


if __name__ == "__main__":
    main()
