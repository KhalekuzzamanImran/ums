# Security Model

## Trust boundaries

Human JWT identities, tenant configuration, edge machine identities, device
credentials, telemetry batches, report artifacts, and imported license documents
are distinct trust domains. License files are untrusted until signature,
installation, validity, and entitlement checks pass. Configuration is data and
cannot execute code.

## Authorization

Deny by default. Missing tenant context, unknown/unmapped actions, invalid
related-object ownership, and out-of-scope IDs must fail closed. Apply the same
scope to list/retrieve/create/update/delete, Django admin, background tasks,
cache, telemetry, reports, and downloads. Navigation visibility is not access
control. `HasActionPermission` now denies actions missing from the map; this has
unit regression coverage. Organization discovery checks membership dates.
Object-level checks and comprehensive tenant isolation remain unqualified gaps.
The protected domain APIs require an active identity and a current
TenantMembership in the tenant selected by public UUID. Organization ownership
must be mapped before access. Scoped grants constrain each action,
including write relationships. Location context is exact. Extended grants and worker ownership checks require PostgreSQL qualification
before tenant delegation.
Django admin access requires an active platform superuser.
Notification delivery now requires an adapter receipt before reporting `SENT`;
no production provider adapter is registered.

## Identity, secrets, and audit

Canonical email uniqueness is enforced in application and database layers. Do
not automatically merge accounts. Passwords use Django hashers. Device secrets
use external Fernet keys/key IDs; ordinary serializers/logs must not disclose
secrets, tokens, passwords, or private keys. Audit actor/machine, tenant, action,
resource, time, result, and safe context without credential payloads or
unnecessary PII.

## Industrial safety

Monitoring is read-only in scope. Edge batches are bounded, authenticated,
assigned, validated, and idempotent. Client-administered software cannot be
guaranteed tamper-proof.

## Negative qualification

Test cross-tenant reads/writes, guessed IDs, FK substitution, privilege
escalation, inactive login, token refresh/logout, secret redaction, report
download scope, edge spoofing, invalid signatures, and license rollback.
