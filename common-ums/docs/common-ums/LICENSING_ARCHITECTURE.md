# Client-Side Licensing Architecture

The licensing authority, customer/product registration, issuance/signing keys,
activation/revocation policy, and portal belong to the vendor and are deployed
separately. This backend is a client verifier only and must contain public keys,
never vendor production private keys.

Client responsibilities: installation identity; online activation or offline
request export; import and verify a versioned signed license; local storage;
module, feature, and capacity entitlement resolution; status API; renewal
synchronization; safe audit; key IDs and public-key rotation; replay/rollback
resistance. The version-1 license and trust payloads use canonical JSON and
Ed25519 with distinct signer and trust-root keys.

Signed data should cover license/customer/product/installation IDs,
issued/not-before/expiry times, entitlements, capacity, issuer/key ID, and
 document version.

Server unavailability must not cause uncontrolled industrial monitoring
interruption. Grace/expiry durations and effects require owner policy; do not
invent them. Offline clients cannot receive immediate revocation. Software under
client administrative control cannot be made completely tamper-proof.

Implemented: stable installation UUID, version 1 Ed25519 verification, and
transactional per-tenant license import. The verifier accepts detached
64-byte signatures over UTF-8 canonical JSON with sorted keys, compact
separators, and ASCII escaping. It checks the configured key ID, installation
and tenant bindings, timestamps, sequence, module and feature codes, and
capacity limits. Import enforces the current activation window and rejects
older or changed same-sequence documents. Byte-identical reimports are
idempotent. Public keys are supplied by trusted installation configuration.

Tests generate ephemeral keys. Verified entitlements restrict admission and
interactive access. Established edge collection requires an approved
continuity policy before operational release.

Offline request version 1 contains installation UUID, tenant UUID, operation
(activate or renew) and last sequence. Response version 1 wraps the signed
license bytes and detached signature in strict base64. The existing verifier
binds the signed payload to the installation and tenant and enforces monotonic
sequence. Multiple externally configured public keys support overlapping key
rotation. The response cannot supply trusted keys. The CLI operates offline.
Online activation and renewal use the same versioned exchange through
`license_exchange --sync`. The installation supplies a trusted HTTPS endpoint.
The client verifies TLS, applies connection and read timeouts, rejects
redirects, and feeds a bounded response through signed import. Transport
failures leave the installed license unchanged.

The vendor authority (`ums-license-server`, LIC-A07) actually serves an
installation-authenticated review queue, not the bare exchange `--sync`
expects. The backend client for that queue:

- `license_exchange --submit [--request-id <uuid>]` posts the version 1
  request as `{activation_request, request_id}` with
  `Authorization: Installation <token>`. Retries reuse the request ID.
- `license_exchange --poll <request_id>` reads the state (`PENDING`,
  `ISSUED` or `REJECTED`). Only an `ISSUED` response is imported, through
  the same verified signed import.
- Settings: `LICENSE_VENDOR_QUEUE_ENDPOINT` (HTTPS, ending in `/`) and
  `LICENSE_VENDOR_CREDENTIAL_FILE` (the token file, mounted by the
  deployment). The optional `LICENSE_VENDOR_CA_FILE` adds a private trust
  anchor; hostname and certificate verification stay on.
- The installation never chooses a plan or term. The vendor operator
  decides in the console.

**Supported workflow (owner decision, 2026-12-07):**
1. The installation submits an authenticated request.
2. The vendor validates the installation identity and records the request.
3. An authorized operator approves or rejects it.
4. A signed license is issued.
5. The installation polls.
6. The backend imports only after signature, installation, tenant and
   trusted-key validation.

**`--sync` is deprecated.** The installation inventory found no consumer:
no scheduled task, script, frontend or sibling application calls it.
- It stays only as an explicitly gated interface.
  `LICENSE_LEGACY_EXCHANGE_ENABLED` defaults to off, and while it is off
  the command refuses before any export or connection.
