#!/usr/bin/env bash
# Release the current commit only if it is still the published main branch.
set -euo pipefail
cd "$(dirname "$0")/.."
project="${GCP_PROJECT:-$(gcloud config get-value project)}"
: "${project:?Set GCP_PROJECT}"
region="${GCP_REGION:-us-central1}"
service=academicreview
flags=(--project "$project" --region "$region")
sha=$(git rev-parse HEAD)
image="$region-docker.pkg.dev/$project/cloud-run-source-deploy/$service"
tag="check-${sha:0:12}"

require_main() {
  local remote
  remote=$(git ls-remote --exit-code origin refs/heads/main | cut -f1)
  if [[ "$remote" != "$sha" ]]; then
    echo "Stopping release of $sha. origin/main is $remote." >&2
    exit 1
  fi
}

require_main
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
git archive "$sha" .dockerignore .gcloudignore Dockerfile Cargo.toml Cargo.lock crates web | tar -x -C "$stage"
digest=$(gcloud builds submit "$stage" "${flags[@]}" --tag "$image:web-$sha" \
  --machine-type=e2-highcpu-8 --suppress-logs --format='value(results.images[0].digest)')
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "Missing image digest" >&2; exit 1; }

require_main
gcloud run deploy "$service" "${flags[@]}" --image "$image@$digest" --no-traffic --tag "$tag" \
  --format='json(status.traffic)' > "$stage/revision.json"
candidate=$(jq -ce --arg tag "$tag" '.status.traffic[] | select(.tag == $tag)' "$stage/revision.json")
url=$(jq -er .url <<< "$candidate")
revision=$(jq -er .revisionName <<< "$candidate")
echo "Checking $revision at $url"
fetch() {
  curl --fail --silent --show-error --max-time 30 --retry 3 --retry-all-errors "$@"
}
# The public Cloud Run frontend returns 404 for /healthz. Check the live database through the app.
fetch "$url/rpc/stats.overview" --json '{}' | jq -e '.total_papers > 0 and .confirmed_high >= 0 and .confirmed_critical >= 0' >/dev/null
fetch "$url/" > "$stage/home"
grep -q 'og:site_name" content="Audit Science"' "$stage/home"
fetch "$url/favicon.svg" | grep -q '<svg'
fetch "$url/rpc/findings.list" --json '{"sort":"impact","page_size":50,"exclude_legacy_cell_lines":true}' \
  | jq -e '.items | length > 0 and (length == (unique_by(.paper_id) | length))' >/dev/null
if [[ -n "${WEB_SMOKE_TEST:-}" ]]; then
  "$WEB_SMOKE_TEST" "$url"
fi

# Never direct traffic to "latest". Another build may have finished during smoke tests.
latest=$(gcloud run services describe "$service" "${flags[@]}" --format='value(status.latestReadyRevisionName)')
[[ "$latest" == "$revision" ]] || { echo "Superseded by $latest" >&2; exit 1; }
require_main
gcloud run services update-traffic "$service" "${flags[@]}" --to-revisions="$revision=100" --remove-tags="$tag"
echo "Released $sha as $revision"
