#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
project=mbuffett-personal
region=us-central1
job=science-audit-batch-scanner
image="$region-docker.pkg.dev/$project/cloud-run-source-deploy/$job:$(date -u +%Y%m%d%H%M%S)"
mkdir -p data_tmp/batch_scanner_test
stage=$(mktemp -d data_tmp/batch_scanner_test/build.XXXXXX)
trap 'rm -rf "$stage"' EXIT
# Only send scanner sources. In particular exclude .env, corpora and receipts.
cp Cargo.toml Cargo.lock "$stage/"
cp infra/Dockerfile.batch-scanner "$stage/Dockerfile"
cp --parents crates/scanners/Cargo.toml crates/scanners/src/*.rs python/tools/{__init__,db,ingest}.py \
  python/tools/scanners/*.py batch_scanner/{requirements.txt,*.py,detectors/*.py} "$stage/"
cat >"$stage/build.yaml" <<'YAML'
steps:
- name: gcr.io/cloud-builders/gsutil
  args: [cp, gs://mbuffett-science-audit-corpus/reference/gencode.v47.transcripts.fa.gz, .]
- name: gcr.io/cloud-builders/docker
  args: [build, -t, '${_IMAGE}', .]
images: ['${_IMAGE}']
options:
  machineType: E2_HIGHCPU_8
YAML
gcloud builds submit "$stage" --project "$project" --region "$region" --config="$stage/build.yaml" --substitutions="_IMAGE=$image"
gcloud run jobs deploy "$job" --project "$project" --region "$region" --image "$image" \
  --cpu 4 --memory 8Gi --tasks 10 --task-timeout 3600s --max-retries 1 \
  --set-cloudsql-instances "$project:$region:science-audit-pg" \
  --set-secrets DATABASE_URL=science-audit-cloudrun-database-url:latest \
  --service-account 382778935041-compute@developer.gserviceaccount.com
echo "$image"
