#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# Deploy (or upgrade) the self-hosted Umami analytics Cloud Run service.
# Requires the isolated `umami` database/user, service account, and Secret
# Manager entries (`umami-database-url`, `umami-app-secret`) to exist.

project="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
: "${project:?Set GCP_PROJECT (or configure a default gcloud project)}"
region="${GCP_REGION:-us-central1}"
sql_instance="${CLOUD_SQL_INSTANCE:-science-audit-pg}"
service="${ANALYTICS_SERVICE:-audit-science-analytics}"
repo="${ANALYTICS_ARTIFACT_REPO:-audit-science-web}"
sa="${ANALYTICS_SERVICE_ACCOUNT:-audit-science-analytics@${project}.iam.gserviceaccount.com}"
umami_version="${UMAMI_VERSION:-3.5.1}"

upstream="ghcr.io/umami-software/umami:${umami_version}"
image="${region}-docker.pkg.dev/${project}/${repo}/umami:${umami_version}"

# Mirror the pinned upstream image into Artifact Registry via Cloud Build.
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cat >"${stage}/cloudbuild.yaml" <<'YAML'
steps:
  - name: gcr.io/cloud-builders/docker
    args: [pull, '${_UPSTREAM}']
  - name: gcr.io/cloud-builders/docker
    args: [tag, '${_UPSTREAM}', '${_IMAGE}']
images: ['${_IMAGE}']
options:
  logging: CLOUD_LOGGING_ONLY
YAML

gcloud builds submit "$stage" \
  --project "$project" \
  --region "$region" \
  --config "${stage}/cloudbuild.yaml" \
  --substitutions "_UPSTREAM=${upstream},_IMAGE=${image}"

gcloud run deploy "$service" \
  --project "$project" \
  --region "$region" \
  --image "$image" \
  --service-account "$sa" \
  --add-cloudsql-instances "${project}:${region}:${sql_instance}" \
  --set-secrets "DATABASE_URL=umami-database-url:latest,APP_SECRET=umami-app-secret:latest" \
  --set-env-vars "HOSTNAME=0.0.0.0,CLIENT_IP_HEADER=x-forwarded-for,TRACKER_SCRIPT_NAME=s.js,COLLECT_API_ENDPOINT=/api/e,DISABLE_TELEMETRY=1" \
  --min-instances 0 \
  --max-instances 2 \
  --cpu 1 \
  --memory 1Gi \
  --cpu-boost \
  --concurrency 80 \
  --timeout 60 \
  --allow-unauthenticated

gcloud run services describe "$service" \
  --project "$project" \
  --region "$region" \
  --format='value(status.url)'
