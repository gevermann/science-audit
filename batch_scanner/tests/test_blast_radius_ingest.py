import json
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
import requests

from scripts import ingest_author_blast_radius as blast


def test_cli_defaults_and_guards():
    args = blast.parse_args([])
    assert not args.apply and not args.include_audited and args.include_first
    assert (args.min_severity, args.limit_seeds, args.min_year) == ("critical", 0, 2014)
    assert (args.max_author_works, args.max_papers_per_author) == (400, 60)
    assert not blast.parse_args(["--dry-run", "--no-include-first"]).include_first
    with pytest.raises(SystemExit):
        blast.parse_args(["--dry-run", "--apply"])
    with pytest.raises(SystemExit):
        blast.parse_args(["--limit-seeds", "-1"])


def test_candidate_normalization():
    assert blast.normalize_doi(" HTTPS://DX.DOI.ORG/10.1038/Foo ") == "10.1038/foo"
    assert blast.normalize_doi("doi: 10.1038/Foo") == "10.1038/foo"
    assert (
        blast.canonical_id(None, "10.1038/s41929-021-00606-0")
        == "DOI_10.1038_s41929-021-00606-0"
    )
    assert blast.canonical_id(None, "10.1007/foo:/bar") == "DOI_10.1007_foo_bar"
    assert blast.candidate({"ids": {"pmcid": "PMID21"}}) is None
    assert blast.candidate({"ids": {"pmcid": "PMC21"}})["doi"] is None
    assert (
        blast.normalize_pmcid("https://www.ncbi.nlm.nih.gov/pmc/articles/123/")
        == "PMC123"
    )
    paper = blast.candidate(
        {
            "ids": {
                "doi": "https://doi.org/10.1038/X",
                "pmcid": "https://example.org/pmc23/",
                "pmid": "https://pubmed.ncbi.nlm.nih.gov/42/",
            },
            "primary_location": {"source": {"display_name": "Journal"}},
            "publication_year": 2018,
            "cited_by_count": 4,
        }
    )
    assert paper == {
        "doi": "10.1038/x",
        "pmcid": "PMC23",
        "pmid": "42",
        "journal": "Journal",
        "title": "",
        "year": 2018,
        "citations": 4,
    }


@pytest.mark.parametrize(
    "pmcid, doi, suffix",
    [
        ("PMC23", "10.1038/x", "pmc"),
        ("PMC12", None, "pmc"),
        ("DOI_1", "10.1038/x", "springer"),
        ("DOI_2", "10.1007/x", "springer"),
        ("DOI_3", "10.1186/x", "springer"),
        ("DOI_4", "10.7554/x", "non_pmc"),
    ],
)
def test_source(pmcid, doi, suffix):
    assert blast.corpus_source(pmcid, doi) == "blast_radius_" + suffix


@pytest.mark.parametrize(
    "count,orcid,ids,expected",
    [
        (None, "present", {"I1"}, False),
        (401, "present", {"I1"}, False),
        (400, "present", set(), True),
        (10, None, {"I1"}, True),
        (10, None, {"https://openalex.org/I2"}, True),
        (10, None, {"I3"}, False),
        (10, None, {None, ""}, False),
    ],
)
def test_eligibility(count, orcid, ids, expected):
    profile = {
        "works_count": count,
        "orcid": orcid,
        "last_known_institutions": [{"id": "I1"}],
        "affiliations": [{"institution": {"id": "https://openalex.org/I2"}}],
    }
    assert blast.is_eligible_author(profile, ids) is expected


