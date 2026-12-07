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

## Activation API (LIC-A03)

- Create an operator credential with
  `python manage.py create_api_credential --operator <username> --name <label>`.
  The token is printed once; only its SHA-256 digest is stored. Revoke it in the
  admin.
- Call `POST /api/v1/activations/` over HTTPS with `Authorization: Vendor <token>`
  and a JSON body:
  - `activation_request`: the customer's raw offline request;
  - `request_id`: a UUID; retries with the same value return the same document;
  - `plan`: the entitlement plan ID;
  - `expires_at`: a Unix timestamp.
- The signer is loaded from `VENDOR_SIGNING_KEY_FILE` and `VENDOR_SIGNING_KEY_ID`,
  mounted from the vendor environment. Without it the API answers 503.
- Run the PostgreSQL concurrency test with `VENDOR_TEST_DATABASE=postgres` and
  `POSTGRES_*` pointing at a disposable database.
