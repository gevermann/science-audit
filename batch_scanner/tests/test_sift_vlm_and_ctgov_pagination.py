import json
import sys
from threading import Barrier
from types import SimpleNamespace

import pytest

from scripts import clinical_trial_registry_audit as audit
from scripts import triage_sift_queue as triage

CONTROL = {
    "classification": "benign_shared_control",
    "panel_a_label": "WT",
    "panel_b_label": "WT",
    "labels_conflict": False,
}


def mock_router(monkeypatch, result):
    def post(url, **kwargs):
        body = kwargs["json"]
        assert body["model"] == "google/gemini-3.1-flash-lite"
        schema = body["response_format"]["json_schema"]["schema"]
        assert set(schema["required"]) == set(CONTROL)
        assert schema["properties"]["labels_conflict"]["type"] == "boolean"
        assert set(schema["properties"]["classification"]["enum"]) == {
            "suspicious_duplication",
            "benign_channel_merge",
            "benign_same_sample",
            "benign_shared_control",
            "uncertain",
        }
        prompt = body["messages"][0]["content"][0]["text"]
        for example in ("WT", "Vehicle", "Untreated", "PBS", "atlas", "zoom"):
            assert example in prompt
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"choices": [{"message": {"content": json.dumps(result)}}]},
        )

    monkeypatch.setattr(triage.requests, "post", post)


@pytest.mark.parametrize(
    "result",
    [
        CONTROL,
        dict(
            CONTROL,
            classification="suspicious_duplication",
            panel_b_label="KO",
            labels_conflict=True,
        ),
    ],
)
def test_assessment(monkeypatch, tmp_path, result):
    mock_router(monkeypatch, result)
    path = tmp_path / "pair.png"
    path.touch()
    assert triage.classify(path, "key", provider="openrouter", details=True) == result
    assert (
        triage.classify(path, "key", provider="openrouter") == result["classification"]
    )


@pytest.mark.parametrize(
    "result",
    [
        {"classification": "uncertain"},
        dict(CONTROL, labels_conflict=0),
        dict(CONTROL, panel_a_label=" "),
        dict(CONTROL, labels_conflict=True),
        dict(CONTROL, classification="suspicious_duplication"),
        dict(CONTROL, classification="other"),
        dict(CONTROL, extra=True),
    ],
)
def test_invalid_assessment(monkeypatch, tmp_path, result):
    mock_router(monkeypatch, result)
    path = tmp_path / "pair.png"
    path.touch()
    with pytest.raises(ValueError):
        triage.classify(path, "key", provider="openrouter", details=True)


def test_parallel_resume(monkeypatch, tmp_path, capsys):
    log = tmp_path / "progress.jsonl"
    log.write_bytes(b'{"id":"1"}\n{"id":')
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "triage",
            "--workers",
            "2",
            "--mirror-only",
            "--limit",
            "2",
            "--vlm-triage",
            "--resume-jsonl",
            str(log),
            "--output",
            str(tmp_path),
        ],
    )
    monkeypatch.setattr(
        triage,
        "queue",
        lambda: [
            {"id": i, "rotation_only": False, "evidence_json": {"mirror": i > 0}}
            for i in range(5)
        ],
    )
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    mock_router(monkeypatch, CONTROL)
    barrier = Barrier(2)

    def evidence(row):
        barrier.wait(timeout=5)
        if row["id"] == 2:
            raise ValueError("bad asset")
        return triage.Image.new("RGB", (8, 8))

    monkeypatch.setattr(triage, "evidence", evidence)
    assert triage.main() == 1
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert records[1:] == [
        json.loads(line) for line in capsys.readouterr().out.splitlines()
    ]
    rows = {r["id"]: r for r in records[1:]}
    assert set(rows) == {2, 3}
    assert "bad asset" in rows[2]["error"]
    assert CONTROL.items() <= rows[3].items()
    assert (tmp_path / "3.png").exists()


def test_resume_dry_run(monkeypatch, tmp_path, capsys):
    log = tmp_path / "progress.jsonl"
    log.write_text('{"id":1}')
    monkeypatch.setattr(
        sys, "argv", ["triage", "--dry-run", "--resume-jsonl", str(log)]
    )
    monkeypatch.setattr(
        triage,
        "queue",
        lambda: [{"id": i, "rotation_only": False} for i in range(1, 3)],
    )
    assert triage.main() == 0
    assert json.loads(capsys.readouterr().out)["id"] == 2
    assert log.read_text() == '{"id":1}'


@pytest.mark.parametrize("pages,expected", [(1, []), (2, [3, 4])])
def test_journal_pages(monkeypatch, capsys, pages, expected):
    calls = []

    def get(url, **params):
        assert url == audit.API
        assert 'AREA[ReferenceCitation]"N Engl J Med"' in params["query.term"]
        assert "AREA[HasResults]true" in params["query.term"]
        calls.append(params.get("pageToken"))
        ids = [1, 2] if len(calls) == 1 else [3, 4, 5]
        return SimpleNamespace(
            json=lambda: {
                "nextPageToken": "next",
                "studies": [
                    {"protocolSection": {"identificationModule": {"nctId": i}}}
                    for i in ids
                ],
            }
        )

    def publications(study, journals, errors):
        assert journals == {"N Engl J Med"}
        i = study["protocolSection"]["identificationModule"]["nctId"]
        if i == 1:
            errors.append("network")
        return [{"pmid": "1"}, {"pmid": "2"}] if i >= 3 else []

    monkeypatch.setattr(audit, "get", get)
    monkeypatch.setattr(audit, "publications", publications)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "audit",
            "--journal",
            "nejm",
            "--limit",
            "2",
            "--max-scan",
            str(pages),
            "--dry-run",
        ],
    )
    assert audit.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["errors"] == ["1 network"]
    assert [s["nct"] for s in report["studies"]] == expected
    assert report["inspected"] == 2 * pages
    assert calls == [None, "next"][:pages]


def test_unfiltered_limit(monkeypatch):
    def get(url, **params):
        assert "ReferenceCitation" not in params["query.term"]
        return SimpleNamespace(
            json=lambda: {"studies": [1, 2, 3], "nextPageToken": "next"}
        )

    monkeypatch.setattr(audit, "get", get)
    assert list(audit.studies(None, 2)) == [1, 2]
