# Cloud Run paper scanner

The worker claims up to ten pending rows at a time with PostgreSQL row locks. It
releases the connection during download and scoring. Each result transaction
checks the original claim timestamp, updates the queue, and writes review leads
under advisory lock 99001. The task with index zero requeues claims older than
65 minutes at startup, assuming the configured 60-minute task timeout.
Use a unique job ID per execution or let Cloud Run supply it. A platform retry
gets a fresh per-task budget. Inspect queue counts even after a successful job,
since individual paper failures are recorded and processing continues.

From the repository root, build and deploy using the configured GCP account.

```bash
bash infra/deploy_batch_scanner.sh
gcloud run jobs execute science-audit-batch-scanner --project mbuffett-personal --region us-central1 --tasks 10 --update-env-vars BATCH_MAX_PAPERS=50 --wait
```

For a larger run, 50 tasks with a budget of 1,000 each can claim up to 50,000
pending papers. Actual parallelism depends on Cloud Run regional quota. Select
`BATCH_CORPUS_FILTER=all` to include A-grade candidates, `S_only` for S grades,
or `nih_author_manuscript` for the manuscript subset across grades.

```bash
gcloud run jobs execute science-audit-batch-scanner --project mbuffett-personal --region us-central1 --tasks 50 --update-env-vars BATCH_MAX_PAPERS=1000,BATCH_CORPUS_FILTER=S_only --wait
```

Use a Python 3.12 environment with the packages in `requirements.txt` and pytest.
The binary test uses a temporary reference. Set `BATCH_TEST_SQL=1` with a
configured database connection to include the temporary-table integration test.

```bash
cargo build --release -p science-audit-scanners
PATH="$PWD/target/release:$PATH" PYTHONPATH=.:python OPENBLAS_NUM_THREADS=1 python -m pytest -q batch_scanner/tests
```

## Interpretation and limits

* A hit is a lead for review. The score is a ranking weight, not a calibrated
  probability. Review captions, panel assignments, source labels, normalization,
  study design, and confidence interval methods before drawing conclusions.
* Clean means no high-tier matches on available inputs. Some NIH manuscripts
  contain only XML. Logs include counts for PDFs, XML, raster files, and books.
  Image engines operate on standalone rasters. PDF analysis uses vector objects
  and text tables. There is no OCR.
* Workbooks are checked column by column. Seed checks cover the first eight
  unscaled, unrounded draws. Clinical checks require explicit headers and
  sufficient denominators. The corpus image scanners contribute their existing
  panel segmentation and geometric checks.
* Inputs are staged on Cloud Run's memory-backed filesystem. The worker removes
  them after each paper, including exceptions. Guardrails include 512 MiB of
  staged package data including archive expansion, 256 MiB of expanded XML per
  workbook, 15 million populated cells per sheet, and 320 megapixels of rasters total.
  A limit or decoding exception can produce a failed row. No partial results
  are saved as clean.

Promotion requires a matching JATS figure caption for microscopy, blot,
cytometry, and colony or specimen matches. This can miss uncatalogued or
supplementary images. The PDF filter drops small, repetitive, or loosely
matching vectors and uncorroborated shared resources. The worker groups
related matches into one lead per rule per paper, with up to five examples.
These filters were tightened against the smoke sample. Its retained lead
count is not an independent estimate of precision.
