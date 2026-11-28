from collectors.common.base import ProtocolAdapterRegistry
from collectors.modbus.adapter import ModbusTcpAdapter
from collectors.snmp.adapter import SnmpAdapter


def bootstrap_collectors():
    ProtocolAdapterRegistry.register(SnmpAdapter)
    ProtocolAdapterRegistry.register(ModbusTcpAdapter)
