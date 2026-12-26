# Common UMS — Linux qualification runbook (PERF-01, admission, recovery)

Source: `common-ums` `feature/refactoring` at `41785f0`. The PERF-01 launcher
corrections are in `204e663`. Package: this directory; see `MANIFEST.md`.

**Rules for every stage:**
- Disposable, dedicated host only: no operational databases, customer
  equipment, production WAL or production signing keys.
- Keep the 3 GiB available-memory floor: `linux/watchdog.sh` runs during
  every heavyweight stage.
- Production service limits, the reference workload and the pass criteria
  are not changed.
- Run stages strictly one after another, A → F. Do not start a stage while
  another stage's containers exist.
- Stop and report on any unexplained failure. Do not retry blindly, and do
  not raise timeouts to hide a failure.
- `qualify_production.ps1` and `qualify_recovery.ps1` create and remove only
  their own Compose projects (`common-ums-production-qual`,
  `common-ums-recovery`).
- Never run `docker system prune` or remove images or volumes you did not
  create.

Commands assume Ubuntu 22.04 or 24.04 x86-64, a user `qual` in the `docker`
group, and this package copied to `~/transfer`.

## 1. Environment preparation

```bash
# Base utilities
sudo apt-get update
sudo apt-get install -y ca-certificates curl git gnupg lsb-release tar coreutils gawk procps util-linux

# Docker Engine + Compose v2 (official Docker apt repository); skip if already installed
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker "$USER"   # then log out and back in

# PowerShell 7 (Microsoft package repository)
curl -fsSLo /tmp/packages-microsoft-prod.deb "https://packages.microsoft.com/config/ubuntu/$(. /etc/os-release && echo "$VERSION_ID")/packages-microsoft-prod.deb"
sudo dpkg -i /tmp/packages-microsoft-prod.deb
sudo apt-get update
sudo apt-get install -y powershell

# uv (installs the pinned Python 3.13 on first use)
curl -LsSf https://astral.sh/uv/install.sh | sh
source "$HOME/.local/bin/env" 2>/dev/null || export PATH="$HOME/.local/bin:$PATH"
```

Verification:

```bash
docker version && docker compose version     # Compose must report v2.x
docker run --rm hello-world                  # daemon reachable without sudo
pwsh -NoProfile -Command '$PSVersionTable.PSVersion'
uv --version && git --version && curl --version | head -1
```

## 2. Package and source verification

```bash
cd ~/transfer
sha256sum -c SHA256SUMS                       # every file must report OK
echo "7be659308ad62802639b9c8f56aff037ed06851f9de5435ff6ee46edb6b056a3  common-ums-feature-refactoring-41785f0.bundle" | sha256sum -c -
git bundle verify common-ums-feature-refactoring-41785f0.bundle
git clone -b feature/refactoring common-ums-feature-refactoring-41785f0.bundle ~/common-ums
cd ~/common-ums
test "$(git rev-parse HEAD)" = 41785f080748f3ca42d10ad0822be98109d88c0d && echo "revision OK"
git rev-parse --abbrev-ref HEAD               # feature/refactoring
git status --short                            # must print nothing
git rev-parse HEAD:scripts/qualify_production.ps1   # d1c0673873fc387be87f20635ea8d5c7f34c0f35
git remote remove origin                      # the bundle is not a remote to push to
chmod +x ~/transfer/linux/*.sh
mkdir -p ~/perf01
```

## 3. Images

```bash
docker pull ghcr.io/astral-sh/uv@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca
docker pull timescale/timescaledb:2.32.1-pg17
docker pull redis:7-alpine
docker pull nginx:1.27-alpine
docker image ls --digests | grep -E 'timescale|redis|nginx|astral' | tee ~/perf01/pulled-images.txt
```

`qualify_production.ps1` builds the application image itself
(`common-ums:qual-41785f0`, from `infrastructure/docker/Dockerfile.production`),
so no separate build is needed. To pre-build and record its ID:

```bash
cd ~/common-ums
docker build -f infrastructure/docker/Dockerfile.production -t common-ums:qual-41785f0 .
docker image inspect --format '{{.Id}}' common-ums:qual-41785f0 | tee ~/perf01/candidate-image-id.txt
```

