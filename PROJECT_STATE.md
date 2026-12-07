# Vendor authority state

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| LIC-A01 Vendor RBAC and audit | Django permissions, admin, immutable issuance records | SQLite tests cover unauthorized signing |
| LIC-A02 Compatible offline issuance | Activation binding validation and Ed25519 signing service | Synthetic output verified by the real Common UMS v1 verifier |
| LIC-A03 Vendor activation API and PostgreSQL | Locally qualified | `POST /api/v1/activations/` with hashed `Vendor` machine credentials (`create_api_credential`), HTTPS required, 16 KiB limit; activation history and append-only audit; idempotent retries recorded as `REPLAYED`; consumed activations refused (409); signer outage 503. The suite passes on SQLite and on disposable PostgreSQL 17. On PostgreSQL, four simultaneous activations for one installation issue exactly one license and the others get 409. The cross-repository import into the Common UMS backend passes with only licensed features effective |
| LIC-A04 Revocation and trust lifecycle | Pending vendor approval | Define authenticated revocation distribution, trusted key transitions, reinstatement and continuity |

The private-key file is mounted from the vendor environment. The signing CLI
authenticates the operator and exports to a new file. Deployment policy must
protect the vendor database and signing credentials. Use `uv run --locked python
manage.py test` with the documented ephemeral test settings.