def test_lookup_batches_and_roles(tmp_path, monkeypatch):
    monkeypatch.setattr(blast.audit_db, "require_env", lambda key: "test")
    api = blast.OpenAlex(tmp_path)
    calls = []

    def get(endpoint, **params):
        if endpoint.startswith("works/"):
            assert endpoint == "works/pmcid:PMC100"
            return {"authorships": [entry(1, "last", "I2")]}
        values = params["filter"].split(":", 1)[1].split("|")
        calls.append((endpoint, len(values)))
        assert params["per-page"] == 100
        if endpoint == "works":
            return {
                "results": [
                    {
                        "doi": doi,
                        "authorships": [
                            entry(int(doi.split("/")[-1]), "last", "I1"),
                            entry(101, "first", "I1"),
                            entry(102, "middle", "I1"),
                            dict(entry(103, "middle", "I1"), is_corresponding=True),
                        ],
                    }
                    for doi in values
                ]
            }
        return {
            "results": [
                {"id": aid, "works_count": 3, "last_known_institutions": [{"id": "I1"}]}
                for aid in values
            ]
        }

    def entry(i, role, institution):
        return {
            "author": {"id": f"https://openalex.org/A{i}"},
            "author_position": role,
            "institutions": [{"id": institution}],
        }

    api.get = get
    seeds = [{"pmcid": f"PMC{i}", "doi": f"10.1234/{i}"} for i in range(1, 52)]
    seeds.append({"pmcid": "PMC100", "doi": None})
    accepted = blast.resolve_authors(
        api, seeds, blast.parse_args(["--no-include-first"])
    )
    assert calls == [("works", 40), ("works", 11), ("authors", 50), ("authors", 2)]
    assert "A101" not in accepted and "A102" not in accepted and "A103" in accepted
    assert [s["pmcid"] for s in accepted["A1"]["seed_papers"]] == ["PMC1"]
    assert "A101" in blast.resolve_authors(api, seeds, blast.parse_args([]))


def test_page_limit_after_seed_and_audited_filters():
    api = MagicMock()
    api.get.side_effect = [
        {
            "meta": {"next_cursor": "more"},
            "results": [
                {"doi": "10.1234/SEED"},
                {"ids": {"pmcid": "PMC2"}},
                {"doi": "10.1234/Audited"},
                {"doi": "10.1234/x"},
                {"doi": "10.1234/X"},
            ],
        },
        {
            "meta": {"next_cursor": "unused"},
            "results": [{"ids": {"pmcid": "PMC33"}}, {"doi": "10.1234/Y"}],
        },
    ]
    args = blast.parse_args(["--max-papers-per-author", "2"])
    papers, skipped = blast.author_works(
        api, "A4", args, {"10.1234/seed"}, {"PMC2", "10.1234/audited"}
    )
    assert [p["pmcid"] for p in papers] == ["DOI_10.1234_x", "PMC33"]
    assert skipped == {"PMC2", "10.1234/audited"}
    assert api.get.call_args.kwargs["cursor"] == "more"
    assert (
        api.get.call_args.kwargs["filter"]
        == "author.id:A4,publication_year:2014-2026,type:article"
    )


def seed(count=1, changes=False, pos="middle"):
    return {
        "pmcid": "PMC1",
        "critical_count": count,
        "changes_outcome": changes,
        "position": pos,
    }


def test_priority_components():
    score = blast.priority_score
    assert score(None, -1, ["A1"], [seed(0)]) == 750
    assert score(None, 99, ["A1", "A1"], [seed()]) == 930
    assert score(None, 0, ["A1"], [seed(2)]) == 930
    assert score(None, 0, ["A1"], [seed(0, True, "first")]) == 800
    assert score(None, 0, ["A1", "A2"], [seed(), seed(0)]) == 950
    for prefix in blast.FLAGSHIP:
        assert (
            score(prefix + "x", 10000, list("12345"), [seed(2, True, "last")]) == 1165
        )


def labs():
    return {
        aid: {"author_id": aid, "seed_papers": [seed()], "sibling_papers": []}
        for aid in ("A1", "A2")
    }


