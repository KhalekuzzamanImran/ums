# Common UMS vendor licensing authority

Vendor admins manage customers, installations and entitlement templates in Django Admin.
The issuance service creates an auditable, idempotent, installation-bound Ed25519
document compatible with the Common UMS backend v1 verifier. A signing provider is
passed by the authorized caller. The production signer and activation transport
remain pending. Never store private signing material in this repository.

Run Django checks and tests with a disposable VENDOR_DJANGO_SECRET_KEY and
VENDOR_TEST_DATABASE=memory. The compatibility test expects common-ums beside this
repository. PostgreSQL is the deployment database. Revocation distribution,
key trust transitions, reinstatement, grace and continuity require vendor policy.
