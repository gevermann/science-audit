# Import the v1 audit snapshot

Use Python 3.12 with the packages in [requirements.txt](requirements.txt). The commands use DATABASE_URL from the environment or the ignored local environment file. The publisher uses the active gcloud identity and requires access to the public bucket. Run from the repository root with CORPUS set to the directory containing audit.db, data and site.

```bash
python scripts/migrate_sqlite_to_pg.py "$CORPUS/audit.db"
python scripts/backfill_pubpeer_novelty.py --missing-citations
python scripts/upload_visual_proofs.py "$CORPUS"
python scripts/upload_visual_proofs.py "$CORPUS" --publish
python scripts/backfill_pubpeer_novelty.py
python scripts/apply_v2_rubric_and_lay_summaries.py
python scripts/verify_import.py "$CORPUS/audit.db"
```

The migration reads a SQLite snapshot in read-only mode, applies the schema, and upserts source records in one transaction. It retains the source key for the single Dataverse record without a PMCID. The three extra work queues retain their full rows as JSONB. The verification command compares exact key sets and is intended for this snapshot before new work enters PostgreSQL.

The two pipe-delimited text files, case classifications and visual comparisons belong to the original v1 finding IDs. Review additions and changed evidence before applying these decisions to another snapshot. A Critical rating can concern the specific comparison or figure identified in the explanation. It does not imply a conclusion about intent.

The first publisher command checks the files without writing. Stored overlays and side-by-side crops have distinct kinds. Crops use the reviewed pixel coordinates and retain the original orientation. A caption identifies isolated color channels. The public objects use content-based names.

PubPeer batch requests include a known discussion as a positive control. A failed lookup leaves a new value unknown and preserves a previously verified result. Novelty is the database's narrow test of no PubPeer discussion and no recorded retraction. Other public commentary, corrections and independent prior discoveries can still exist.
