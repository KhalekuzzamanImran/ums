from decimal import Decimal


class SnmpValueDecoder:
    @staticmethod
    def decode(raw_value, mapping):
        if mapping.state_map:
            key = str(raw_value)
            if key in mapping.state_map:
                return mapping.state_map[key]
        value = raw_value
        if mapping.scale is not None:
            value = Decimal(str(value)) * mapping.scale
        if mapping.offset is not None:
            value = Decimal(str(value)) + mapping.offset
        return value
