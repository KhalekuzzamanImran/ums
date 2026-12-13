# Independent collector state

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| EDGE-C01 Durable v1 submission | Bounded SQLite backlog, receipt validation and stable batch IDs | Local persistence and receipt tests passed |
| EDGE-C02 Runtime | Verified TLS client, read-only adapter interface and single-controller supervisor | Local synthetic adapter test passed |
| EDGE-C03 Protocol adapters | In progress | Modbus TCP and RTU over TCP are implemented and tested on loopback simulators. RTU framing (`modbus_rtu.py`) only encodes reads (functions 3/4), validates CRC, unit, function and byte count, and decodes exception frames; serial RTU uses an injected stream opener with no driver bundled. BACnet/IP (`bacnet.py`) is a standard-library client that only encodes confirmed ReadProperty for present-value. It matches replies by device address and invoke ID, decodes REAL, double, unsigned, signed, enumerated and boolean values, and raises on Error, Reject or Abort PDUs; it is tested against a UDP simulator. SNMP and MQTT: see EDGE-C05 and EDGE-C06 |
| EDGE-C04 Multi-controller supervisor | Implemented, locally qualified against a stand-in backend | `supervisor.py`, gated on `Client(experimental_v2=True)`. Per assignment: checksum-validated retrieval, explicit translation of the backend's BACnet publication (numeric object types, present-value only, `timeout_ms`; routed networks refused), validation before acknowledgment, atomic replacement (an unusable revision is never acknowledged and the previous one keeps running), independent schedules, per-endpoint concurrency, failure isolation with bounded backoff, selective removal, retirement on 403/404 (buffer kept), graceful shutdown and a health report. The sender drains FIFO, honors `Retry-After`, uses exponential backoff with jitter, quarantines 400/409/413/422 batches (kept, not deleted) and stops on 401/403 with every batch retained. 6 tests use the real BACnet adapter against loopback UDP simulators. Wire qualification against the real backend v2 routes is still pending (Track E). `ums_edge/qualification.py` runs this code against a backend URL with a loopback synthetic BACnet device, in `full`, `collect-only` and `send-only` modes; `tests/test_qualification.py` passes; the cross-application run is driven from `common-ums` and has not run yet |
| EDGE-C05 SNMP | Implemented, locally qualified | `snmp.py` (pysnmp 7.1, LeXtudio). GET-only polling, SNMPv3 authNoPriv/authPriv with SHA-1/SHA-2 and AES-128/192/256. v2c only with an explicit deployment opt-in; v1, MD5 and DES refused. Secrets come from a `credential_ref` resolved locally and are excluded from `repr`. Timeout and retries are bounded, at most 32 varbinds per request, and response bindings are checked against the request. Errors are classified (TIMEOUT, AUTHENTICATION, PROTOCOL, CONFIGURATION); unavailable or non-numeric OIDs become point diagnostics, never values. `TrapReceiver`: an independent receiver for v3 informs and traps (per sender engine ID) and opt-in v2c, with a bounded queue that counts drops. 5 tests run against an in-process loopback pysnmp agent and notification sender; the agent saw only GET PDUs. Receiver qualification is separate from backend normalized-event ingestion, which does not exist for this path yet |
| EDGE-C06 MQTT | Implemented, locally qualified | `mqtt.py` (Eclipse paho-mqtt 2.2). Subscribe-only, TLS 1.2+ with certificate and host-name verification, username and password from `credential_ref`, exact topics only (no wildcards), QoS 0/1, bounded 4 KiB payloads (a number, or JSON with a numeric field and an optional aware `ts`), de-duplication by (point, time, value), explicit retained semantics (`ignore`, or `accept` only with a payload time), a bounded queue with overflow counting, and paho reconnection with 1–60 s backoff and resubscription. 5 tests, 3 of them against a disposable Eclipse Mosquitto 2.0 container with a synthetic CA, password authentication and an ACL: delivery, duplicates, retained, invalid payloads, bad password, untrusted CA, and reconnection after a broker restart |
| EDGE-C07 Durable buffer qualification | Measured | The SQLite WAL queue (`synchronous=FULL`) survives a killed writer with `integrity_check` ok, FIFO order and only complete batches. Quarantine keeps permanently rejected batches. Measured 2026-12-07 with representative 500-observation v2 batches: 138.07 encoded bytes and 139.5 SQLite bytes per observation (1.0% overhead). 72 hours of 8,000 points every 30 s (69.12 M observations) needs **8.98 GiB**. 1,000 points every 60 s needs 0.56 GiB. **The default 128 MiB buffer holds about 1.0 h and 16 h respectively**, so the 72-hour target requires deployment sizing of `max_bytes` and disk; it is not met by default. Reproduce with `python -m ums_edge.capacity --points N --interval S` |

