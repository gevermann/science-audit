#!/usr/bin/env bash
set -euo pipefail

# Deploy Academic Review (academicreview.mbuffett.com) to Google Cloud Run.
# Usage:
#   GCP_PROJECT=your-gcp-project-id ./scripts/deploy_gcp.sh [region]

PROJECT_ID="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
REGION="${1:-us-central1}"
SERVICE_NAME="academicreview"
CUSTOM_DOMAIN="science.mbuffett.com"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "Error: set GCP_PROJECT=<your-project-id> or run 'gcloud config set project <id>'" >&2
  exit 1
fi

echo "==> Exporting latest static snapshot & overlays from audit.db..."
.venv/bin/python scripts/publish_site.py --dry-run

echo "==> Enabling required GCP APIs on project ${PROJECT_ID}..."
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  --project "${PROJECT_ID}"

echo "==> Deploying ${SERVICE_NAME} to Cloud Run (${REGION})..."
gcloud run deploy "${SERVICE_NAME}" \
  --source . \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --memory 512Mi \
  --cpu 1 \
  --min-instances 0 \
  --max-instances 5 \
  --set-env-vars "AUDIT_READ_ONLY=1"

echo ""
echo "==> Mapping custom domain ${CUSTOM_DOMAIN} (run once if not yet mapped)..."
echo "    gcloud beta run domain-mappings create --service ${SERVICE_NAME} --domain ${CUSTOM_DOMAIN} --region ${REGION} --project ${PROJECT_ID}"
echo ""
echo "==> DigitalOcean DNS record required:"
echo "    Type: CNAME | Hostname: academicreview | Value: ghs.googlehosted.com."
