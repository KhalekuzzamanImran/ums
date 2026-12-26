# Disaster recovery

Business owners must approve RPO/RTO. A reasonable initial planning placeholder is RPO <= 15 minutes and RTO <= 2 hours, but this is not a contractual value.

Recovery sequence:

1. Isolate failed environment and preserve evidence.
2. Restore PostgreSQL/TimescaleDB from the selected backup/PITR point.
3. Restore object storage if required.
4. Restore/reissue secrets from the secret manager.
5. Start infrastructure services.
6. Run `python manage.py check` and `verify_runtime_dependencies`.
7. Verify Timescale hypertables/policies.
8. Validate organizations, devices, schedules, latest telemetry and audit continuity.
9. Start workers, then API traffic.
10. Record actual data-loss window and recovery duration.

A backup is not considered operationally valid until it has been restored in an isolated environment.
