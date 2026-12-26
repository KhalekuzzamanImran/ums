# Edge integration contract v1

The edge collector is a separate future asynchronous Python application. It
does not import the central Django ORM or access the central database. Existing
SNMP, Modbus TCP, MQTT, and Celery collectors remain until a replacement and
collection ownership transition are qualified.

The central backend must expose versioned contracts for installation
registration; machine authentication, rotation, and revocation; tenant/site/device
assignment; published configuration retrieval and revision acknowledgment;
heartbeat, health, and bounded diagnostics; batch submission and durable
acknowledgment.

Configuration is validated declarative data. Revisions are immutable; rollback
publishes a valid prior state as a new revision. Batches are bounded, validated,
and idempotent with stable keys and counts for accepted, duplicate, rejected, and
retryable items. Every operation checks installation and assigned resource scope.

The separate runtime targets bounded async concurrency, persistent sessions,
grouped reads, retry/backoff, durable local buffering, backpressure, and 72-hour
offline buffering. These are qualification targets, not claims. The backend publishes read-only BACnet configurations and receives heartbeats
and batches on the primary router behind a release switch. Legacy collection
continues for its existing protocols.

## Platform provisioning

A platform administrator creates and validates the controller configuration
with `configure_bacnet`. The collector does not create its own account.
Provision it from the backend host with:

```bash
python backend/manage.py configure_edge --actor "$ACTOR_ID" --tenant "$TENANT_ID" \
  register --site "$SITE_ID" --name "Site collector" --credential-out "$PRIVATE_FILE"
python backend/manage.py configure_edge --actor "$ACTOR_ID" --tenant "$TENANT_ID" \
  publish --collector "$COLLECTOR_ID" --controller "$CONTROLLER_ID"
```

The credential file is created exclusively with owner-only permissions.
The token is not printed or stored in the database. Transfer the file to the
collector via the approved secret delivery channel. `rotate --collector ...
--credential-out ...` replaces the current credential. If exclusive file
creation fails, credential rotation rolls back. `revoke --collector ...`
invalidates the credential and deactivates the collector's assignments. These
are platform commands, with site, tenant and license checks at registration
and publication. One active collector assignment can own a controller.

## Versioned wire behavior

### Multi-controller candidate (pending database qualification)

The existing v1 routes keep their single-controller representation and receipt digest.
For a newly provisioned collector, `configure_edge publish-assignment` adds or republishes a
BACnet controller and returns its assignment UUID. Provision that identifier to the collector.
Each publication pins its own points, scope and controller in one immutable revision. A
collector uses one publication mode throughout its lifetime. The platform may selectively
remove an assignment with `configure_edge remove-assignment`; republishing a removed
controller creates a new assignment identity.

Under `/api/v1/edge/v2/<collector>/`, GET `assignments/<assignment>/configuration/`
returns the revision and its SHA-256 checksum. The checksum covers the JSON object without
the checksum field, serialized with Python JSON ASCII escaping, sorted keys, no whitespace
and comma/colon separators. POST `assignments/<assignment>/acknowledgment/` accepts the
revision number and checksum. Acknowledgments of another assignment never supersede this one.
POST `batches/` accepts a batch UUID and a nonempty `groups` array. Each group has a distinct
`assignment_id`, a `revision` and v1-format `observations`. The aggregate cap remains 500
observations. An invalid group rolls back the entire transaction. After removal, the current
implementation denies fresh submissions for that assignment, including delayed submissions.
An authenticated retry of identical previously committed content returns the recorded receipt.

At 500 observations per full batch, five collectors each producing 8,000 observations per
30 seconds need at least 32 ingestion requests per collector per minute and 80,000 observations
per tenant per minute before retries or replay. The existing 30-request/minute default is
insufficient. For v2 batches a single Redis operation reserves a verified collector's
request and observation budgets, tenant observation budget and concurrency slot.
The minute budget uses Redis time and resets on the minute boundary. The concurrency
lease expires after 120 seconds following a worker failure. Database ingestion still takes
the collector row lock. A production concurrency qualification must exercise requests
that outlive a lease as well as worker crashes. Other collector endpoints retain their
existing throttle. The existing 512 KiB request-body cap still applies.

