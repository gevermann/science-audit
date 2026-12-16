import hashlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from scripts import author_blast_radius as blast


@pytest.mark.parametrize(
    ("count", "orcid", "institution", "expected"),
    [
        (400, None, "I1", True),
        (401, None, "I1", False),
        (601, None, "I1", False),
        (701, "0000-0001-2345-6789", "I2", True),
        (5, None, "I2", False),
        (None, None, "I1", False),
    ],
)
def test_guard(count, orcid, institution, expected):
    assert (
        blast.eligible(
            {
                "works_count": count,
                "orcid": orcid,
                "affiliations": [{"institution": {"id": institution}}],
            },
            {"I1"},
        )
        is expected
    )


def test_roles():
    api = MagicMock()
    entries = [
        {
            "author": {"id": f"https://openalex.org/A{i}"},
            "author_position": role,
            "is_corresponding": i == 2,
            "institutions": [],
        }
        for i, role in enumerate(["first", "middle", "middle", "last"], 1)
    ]
    api.lookup.side_effect = lambda path, **kw: (
        {"authorships": entries} if path.startswith("works") else {"orcid": "id"}
    )
    seed = [{"pmcid": "PMC1", "doi": "10.1/X"}]
    assert set(blast.authors(api, seed, False)) == {"A2", "A4"}
    assert set(blast.authors(api, seed, True)) == {"A1", "A2", "A4"}


def test_harvest(monkeypatch):
    api = MagicMock()

    def lookup(path, cursor, **params):
        keys = ["seed", "audited", "X", "x"] if cursor == "*" else ["y", "z"]
        return {
            "meta": {"next_cursor": "next" if cursor == "*" else None},
            "results": [
                {
                    "doi": "https://doi.org/10.1038/" + key,
                    "id": key,
                    "cited_by_count": 5,
                }
                for key in keys
            ],
        }

    api.lookup.side_effect = lookup

    def annotate(page):
        for paper in page:
            paper["audited"] = paper["doi"].endswith("audited")

    monkeypatch.setattr(blast, "annotate", annotate)
    rows = [{"doi": "10.1038/seed", "pmcid": "PMC1"}]
    selected = {"A1": ["PMC1"], "A2": ["PMC1"]}
    result = blast.harvest(
        api,
        selected,
        rows,
        SimpleNamespace(include_audited=False, max_papers_per_author=2),
    )
    assert [p["doi"] for p in result] == ["10.1038/x", "10.1038/y"]
    assert result[0]["authors"] == selected


def test_flags(monkeypatch):
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.fetchall.side_effect = [
        [{"doi": "10.1/a", "pmcid": "PMC3"}],
        [{"doi": None, "pmcid": "PMC3"}],
    ]
    monkeypatch.setattr(blast.audit_db, "connect", lambda: conn)
    papers = [
        blast.candidate({"id": "W1", "doi": "10.1/a", "cited_by_count": 1}),
        blast.candidate({"id": "W2", "doi": "10.1371/b", "cited_by_count": 2}),
    ]
    blast.annotate(papers)
    assert conn.read_only is True
    assert (
        papers[0]["audited"]
        and papers[0]["in_grade_s_candidates"]
        and papers[0]["has_pmcid"]
    )
    assert papers[1]["non_pmc_publisher_doi"] and papers[1]["publisher"] == "PLOS"


def test_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(blast, "seeds", lambda args: [])
    monkeypatch.setattr(blast, "OpenAlex", MagicMock)
    monkeypatch.setattr(
        blast,
        "harvest",
        lambda *args: [
            {"pmcid": None, "doi": f"10.1/{i}", "citations": i} for i in (3, 5, 4)
        ],
    )

    def download(p, root):
        root.mkdir(parents=True)
        (root / "book.csv").write_bytes(b"test")

    monkeypatch.setattr(blast, "download", download)
    monkeypatch.setattr(
        blast.v9,
        "scan_paper",
        lambda paths, **kw: [{"rule": "offset_modes"}, {"rule": "other"}],
    )
    flags = ["--output", str(tmp_path), "--download-assets", "--scan-v9"]
    blast.main([*flags, "--dry-run"])
    assert not list(tmp_path.iterdir())
    blast.main(flags)
    hits = [
        json.loads(line)
        for line in (tmp_path / "blast_radius_hits.jsonl").read_text().splitlines()
    ]
    assert [h["citations"] for h in hits] == [5, 4, 3, 5, 4, 3]
    assert hits[0]["high_signal_rule"]
    assert (
        hashlib.sha256(b"test").hexdigest()
        in (tmp_path / "blast_radius.jsonl").read_text()
    )


def test_publisher_figures():
    pkg = MagicMock()
    blast.publisher_figures(
        pkg,
        """<figure>
        <img src="//media.springernature.com/a.jpg">
        <img src="https://unrelated.org/b.jpg">
        <img src="https://media.springernature.com/c.exe">
        </figure>""",
        [],
    )
    pkg._download_bounded.assert_called_once_with(
        "https://media.springernature.com/a.jpg", "figure-0.jpg"
    )


def test_invalid_xlsx_does_not_block_valid_tables(monkeypatch, tmp_path):
    def download(p, root):
        root.mkdir(parents=True)
        (root / "._book.xlsx").write_bytes(b"Mac OS X")
        (root / "valid.csv").write_bytes(b"data")

    monkeypatch.setattr(blast, "download", download)
    scan = MagicMock(return_value=[])
    monkeypatch.setattr(blast.v9, "scan_paper", scan)
    paper = {"doi": "10.1/test", "pmcid": None}
    blast.process(
        paper, SimpleNamespace(output=tmp_path, download_assets=True, scan_v9=True)
    )
    assert paper["workbooks"] == 1
    assert len(paper["assets"]) == 2
    assert [p.name for p in scan.call_args.args[0]] == ["valid.csv"]
