# Runtime maintenance and provider delivery receipts

## Runtime maintenance

`maintenance.0002_runtime_maintenance` adds time and runtime plan triggers. A
runtime plan binds an equipment measurement role to an active numeric time
counter, a persisted evaluation user, a positive threshold, freshness/gap
limits and a valid commissioning baseline. Thresholds and accumulated runtime
use the measurement's declared canonical unit; the backend does not convert
units or infer missing operating time.

The platform-superuser-only `configure_runtime_maintenance` command supports
preview and explicit publication. Publication requires a recent good sample
and current source authorization for the evaluation user. The runtime worker
rechecks the equipment binding, active tenant/license capability, exact
observation ownership, sample quality, freshness, history bound and current
source authorization. Counter handling uses the shared conservative
counter-period service, including configured rollover only. Missing, stale,
invalid, reset, incomplete or too-gapped histories do not generate estimated
runtime. The plan row lock and active-work-order check make concurrent due
dispatch idempotent. Finishing the plan work order establishes a new baseline
only from a fresh, authorized sample.

Qualification: the focused `runtime-maintenance` PostgreSQL stage passed its
synthetic baseline, accumulation, duplicate prevention, finish/reset, stale
sample and counter-reset checks. The subsequent full ordinary PostgreSQL run
passed 130 tests, three subtests, with two TimescaleDB tests deselected and
85% coverage. This is not distributed Celery worker qualification.

## Provider receipt contract

The backend now accepts a provider-neutral callback at
`POST /api/v1/notifications/provider-channels/{channel_id}/receipts/`. The
callback uses the channel's active, same-organization TOKEN credential with a
`receipt_hmac_key` secret. The provider sends
`X-UMS-Receipt-Timestamp` (Unix seconds) and
`X-UMS-Receipt-Signature` (lowercase or uppercase hex HMAC-SHA256) over
`timestamp + "." + exact_request_body`. The timestamp must be within five
minutes of server time. JSON bodies are bounded by the shared 512 KiB parser.

The body has `receipt_id`, `provider_reference`, `state`, and timezone-aware
`occurred_at`. Accepted states are `SUBMITTED`, `ACCEPTED`, `DELIVERED`,
`FAILED`, and `UNKNOWN`; internal delivery acceptance records `ACCEPTED`.
Receipt IDs are unique per channel and payload digests make exact retries
idempotent while rejecting altered reuse. Older receipts are retained but do
not roll back state. Conflicting final results produce `UNKNOWN` and an audit
record. Delivery status remains distinct from provider status.

The generated and strictly validated compatible contract is
[`OpenAPI 1.4.0-rc.1`](openapi/v1.4.0-rc.1-provider-receipts.yaml); earlier
versioned artifacts remain frozen.

This documents a Common UMS callback contract only. No SMS/email vendor API,
signature format or receipt mapping is assumed to implement it. Vendor
specifications are still required for endpoint registration, callback
authentication/signing, provider event identifiers, delivery state mapping,
retry behavior, and final-receipt guarantees. Qualification uses fake data and
does not deliver external messages.
