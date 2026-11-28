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

Vendor decisions still required are the authenticated revocation feed and
state-transition rules, the permitted verification-key distribution and
revocation process, and the operation-level rules for expired, grace and
unavailable states. These decisions determine industrial continuity behavior.
