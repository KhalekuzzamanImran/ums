# Production deployment runbook (Linux Docker host)

**Status:** disposable stack qualification passed for the `78354d2`
application source. See [production evidence](evidence/production-78354d2.json).
`scripts/qualify_production.ps1` automates disposable qualification in the
`common-ums-production-qual` project, with synthetic secrets, a self-signed
certificate and loopback ports 58443/58080. It covers:
- image build, non-root UID 10001 and Gunicorn as PID 1;
- the schema gate on an empty database and on a reversed migration;
- explicit migration and `configure_timescale`;
- the TLS proxy (TLS 1.3 accepted, 1.1 refused, HSTS, HTTP redirect),
  readiness and version;
- JWT login and onboarding through HTTPS;
- every worker group answering `inspect ping`, and the collector worker
  registering the poll tasks;
- Beat dispatch;
- no host ports for PostgreSQL or Redis, and an internal `data` network;
- memory limits, JSON logs, private report storage, and no secrets in the
  image history;
- the backup profile, a database restart, and graceful stop and restart;
- a distinct application rollback with `-RollbackImage`. The run verified
  the API and proxy against the `72c9a2e` image and again against
  `78354d2`. Schema compatibility, running image identity, HTTPS readiness
  and tenant persistence were checked in both directions.

The production backup profile completed with a TimescaleDB
continuous-aggregate warning. Production archive and restore acceptance
still depends on storage selection and representative recovery evidence.

## Components

| File | Purpose |
| --- | --- |
| `infrastructure/docker/Dockerfile.production` | Locked dependencies (`uv sync --locked --no-dev`) on the pinned uv/Python image. Non-root user `ums` (10001), collected static files, Gunicorn |
| `infrastructure/production/compose.production.yml` | Database (TimescaleDB 2.32.1-pg17), password-protected Redis, schema gate, API, four worker groups, Beat, TLS proxy, plus explicit `migrate` and `backup` profiles |
| `infrastructure/production/nginx.conf` | TLS 1.2/1.3 termination, HSTS, static files, `X-Forwarded-Proto` for Django's SSL redirect |
| `infrastructure/production/ums.env.example` | Owner-managed environment template. Real values stay outside the repository with mode 600 |

## Network isolation

The `data` network is internal: PostgreSQL and Redis publish no ports and
have no egress. The API joins `data` and `edge`. Only the proxy publishes
ports 80 and 443. Only `collector-worker` (field devices) and
`operations-worker` (approved notification providers, when enabled) have an
egress network.

## Install

1. Build and push the image from a reviewed commit:
   `docker build -f infrastructure/docker/Dockerfile.production -t <registry>/common-ums:<release> .`
2. Create `/etc/ums/ums.env` from the template. Generate every secret,
   including the Fernet keys and the Django secret, and place the TLS
   certificate and key in `UMS_TLS_DIRECTORY`.
3. Start the database and Redis:
   `docker compose -p ums -f infrastructure/production/compose.production.yml --env-file /etc/ums/ums.env up -d db redis`
4. Review the plan, then apply migrations explicitly:
   `... run --rm migrate python manage.py migrate --plan`, then
   `... --profile migrate run --rm migrate`.
5. Run `configure_timescale` once on the new database:
   `... --profile migrate run --rm migrate python manage.py configure_timescale`.
6. Start the stack: `... up -d`. `schema-check` runs `migrate --check`; the
   API, workers and Beat start only when the schema is current.
7. Verify `https://<host>/health/ready/` reports database and cache `true`,
   and `/health/version/` reports the release.

## Upgrade

1. Take a backup (below) and confirm `pg_restore --list` succeeds.
2. Set `UMS_IMAGE` to the new release.
3. Run `migrate --plan`, review it, then run the `migrate` profile.
4. Run `... up -d`. The schema gate blocks the new containers if a migration
   is missing.

## Rollback: three distinct procedures

Choose the least destructive procedure that resolves the incident.

1. **Application rollback (preferred, no data change).** Redeploy the
   previous image against the current schema. This is supported only when
   the previous release runs on the current schema, meaning the newer release
   added no migrations or only additive ones that the previous code ignores.
   Confirm with `migrate --check` from the previous image. A non-zero result
   means the schema gate will block the previous image, and this procedure
   does not apply.
2. **Database migration reversal (owner approval required, can be lossy).**
   `migrate <app> <previous>` runs the reverse operations. It is **not
   lossless**. For example, reversing `configuration.0005_onboarding_revision`
   drops the `OnboardingRevision` table and every recorded onboarding
   revision: manifest, checksum, actions and applying user
   (`test_onboarding_migration.py`). Before any reversal:
   - take and verify a backup (below);
   - export the affected evidence, for example
     `python manage.py configure_onboarding --history --organization <id> --actor <id>`
     for every organization, plus a table-level
     `pg_dump -Fc -t configuration_onboardingrevision`;
   - record the exports with the change ticket.
   Audit events (`audit_events`) are not touched by that reversal.
   Reverse migrations on an operational database only with explicit owner
   approval.
3. **Backup restoration (data returns to the backup point).** Restore the
   pre-upgrade backup or recover to a point in time (below), then deploy the
   matching previous image. Writes made after the recovery point are lost
   unless the edge collectors replay them (see the 72-hour replay note).

