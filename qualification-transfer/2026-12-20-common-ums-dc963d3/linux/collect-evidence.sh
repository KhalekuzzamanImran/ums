#!/usr/bin/env bash
# Package Common UMS Linux qualification evidence for return to the workstation.
# Usage: collect-evidence.sh <evidence-root> <repository-checkout>
# Writes <evidence-root>/host/*, refuses to package if a secret pattern is found,
# then creates <evidence-root>.tar.gz and <evidence-root>.tar.gz.sha256 beside it.
set -euo pipefail
root="$(cd "${1:?evidence root required}" && pwd)"
repo="$(cd "${2:?repository checkout required}" && pwd)"
mkdir -p "$root/host"
set +e
{
  date -Is
  [ -r /etc/os-release ] && cat /etc/os-release
  uname -a
  lscpu
  free -m
  df -h "$HOME" "$(docker info --format '{{.DockerRootDir}}')"
  docker version
  docker compose version
  docker info --format 'cgroup {{.CgroupVersion}}; CPUs {{.NCPU}}; memory {{.MemTotal}}; storage {{.Driver}}'
  pwsh -NoProfile -Command '$PSVersionTable.PSVersion.ToString()'
  uv --version
} > "$root/host/host-info.txt" 2>&1
set -e
{
  echo "HEAD $(git -C "$repo" rev-parse HEAD)"
  echo "branch $(git -C "$repo" rev-parse --abbrev-ref HEAD)"
  echo "status:"; git -C "$repo" status --short
  git -C "$repo" log --oneline -5
} > "$root/host/source.txt"
docker image ls --digests --format '{{.Repository}}:{{.Tag}} {{.Digest}} {{.ID}}' \
  | grep -E 'common-ums|timescale|redis|nginx|astral-sh/uv' > "$root/host/images.txt" || true
for image in timescale/timescaledb:2.32.1-pg17 redis:7-alpine nginx:1.27-alpine; do
  printf '%s %s\n' "$image" "$(docker image inspect --format '{{join .RepoDigests ","}} {{.Id}}' "$image" 2>/dev/null)"
done > "$root/host/pinned-image-digests.txt"
# Refuse to package anything that looks like a credential.
hits=$(grep -r -l -I -E 'BEGIN [A-Z ]*PRIVATE KEY|POSTGRES_PASSWORD=|REDIS_PASSWORD=|DJANGO_SECRET_KEY=|CREDENTIAL_ENCRYPTION_KEYS=|"token" *: *"[^"]{16,}"|Authorization: (Bearer|Edge) [A-Za-z0-9]' "$root" || true)
if [ -n "$hits" ]; then
  echo "Possible secrets found; nothing was packaged. Review and remove them:" >&2
  echo "$hits" >&2
  exit 3
fi
archive="$root.tar.gz"
tar -C "$(dirname "$root")" -czf "$archive" "$(basename "$root")"
( cd "$(dirname "$archive")" && sha256sum "$(basename "$archive")" > "$(basename "$archive").sha256" )
cat "$archive.sha256"
