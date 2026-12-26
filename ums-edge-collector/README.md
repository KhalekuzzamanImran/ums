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

Use an explicit byte budget appropriate to the workload. The buffer limit
counts encoded pending and quarantined batches together. The queue also
checks free disk, reports capacity and stops admitting new batches when
the capacity or filesystem reserve is exhausted. Existing unacknowledged
batches remain in order. Provision additional disk for SQLite pages,
indexes and the WAL.

Run an accelerated 72-hour storage check on a disposable directory with
an explicit storage budget:

```text
python -m ums_edge.capacity --points 250 --interval 60 --fill-window /path/to/disposable --max-storage-mib 192
```

To rotate a collector credential, use the authorized backend rotation
command and replace the locally mounted credential file atomically once it
has arrived through the approved channel. The loader requires the same
collector identity for the replacement. If the supervisor already stopped on
401 or 403, restart it with the same buffer after placing the new file.
