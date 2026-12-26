#!/usr/bin/env bash
# Pull the qualification images by the digests recorded in
# infrastructure/qualification/image-lock.json, tag them with the tags the
# Compose files use (the launchers never pull, so Compose runs these bytes),
# and verify each tag resolves to the locked digest.
# Usage: pull-locked-images.sh <common-ums checkout> <output file>
# Exit 0 = all verified, 4 = a digest is unavailable or a tag does not match.
set -euo pipefail
repo=${1:?checkout path}; out=${2:?output file}
lock="$repo/infrastructure/qualification/image-lock.json"
test -f "$lock" || { echo "missing $lock" >&2; exit 4; }
arch=$(docker info --format '{{.Architecture}}')
case "$arch" in x86_64|amd64) ;; *) echo "host architecture $arch: only linux/amd64 was verified; requalification required" >&2; exit 4 ;; esac
pairs='timescale/timescaledb:2.32.1-pg17=sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c
redis:7-alpine=sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe
nginx:1.27-alpine=sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10
eclipse-mosquitto:2.0=sha256:6a332cc7a8dbe011cbc076180cbb76b37c6f0f55809682ea08e7980ef0112ad9
ghcr.io/astral-sh/uv=sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca'
status=0
: > "$out"
while IFS='=' read -r ref digest; do
  grep -q "$digest" "$lock" || { echo "MISMATCH $ref: $digest not in $lock" | tee -a "$out"; status=4; continue; }
  repo_name=${ref%:*}; [ "$ref" = ghcr.io/astral-sh/uv ] && repo_name=$ref
  if ! docker pull -q "$repo_name@$digest" >/dev/null; then
    echo "UNAVAILABLE $repo_name@$digest" | tee -a "$out"; status=4; continue
  fi
  if [ "$ref" != ghcr.io/astral-sh/uv ]; then docker tag "$repo_name@$digest" "$ref"; fi
  check=$ref; [ "$ref" = ghcr.io/astral-sh/uv ] && check="$repo_name@$digest"
  if docker image inspect --format '{{join .RepoDigests " "}}' "$check" | tr ' ' '\n' | grep -qx "$repo_name@$digest"; then
    echo "OK $ref $digest $(docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}}' "$check")" | tee -a "$out"
  else
    echo "MISMATCH $ref does not resolve to $digest" | tee -a "$out"; status=4
  fi
done <<< "$pairs"
exit $status
