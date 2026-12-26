import asyncio
from dataclasses import dataclass

from collectors.common.base import (
    CollectorAuthenticationError,
    CollectorConnectionError,
    CollectorTimeoutError,
)


@dataclass(frozen=True)
class SnmpReadResult:
    oid: str
    value: object | None
    error: str | None = None


class SnmpClient:
    def get_many(self, host, port, version, credential, oids, timeout_seconds, retries):
        return asyncio.run(
            self._get_many(host, port, version, credential, oids, timeout_seconds, retries)
        )

    async def _get_many(self, host, port, version, credential, oids, timeout_seconds, retries):
        try:
            from pysnmp.hlapi.v3arch.asyncio import (
                CommunityData,
                ContextData,
                ObjectIdentity,
                ObjectType,
                SnmpEngine,
                UdpTransportTarget,
                UsmUserData,
                get_cmd,
            )
        except ImportError as exc:
            raise CollectorConnectionError("pysnmp is not installed") from exc

        if version in {"1", "v1"}:
            auth = CommunityData(credential.get("community", ""), mpModel=0)  # noqa: S508
        elif version in {"2", "2c", "v2c"}:
            auth = CommunityData(credential.get("community", ""), mpModel=1)  # noqa: S508
        elif version in {"3", "v3"}:
            username = credential.get("username")
            if not username:
                raise CollectorAuthenticationError("SNMPv3 username is missing")
            auth = UsmUserData(
                username,
                authKey=credential.get("auth_key"),
                privKey=credential.get("privacy_key"),
            )
        else:
            raise CollectorConnectionError(f"Unsupported SNMP version: {version}")

        try:
            target = await UdpTransportTarget.create(
                (host, int(port)),
                timeout=float(timeout_seconds),
                retries=int(retries),
            )
            error_indication, error_status, error_index, var_binds = await get_cmd(
                SnmpEngine(),
                auth,
                target,
                ContextData(),
                *[ObjectType(ObjectIdentity(oid)) for oid in oids],
            )
        except TimeoutError as exc:
            raise CollectorTimeoutError("SNMP request timed out") from exc
        except Exception as exc:
            raise CollectorConnectionError("SNMP request failed") from exc

        if error_indication:
            text = str(error_indication)
            if "authentication" in text.lower() or "unknown user" in text.lower():
                raise CollectorAuthenticationError("SNMP authentication failed")
            if "timeout" in text.lower():
                raise CollectorTimeoutError("SNMP request timed out")
            raise CollectorConnectionError(f"SNMP error: {text}")
        if error_status:
            return [SnmpReadResult(oid, None, str(error_status.prettyPrint())) for oid in oids]

        by_oid = {str(name): value.prettyPrint() for name, value in var_binds}
        return [
            SnmpReadResult(oid, by_oid.get(oid), None if oid in by_oid else "No value returned")
            for oid in oids
        ]
