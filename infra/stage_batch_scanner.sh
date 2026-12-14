#!/usr/bin/env bash
# Build identical, isolated scanner sources for local tests and Cloud Build.
set -euo pipefail
cd "$(dirname "$0")/.."
stage=${1:?provide a staging directory}
mkdir -p "$stage"
cp Cargo.toml Cargo.lock "$stage/"
sed -i '/"crates\/core",/d; /"crates\/api",/d' "$stage/Cargo.toml"
cp --parents crates/scanners/Cargo.toml crates/scanners/src/*.rs "$stage/"
patch --batch --fuzz=0 --no-backup-if-mismatch -d "$stage" -p1 < infra/batch_scanner.patch
