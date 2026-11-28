# Architecture overview

Debonair is a modular monolith. Transactional/configuration domains live under `backend/apps`, protocol runtime under `backend/collectors`, HTTP concerns under `backend/api`, and shared infrastructure helpers under `backend/libs`.

The key invariant is protocol independence downstream of collectors. SNMP, Modbus TCP, and MQTT produce a normalized `TelemetryEnvelope`; telemetry ingestion owns persistence, deduplication, latest values, and TimescaleDB policy. Business calculations consume telemetry rather than collector output. Alerts consume telemetry/business/runtime facts. Reports consume trusted handlers rather than arbitrary SQL.

Historical traceability follows:

```text
Organization -> Site/Location -> Device -> Endpoint -> Mapping
-> Collection Configuration Revision -> Schedule -> PollRun -> Attempt
-> IngestionBatch -> Telemetry -> Derived Result -> Alert/Report
```
