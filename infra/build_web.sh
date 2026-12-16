#!/usr/bin/env bash
# Called in the Docker builder with a clean checkout at /workspace.
set -euo pipefail
registry=${1:?registry}
sha=${2:?commit}
[[ "$sha" =~ ^[0-9a-f]{40}$ ]]
export DOCKER_BUILDKIT=1

# Hash names and contents, including added and removed files. Expire base
# images weekly, even when neither the toolchain nor the lockfiles change.
key() {
  { date -u +%G-%V; find Dockerfile .dockerignore "$@" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum; } |
    sha256sum | cut -d' ' -f1
}
cache() {
  local target=$1 image=$2
  if docker pull "$image"; then
    echo "Reusing $target"
  else
    docker build --target "$target" -t "$image" .
    docker push "$image"
  fi
}

api="$registry/runtime:$(key Cargo.toml Cargo.lock crates/core crates/api crates/scanners/Cargo.toml)"
deps="$registry/deps:$(key web/package.json web/pnpm-lock.yaml)"
cache runtime "$api"
cache deps "$deps"
image="$registry/site:$sha"
docker build --build-arg API_IMAGE="$api" --build-arg WEB_DEPS="$deps" -t "$image" .
docker push "$image"
docker inspect --format='{{index .RepoDigests 0}}' "$image" > release-image