- The platform status route reports `vendor_connectivity: UNKNOWN` when
  the queue endpoint is configured, or when the legacy exchange is enabled
  and configured.
- Remove `--sync` once no installation sets the flag.

Qualification:
- Backend (`tests/test_license_transport.py`):
  - the credential header, HTTPS only, and verification on;
  - an untrusted certificate (Track E);
  - pending and rejected states;
  - only `ISSUED` imported;
  - contract and status refusals;
  - 503 and a refused connection reported as unavailability, with no
    import;
  - a tampered payload, a foreign installation and an untrusted signing
    key rejected by the real import, with nothing installed;
  - the legacy gate.
- License server (`test_console.py`):
  - idempotent duplicates and a reused-ID conflict (409);
  - rejection with reason;
  - ownership: 403 for a foreign binding, 404 for another installation's
    request;
  - plain HTTP refused and bad credentials (401).
- The automatic approval in `qualification_server.py` runs only on the
  in-memory database and is never part of the vendor console or API.

The initial signed revocation feed and verification-key lifecycle are
implemented below. Production root distribution and operation-level rules
for grace, expired, unavailable, invalid and revoked states remain owner
decisions.

## Continuity decision record

The new platform status route separates local license state from vendor
connectivity. A configured endpoint alone yields `UNKNOWN` connectivity.
The six-state schema includes Grace and Revoked, which require vendor policy
and authenticated revocation evidence before they can be evaluated.

| State | Collection and buffered ingestion | Viewing, dashboards and reports | Equipment, changes and capacity | Renewal or recovery |
| --- | --- | --- | --- | --- |
| Valid with vendor offline | Confirm local validity remains sufficient for normal collection. | Confirm normal scoped access until the local license changes state. | Confirm the valid local entitlements govern changes and allocation. Equipment control is outside this backend. | Confirm retry cadence and preservation of the last verified license. |
| Grace | Specify start, duration and whether collection and replay can continue for the full period. | Specify live and historical viewing, dashboard, report generation and download rights. | Specify allowed configuration changes and whether new allocation is paused. Keep equipment operation separate. | Specify which signed renewal ends grace and what happens at its end. |
| Expired | Specify whether established collection and buffered replay continue, and for how long. | Specify whether historical viewing, dashboards and reports remain available. | Specify which configuration edits, if any, continue and whether any new allocation is allowed. | Specify recovery after expiry and acceptance of a new sequence. |
| Unavailable | Distinguish unreachable vendor with a valid local license from missing local evidence. Specify behavior in each. | Specify access when local evidence is missing and how to label stale status. | Specify edits and capacity when local evidence cannot be established. | Specify retry versus offline renewal and when to escalate. |
| Invalid | Specify the response to an invalid replacement independently from corruption of a previously installed license. | Specify which existing data remains visible and exportable. | Specify configuration restrictions and eligibility for new allocation. | Specify signed replacement and recovery steps. |
| Revoked | Specify whether and when established collection or buffered replay stops for the revoked scope. | Specify historical viewing, dashboards, report generation and access to prior artifacts. | Specify configuration and capacity restrictions. Define any equipment operation process separately. | Confirm revocation document scope, signing trust, monotonic sequence and signed reinstatement. |

The matrix records decisions for the owner and vendor. The current change
adds no shutdown policy or new continuity entitlements.

Vendor contract decisions cover signing trust and rotation, the revocation
document format and scope, its monotonic sequence, and signed reinstatement.
Owner commercial decisions cover the duration, operation permissions and
recovery behavior in the matrix. Status authorization and transport tests
passed in the ordinary PostgreSQL qualification at `57803cf`.

The vendor still owns the signed revocation format, affected entitlement
scope, signature trust, sequence and replay or rollback handling, trusted
key rotation, and reinstatement authority and rules. Vendor integration
requires the separate authority and synthetic end-to-end qualification.

