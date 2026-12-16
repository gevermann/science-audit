# Audit Science scanners

Build with `cargo build --release -p science-audit-scanners`. Inputs are directories of paper folders, ideally named by PMCID. Keep supplementary PDFs in the same paper folder. Inventory descends into nested figure directories. Each finding is a review candidate with a source asset, rule, tier and supporting measurements.

```sh
bin=target/release/science-audit-scanners
"$bin" extract-features --input papers --out features.jsonl
"$bin" scan --input papers --modules all --threads 8 \
    --cache features.jsonl --gencode gencode.v47.transcripts.fa.gz --out candidates.jsonl
"$bin" benchmark --sample-dir papers --threads 8
```

- Local feature files are append-only. Use one writer per file. Each row maps to the Postgres feature_cache columns. Import with a conflict key of (asset_sha256, extractor_version). There is no database connection in this binary. Bump VERSION when feature semantics change. A scan hashes original bytes, seeks directly to matching rows, and extracts any misses in memory.
- A scan with `--modules reagent` requires `--gencode` or GENCODE_FASTA. Supply the human v47 transcript FASTA with standard pipe-separated headers. With `all` and no reference, the CLI warns and omits target verification. A benchmark without a reference measures XML parsing, statistical checks and claim extraction. Each throughput group is timed independently, including a combined paper pass. Set SCIENCE_AUDIT_PAPERS for optional regression fixtures.
- Build the Cloud Run Job image from the repository root using `docker build -f infra/Dockerfile.scanner .`. Use a bounded gs:// input prefix per task and distinct output object names. The image stages the prefix and any remote FASTA in temporary storage with gcloud, then uploads completed output. Size the job for staged files plus working memory. Remote output is a fresh object. Resume extraction with a local feature file. Grant the job identity read/list access to inputs and write access to its destination.
- PDF matching compares normalized chart coordinates and ordered traces, with one-to-one assignment for clouds. Printed AUC closure requires one readable claim and one monotone curve spanning the frame. PDF coordinates are in page user space. Raster matching uses top-left pixel boxes and normalized 40 × 40 RGB panels. Sparse plots, ambiguous labels, unconventional tables, overlapping panels, custom PDF fonts and reused controls need manual review. A missing candidate does not establish that an asset is clean.
