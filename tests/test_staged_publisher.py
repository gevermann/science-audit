import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from email.utils import formatdate
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from batch_scanner import fetch, pacing, staged, worker
from batch_scanner.fetch import FetchError, Package
from scripts import scan_staged_publisher as checker
from scripts import stage_publisher_source_data as downloader

PAPER = {"pmcid": "PMID1", "doi": "10.1038/example"}
BOOK = "https://static-content.springer.com/esm/example.csv"
CSV = b"x,y\n1,2\n3,5\n"


@pytest.fixture
def clock(monkeypatch):
    now = [0.]
    def sleep(delay):
        now[0] += delay
    monkeypatch.setattr(pacing, "time", SimpleNamespace(
        sleep=sleep, monotonic=lambda: now[0], time=lambda: 1000 + now[0]))
    return now


def transport(monkeypatch, responses):
    calls = []
    def send(adapter, request, **kwargs):
        calls.append((request.url, pacing.time.monotonic()))
        item = responses[len(calls)-1]
        if isinstance(item, Exception):
            raise item
        status, body, delay = item
        response = requests.Response()
        response.url = request.url
        response.status_code = status
        response.raw = io.BytesIO(body)
        if delay:
            response.headers["Retry-After"] = delay
        return response
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    return calls


def test_host_clocks_and_recovery(clock):
    pacer = pacing.HostPacer(2.5, 8)
    pacer.wait("article")
    pacer.wait("cdn")
    assert clock[0] == 0
    pacer.wait("article")
    assert clock[0] == 2.5
    pacer.record("article", 429, "bad")
    pacer.wait("article")
    assert clock[0] == 7.5
    pacer.record("article", 503, "15")
    pacer.wait("article")
    assert clock[0] == 22.5
    assert pacer.hosts["cdn"].interval == 2.5
    for _ in range(19):
        pacer.record("article", 200)
    assert pacer.hosts["article"].interval == 8
    pacer.record("article", 200)
    assert pacer.hosts["article"].interval == 7.2


@pytest.mark.parametrize("delay", ["60", formatdate(1060, usegmt=True)])
def test_direct_retry_before_guard(tmp_path, monkeypatch, clock, delay):
    calls = transport(monkeypatch, [(429, b"", delay), (200, b"<p>OK</p>", None)])
    assert Package(tmp_path).fetch(PAPER) == "publisher_direct"
    assert [t for _, t in calls] == [0, 60]


def test_publisher_direct_no_double_pacing(tmp_path, monkeypatch, clock):
    monkeypatch.setenv("PUBLISHER_MIN_INTERVAL_SEC", "5")
    legacy = Mock(side_effect=AssertionError("legacy _pace_publisher should not run"))
    monkeypatch.setattr(fetch, "_pace_publisher", legacy)
    calls = transport(monkeypatch, [(200, b"<p>OK</p>", None)])
    assert Package(tmp_path).fetch(PAPER) == "publisher_direct"
    assert len(calls) == 1
    assert legacy.call_count == 0


def options(tmp_path):
    return SimpleNamespace(corpus="springer_all", reset_429=False, limit=1,
                           local_dir=tmp_path, gcs_bucket=None)


def test_exhaustion_keeps_pending(tmp_path, monkeypatch, clock):
    calls = transport(monkeypatch, [(429, b"", "40")] * 4)
    db = Mock()
    db.execute.return_value.fetchone.side_effect = [{"locked": True}, PAPER]
    pacer = pacing.HostPacer()
    downloader.run(db, options(tmp_path), pacer)
    assert [t for _, t in calls] == [0, 40, 80, 120]
    assert clock[0] == 160
    assert pacer.throttles == 4
    assert all(c.args[0].startswith("SELECT") for c in db.execute.call_args_list)
    assert not list(tmp_path.iterdir())


def test_denied_is_not_empty(tmp_path, monkeypatch, clock):
    transport(monkeypatch, [(403, b"", None)])
    with pytest.raises(FetchError):
        downloader.stage(PAPER, pacing.HostPacer(), tmp_path, None)


def test_timeout_defers_and_continues(tmp_path, monkeypatch, clock):
    paper2 = {"pmcid": "PMID2", "doi": "10.1038/ok"}
    transport(monkeypatch, [requests.Timeout("slow"), (200, b"<p>No tables</p>", None)])
    db = Mock()
    update_res = Mock(rowcount=1)
    lock_res = Mock()
    lock_res.fetchone.return_value = {"locked": True}
    p1_res = Mock()
    p1_res.fetchone.return_value = PAPER
    p2_res = Mock()
    p2_res.fetchone.return_value = paper2
    empty_res = Mock()
    empty_res.fetchone.return_value = None
    db.execute.side_effect = [lock_res, p1_res, p2_res, update_res, empty_res]
    args = options(tmp_path)
    args.limit = 2
    downloader.run(db, args, pacing.HostPacer())
    updates = [c for c in db.execute.call_args_list if c.args[0].lstrip().startswith("UPDATE")]
    assert len(updates) == 1
    assert updates[0].args[1][3] == "PMID2"
    assert updates[0].args[1][1] is True  # zero files -> scanned_clean


