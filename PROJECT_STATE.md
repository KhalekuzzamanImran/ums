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

- Console browser pass in production mode: done 2026-12-13 (see below). It
  still needs a run behind the real vendor TLS proxy at deployment.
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

## LIC-A05 production-mode console browser qualification (2026-12-13)

- Harness: `qualification/console/` (`serve.py`, `playwright.config.ts`,
  `console.spec.ts`, README), committed with this record. Application code
  is unchanged at `1071546`.
- Real `vendor.settings`: DEBUG off, Secure and HttpOnly session cookie,
  Secure CSRF cookie, `X-Frame-Options: DENY`, nosniff and
  `Referrer-Policy: same-origin`.
- Served over TLS on 127.0.0.1:18444 with a disposable loopback CA.
  - Python verified the chain against that CA, and the system trust store
    refused it.
  - Chromium accepted only the pinned disposable leaf key.
  - Playwright's request client used `NODE_EXTRA_CA_CERTS`.
- Database: disposable `ums_vendor_console` on the native PostgreSQL 17.11
  qualification cluster (55438). Two synthetic operators: one with all
  console grants except signing, and one that may only view customers.
- Result: **9 passed** (Chromium desktop).
  - Unauthenticated access is redirected to sign-in, and a wrong password is
    refused.
  - Cookie flags hold, and script cannot read the session.
  - Customer creation and search are audited (`customer.created`).
  - An API credential is shown once, absent from the listing, then revoked.
  - Signing navigation is hidden, and a forced `/console/activate/` is 403.
  - The viewer's navigation shows only Overview and Customers. Audit,
    customer creation, credentials and licenses are 403 for it.
  - A POST without a CSRF token is refused for a write-capable operator,
    and nothing is created.
  - Sign-out ends the session, and Django admin refuses a non-staff
    operator.
- Not covered: license signing, export, online request review and signing
  keys. These need a disposable signing key in the console host, which is
  the next console task. Production signing infrastructure stays an owner
  decision.

## Checkpoint 2026-12-13: edge protocol catalog (`21f84c1`)

- `register_edge_protocols --actor` idempotently registers `edge.modbus`,
  `edge.snmp`, `edge.snmp.events` and `edge.mqtt`. It never grants them to
  existing customers.
- 31 tests passed on memory and on PostgreSQL (cross-repository).
- Console browser coverage is open for protocol entitlement selection,
  signing, review approval and rejection, renewal, revocation, reinstatement
  and audit.

## Checkpoint 2026-12-14: console licensing workflow in the browser (`ea6b51c`, `4169aff`)

- New console action: the license page shows the license's state in the
  installation's latest signed trust snapshot. Operators with
  `publish_license_trust` can revoke or reinstate the license with a reason.
  Each action publishes a newly signed snapshot (audited as
  `TRUST_PUBLISHED`). Without a configured trust root nothing is published.
- `qualification/console/serve.py prepare` now generates a disposable signing
  key and a separate disposable trust root in the state directory, registers
  the signing key and the edge catalog, and creates two fresh installations
  per run.
- Production-mode browser run (DEBUG off, Secure cookies, CSRF, TLS on
  loopback, PostgreSQL 17): 15 passed, covering both `console.spec.ts` and
  `licensing.spec.ts`. The licensing spec covers:
  - customer and installation selection;
  - a plan with `bms.edge`, `edge.modbus`, `edge.snmp`, `edge.snmp.events`
    and `edge.mqtt`;
  - offline signing, and an export whose signature is verified against the
    registered public key;
  - renewal, and refusal of a stale renewal;
  - revocation and reinstatement;
  - online request rejection and approval;
  - signing-key registration;
  - refusal of an operator without signing grants, and of a viewer holding a
    valid CSRF token;
  - the audit history.
- Vendor suite: 32 tests OK on PostgreSQL (1 skipped) and in memory. The
  PostgreSQL run found that the new trust audit assertion relied on
  SQLite's case-insensitive `contains`; it now matches the exact action.
- Still open: a run behind the real vendor TLS proxy at deployment, and the
  Track E browser scenario.
