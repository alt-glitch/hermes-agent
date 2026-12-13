#!/bin/sh
# Build the image from a committed revision of this checkout:
#   packaging/docker/build.sh [REF (default HEAD)] [TAG (default hermes-agent:local)] [docker build args...]
# `pm bundle` snapshots the repository with git, so the build context must be a real checkout: a
# shallow clone of REF in a temporary directory (a worktree's `.git` is only a pointer, and the
# working tree may hold uncommitted files that no published image would carry).
set -eu
ref=${1:-HEAD}
tag=${2:-hermes-agent:local}
[ $# -gt 0 ] && shift
[ $# -gt 0 ] && shift
top=$(git rev-parse --show-toplevel)
commit=$(git -C "$top" rev-parse --verify "$ref^{commit}")
context=$(mktemp -d "${TMPDIR:-/tmp}/hermes-image.XXXXXXXX")
trap 'rm -rf "$context"' EXIT INT TERM
git init -q "$context"
git -C "$context" fetch -q --depth 1 "file://$top" "$commit"
git -C "$context" checkout -q --detach FETCH_HEAD
for t in $(git -C "$top" tag --points-at "$commit"); do git -C "$context" tag "$t" FETCH_HEAD; done
docker build -f "$context/packaging/docker/Dockerfile" -t "$tag" --label "org.opencontainers.image.revision=$commit" "$@" "$context"
