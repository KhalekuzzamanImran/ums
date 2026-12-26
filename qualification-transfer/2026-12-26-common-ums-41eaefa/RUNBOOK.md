# Common UMS — Linux qualification runbook v3 (PERF-01, admission, recovery)

Source: `common-ums` `feature/refactoring` at `41eaefa`. Harness history:
- `204e663`: PERF-01 launcher corrections;
- `3fcfd4b`: continuous sustained, overload and recovery profiles;
- `1030cce`: backpressure attribution and the infrastructure-failure gate.

Package: this directory; see `MANIFEST.md`. This is the frozen qualification
candidate. It replaces the dc963d3 and 41785f0 runbooks, which are kept
unchanged.

Changes from v2:
- The Stage D criteria are owner-approved and mandatory.
- Only 429s attributable to the admission quota count as backpressure, and
  any 503 in stages A–D is unexpected.
- Every multi-controller run records infrastructure evidence and fails on
  container, worker, database, Redis or proxy failures, or on missing
  evidence.

## 0. Host resources and time

| Item | Requirement |
| --- | --- |
| Architecture | x86-64 (the only verified image platform) |
| Memory | ≥ 16 GiB installed. Preflight requires ≥ 8 GiB available for perf01 and ≥ 6 GiB for smoke, admission and recovery. The production limits sum to about 8.8 GiB (db 4g, redis 512m, api 1g, 4 workers × 768m, beat 256m), and the 3 GiB floor stays free |
| CPU | ≥ 4 cores (preflight gate); 8 recommended so the load client does not compete with the stack |
| Disk | ≥ 40 GB free (preflight gate). Stage D persists 4,000,000 telemetry rows plus WAL; estimate 3–6 GB |
| Network | Outbound to Docker Hub, ghcr.io, the Docker, Microsoft and astral apt/installer sources during preparation only. No access to customer networks |

