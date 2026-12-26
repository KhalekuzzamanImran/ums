#!/usr/bin/env bash
# Common UMS qualification memory watchdog (Linux). Every 3 s it logs MemAvailable.
# If MemAvailable falls below the 3 GiB floor, it stops (does not remove) the
# running containers of the disposable qualification projects only, then exits 2.
# Usage: watchdog.sh <log-file>
# Environment: FLOOR_GIB (default 3); DRY_RUN=1 logs instead of stopping;
# MEMINFO (default /proc/meminfo) only for testing the watchdog itself.
set -u
log="${1:?log file required}"
floor_kib=$(( ${FLOOR_GIB:-3} * 1048576 ))
projects='^common-ums-(production-qual|recovery|qualification)'
echo "$(date -Is) watchdog start floor ${FLOOR_GIB:-3} GiB pid $$" >> "$log"
while true; do
  avail=$(awk '/^MemAvailable:/{print $2}' "${MEMINFO:-/proc/meminfo}")
  if ! [[ "$avail" =~ ^[0-9]+$ ]]; then
    # Fail closed: a watchdog that cannot read memory must not appear to protect the run.
    echo "$(date -Is) ERROR cannot read MemAvailable; watchdog exiting" >> "$log"
    echo "watchdog: cannot read MemAvailable from ${MEMINFO:-/proc/meminfo}" >&2
    exit 3
  fi
  echo "$(date -Is) available $((avail/1024)) MiB" >> "$log"
  if [ "$avail" -lt "$floor_kib" ]; then
    echo "$(date -Is) FLOOR breach: available $((avail/1024)) MiB" >> "$log"
    ids=$(docker ps --format '{{.ID}} {{.Label "com.docker.compose.project"}}' | awk -v p="$projects" '$2 ~ p {print $1}')
    echo "$(date -Is) stopping: ${ids:-none}" >> "$log"
    if [ -z "${DRY_RUN:-}" ] && [ -n "$ids" ]; then docker stop $ids >> "$log" 2>&1; fi
    exit 2
  fi
  sleep 3
done