def test_zero_files_skips_storage_upload(tmp_path, monkeypatch, clock):
    transport(monkeypatch, [(200, b"<p>No source data</p>", None)])
    monkeypatch.setattr(staged, "bucket", lambda _: pytest.fail("should not upload empty bundle"))
    signals = downloader.stage(PAPER, pacing.HostPacer(), tmp_path, "test")
    assert signals["staged_files"] == 0
    assert signals["staged_urls"] == []
    assert "staged_gcs_prefix" not in signals
    assert "staged_local_dir" not in signals
    assert not list(tmp_path.iterdir())


def test_reset_429_requeues_failed(tmp_path, monkeypatch, clock):
    db = Mock()
    lock_res = Mock()
    lock_res.fetchone.return_value = {"locked": True}
    requeue_res = Mock(rowcount=7)
    empty_res = Mock()
    empty_res.fetchone.return_value = None
    db.execute.side_effect = [lock_res, requeue_res, empty_res]
    args = options(tmp_path)
    args.reset_429 = True
    downloader.run(db, args, pacing.HostPacer())
    sql, params = db.execute.call_args_list[1].args
    assert "scan_status='pending'" in sql and "scan_status='failed'" in sql
    assert params == ("%HTTP 429%",)


def test_dual_write_and_offline_check(tmp_path, monkeypatch, clock):
    calls = transport(monkeypatch, [(200, BOOK.encode(), None), (429, b"", "12"), (200, CSV, None)])
    remote = {}
    def blob(key):
        return SimpleNamespace(
            upload_from_filename=lambda path: remote.update({key: Path(path).read_bytes()}),
            download_to_filename=lambda path: Path(path).write_bytes(remote[key]))
    monkeypatch.setattr(staged, "bucket", lambda _: SimpleNamespace(blob=blob))
    signals = downloader.stage(PAPER, pacing.HostPacer(), tmp_path, "test")
    paper = dict(PAPER, impact_signals=signals)
    assert signals["staged_urls"] == [BOOK]
    assert signals["staged_files"] == 1
    assert list(remote)[-1] == "staged_publisher/PMID1/manifest.json"
    assert [t for _, t in calls] == [0, 0, 12]
    monkeypatch.setattr(requests.Session, "send", lambda *a, **kw: pytest.fail("publisher traffic"))
    local = Path(signals["staged_local_dir"])
    with monkeypatch.context() as m:
        m.setattr(staged, "bucket", lambda _: pytest.fail("expected local"))
        assert checker.check(paper) == []
        next(local.glob("*.csv")).write_bytes(b"corrupt")
        with pytest.raises(FetchError, match="checksum"):
            checker.check(paper)
    root = tmp_path / "check"
    root.mkdir()
    assert Package(root).fetch(paper) == "gcs_staged"
    assert not (root / "manifest.json").exists()
    assert next(root.glob("*.csv")).read_bytes() == CSV
    del signals["staged_local_dir"]
    assert checker.check(paper) == []


@pytest.mark.parametrize(
    "manifest_body,match",
    [
        (b"{not-json", "invalid staged manifest"),
        (json.dumps({"pmcid": "OTHER", "sha256": {"a.csv": "dead"}}).encode(), "invalid staged manifest"),
        (json.dumps({"pmcid": "PMID1", "sha256": {"../escape.csv": "dead"}}).encode(), "invalid staged filename"),
        (json.dumps({"pmcid": "PMID1", "sha256": {"evil.py": "dead"}}).encode(), "invalid staged filename"),
        (json.dumps({"pmcid": "PMID1", "sha256": {"missing.csv": "dead"}}).encode(), "staged file unavailable"),
    ],
)
def test_corrupt_staged_manifests_rejected(tmp_path, manifest_body, match):
    bundle = tmp_path / "PMID1"
    bundle.mkdir()
    (bundle / "manifest.json").write_bytes(manifest_body)
    paper = {
        "pmcid": "PMID1",
        "impact_signals": {"staged_local_dir": str(bundle), "staged_files": 1},
    }
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(FetchError, match=match):
        staged.load_bundle(paper, work)


