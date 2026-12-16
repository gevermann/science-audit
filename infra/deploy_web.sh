#!/usr/bin/env bash
# Manual retry only. Pushes to main already start this trigger.
set -euo pipefail
cd "$(dirname "$0")/.."
project="${GCP_PROJECT:-$(gcloud config get-value project)}"
: "${project:?Set GCP_PROJECT}"
exec gcloud builds triggers run audit-science-web --project="$project" --region=global --branch=main
