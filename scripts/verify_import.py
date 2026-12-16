"""Check source key sets, review decisions, proof links and coverage after enrichment."""

import argparse
import hashlib
import sqlite3
from pathlib import Path

from audit_db import CONFIRMED, connect, require_env


def verify(path):
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db, connect() as pg:
        db.execute("BEGIN")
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
            key = {"focus_areas": "slug", "mission_queue": "pmcid"}.get(table, "id")
            original = {r[0] for r in db.execute(f"SELECT {key} FROM {table}")}
            pg_key = "pmcid" if table == "papers" else key
            migrated = {r[pg_key] for r in pg.execute(f"SELECT {pg_key} FROM {table}")}
            assert original == migrated, (table, len(original - migrated), len(migrated - original))
            print(table, len(migrated))
        expected = {
            i: hashlib.sha256(source.encode()).hexdigest()
            for i, source in db.execute("SELECT id,verification_script FROM findings")
        }
        hashes = {
            r["id"]: r["verification_sha256"]
            for r in pg.execute("SELECT id,verification_sha256 FROM findings")
        }
        assert hashes == expected
        assert not pg.execute("""SELECT id FROM findings WHERE
          verification_sha256<>encode(sha256(convert_to(verification_script,'UTF8')),'hex')""").fetchall()
        assert not pg.execute("""SELECT f.id FROM findings f LEFT JOIN LATERAL (
            SELECT verdict,final_severity FROM reviews WHERE finding_id=f.id
            AND reviewer_agent<>f.auditor_agent ORDER BY created_at DESC,id DESC LIMIT 1
        ) r ON true WHERE f.effective_verdict<>coalesce(r.verdict,'under_review')
          OR f.source_metadata->>'review_severity'<>coalesce(r.final_severity,f.initial_severity)""").fetchall()
        assert not pg.execute(f"""SELECT id FROM findings WHERE {CONFIRMED} AND (
          least(length(coalesce(lay_title,'')),length(coalesce(lay_summary,'')),
                length(coalesce(lay_what_happened,'')),length(coalesce(lay_why_it_matters,'')))=0
          OR (effective_severity='critical')<>(conclusion_impact='changes_or_invalidates_outcome')
          OR (issue_type='legacy_cell_line' AND (effective_severity<>'high' OR conclusion_impact<>'methodological_concern'))
          OR (issue_type='cross_paper_image_reuse' AND effective_severity<>'critical')
          OR (category_raw IN ('image_reuse','image_similarity','flow_cytometry') AND NOT has_visual_proof)
        )""").fetchall()
        public_bucket = require_env("GCS_PUBLIC_BUCKET").removeprefix("gs://")
        url_prefix = f"https://storage.googleapis.com/{public_bucket}/overlays/"
        assert not pg.execute(
            """SELECT id FROM findings CROSS JOIN LATERAL jsonb_array_elements(visual_proofs) v
            WHERE coalesce(v->>'caption','')='' OR NOT starts_with(
                coalesce(v->>'url',''),
                %s || paper_id || '/'
            )""",
            (url_prefix,),
        ).fetchall()
        for r in pg.execute(f"""SELECT issue_type,
            count(*) filter(where effective_severity='critical') critical,
            count(*) filter(where effective_severity='high') high,
            sum(jsonb_array_length(visual_proofs)) proofs
            FROM findings WHERE {CONFIRMED} GROUP BY ROLLUP(issue_type) ORDER BY issue_type"""):
            print(r)
        print(
            pg.execute(f"""SELECT count(*) papers, count(pubpeer_checked_at) checked,
            count(*) filter(where is_on_pubpeer) discussed,
            count(*) filter(where not is_on_pubpeer) absent,
            count(*) filter(where is_on_pubpeer is null) unknown,
            count(notice_details->'crossref_checked_at') crossref,
            count(*) filter(where is_retracted) retracted,
            count(*) filter(where has_correction) corrected,
            count(*) filter(where has_expression_of_concern) concerns,
            count(*) filter(where is_novel_discovery) novel,
            count(*) filter(where citations=0) zero_citations
            FROM papers WHERE pmcid IN (SELECT paper_id FROM findings WHERE {CONFIRMED})""").fetchone()
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite", type=Path)
    verify(parser.parse_args().sqlite)
