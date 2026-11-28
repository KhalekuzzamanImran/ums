# Existing Code Assessment

Assessment verified tracked source and migrations; no operational database was
queried. The repository is a usable modular-monolith foundation and is retained.

| Area | Classification | Verified finding |
| --- | --- | --- |
| Settings, CI, Docker, Compose | RETAIN / REFACTOR | Django/DRF, CI and deployment artifacts exist. CI uses a Timescale service. |
| Users | REFACTOR | Custom `AbstractUser` and `0001_initial` retained. Generic manager, email-based admin, and `0002` are uncommitted/unqualified. Historical manager path remains. |
| Organizations | EXTEND | Organization/unit/site/location, roles and memberships exist; Tenant is now additive schema, while organization mapping and tenant membership integration are pending. |
| API permissions | REFACTOR | Organization/site scope exists; tenant membership enforcement is pending identity migration qualification and mapping. Missing action mappings now deny; object-level scope remains incomplete. |
| Catalog/devices/credentials/metrics | REUSE / EXTEND | Utilities, equipment/device model, endpoints, Fernet secrets and SNMP/Modbus/MQTT mappings exist; BACnet and richer assets absent. |
| Configuration/scheduler | REUSE / EXTEND | Profiles, assignments, revisions, schedules and poll runs exist; publish/rollback and edge ack absent. |
| Telemetry | REFACTOR | Timescale tables exist; bulk insert counts ignored, duplicates reported zero, latest update is read-then-write per event. |
| Business | REUSE / EXTEND | Tariffs, emission factors, formulas and calculations exist; provenance and validation need review. |
| Alerts/notifications | REFACTOR | Alert lifecycle exists; notification task now requires provider confirmation and atomically claims a delivery. Provider integrations/retries are absent. |
| Reports/audit | EXTEND | Exporters/storage and audit exist; handler population, tenant scope and artifact authorization need review. |
| Licensing/navigation/dashboard | NEW | No implementation found. |
| Documentation/bootstrap | REFACTOR | README migration guidance was corrected to reflect tracked migrations. Bootstrap invokes `makemigrations` and `migrate`. |

Commit `0b178d9` removed the generated egg-info metadata from tracking.
