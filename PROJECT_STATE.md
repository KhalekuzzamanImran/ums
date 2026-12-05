# Independent collector state

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| EDGE-C01 Durable v1 submission | Bounded SQLite backlog, receipt validation and stable batch IDs | Local persistence and receipt tests passed |
| EDGE-C02 Runtime | Verified TLS client, read-only adapter interface and single-controller supervisor | Local synthetic adapter test passed |
| EDGE-C03 Protocol adapters | Pending | Begin read-only adapter implementation on isolated simulators |
| EDGE-C04 Multi-assignment and replay | Checksum validation primitive | v2 release and 72-hour capacity qualification pending |

Pending observations are retained until a complete durable receipt is returned.
Credential distribution belongs to the approved deployment channel. Use
`uv run --locked python -m unittest discover -s tests` for the local suite.
Live industrial communications require explicit authorization.