def test_offline_checker_run_blocks_publisher_and_records_corrupt(tmp_path, monkeypatch):
    monkeypatch.setattr(requests.Session, "send", lambda *a, **kw: pytest.fail("publisher traffic"))
    good_dir = tmp_path / "PMID1"
    good_dir.mkdir()
    csv_path = good_dir / "pub0-example.csv"
    csv_path.write_bytes(CSV)
    good_signals = staged.publish(good_dir, "PMID1", [BOOK], tmp_path / "staged", None)

    bad_dir = tmp_path / "staged" / "PMID2"
    bad_dir.mkdir(parents=True)
    (bad_dir / "pub0-bad.csv").write_bytes(b"corrupted")
    (bad_dir / "manifest.json").write_text(json.dumps({
        "pmcid": "PMID2",
        "staged_files": 1,
        "sha256": {"pub0-bad.csv": "0" * 64},
    }))

    batch = [
        {"pmcid": "PMID1", "impact_signals": good_signals},
        {"pmcid": "PMID2", "impact_signals": {"staged_local_dir": str(bad_dir), "staged_files": 1}},
    ]
    claimed_filters = []
    finished = []

    def fake_claim(db, job, count, corpus):
        claimed_filters.append(corpus)
        return batch if len(claimed_filters) == 1 else []

    def fake_finish(db, paper, hits, error):
        finished.append((paper["pmcid"], hits, error))
        return ("failed" if error else "scanned_clean"), []

    monkeypatch.setattr(worker, "claim", fake_claim)
    monkeypatch.setattr(worker, "finish", fake_finish)
    with ThreadPoolExecutor(1) as pool:
        checker.run(Mock(), pool, 2, False)
    assert claimed_filters == ["staged_offline", "staged_offline"]
    assert finished[0] == ("PMID1", [], None)
    assert finished[1][0] == "PMID2"
    assert finished[1][1] == []
    assert "FetchError staged checksum mismatch" in finished[1][2]


def test_worker_filters_and_rate_limited_defers_not_fails(monkeypatch):
    assert "staged_publisher" in worker.FILTERS
    assert "staged_offline" in worker.FILTERS
    assert "pmc_oa" in worker.FILTERS

    paper = {
        "pmcid": "PMID9",
        "batch_job_id": "job-1",
        "claimed_at": "2026-12-17T00:00:00Z",
    }
    db = Mock()
    monkeypatch.setenv("BATCH_MAX_PAPERS", "1")
    monkeypatch.setenv("BATCH_CLAIM_SIZE", "1")
    monkeypatch.setenv("CLOUD_RUN_TASK_INDEX", "1")
    monkeypatch.setattr(worker, "connect", lambda: nullcontext(db))
    monkeypatch.setattr(worker, "claim", lambda *a, **kw: [paper])
    monkeypatch.setattr(worker, "process", lambda p: (_ for _ in ()).throw(pacing.RateLimited("HTTP 429")))
    monkeypatch.setattr(worker, "finish", lambda *a, **kw: pytest.fail("429 must never call finish/fail"))
    worker.main()
    sql, params = db.execute.call_args.args
    assert "scan_status='pending'" in sql
    assert params == ("PMID9", "job-1", "2026-12-17T00:00:00Z")


@pytest.mark.skipif(not os.getenv("BATCH_TEST_SQL"), reason="temporary PostgreSQL tables")
def test_queue_roundtrip(tmp_path, monkeypatch, clock):
    transport(monkeypatch, [(200, BOOK.encode(), None), (200, CSV, None), (200, b"<p>None</p>", None)])
    with worker.connect() as db, ThreadPoolExecutor(1) as pool:
        db.execute("CREATE TEMP TABLE grade_s_candidates (LIKE public.grade_s_candidates INCLUDING ALL)")
        db.execute("SET search_path TO pg_temp")
        db.execute("""INSERT INTO grade_s_candidates(pmcid,doi,corpus_source,scan_status,error_message)
            VALUES ('PMID1','10.1038/a','blast_radius_springer','failed','HTTP 429'),
                   ('PMID2','10.1038/b','springer_nature','pending',NULL)""")
        args = options(tmp_path)
        args.reset_429 = True
        args.limit = None
        downloader.run(db, args, pacing.HostPacer())
        def states():
            return [(r["scan_status"], r["impact_signals"]["staged_files"]) for r in
                db.execute("SELECT * FROM grade_s_candidates ORDER BY pmcid")]
        assert states() == [("pending", 1), ("scanned_clean", 0)]
        checker.run(db, pool, 1, False)
        assert states() == [("scanned_clean", 1), ("scanned_clean", 0)]