Backend gap: the backend publishes only BACnet/IP edge configurations, so SNMP and MQTT
adapters run on a declared local configuration shape until the backend publishes them.

Verification (2026-12-07): `uv run --locked python -m unittest discover -s tests` gives 37 tests,
all passing (the Mosquitto tests run when Docker has `eclipse-mosquitto:2.0`). On Windows,
asyncio's proactor logs harmless `WinError 10022` tracebacks for unbound client UDP sockets.

Pending observations are retained until a complete durable receipt is returned.
Credential distribution belongs to the approved deployment channel. Use
`uv run --locked python -m unittest discover -s tests` for the local suite.
Live industrial communications require explicit authorization.

Track E subsequently passed one test in 37 seconds with this collector at
`aa3856c`, backend `49a9551` and licensing authority `e07ebb7`. It used
the real supervisor, a loopback BACnet simulator, Redis-backed HTTPS admission,
durable receipt validation, and refusal after credential revocation with
all unacknowledged data retained. This qualification did not run a browser
or a provisioned 72-hour buffer. The backend test strategy records the
collector suite at 40 tests at this checkpoint.

## Buffer and credential checkpoint (2026-12-10)

Buffer usage is accounted for transactionally, including existing queues.
Pending and quarantined data share the configured capacity. Health reports
include remaining bytes, encoded utilization, filesystem free bytes and
capacity state. The v1 collector keeps sampling while uploads back off.
The credential file loader rereads the mounted token and rejects a change to
the collector UUID. An already refused sender needs an operator restart.

Local suite reported 43 cases with 3 MQTT broker skips because Docker
was inaccessible. Accelerated capacity qualification used 250 points
per 60 seconds, 1,080,000 observations in 4,320 batches, and a 192 MiB
budget. SQLite measured 150,663,168 bytes plus a peak 4,181,832-byte WAL.
Reopening passed integrity checks, retained every batch, and removed one
batch after validating its complete replay receipt. The crash test
separately killed a SQLite writer and verified committed FIFO batches.
The 8,000-point workload and a 72-hour elapsed-duration run remain open.
Next execute backend-driven SNMP and MQTT publication and ingestion with
the committed adapters and isolated equipment simulators.

## Backend publication for SNMP, MQTT and Modbus RTU: blocked on a licensing decision (2026-12-13)

The backend has endpoint configuration models for SNMP, SNMP traps, Modbus
TCP and RTU, and MQTT (`apps/devices/models.py`). It has no edge
publication for them, for two reasons:

- **Owner decision (blocking):** collector admission and publication check
  only the `bms.edge` feature, which licenses BACnet BMS collection. No
  feature code licenses SNMP, MQTT or Modbus edge collection, and reusing
  `bms.edge` would invent capability policy.
- **Engineering, after that decision:**
  - an `EdgeAssignment` that references a `DeviceEndpoint`, not only a
    `BacnetController`;
  - per-protocol point mappings (SNMP OID, MQTT topic and JSON field, Modbus
    register) to measurements, validated like `BacnetPoint`;
  - additive v2 assignment payloads per protocol, matching the collector's
    declared local configuration shapes;
  - an OpenAPI candidate behind a default-off switch;
  - qualification against loopback simulators only.

Until then the collector keeps the declared local configuration shape. No
live equipment has been contacted.

## Checkpoint 2026-12-13: backend-published protocols and SNMP events

- `a378911` translates backend-published Modbus TCP, RTU and RTU-over-TCP,
  SNMP and MQTT assignments.
- `5870448` handles SNMP_TRAP assignments: the published sender and
  notifications are normalized, spooled durably with fixed event IDs, and sent
  to the backend events route (v1.24.0-rc.2). Refused events stay pending.
- Suite: 53 tests OK, 3 skipped (MQTT broker needs Docker).
- The cross-process HTTPS wire run and Track E remain blocked on Docker and
  Redis.

## 2026-12-14: MQTT broker tests executed

Full suite at `4a0dd1d`: 53 tests OK, 0 skipped. The MQTT broker tests ran against a
disposable `eclipse-mosquitto:2.0` over verified TLS. They cover reconnect and
resubscribe after a broker restart, rejection of bad credentials and untrusted
CAs, and duplicate, retained and invalid payloads. The cross-process HTTPS run
with the backend (Track E) is still blocked by host memory.