@pytest.mark.parametrize(
    "stored, supplied",
    [
        ("PMC123", None),
        ("DOI_10.1038_x", "PMC123"),
        ("PMID45", "PMC123"),
    ],
)
def test_existing_doi_uses_stored_primary_key(stored, supplied, monkeypatch):
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.fetchall.return_value = [
        {"pmcid": stored, "doi": "10.1038/x", "scan_status": "claimed"}
    ]
    monkeypatch.setattr(blast.audit_db, "connect", lambda: conn)
    paper = blast.candidate({"doi": "10.1038/X", "ids": {"pmcid": supplied}})
    existing = blast.existing_candidates([paper])
    sql, params = conn.execute.call_args.args
    assert conn.read_only and "lower(doi)=ANY" in sql and "pmcid=ANY" in sql
    assert params == ([paper["pmcid"]], ["10.1038/x"])
    clusters = labs()
    result = blast.plan_candidates(
        {"A1": [paper], "A2": [blast.candidate({"doi": "10.1038/X"})]},
        clusters,
        existing,
        set(),
        set(),
        set(),
    )
    assert [p["pmcid"] for p in result] == [stored]
    assert result[0]["blast_radius"]["author_ids"] == ["A1", "A2"]
    assert result[0]["priority_score"] == 975
    for lab in clusters.values():
        assert lab["sibling_papers"][0]["pmcid"] == stored


def test_pmc_only_alias_and_audited_exclusion():
    paper = blast.candidate({"ids": {"pmcid": "PMC2"}})
    existing = [{"pmcid": "PMC2", "doi": "10.1234/x", "scan_status": "flagged"}]
    for excluded, audited in [({"10.1234/x"}, set()), (set(), {"10.1234/x"})]:
        assert not blast.plan_candidates(
            {"A1": [paper]}, labs(), existing, excluded, audited, set()
        )
    result = blast.plan_candidates(
        {"A1": [paper]}, labs(), existing, set(), set(), set()
    )
    assert result[0]["pmcid"] == "PMC2" and result[0]["doi"] == "10.1234/x"


def test_upsert_batches_preserve_queue_and_merge_only_tag():
    conn = MagicMock()
    batches = []

    def execute(sql, params=None):
        if params is None:
            assert sql == "SELECT pg_advisory_xact_lock(99001)"
            return
        insert, update = sql.lower().split("on conflict (pmcid) do update set")
        update = update.split("returning")[0]
        assert "jsonb_build_object('blast_radius', blast_radius)" in insert
        assert (
            "coalesce(g.impact_signals, '{}'::jsonb) || excluded.impact_signals"
            in update
        )
        assert "greatest(g.priority_score, excluded.priority_score)" in update
        assert "predicted_grade = 's'" in update and "updated_at = now()" in update
        for column in (
            "corpus_source",
            "s3_bucket",
            "s3_key",
            "ftp_path",
            "scan_status",
        ):
            assert column not in update
        batch = params[0].obj
        batches.append(len(batch))
        cur = MagicMock()
        cur.fetchall.return_value = [
            {
                "pmcid": p["pmcid"],
                "scan_status": "claimed",
                "inserted": p["pmcid"] != "PMC0",
            }
            for p in batch
        ]
        return cur

    conn.execute.side_effect = execute
    rows = [
        {"pmcid": f"PMC{i}", "blast_radius": {"author_ids": ["A1"]}} for i in range(501)
    ]
    for _ in range(2):
        assert blast.upsert_batches(conn, rows) == {"PMC0": "claimed"}
    assert batches == [500, 1, 500, 1]
    assert conn.transaction.call_count == 4 and conn.execute.call_count == 8


def test_default_dry_run_writes_only_manifest(tmp_path, monkeypatch):
    clusters = labs()
    clusters["A1"]["seed_papers"][0]["latest_created_at"] = datetime.now(UTC)
    papers = blast.plan_candidates(
        {"A1": [blast.candidate({"doi": "10.1234/x"})]},
        clusters,
        [],
        set(),
        set(),
        set(),
    )
    monkeypatch.setattr(blast, "OpenAlex", MagicMock())
    monkeypatch.setattr(blast, "load_seeds", lambda args: [])
    monkeypatch.setattr(blast, "resolve_authors", lambda *args: clusters)
    monkeypatch.setattr(blast, "harvest", lambda *args: (papers, {}, 0))
    monkeypatch.setattr(
        blast.audit_db, "connect", lambda: pytest.fail("unexpected write")
    )
    path = tmp_path / "subdir" / "labs.jsonl"
    for _ in range(2):
        blast.main(["--write-clusters", str(path)])
    rows = list(map(json.loads, path.read_text().splitlines()))
    assert [r["author_id"] for r in rows] == ["A1", "A2"]
    assert rows[0]["sibling_papers"][0]["pmcid"] == "DOI_10.1234_x"
    assert rows[1]["sibling_papers"] == []


