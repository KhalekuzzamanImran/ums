#!/usr/bin/env bash
# Common UMS PERF-01 host preflight. Read-only: prints host facts and checks the
# documented minimums. Exit 0 = all minimums met, 1 = a minimum failed.
# Usage: preflight.sh [stage]   stage: perf01 (default) | smoke | admission | recovery
set -u
stage="${1:-perf01}"
fail=0
check() { # check <ok:0|1> <message>
  if [ "$1" -eq 0 ]; then echo "PASS  $2"; else echo "FAIL  $2"; fail=1; fi
}
echo "== Host"
date -Is
[ -r /etc/os-release ] && . /etc/os-release && echo "OS: ${PRETTY_NAME:-unknown}"
echo "Kernel: $(uname -srm)"
echo "CPU: $(nproc) logical; $(lscpu 2>/dev/null | awk -F: '/Model name/{gsub(/^ +/,"",$2);print $2;exit}')"
mem_total_kib=$(awk '/^MemTotal:/{print $2}' /proc/meminfo)
mem_avail_kib=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)
mem_total_kib=${mem_total_kib:-0}
mem_avail_kib=${mem_avail_kib:-0}   # missing MemAvailable fails the memory check below
echo "Memory: total $((mem_total_kib/1024)) MiB, available $((mem_avail_kib/1024)) MiB"
echo "Swap: $(awk '/^SwapTotal:/{print int($2/1024)" MiB"}' /proc/meminfo)"
echo "== Tools"
for tool in docker git curl pwsh uv sha256sum tar awk; do
  if command -v "$tool" >/dev/null 2>&1; then echo "found $tool: $(command -v "$tool")"; else echo "MISSING $tool"; fail=1; fi
done
docker version --format 'Docker client {{.Client.Version}}, server {{.Server.Version}}' 2>&1 | head -1
docker compose version 2>&1 | head -1
pwsh -NoProfile -Command '$PSVersionTable.PSVersion.ToString()' 2>&1 | sed 's/^/PowerShell /' | head -1
uv --version 2>&1 | head -1
git --version
echo "== Docker"
docker info --format 'Docker root {{.DockerRootDir}}; cgroup {{.CgroupVersion}}; CPUs {{.NCPU}}; memory {{.MemTotal}}' 2>&1 | head -1
docker compose version --short 2>/dev/null | grep -q '^2\.' ; check $? "Docker Compose v2"
docker ps -q >/dev/null 2>&1; check $? "Docker daemon reachable without sudo"
others=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -v -E '^common-ums-' | wc -l)
echo "Other running containers: $others"
[ "$others" -eq 0 ]; check $? "No unrelated containers running (dedicated host)"
root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)
disk_kib=$(df -Pk "$root" 2>/dev/null | awk 'NR==2{print $4}')
home_kib=$(df -Pk "$HOME" | awk 'NR==2{print $4}')
echo "Disk free: docker root ${root} $((${disk_kib:-0}/1048576)) GiB; home $((home_kib/1048576)) GiB"
echo "== Minimums for stage: $stage"
nproc_count=$(nproc)
[ "$nproc_count" -ge 4 ]; check $? "At least 4 logical CPUs (8 recommended): $nproc_count"
[ "${disk_kib:-0}" -ge $((40*1048576)) ]; check $? "At least 40 GB free under the Docker root"
case "$stage" in
  perf01)   need_gib=8 ;;   # owner target 7-8 GiB free before PERF-01; production limits sum to about 8.8 GiB
  smoke|admission|recovery) need_gib=6 ;;
  *) echo "unknown stage $stage"; exit 1 ;;
esac
[ "$mem_avail_kib" -ge $((need_gib*1048576)) ]; check $? "At least ${need_gib} GiB available before ${stage} (3 GiB runtime floor kept by watchdog.sh)"
[ "$mem_total_kib" -ge $((15*1048576)) ]; check $? "At least 16 GiB installed (32 GiB recommended)"
exit $fail