## 4. Per-stage procedure

Use this for every stage below. Replace `<stage>` and `<launcher command>`.

```bash
cd ~/common-ums
~/transfer/linux/preflight.sh perf01 | tee ~/perf01/preflight-<stage>.txt   # use 'smoke', 'admission' or 'recovery' for those stages
#   do not continue if it exits non-zero
nohup ~/transfer/linux/watchdog.sh ~/perf01/watchdog-<stage>.log >/dev/null 2>&1 &
WATCHDOG=$!
<launcher command> 2>&1 | tee ~/perf01/<stage>.log
echo "launcher exit ${PIPESTATUS[0]}" | tee -a ~/perf01/<stage>.log
kill "$WATCHDOG"; grep -E 'FLOOR|ERROR' ~/perf01/watchdog-<stage>.log    # must print nothing
# Cleanup checks (the launcher tears down its own project):
docker ps -a --format '{{.Names}}' | grep -E '^common-ums-(production-qual|recovery)' || echo "no stage containers left"
ls -d /tmp/common-ums-production-work.* 2>/dev/null || echo "synthetic-secret work directory removed"
```

If the watchdog logged `FLOOR`, the stage is void. Record it, do not repeat it
on the same host state, and report it.

## 5. Stages

### Stage A — Linux environment and 50-device smoke (smoke qualification only)

```bash
pwsh ./scripts/qualify_production.ps1 -MultiController -BenchmarkDevices 50 -BenchmarkSweeps 3 -EvidenceDirectory ~/perf01/A-smoke50
```

Check:
- `production.json`: TLS 1.3 200, TLS 1.1 refused, HSTS, ready 200,
  `workers_responding` 4, both schema gates refused.
- `https-benchmark.json`, under `devices_50`:
  - `gunicorn` = 4 workers, 2 threads;
  - `sampler` summary present, with `gunicorn_workers.count_max` 4,
    database and Redis figures, probe percentiles and
    `report_during_ingestion`.
- `sampler-50.jsonl` and `sampler-50-summary.json` exist.
- The cleanup checks in section 4 pass.

This exercises Linux launcher compatibility and the live sampler. It is not
PERF-01 evidence.

### Stage B — PERF-01, production default (4 workers × 2 threads)

```bash
pwsh ./scripts/qualify_production.ps1 -MultiController -BenchmarkDevices 500 -BenchmarkSweeps 20 -EvidenceDirectory ~/perf01/B-w4t2
```

Workload, fixed by the scripts:
- 500 devices; 5 collectors × 100 devices, each independently authenticated;
- 80 observations per device; 30 s fixed cadence;
- 40,000 observations per sweep, about 1,333.33 observations/s;
- 20 sweeps (10 minutes);
- production memory limits (the 500-device run omits the workstation
  overrides);
- verified HTTPS through the production proxy.

The ingestion limits are the documented reference-run values from
`EDGE_INTEGRATION_CONTRACT.md`: 60 requests/min, 24,000 collector
observations/min, 120,000 tenant observations/min, concurrency 2.

Pass criteria (existing, unchanged):
- no `backlog_limit` line;
- in every sweep, `missed_intervals_so_far` 0 and `seconds` ≤ 30;
- in every sweep, `successful_requests` = all, `failed_requests` 0,
  `http_429` 0, `http_503` 0 and `other_errors` empty;
- `inserted` 40,000 per sweep, with `offered` 40,000 and
  `offered_per_second` 1,333.33;
- replay: `matched_receipts` = `duplicate_only_batches` = batch count;
- the private report after the load succeeds;
- launcher exit 0 and teardown 0.

### Stage C — Comparison, 4 workers × 5 threads

```bash
pwsh ./scripts/qualify_production.ps1 -MultiController -BenchmarkDevices 500 -BenchmarkSweeps 20 -WebConcurrency 4 -GunicornThreads 5 -EvidenceDirectory ~/perf01/C-w4t5
```

Compare B and C from `https-benchmark.json` (per sweep) and
`sampler-500-summary.json`:
- throughput: offered, accepted (`inserted`) and persisted (`database`
  before and after);