def test_cache_retry_and_secret_redaction(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(blast.audit_db, "require_env", lambda _: "fake-secret")
    monkeypatch.setattr(blast.time, "sleep", lambda _: None)
    api = blast.OpenAlex(tmp_path)
    session = api.local.session = MagicMock()
    response = session.get.return_value.__enter__.return_value
    response.status_code = 200
    response.json.return_value = {"results": []}
    session.get.side_effect = [
        requests.ConnectionError("fake-secret"),
        session.get.return_value,
    ]
    for _ in range(2):
        assert api.get("works") == {"results": []}
    assert session.get.call_count == 2 and api.stats["cached"] == 1
    session.get.side_effect = requests.ConnectionError("fake-secret")
    with pytest.raises(RuntimeError) as exc:
        api.get("authors")
    assert "fake-secret" not in str(exc.value) + caplog.text
    assert all("fake-secret" not in p.read_text() for p in tmp_path.iterdir())


def test_rate_limit_and_server_errors_back_off(tmp_path, monkeypatch):
    monkeypatch.setattr(blast.audit_db, "require_env", lambda _: "fake-secret")
    delays = []
    clock = [100.0]

    def fake_sleep(seconds):
        delays.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(blast.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(blast.time, "sleep", fake_sleep)
    api = blast.OpenAlex(tmp_path, min_interval=0.0)
    session = api.local.session = MagicMock()
    replies = []
    for status in (429, 503, 200):
        reply = MagicMock()
        reply.__enter__.return_value = reply
        reply.status_code = status
        reply.headers = {"Retry-After": "3"} if status == 429 else {}
        reply.json.return_value = {"results": []}
        replies.append(reply)
    session.get.side_effect = replies
    assert api.get("works") == {"results": []}
    assert api.stats["retries"] == 2 and len(delays) == 2
    assert delays[0] >= 2.9 and delays[1] == 2


def test_new_sibling_prefers_pmc_across_authors():
    by_author = {
        "A1": [blast.candidate({"doi": "10.1234/x"})],
        "A2": [blast.candidate({"doi": "10.1234/X", "ids": {"pmcid": "PMC99"}})],
    }
    result = blast.plan_candidates(by_author, labs(), [], set(), set(), set())
    assert [p["pmcid"] for p in result] == ["PMC99"]
    assert result[0]["priority_score"] == 950


def test_no_silent_synthetic_id_collision():
    by_author = {
        "A1": [blast.candidate({"doi": "10.1234/x_y"})],
        "A2": [blast.candidate({"doi": "10.1234/x/y"})],
    }
    with pytest.raises(ValueError, match="Conflicting DOIs"):
        blast.plan_candidates(by_author, labs(), [], set(), set(), set())


def test_include_audited_still_excludes_resolved_seed_aliases(monkeypatch):
    api = MagicMock()
    api.batch.side_effect = [
        [
            {
                "doi": "10.1/seed",
                "id": "W1",
                "ids": {"pmcid": "PMC5"},
                "authorships": [{"author_position": "last", "author": {"id": "A1"}}],
            }
        ],
        [{"id": "A1", "orcid": "valid", "works_count": 4}],
    ]
    api.get.return_value = {
        "results": [
            {"id": "W1", "doi": "10.1/other"},
            {"ids": {"pmcid": "PMC5"}},
            {"doi": "10.1/seed"},
            {"doi": "10.1/sibling"},
        ],
        "meta": {},
    }
    args = blast.parse_args(["--include-audited"])
    seeds = [dict(seed(), pmcid="DOI_10.1_seed", doi="10.1/seed")]
    clusters = blast.resolve_authors(api, seeds, args)
    monkeypatch.setattr(blast, "existing_candidates", lambda _: [])
    monkeypatch.setattr(
        blast.audit_db, "connect", lambda: pytest.fail("unexpected audit check")
    )
    papers, _, skipped = blast.harvest(api, seeds, clusters, args)
    assert skipped == 0 and [p["doi"] for p in papers] == ["10.1/sibling"]
