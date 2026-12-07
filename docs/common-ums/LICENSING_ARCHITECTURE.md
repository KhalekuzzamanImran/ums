# Client-Side Licensing Architecture

The licensing authority, customer/product registration, issuance/signing keys,
activation/revocation policy, and portal belong to the vendor and are deployed
separately. This backend is a client verifier only and must contain public keys,
never vendor production private keys.

Client responsibilities: installation identity; online activation or offline
request export; import and verify a versioned signed license; local storage;
module, feature, and capacity entitlement resolution; status API; renewal
synchronization; safe audit; key IDs and public-key rotation; replay/rollback
resistance. Ed25519 is the preferred algorithm to qualify. Canonical serialization
and key-update trust remain design work.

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

Vendor decisions still required are the authenticated revocation feed and
state-transition rules, the permitted verification-key distribution and
revocation process, and the operation-level rules for expired, grace and
unavailable states. These decisions determine industrial continuity behavior.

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
