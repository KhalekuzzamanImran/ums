# Vendor authority state

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| LIC-A01 Vendor RBAC and audit | Django permissions, admin, immutable issuance records | SQLite tests cover unauthorized signing |
| LIC-A02 Compatible offline issuance | Activation binding validation and Ed25519 signing service | Synthetic output verified by the real Common UMS v1 verifier |
| LIC-A03 Vendor activation API and PostgreSQL | Locally qualified | `POST /api/v1/activations/` with hashed `Vendor` machine credentials (`create_api_credential`), HTTPS required, 16 KiB limit; activation history and append-only audit; idempotent retries recorded as `REPLAYED`; consumed activations refused (409); signer outage 503. The suite passes on SQLite and on disposable PostgreSQL 17. On PostgreSQL, four simultaneous activations for one installation issue exactly one license and the others get 409. The cross-repository import into the Common UMS backend passes with only licensed features effective |
| LIC-A05 Vendor administration console | Locally qualified | `/console/`: session login with CSRF, per-operation Django permissions and permission-filtered navigation. Customers (search, create, edit, deactivate), installations (register, edit; issued bindings frozen), product module/feature catalog, entitlement plans validated against active catalog codes, license inventory with factual states (CURRENT, EXPIRED, SUPERSEDED, NOT_YET_VALID; no grace), license detail and signed-response export (`export_license`, audited, `no-store`), activation history and audit trail with filters, vendor API credentials created for the signed-in operator only and revocable |
| LIC-A06 Offline activation and renewal workflow | Locally qualified | The console form and the machine API share `workflows.process_activation`. A hidden per-form request ID makes resubmission idempotent; replayed activations get 409; renewals must cite the last issued sequence; past expiry and malformed requests are refused. The operator chooses plan and expiry explicitly: no default term is assumed |
| LIC-A07 Online activation queue | Locally qualified | An installation holding an `Installation` credential (hashed, created and revoked in the console) submits its own request to `POST /api/v1/installation/activation-requests/` and polls `GET .../<request_id>/`. It cannot choose a plan or term: a vendor operator with `review_onlineactivationrequest` approves (issues) or rejects with a reason. Other installations' requests answer 404. On PostgreSQL, four simultaneous approvals issue exactly one license |
| LIC-A08 Signing-key metadata | Locally qualified | Registers public Ed25519 keys (key ID, base64, SHA-256 fingerprint) and shows the mounted signer's public fingerprint and whether it is registered, plus the `LICENSE_VERIFICATION_KEYS` document for installations. Private material is never loaded into a page; a test asserts it never appears |
| LIC-A04 Revocation and trust lifecycle | Implemented, isolated PostgreSQL qualified | An authorized operator publishes an Ed25519 trust snapshot by installation and tenant. The authenticated HTTPS queue serves the latest snapshot. Concurrent publication, explicit retirement, revocation, reinstatement and import by the real backend verifier passed. Production continuity decisions remain open |

## Verification (2026-12-07)

- SQLite: 22 tests, 19 pass, 3 skipped (PostgreSQL-only and the opt-in cross-repository test).
- Disposable PostgreSQL 17 (temporary container on 127.0.0.1:55436, tmpfs, removed afterwards):
  22 tests, 21 pass, 1 skipped (cross-repository).
- Cross-repository import (`UMS_QUALIFY_CROSS_REPOSITORY=1`): passes against `common-ums` `f7fb1ec`.

## LIC-A04 qualification (2026-12-10)

The full vendor suite passed all 26 tests on disposable PostgreSQL 17.11
with the cross-repository qualification enabled. The real backend verifier
imported the vendor's generated license and signed revocation and
reinstatement snapshots. That verifier subprocess used an isolated SQLite
database. Separate backend PostgreSQL tests exercised the backend's
concurrent trust import and verification. The vendor suite included a
verified TLS queue test and authenticated trust route coverage.

The production continuity matrix and trust root deployment remain owner
decisions. The catalog has no deactivation effect on issued documents.

## Next

- Serve the console behind the vendor TLS proxy and run a browser pass.
- Track E: `licensing/qualification_server.py` is a disposable HTTPS host.
  - It runs the real vendor URLs on the in-memory database with a signer
    generated in the process; the private key is never written or printed.
  - Vendor approval is a harness decision made through
    `review_online_request`, not a licensing policy.
  - `licensing.test_qualification_server` passed. It covers TLS, a refused
    credential, queue, approval, a verifiable signed response, and refusal
    of an untrusted CA.
  - The suite stands at 23 tests, 3 skipped.
  - The cross-application run passed one test in 37 seconds at backend
    `49a9551`, this authority at `e07ebb7`, and collector `aa3856c`.
    The synthetic vendor reviewed the installation request over verified
    HTTPS and the backend retrieved and verified the signed license.
    Production console browser and Track E browser acceptance remain open.

The private-key file is mounted from the vendor environment. The signing CLI
authenticates the operator and exports to a new file. Deployment policy must
protect the vendor database and signing credentials. Use `uv run --locked python
manage.py test` with the documented ephemeral test settings.