Protecting onboarding history and audit evidence: prefer a forward fix
(procedure 1 plus a corrective release) over reversal. Never reverse a
migration that drops evidence tables when a restore or forward fix is
available.

## Backup and restore

- **Logical backup:**
  `... --profile backup run --rm backup` writes
  `ums-<UTC timestamp>.dump` and validates it with `pg_restore --list`.
- **Restore:** run it into a new, empty database. Use
  `pg_restore -h <host> -U ums -d <new database> --no-owner <dump>`, then run
  `migrate --check` and `configure_timescale`, and verify the counts recorded
  at backup time.
- **TimescaleDB hypertables:** follow the TimescaleDB pre-restore and
  post-restore procedure for the 2.32.1 extension version on the target.
- **Report artifacts:** back up the `reports` volume together with the
  database dump. Artifact rows refer to files by storage key.
- **The 15-minute RPO** requires continuous WAL archiving (for example
  `archive_mode=on` with a reviewed `archive_command` to protected storage)
  or a managed PostgreSQL PITR service. Logical dumps alone do not meet it.
  The WAL archive target is an owner infrastructure decision.
- **RTO:** measure restore duration on representative data before declaring
  the two-hour RTO met (Gate 4 evidence).
- **Proposed recovery architecture (pending owner decision on WAL storage):**
  - continuous WAL archiving with `archive_timeout=60` to prompt segment
    switching when writes occur;
  - a daily `pg_basebackup` with a retention window covering at least the
    72-hour edge replay period;
  - point-in-time recovery into a new server;
  - a logical dump for portability.
  `scripts/qualify_recovery.ps1` exercises the whole chain in the disposable
  `common-ums-recovery` project:
  - WAL archiving on the primary;
  - a base backup and a logical dump;
  - a SIGKILL of the primary;
  - point-in-time recovery to a recorded target, with later writes absent;
  - a logical restore using the TimescaleDB pre/post-restore procedure;
  - report-artifact restore by checksum;
  - post-restore writes;
  - measured timings.
  **Executed on 2026-12-01 (recovery run 1, `72c9a2e`):** PITR to the exact
  target in 20.15 s from primary loss to verified state, for 71 MB. Logical
  restore took 10.37 s with 0 mismatches. Artifacts were SHA-256 identical.
  See TEST_STRATEGY.

### Representative recovery drill

Use a disposable restore target with the same PostgreSQL and TimescaleDB
versions, production storage characteristics, and representative database
and report volumes. Verify the base backup manifest and logical dump
catalog. Record UTC and WAL positions at known pre-target and post-target
writes, then measure the last recoverable position using the retained
archive. Check `pg_stat_archiver` for success, failure and lag, compare
pending archive segments with stored WAL, and exercise alerting during a
controlled archive interruption. Confirm continuous WAL coverage before
attempting PITR. Restore the matching report artifact snapshot and check
storage keys and checksums against database rows at the recovery target.
Measure from simulated primary loss through validated API readiness,
artifact access and a successful write. Compare the measured data loss
and elapsed time with the 15-minute RPO and two-hour RTO.

### HTTP load and production hardware soak

Provision one synthetic BACnet collector per synthetic device in an
isolated stack, publish 80 points per collector, and keep its credential
file outside the checkout. The file contains a JSON array of objects with
`id` and `token` fields. Use the proxy certificate or its trusted CA.
Start at 50 devices and three sweeps.

```powershell
uv run --locked python scripts/benchmark_collector_https.py --collectors <disposable-json> --certificate <proxy-ca-pem> --devices 50 --sweeps 3
```

For the isolated production harness, `-BenchmarkDevices 1` runs the
single-collector smoke and captures JSON evidence. The attempted
`-BenchmarkDevices 50` run reached HTTP 429 during setup from one source.
The existing 30-request/minute anonymous throttle is shared by these
collector views for that source. Qualifying the larger reference workload
requires an approved test topology with realistic independent sources
and an explicit decision on the collector rate policy.

After validating the smoke result, repeat at 500 devices and six sweeps.
For a longer soak on approved hardware, repeat bounded runs for the
agreed duration at 30-second cadence and retain per-sweep JSON output.
Record build SHA, hardware, container limits, available disk and start
and end database and index sizes. Sample CPU and memory with Docker stats,
connections via `pg_stat_activity`, Redis queue depths and worker task
timings throughout. Probe API readiness between sweeps and check worker
restarts, queue drainage, latency changes and replay results. Stop when
resource or error limits agreed for that host are reached. Report measured
capacity separately from SLA acceptance.

## Graceful shutdown

Gunicorn uses a 30 s graceful timeout and the API container stops after
40 s. Celery workers receive SIGTERM with a 90 s stop period. With late
acknowledgment and reject-on-worker-lost, an interrupted task returns to the
broker. Durable work (report runs, maintenance plans, notification claims,
poll attempts) is also recovered from PostgreSQL by the scheduled
dispatchers, as qualified in the distributed stage.

## Troubleshooting

- **API or workers not starting:** `docker compose ... logs schema-check`. A
  non-zero exit means unapplied migrations.
- **`/health/ready/` returns 503:** the response names the failing
  dependency (database or cache).
- **Queue backlog:** run `celery -A config inspect active` and
  `inspect reserved` in a worker container, and use Redis `LLEN <queue>`
  with the configured password.
- **No collection:** confirm the device was activated explicitly (activation
  `collection` section) and that `collector-worker` has egress to the device
  network.