| Stage | Estimated wall time |
| --- | --- |
| A smoke | 15–20 min |
| B and C | 25–35 min each (setup, 10 min load, replay, report) |
| D | 65–85 min (setup about 10 min, 30 min normal, 5 min overload, ≥ 10 min recovery, drain ≤ 10 min, replay) |
| E admission | about 12 min (692 s on the workstation) |
| F recovery | 3–5 min |
| Total, run one after another | about 3–3.5 h |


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
echo "c219618a8f94eabc9c618ec1c3afa3c438fa428eab35908ae7485aebe810dee0  common-ums-feature-refactoring-41eaefa.bundle" | sha256sum -c -
git bundle verify common-ums-feature-refactoring-41eaefa.bundle
git clone -b feature/refactoring common-ums-feature-refactoring-41eaefa.bundle ~/common-ums
cd ~/common-ums
test "$(git rev-parse HEAD)" = 41eaefaba1adb2b9308ca33508e03f1cbc4cb99c && echo "revision OK"
git rev-parse --abbrev-ref HEAD               # feature/refactoring
git status --short                            # must print nothing
git rev-parse HEAD:scripts/qualify_production.ps1               # 25a2facbdd98771e5f61befea436ef0a064053cf
git rev-parse HEAD:scripts/benchmark_multicontroller_https.py   # 185e765e8edcf52ba52862f10dc3cbad95b76c43
git rev-parse HEAD:scripts/perf01_infrastructure.py             # 2128a5383c88e130207bb6b10efb3e4ba73d2c14
git rev-parse HEAD:infrastructure/qualification/image-lock.json # 1c0a4aac3419c5d16da9429a0cca17800e01705a
git remote remove origin                      # the bundle is not a remote to push to
chmod +x ~/transfer/linux/*.sh
mkdir -p ~/perf01

# Harness unit tests on the host (no database or Docker needed)
uv sync --locked
PYTHONPATH=backend uv run --locked pytest backend/tests/test_perf01_harness.py backend/tests/test_perf01_attribution.py -o addopts="" -p no:cacheprovider -q 2>&1 | tee ~/perf01/harness-unit-tests.txt
#   expect: 75 passed (the simulations are timing-based; a host suspend during them can fail one, so rerun once and record both)
```

## 3. Images

```bash
cd ~/common-ums
~/transfer/linux/pull-locked-images.sh ~/common-ums ~/perf01/locked-images.txt
echo "image lock exit $?"     # must be 0; every line starts with OK
```

Exit 4 means one of three things:
- a locked digest could not be pulled;
- a tag resolved to a different image;
- the host is not x86-64.

Stop and report it. Do not substitute newer tags: that needs owner
approval and requalification.

`qualify_production.ps1` builds the application image itself
(`common-ums:qual-41eaefa`, from `infrastructure/docker/Dockerfile.production`,
whose base is pinned by digest). The launcher never pulls, so Compose uses
the locked images tagged above. To pre-build and record the application
image ID:

```bash
cd ~/common-ums
docker build -f infrastructure/docker/Dockerfile.production -t common-ums:qual-41eaefa .
docker image inspect --format '{{.Id}}' common-ums:qual-41eaefa | tee ~/perf01/candidate-image-id.txt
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

For every multi-controller stage (A–D) the launcher also writes:
- `infrastructure-<devices>.json`: verdict, failures, missing evidence,
  container states before and after, events canaries, log findings and
  worker PIDs;
- `infrastructure-<devices>/`: sanitized api, db, redis and proxy logs and
  the docker events stream;
- `attempts-<devices>.jsonl`: every non-accepted delivery attempt with its
  attribution class, phase, batch id, times and Retry-After. No bodies or
  tokens are stored.

Two launcher failures mean the stage did not qualify:
- "Infrastructure failure during the load window";
- "Infrastructure evidence is incomplete" (fail closed).

Keep the evidence and investigate. A harness defect is corrected and the
affected stage rerun; an application defect is corrected and the affected
regression and qualification tests rerun. Never rerun a failed stage
unchanged to obtain a pass.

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
  - `profile` is `Fixed`;
  - the `sampler` summary is present, with `gunicorn_workers.count_max` 4,
    database and Redis figures, probe percentiles, and
    `reports_during_ingestion`: one entry, `state` SUCCEEDED, timed after
    load started;
  - `reconciliation.matches` is true: database rows gained = receipts
    inserted = 12,000 (50 devices × 80 × 3 sweeps), and the wrong-token batch has 0 receipts;
  - `infrastructure.passed` is true, with `events_canaries` holding two
    entries, `missing_evidence` empty and worker `distinct_pids` 4.
- In the final benchmark line, `attribution` contains only `accepted`.
- The last line of the benchmark output has `"passed": true` and
  `reconciliation.reconciled` true.
- `sampler-50.jsonl`, `sampler-50-summary.json` and `timeline-50.json`
  exist.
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

Also recorded by the harness (`3fcfd4b`):
- `phase_summary` normal: acknowledgment and request p50, p95 and p99;
  maximum backlog;
- the final line: `reconciliation` (offered unique 800,000 = persisted)
  and `passed` true;
- `https-benchmark.json` `devices_500.reconciliation.matches` true.

A false `matches` makes the launcher fail.

Attribution and infrastructure, also gating: the final `attribution`
contains only `accepted`, since no 429, 503 or transport error is allowed
at the reference rate, and `infrastructure-500.json` has `passed` true.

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

### Gunicorn configuration decision (after B and C)

The production default stays 4 workers × 2 threads. Compare B and C on
equivalent workloads and report the measurements and a recommendation to the
owner. The default changes only with owner approval. If a different
configuration is approved, rerun Stage D with
`-WebConcurrency <w> -GunicornThreads <t>` added, and that run must pass.

### Stage D — Continuous sustained load, 2× overload and recovery (one run, one stack)

```bash
pwsh ./scripts/qualify_production.ps1 -MultiController -BenchmarkDevices 500 -BenchmarkSweeps 60 -BenchmarkProfile Overload -OverloadMinutes 5 -RecoveryMinutes 10 -DrainLimitMinutes 10 -EvidenceDirectory ~/perf01/D-sustained-overload
```

Production default 4 workers × 2 threads. Production memory limits. The
reference-run limits are not changed. A single client process drives three
phases without a restart, so database, Redis, collector identities, receipts
and the backlog carry across phases:

| Phase | Ticks | Offered | Rate |
| --- | --- | --- | --- |
| normal (the 30-minute continuous sustained run) | 60 × 30 s | 2,400,000 | 1,333.33/s |
| overload: distinct sweeps every 15 s from the same 500 devices and 5 collectors; no duplicate observations | 20 × 15 s | 800,000 | 2,666.67/s |
| recovery (≥ 10 min) | 20 × 30 s | 800,000 | 1,333.33/s |
| drain after the last tick | bounded at 10 min | — | — |

The total offered is 4,000,000 unique observations. Ticks keep their
scheduled times: a late tick is counted as missed and never shifts later
ticks.

Expected behaviour at the reference-run limits. During overload each
collector offers 32,000 observations/min against 24,000, and the tenant
offers 160,000/min against 120,000. Admission therefore answers 429 with
Retry-After until the next minute window. The client retries the same batch
(same `batch_id`, same timestamps) after Retry-After; a 503 or transport
error is retried the same way. The backlog drains during recovery through
the headroom of about 8,000 per collector per minute (theoretical estimate,
about 5 minutes).

Pass criteria, approved by the owner on 2026-12-20 and mandatory. The
harness and launcher enforce them; any failure makes the launcher exit
non-zero.
- **Normal phase, existing thresholds unchanged:**
  - no `backlog_limit`;
  - missed intervals 0;
  - 429, 503, refused and unexpected all 0;
  - every sweep `inserted` 40,000 and `seconds` ≤ 30.
- **Full workload:** 500 devices; overload offers 2,666.67/s (800,000
  distinct observations).
- **Backpressure attributable to admission:** overload
  `admission_quota_429` ≥ 1. A 429 counts only when its Retry-After points
  at the end of the admission minute in which it was decided, and the
  volume already admitted that minute reached a configured limit (60
  requests, 24,000 per collector, 120,000 per tenant).
  - `admission_concurrency` (Retry-After 1 after an abandoned attempt) is
    expected but does not count.
  - `throttle_unattributed` and `malformed_429` are unexpected.
- **No 503 counts as backpressure.** `EdgeAdmissionUnavailable` also covers
  Redis, database (`OperationalError`, statement budget) and lease failures,
  so every 503 in this stage is unexpected:
  - `admission_unavailable_unapproved`;
  - `proxy_or_unknown_503`;
  - `unattributed_503:missing_response_evidence`.
- **Overload and recovery:** `unexpected` empty and `refused_batches` 0.
- **Drain:** recovery `drain_seconds` not null, meaning the backlog cleared
  within the recovery phase plus the 10-minute drain.
- **Reconciliation:**
  - `pending` 0, `rejected_in_receipts` 0, `duplicates_in_receipts` 0 and
    `reconciled` true;
  - database rows gained = receipts inserted = 4,000,000. Unique
    constraints on (`observed_at`, `event_key`) rule out duplicate rows;
  - a replayed receipt is not an insertion, and duplicate submissions are
    recorded separately (`replay.duplicate_submissions_observations`).
- **Replay:** identical receipts, and fresh-id copies are duplicate-only.
- **Authorization:** the wrong-token batch is refused (401/403) and has no
  receipt.
- **Infrastructure:** `infrastructure-500.json` `passed` true. No container
  lifecycle event, OOM kill, restart, health loss, Gunicorn worker exit or
  replacement, database, Redis or proxy failure signature, or failed
  readiness, and no missing evidence. The 3 GiB watchdog logs no `FLOOR`.
- The private report succeeds, and teardown is 0.
- **Reported, not gating:** missed intervals and acknowledgment latency
  during overload and recovery.

Evidence to read:
- benchmark output (`https-benchmark.json` → `devices_500.samples`): one
  line per tick tagged with `phase`, three `phase_summary` lines, `replay`,
  `unauthorized`, and the final `reconciliation`, `failures` and `passed`;
- `devices_500.reconciliation`;
- `sampler-500-summary.json` → `phases[]`: per-phase container, worker,
  database (connections, lock waits, WAL generated, growth), Redis and
  probe figures, with reports submitted at mid-normal, inside overload and
  inside recovery;
- `timeline-500.json` (phase windows, wall clock);
- `attempts-500.jsonl` (every non-accepted attempt and its class);
- `infrastructure-500.json` and `infrastructure-500/` (container states,
  events, sanitized logs).

Scope and limits:
- The client is synthetic and holds unacknowledged batches in memory. This
  stage qualifies server-side admission, backpressure, idempotent retry and
  the absence of loss or duplication under overload.
- It does **not** qualify the independent edge collector's durable buffer
  across restarts or power loss. That is EDGE-C07, qualified separately as
  an accelerated test.
- This is an engineering qualification, not an operational soak. A 24-hour
  run (`-BenchmarkSweeps 2880`, Fixed profile) is supported by the harness
  but is **not authorized**. Do not run it without separate owner approval.

If the normal phase aborts with `backlog_limit`, the stage fails under the
existing criteria. Record it; do not rerun with changed limits.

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
(12/600/1000/4). That is harness configuration, not production. Its
worker-termination and Redis-outage scenarios are deliberately induced,
expected faults. They are judged by `edge-admission.json` and do not pass
through the infrastructure gate of stages A–D.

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

### Final regression on the host (after F)

```bash
cd ~/common-ums
pwsh ./scripts/qualify_common_ums.ps1 -Stage postgres 2>&1 | tee ~/perf01/G-regression-postgres.log
```

This is the ordinary PostgreSQL regression of record, and coverage must stay
≥ 85%. The launcher has been qualified on the Windows workstation only. If it
fails on Linux for a portability reason, record that as a harness defect and
report it; do not substitute a different command silently.

## 6. Evidence return

```bash
cd ~/common-ums && git status --short          # must be empty unless corrections were committed
~/transfer/linux/collect-evidence.sh ~/perf01 ~/common-ums
# -> ~/perf01.tar.gz and ~/perf01.tar.gz.sha256 ; exit 3 means a possible secret was found: review, remove, rerun
```

If application or harness corrections are committed on the host, make
scoped local commits on `feature/refactoring`. Never push. Then:

```bash
git bundle create ~/common-ums-return.bundle 41eaefa..feature/refactoring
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
docker image rm common-ums:qual-41eaefa 2>/dev/null || true
```
