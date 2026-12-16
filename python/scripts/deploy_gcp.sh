#!/usr/bin/env bash
# Route legacy invocations through the same release checks as the web app.
set -euo pipefail
export GCP_REGION="${1:-${GCP_REGION:-us-central1}}"
exec bash "$(dirname "$0")/../../infra/deploy_web.sh"
