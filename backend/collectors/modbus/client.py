from collectors.common.base import CollectorConnectionError, CollectorTimeoutError


class ModbusClient:
    def read_registers(self, host, port, unit_id, function_code, address, count, timeout_seconds):
        try:
            from pymodbus.client import ModbusTcpClient
        except ImportError as exc:
            raise CollectorConnectionError("pymodbus is not installed") from exc
        client = ModbusTcpClient(host=host, port=port, timeout=float(timeout_seconds))
        try:
            if not client.connect():
                raise CollectorConnectionError("Unable to connect to Modbus TCP endpoint")
            if function_code == 3:
                result = client.read_holding_registers(
                    address=address, count=count, device_id=unit_id
                )
            elif function_code == 4:
                result = client.read_input_registers(
                    address=address, count=count, device_id=unit_id
                )
            else:
                raise CollectorConnectionError(f"Unsupported Modbus function code: {function_code}")
            if result.isError():
                raise CollectorConnectionError(f"Modbus exception response: {result}")
            return list(result.registers)
        except TimeoutError as exc:
            raise CollectorTimeoutError("Modbus request timed out") from exc
        finally:
            client.close()
