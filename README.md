# Audit Science (`audit.science`)

Automated, reproducible scientific literature integrity auditing engine, cloud corpus pipeline, and public verification workbench.

## Architecture (v2)

- **Database:** PostgreSQL 16 (e.g. Cloud SQL `<your-gcp-project>:<region>:science-audit-pg`, configured via `DATABASE_URL`) — schema in [`migrations/0001_init.sql`](migrations/0001_init.sql).
- **Corpus Storage:** Google Cloud Storage (`gs://<your-corpus-bucket>` via `GCS_CORPUS_BUCKET` for raw papers/PDFs/figures/workbooks; `gs://<your-public-bucket>` via `GCS_PUBLIC_BUCKET` for verified side-by-side visual proof overlays).
- **Rust Scanner Engine (`crates/scanners`):** High-throughput Rayon-parallel deterministic forensic scanners (`pdf-vector`, `image-forensics`, `reagent-gencode`, `stats-closure`) with incremental feature caching.
- **Rust RPC Backend (`crates/api`):** `axum` + `sqlx` typed JSON-RPC API (`/rpc/*`) with server-side pagination, field/journal concentration analytics, and SPA serving (defaults `PUBLIC_BASE_URL` to `https://audit.science`).
- **Frontend (`web/`):** React + Vite + Tailwind. The homepage shows live audit totals, three animated evidence comparisons and a searchable feed of verified findings. To create or replace a comparison, follow the [featured findings guide](web/src/components/featured/README.md).
- **Legacy Python Suite (`python/`):** Preserved deterministic forensic scanners and unit tests from v1 Waves 1–50.

## Severity & Impact Rubric

- **`critical`:** Materially changes or invalidates a paper's headline outcome/conclusion, or represents unexplained visual/vector duplication directly underpinning a core claim.
- **`high`:** Serious visual/data-integrity, analytical, or reagent discrepancy affecting a major result.
- **`medium` / `low`:** Secondary / author-helpful reporting or arithmetic diagnostics (hidden from the public headline feed by default).