Configure disposable reference runs with `EDGE_INGESTION_REQUESTS_PER_MINUTE=60`,
`EDGE_INGESTION_COLLECTOR_OBSERVATIONS_PER_MINUTE=24000`,
`EDGE_INGESTION_TENANT_OBSERVATIONS_PER_MINUTE=120000` and
`EDGE_INGESTION_CONCURRENCY=2`. All admitted requests, including replay, count against
the same budgets. On 429 or retryable admission-store 503, retain the original batch and
UUID, wait at least `Retry-After` and add randomized, bounded exponential backoff before
retrying. Limit replay concurrency and share the available budget with live batches.

Temporary disconnection and acknowledged revision replacement allow replay within the
72-hour observation window while the assignment remains active and ownership remains pinned.
Removal, reassignment or movement close the path for new submissions against the old
assignment. Credential revocation also blocks retrieval of prior receipts. A secure
post-retirement replay exception would require an approved way to prove that buffered
content existed before retirement. The client observation timestamp alone cannot provide
that proof. License grace and continuity still require approved policy.

### Single-controller v1

Use the versioned collector routes in API_INVENTORY over HTTPS. The collector
must retrieve and acknowledge the current revision before posting data.
A batch contains a client-generated UUID, revision number, and 1–500
observations. Each observation has the published point UUID, an aware ISO
8601 timestamp, quality code and raw numeric or state value. Each revision
pins one controller. Publishing a different controller deactivates the
collector's previous assignment. A collector therefore cannot combine points
from multiple controllers in a batch or alternate controller publications
to sustain simultaneous assignments. The v1 limit is 500 observations even
when the encoded body is below 512 KiB. Fleet benchmarks using one collector
per controller measure a different topology from five collectors each owning
100 devices.
The server applies
numeric scale and offset. The time window is 72 hours in the past and five
minutes in the future.

Successful ingestion and its receipt commit in one transaction. An active
machine credential can retrieve the same acknowledgment by retrying identical
batch contents. Changed content for a committed UUID returns 409. A revoked
credential receives 403, including on receipt retries. Batch validation rolls
back all writes on failure.

New batches require an active assignment and an acknowledged revision.
A superseded revision remains eligible for delayed observations collected
between its acknowledgment and the next revision's acknowledgment if the
same assignment and pinned scope are still active. Prior revisions without
pins, inactive or replaced assignments, and observations outside the verified
interval are rejected as whole batches. Device movement blocks new ingestion
under the old configuration. Already persisted rows retain their original
scope. Collectors should retain rejected batches for operator diagnosis.

The API limits encoded request bodies to 512 KiB. A verified collector
has its own request budget at the configured anonymous rate (30 requests
per minute by default), shared across its collector endpoints. Invalid
credentials remain limited by source. A source already at the anonymous
limit receives 429 before credential lookup. A collector UUID by itself
does not identify a limiter bucket. The existing 429 retry guidance applies.

Send `Authorization: Edge <token>` on all these operations under
`/api/v1/edge/v1/<collector UUID>/`. GET `configuration/` returns JSON with
`version`, `revision`, read settings and `points`. Use each point's `id` in
observations. POST `acknowledgment/` supplies `{ "revision": N }` and returns
204. POST `heartbeat/` has no request body and returns 204. POST `batches/`
supplies `batch_id`, `revision` and `observations`. Each observation supplies
exactly `point_id`, `observed_at`, `quality` and `value`.

```json
{
  "batch_id": "433633dd-dd0b-47ce-9084-242cf213402a",
  "revision": 3,
  "observations": [
    {
      "point_id": "531c403f-0f42-4af1-8090-b3502485e09c",
      "observed_at": "2026-01-01T08:30:00Z",
      "quality": "GOOD",
      "value": 23.5
    }
  ]
}
```

Use fresh timestamps and the actual published point IDs. This payload shows
the v1 request structure.

A successful batch returns 200 with `batch_id`, `accepted`, `inserted`,
`duplicates` and `rejected`. The primary API uses its standard error envelope
with `status_code`, `details` and `request_id` under `error`. Invalid input
can return 400 or 409, unverified machine access returns 403, a disabled route
returns 404, and an oversized body returns 413. Clients can use OpenAPI for
the versioned configuration, observation and receipt structures.

For a transport timeout, transient server error, or rate-limit response,
retry the same batch ID, revision and observation payload after backoff.
Honor `Retry-After` when present. A 409 can indicate a stale revision, an
invalid observation or a conflicting payload. Inspect the error before
retrying and retain the source data. A 403 stops authenticated replay until
the operator resolves the credential or scope problem. A 413 requires
repacking unaccepted observations into smaller batches with fresh IDs.

The machine schema is pinned in [OpenAPI v1 at 57803cf](openapi/v1-57803cf.yaml).
