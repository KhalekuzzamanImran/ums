# Common UMS independent edge collector

The foundation provides a certificate-validating v1 HTTPS client, a read-only adapter
interface, configuration acknowledgment, and a durable local queue. A batch stays on
disk until the receipt accounts for every observation. A full buffer raises an
explicit error and retains pending records. Run python -m unittest discover -s tests.

Read-only adapters: Modbus TCP and RTU, BACnet/IP, SNMP (v3 GET plus a trap and inform
receiver) and MQTT (TLS subscribe-only). `supervisor.py` runs several v2 controller
assignments independently. `python -m ums_edge.capacity` measures buffer bytes per
observation and the storage needed for 72 hours. See PROJECT_STATE.md for evidence. The v2 checksum primitive follows the
experimental backend contract. Live industrial communications require separate approval.