The owner still decides the grace duration and continuity policy for
established collection, buffered replay, latest and historical viewing,
dashboards, alert evaluation, notification delivery, report generation and
download, configuration edits, and new device and collector allocations.
The new ESG and operations features use ordinary verified entitlements.

## Approved continuity policy (owner directive, 2026-12-13)

The owner approved this policy as the engineering behaviour. It supersedes the
open questions in the decision record above and the earlier "grace grants no
capabilities" rule. `apps.licensing.continuity.MATRIX` is the single
definition. Enforcement sits in backend services and is never left to frontend
navigation alone.

| Local state | Permitted | Refused |
| --- | --- | --- |
| VALID | Every licensed operation, subject to all other authorization. | Nothing extra. |
| GRACE (ordinary expiry, `LICENSE_EXPIRY_GRACE_DAYS`, engineering default 7) | Established collection, edge submission and replay, live and historical reads, dashboards, alerts, notifications, report generation and download, and maintenance of existing configuration (for example, credential rotation or republishing an existing assignment). | Entitlement expansion, which needs a new signed license and ends grace. New device or collector allocation. New operational configuration. |
| EXPIRED (after grace) | Authorized read-only history and dashboards (read-only capability evaluation), downloads of existing reports, and license renewal and recovery. Credential revocation also stays available. | Edge configuration fetch and activation, telemetry and event ingestion, replay, operational configuration changes, new interactive or scheduled report runs, and alert and notification processing. |
| INVALID, REVOKED, UNAVAILABLE (missing trusted evidence) | License renewal and recovery only. | All licensed operations. They fail closed, with no grace. |

Implementation:

- `evaluate_license` keeps the verified document for GRACE and EXPIRED.
- `effective_capabilities(tenant, read_only=False)` returns features for VALID
  and GRACE. It returns them for EXPIRED only when `read_only=True`.
  `feature_allows_device` treats `view_*` permissions as read-only, and so do
  workspace navigation and operation queries.
- The edge path calls `continuity.require` for collection, ingestion,
  allocation and maintenance.
- Report generation and download call `require_platform_operation`.
- Notification routing and dispatch leave refused work pending. Nothing is
  discarded or deleted.
- Local evaluation never contacts the vendor service, so an unreachable vendor
  cannot invalidate a valid trusted local license.
- Collectors keep unacknowledged observations in their buffers while the
  backend refuses them.
- No equipment commands are issued.

Never-licensed tenants (owner directive, 2026-12-14): there is no exception.
Report generation, report download, notification routing and dispatch
require trusted license evidence or a permitted continuity state, like every
other licensed operation. Only licensing administration, renewal and recovery
remain available without evidence. Notification recipients also need the
licensed `notifications.delivery` feature. A single evaluation point,
`apps.licensing.entitlements.evaluate_license`, serves capabilities,
continuity, onboarding and visibility.

Still owner decisions:

- The production commercial grace value. The settings default is the approved
  7-day engineering default.
- Any commercial plan or customer license change.

## LIC-A04 trust snapshot version 1

A deployment pins one or more Ed25519 **trust-root** public keys in
`LICENSE_TRUST_ROOT_KEYS` as a JSON map from root ID to base64 raw public
key. The trust root is a separate vendor-controlled key from any license
signer. Install and change the root set through the authorized installation
configuration channel. When rotating roots, pin both roots before the vendor
publishes with the successor. Retain the old root while any installation still
needs to verify its last persisted snapshot.

The vendor signs the ASCII canonical JSON payload (sorted keys and compact
separators) and returns the usual version-1 envelope containing base64
`payload` and detached `signature`. The trust payload contains exactly:

- `version: 1`, `kind: "common-ums-trust"`, `algorithm: "Ed25519"`,
  `root_key_id`, `installation_id`, `tenant_id`, `sequence` and
  `issued_at` (integer Unix seconds).