- acknowledgment p50, p95 and p99; missed intervals;
- 429, 503 and other errors; backlog;
- container and per-worker CPU and memory;
- database connections and lock waits;
- Redis memory and ops/s;
- WAL generated; database and index growth;
- scoped-read probe latency; report-during-ingestion time.

Decision rule (HANDOFF step 8, fixed before any results): keep 4 × 2 unless
B fails a criterion that C passes, or B's probe p95 or report time is
materially worse with no offsetting memory or connection cost in C. The
production default is changed only with owner approval.

### Stage D — Sustained load and backpressure (what the existing harness supports)

- **Sustained at the reference rate.** The launcher supports at most 20
  sweeps (10 minutes) per run and rebuilds the stack on every run. Stage B
  is therefore the longest continuous reference-rate run available.
  `PRODUCTION_DEPLOYMENT.md` defines a longer soak as "repeat bounded runs
  for the agreed duration", and no duration has been agreed. A longer soak
  needs an owner decision on its duration and, for one continuous run, a
  harness extension. It is **not** represented by B or C.
- **Fixed cadence, durable replay, duplicate prevention, receipts:** covered
  by B's per-sweep and replay criteria.
- **Backpressure, retry and recovery after overload, no unauthorized
  persistence:** covered by Stage E's admission scenarios (429/503 with
  Retry-After, lease expiry, Redis outage and recovery, wrong-token and
  foreign-assignment refusal). Those run at 50 devices and deliberately
  small limits. A 500-device overload scenario does not exist in the
  harness.

### Stage E — Linux cross-Gunicorn admission

```bash
pwsh ./scripts/qualify_production.ps1 -MultiController -BenchmarkDevices 50 -Admission -EvidenceDirectory ~/perf01/E-admission
```

Pass:
- `edge-admission.json`: `passed` true, with all 7 scenarios
  (`request_rate`, `observation_rate`, `tenant_quota`,
  `leases_and_commit_boundary`, `worker_termination`, `redis_outage`,
  `unauthorized`);
- `processes` lists several real worker PIDs.

Admission mode always runs 4 workers × 5 threads with small limits
(12/600/1000/4). That is harness configuration, not production.

### Stage F — Extended recovery

```bash
pwsh ./scripts/qualify_recovery.ps1 -EvidenceDirectory ~/perf01/F-recovery
```

Pass:
- `verify_pitr.json` and `verify_logical.json`: `mismatched` empty and
  `sequences_behind` empty;
- the snapshot keys `schema:constraints`, `schema:indexes` and
  `schema:invalid_indexes` match, with invalid indexes 0;
- the post-target telemetry rows are excluded;
- report artifacts identical;
- the post-restore tenant was created.

Record:
- `timings.json` (PITR RTO and logical restore);
- the archiver figures in `mark_target.json`;
- database sizes.

This is isolated synthetic data. Production-sized disaster recovery stays a
separate operational qualification.

## 6. Evidence return

```bash
cd ~/common-ums && git status --short          # must be empty unless corrections were committed
~/transfer/linux/collect-evidence.sh ~/perf01 ~/common-ums
# -> ~/perf01.tar.gz and ~/perf01.tar.gz.sha256 ; exit 3 means a possible secret was found: review, remove, rerun
```

If application or harness corrections are committed on the host, make
scoped local commits on `feature/refactoring`. Never push. Then:

```bash
git bundle create ~/common-ums-return.bundle 41785f0..feature/refactoring
git bundle verify ~/common-ums-return.bundle && sha256sum ~/common-ums-return.bundle
```

Return `perf01.tar.gz`, its `.sha256`, and any return bundle with its
checksum to the workstation. There, the evidence goes under
`Desktop/ums/qualification-evidence/<date>-linux-<commit>/`.

## 7. Safe cleanup on the host (after the evidence is returned)

```bash
docker ps -a --format '{{.Names}}' | grep -E '^common-ums-' || echo "none"   # expect none
docker volume ls --format '{{.Name}}' | grep -E '^common-ums-(production-qual|recovery)' || echo "none"
# Remove only images this procedure created, if the host is to be reused:
docker image rm common-ums:qual-41785f0 2>/dev/null || true
```
