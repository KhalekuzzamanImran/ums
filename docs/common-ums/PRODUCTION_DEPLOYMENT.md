# Production deployment runbook (Linux Docker host)

**Status:** prepared, not yet qualified. The image build and stack bring-up
have not been executed. Gate 4 deployment qualification remains open until
the steps below are run in an isolated environment and recorded in
TEST_STRATEGY.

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

## Supported rollback

Roll back the image only when the release added no migrations, or when every
added migration is reversible and was reversed explicitly with
`migrate <app> <previous>`. Reversal of `configuration.0005_onboarding_revision`
drops onboarding evidence (qualified in `test_onboarding_migration.py`).
Otherwise restore the pre-upgrade backup. Never reverse migrations on an
operational database without owner approval.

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