- `keys`, an inventory keyed by license signer ID. Each entry has a
  base64-encoded raw Ed25519 `public_key` and `state` of `ACTIVE` or
  `RETIRED`. A retired ID remains in the inventory. Key material stays
  bound to its ID.
- `license_status`, an inventory keyed by issued license UUID. Each entry
  declares `scope: "LICENSE"`, binds the UUID to a `license_sequence` and supplies `state` of
  `REVOKED` or `REINSTATED` and a `reason`. The scope is one license
  issuance within the signed installation and tenant binding. Retirement
  separately affects all licenses under the retired signing key in that
  trust scope. A deployment-wide order is outside this version of the protocol.

The vendor appends signed versions under a lock on the installation binding.
The backend checks the pinned root, signature, canonical payload, binding,
sequence and continuity, then inserts an audited snapshot under its existing
installation lock. The highest accepted sequence is the persistent floor.
Identical latest duplicates are idempotent. Older versions and same-sequence
changes are refused. Key and license records survive newer snapshots. An
offline client can jump to a later root-signed full snapshot, including
reinstatements that occurred while disconnected. Bootstrap and changes to the
root settings need an independently trusted operator and channel. Preserve
the trust history and floor on backup and restore. A restored older database
cannot on its own infer trust versions it has lost.

Before a scoped snapshot is installed, the existing externally configured
license keys still apply. After installation, the latest verified snapshot
supplies the entire effective signer set for the bound tenant. A retired
signer fails verification and therefore receives no grace. Reinstatement
restores eligibility under the current signer, identity, time, version and
sequence rules. The vendor also refuses new issuance with a signer outside
the scope's active trusted key set.

Use the vendor command `publish_license_trust` under a permitted operator
to register a change. Public license signing keys must already be registered
in the console. The vendor command reads the distinct root through
`VENDOR_TRUST_ROOT_KEY_FILE` and `VENDOR_TRUST_ROOT_KEY_ID`, generates
a signed envelope and writes an audit event. Deliver the signed response
through the approved offline channel for
`license_exchange --import-trust <file>`, or use
`license_exchange --sync-trust`. The online command fetches the snapshot
over the existing verified HTTPS queue transport with the installation
credential. The queue URL has a `trust/` subroute. A failed fetch or
failed verification preserves the active local state.

Offline freshness is bounded by the most recent authenticated snapshot
delivered to the installation. A disconnected installation can keep using
a locally valid license until it learns of the relevant trust change or the
license expires.

### Capability decisions still open

A locally valid signed license uses normal licensed and authorized behavior,
including during temporary vendor unavailability. Missing local evidence,
invalid signatures or bindings, retired signers and explicit revocation
withhold effective license entitlements. Ordinary expiry can report
`GRACE` with `LICENSE_EXPIRY_GRACE_DAYS=7` in qualification. Production
defaults to zero days. Reporting grace alone grants no capabilities pending
operation-specific approval. Licensing and recovery administration retain
their existing platform authority. These changes do not delete historical
data or issue equipment control commands.

| Operation | Owner decision for grace, expired, unavailable local evidence, invalid or revoked |
| --- | --- |
| Telemetry collection | Decide whether already assigned collectors continue sampling in each state and for how long. |
| Buffered replay | Decide whether to accept retained samples, including whether collection or replay time controls admission. |
| Historical data access | Decide which authorized readers retain access to existing data and exports. |
| Dashboards | Decide whether historical dashboards remain visible without live reads. |
| Alerts | Decide whether evaluation, viewing or acknowledgment continues independently. |
| Notifications | Decide whether to deliver new notifications, pending notifications and escalations. |
| Reports | Decide which states permit new runs and downloads of existing private artifacts. |
| Configuration changes | Decide which edits for existing assets are allowed separately from allocation. |
| Device allocation | Keep expansion denied during grace. Decide which replacement actions can stay within existing capacity. |
| Collector allocation | Keep expansion denied during grace. Decide which replacement or credential-recovery actions can stay within existing capacity. |
