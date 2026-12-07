# Independent collector state

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| EDGE-C01 Durable v1 submission | Bounded SQLite backlog, receipt validation and stable batch IDs | Local persistence and receipt tests passed |
| EDGE-C02 Runtime | Verified TLS client, read-only adapter interface and single-controller supervisor | Local synthetic adapter test passed |
| EDGE-C03 Protocol adapters | In progress | Modbus TCP and RTU over TCP are implemented and tested on loopback simulators. RTU framing (`modbus_rtu.py`) only encodes reads (functions 3/4), validates CRC, unit, function and byte count, and decodes exception frames; serial RTU uses an injected stream opener with no driver bundled. BACnet/IP (`bacnet.py`) is a standard-library client that only encodes confirmed ReadProperty for present-value. It matches replies by device address and invoke ID, decodes REAL, double, unsigned, signed, enumerated and boolean values, and raises on Error, Reject or Abort PDUs; it is tested against a UDP simulator. SNMP and MQTT need vetted library dependencies and are pending |
| EDGE-C04 Multi-assignment and replay | Checksum validation primitive | v2 release and 72-hour capacity qualification pending |

Pending observations are retained until a complete durable receipt is returned.
Credential distribution belongs to the approved deployment channel. Use
`uv run --locked python -m unittest discover -s tests` for the local suite.
Live industrial communications require explicit authorization.
