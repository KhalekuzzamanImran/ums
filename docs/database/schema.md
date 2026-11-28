# Database design

PostgreSQL stores tenant/configuration/runtime/business/audit metadata. TimescaleDB stores numeric and state telemetry. Normal tables use bigint internal identifiers plus public UUIDs. External APIs use public UUIDs. Hot telemetry FKs use internal integer identifiers for compact storage.

Initial Timescale policy defaults are 7-day compression and 180-day raw retention. These are baseline examples and must be aligned with contractual retention requirements before production.
