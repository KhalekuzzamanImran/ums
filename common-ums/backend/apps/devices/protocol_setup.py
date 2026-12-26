import re
from ipaddress import ip_address
from struct import calcsize
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.configuration.models import CollectionProfile, DeviceCollectionAssignment
from apps.configuration.services.resolver import CollectionConfigurationService
from apps.credentials.models import CredentialProfile, CredentialType
from apps.devices.models import (
    Device,
    DeviceEndpoint,
    Gateway,
    ModbusRtuEndpointConfig,
    ModbusTcpEndpointConfig,
    MqttEndpointConfig,
    SnmpEndpointConfig,
    SnmpTrapEndpointConfig,
)
from apps.edge.models import EdgeAssignment
from apps.metrics.models import ModbusMetricMapping, MqttMetricMapping, SnmpMetricMapping
from apps.protocols.models import ProtocolCapability, ProtocolCode
from apps.scheduler.models import CollectionSchedule
from apps.tenancy.models import Tenant, TenantStatus
from apps.tenancy.worker_scope import scoped_organizations
from collectors.modbus.decoder import FORMATS
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import DomainNameValidator
from django.db import transaction
from django.db.models import F, Q

RTU = {ProtocolCode.MODBUS_RTU, ProtocolCode.MODBUS_RTU_TCP}
MODBUS = {ProtocolCode.MODBUS_TCP, *RTU}
POLLING = MODBUS | {ProtocolCode.SNMP}
RTU_OPTIONS = {
    "unit_id": (1, 247),
    "timeout_seconds": (1, 60),
    "max_registers_per_request": (1, 125),
}
MQTT_PATH = re.compile(r"(?:\$\.)?[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")
SERIAL_BAUD_RATES = {1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200}
PROTOCOLS = {
    ProtocolCode.MODBUS_TCP: (
        ModbusTcpEndpointConfig,
        ModbusMetricMapping,
        {"unit_id": (0, 255), "timeout_seconds": (1, 60), "max_registers_per_request": (1, 125)},
    ),
    ProtocolCode.MODBUS_RTU: (
        ModbusRtuEndpointConfig,
        ModbusMetricMapping,
        {
            **RTU_OPTIONS,
            "baud_rate": (1200, 115200),
            "parity": ("none", "even", "odd"),
            "stop_bits": (1, 2),
        },
    ),
    ProtocolCode.MODBUS_RTU_TCP: (ModbusRtuEndpointConfig, ModbusMetricMapping, RTU_OPTIONS),
    ProtocolCode.SNMP: (
        SnmpEndpointConfig,
        SnmpMetricMapping,
        {
            "version": ("2c", "3"),
            "timeout_seconds": (1, 60),
            "retries": (0, 10),
            "max_oids_per_request": (1, 100),
        },
    ),
    ProtocolCode.SNMP_TRAP: (
        SnmpTrapEndpointConfig,
        SnmpMetricMapping,
        {"version": ("3",), "receiver": str, "notifications": list},
    ),
    ProtocolCode.MQTT: (
        MqttEndpointConfig,
        MqttMetricMapping,
        {"tls_enabled": bool, "clean_session": bool, "keepalive_seconds": (1, 65535)},
    ),
}
UUID_FIELDS = ("credential", "profile")


def _reference(value):
    try:
        return UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValidationError("References must be public UUIDs.") from exc


def parse_protocol_setup(document):
    fields = {
        "protocol",
        "address",
        "port",
        "credential",
        "profile",
        "options",
        "mappings",
    }
    if not isinstance(document, dict) or not fields <= document.keys() <= fields | {"gateway"}:
        raise ValidationError(
            "Provide protocol, address, port, credential, profile, options and mappings."
        )
    protocol = document["protocol"]
    if not isinstance(protocol, str) or protocol not in PROTOCOLS:
        raise ValidationError("Unsupported commissioning protocol.")
    gateway_id = _reference(document["gateway"]) if "gateway" in document else None
    if (gateway_id is not None) != (protocol in RTU):
        raise ValidationError("Only RTU commissioning requires a gateway reference.")
    address, port = document["address"], document["port"]
    if protocol == ProtocolCode.MODBUS_RTU:
        if (
            not isinstance(address, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", address)
            or port is not None
        ):
            raise ValidationError("Use a collector serial-port alias with a null network port.")
    else:
        if not isinstance(address, str) or "%" in address or not 1 <= len(address) <= 253:
            raise ValidationError("Provide a host name or IP address.")
        try:
            address = str(ip_address(address))
        except ValueError:
            if protocol == ProtocolCode.SNMP_TRAP:
                raise ValidationError("SNMP trap sources require an exact IP address.") from None
            DomainNameValidator(accept_idna=False)(address)
            if protocol == ProtocolCode.MODBUS_RTU_TCP:
                address = address.rstrip(".").lower()
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValidationError("Port must be between 1 and 65,535.")

    options = document["options"]
    rules = PROTOCOLS[protocol][2]
    delivery_key = {"delivery"} if protocol == ProtocolCode.MQTT else set()
    if (
        not isinstance(options, dict)
        or not rules.keys() <= options.keys() <= rules.keys() | delivery_key
    ):
        raise ValidationError("Endpoint options must match the selected protocol.")
    for name, rule in rules.items():
        value = options[name]
        if rule is str:
            valid = isinstance(value, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", value)
        elif rule is list:
            valid = isinstance(value, list) and 1 <= len(value) <= 100
        elif rule is bool:
            valid = type(value) is bool
        elif type(rule[0]) is int:
            valid = type(value) is int and rule[0] <= value <= rule[1]
        else:
            valid = isinstance(value, str) and value in rule
        if not valid:
            raise ValidationError(f"Invalid endpoint option {name}.")
    if "delivery" in options:
        _validate_mqtt_delivery(options["delivery"])
    if protocol == ProtocolCode.MODBUS_RTU and (
        options["baud_rate"] not in SERIAL_BAUD_RATES
        or options["stop_bits"] != (2 if options["parity"] == "none" else 1)
    ):
        raise ValidationError("Use a supported baud rate and RTU parity/stop-bit combination.")
    references = {
        key: _reference(document[key]) if document[key] is not None else None for key in UUID_FIELDS
    }
    if (protocol in POLLING) != (references["profile"] is not None):
        raise ValidationError("Only polling protocols require a collection profile.")
    credential_types = {
        ProtocolCode.SNMP: {
            CredentialType.SNMP_V3 if options.get("version") == "3" else CredentialType.SNMP_V2C
        },
        ProtocolCode.SNMP_TRAP: {CredentialType.SNMP_V3},
        ProtocolCode.MQTT: {CredentialType.USER_PASSWORD, CredentialType.TOKEN},
        **dict.fromkeys(MODBUS, set()),
    }[protocol]
    if protocol in {ProtocolCode.SNMP, ProtocolCode.SNMP_TRAP} and references["credential"] is None:
        raise ValidationError("SNMP commissioning requires a credential reference.")
    if protocol in MODBUS and references["credential"] is not None:
        raise ValidationError("Modbus commissioning does not accept credentials.")
    if protocol == ProtocolCode.MQTT and references["credential"] and not options["tls_enabled"]:
        raise ValidationError("MQTT credential references require TLS.")
    mappings = document["mappings"]
    if not isinstance(mappings, list) or not 1 <= len(mappings) <= 100:
        raise ValidationError("Provide between 1 and 100 mapping UUIDs.")
    mappings = {_reference(value) for value in mappings}
    if len(mappings) != len(document["mappings"]):
        raise ValidationError("Mapping references must be unique.")
    if protocol == ProtocolCode.SNMP_TRAP:
        _validate_trap_notifications(options["notifications"], mappings)
    return protocol, address, port, options, references, credential_types, mappings, gateway_id


def _oid(value):
    return (
        isinstance(value, str)
        and len(value) <= 255
        and re.fullmatch(r"[0-2](?:\.[0-9]{1,10}){1,127}", value)
        and all(str(int(part)) == part and int(part) <= 2**32 - 1 for part in value.split("."))
        and (value[0] == "2" or int(value.split(".")[1]) <= 39)
    )


def _validate_trap_notifications(notifications, mappings):
    found, selected = set(), set()
    for notification in notifications:
        if (
            not isinstance(notification, dict)
            or notification.keys() != {"enterprise_oid", "notification_oid", "mappings"}
            or not _oid(notification["enterprise_oid"])
            or not _oid(notification["notification_oid"])
            or not isinstance(notification["mappings"], list)
            or not 1 <= len(notification["mappings"]) <= 100
        ):
            raise ValidationError("Invalid SNMP notification or varbind configuration.")
        identity = (notification["enterprise_oid"], notification["notification_oid"])
        refs = {_reference(value) for value in notification["mappings"]}
        if identity in found or len(refs) != len(notification["mappings"]) or not refs <= mappings:
            raise ValidationError("Use distinct notifications and declared varbind mappings.")
        if any(str(_reference(value)) != value for value in notification["mappings"]):
            raise ValidationError("Varbind references must use canonical UUIDs.")
        found.add(identity)
        selected |= refs
    if selected != mappings:
        raise ValidationError("Every trap mapping must be assigned to a notification.")


def _validate_mqtt_delivery(delivery):
    if (
        not isinstance(delivery, dict)
        or delivery.keys()
        != {"qos", "allow_retained", "reconnect_min_seconds", "reconnect_max_seconds"}
        or type(delivery["qos"]) is not int
        or not 0 <= delivery["qos"] <= 2
        or type(delivery["allow_retained"]) is not bool
        or type(delivery["reconnect_min_seconds"]) is not int
        or type(delivery["reconnect_max_seconds"]) is not int
        or not 1 <= delivery["reconnect_min_seconds"] <= delivery["reconnect_max_seconds"] <= 3600
    ):
        raise ValidationError("Invalid MQTT QoS, retained-message or reconnect policy.")


def _mapping_contract(mapping, options):
    metric = mapping.device_model_metric.metric
    if metric.value_type == "NUMERIC" and (
        metric.canonical_unit is None or not metric.canonical_unit.is_active
    ):
        raise ValidationError("Numeric mappings require an active engineering unit.")
    if isinstance(mapping, ModbusMetricMapping):
        fields = (
            "function_code",
            "address",
            "register_count",
            "data_type",
            "byte_order",
            "word_order",
        )
        if (
            mapping.function_code not in (3, 4)
            or mapping.data_type not in FORMATS
            or mapping.register_count != calcsize(FORMATS[mapping.data_type]) // 2
            or mapping.register_count > options["max_registers_per_request"]
            or mapping.address + mapping.register_count > 65536
            or mapping.byte_order not in ("BIG", "LITTLE")
            or mapping.word_order not in ("BIG", "LITTLE")
        ):
            raise ValidationError("Invalid read-only Modbus register mapping.")
    elif isinstance(mapping, SnmpMetricMapping):
        if (
            (
                not _oid(mapping.oid)
                if "notifications" in options
                else (
                    not re.fullmatch(r"[0-2](?:\.[0-9]{1,10}){1,127}", mapping.oid)
                    or any(int(part) > 2**32 - 1 for part in mapping.oid.split("."))
                )
            )
            or mapping.data_type != "AUTO"
            or not isinstance(mapping.state_map, dict)
        ):
            raise ValidationError("Invalid SNMP object identifier or decoder settings.")
        fields = ("oid", "data_type", "state_map")
    else:
        if (
            not mapping.topic_filter
            or any(char in mapping.topic_filter for char in "+#\0")
            or mapping.payload_type not in ("JSON", "TEXT")
            or (mapping.payload_type == "TEXT" and mapping.value_path)
            or (
                "delivery" in options
                and (
                    mapping.payload_type != "JSON"
                    or not MQTT_PATH.fullmatch(mapping.value_path)
                    or not MQTT_PATH.fullmatch(mapping.timestamp_path)
                    or (mapping.quality_path and not MQTT_PATH.fullmatch(mapping.quality_path))
                )
            )
            or ("delivery" not in options and (mapping.timestamp_path or mapping.quality_path))
        ):
            raise ValidationError(
                "Use literal MQTT topics with supported payload and path settings."
            )
        fields = ("topic_filter", "payload_type", "value_path")
        if "delivery" in options:
            fields += ("timestamp_path", "quality_path")
    return {
        **{field: getattr(mapping, field) for field in fields},
        "mapping": str(mapping.public_id),
        "measurement": str(mapping.device_model_metric.public_id),
        "unit": metric.canonical_unit.code if metric.canonical_unit_id else None,
        "scale": str(mapping.scale) if mapping.scale is not None else None,
        "offset": str(mapping.offset) if mapping.offset is not None else None,
    }


def _resolve_mappings(device, protocol, mapping_ids, options):
    mapping_model = PROTOCOLS[protocol][1]
    # MQTT dispatches every active mapping for the model, including those outside a manifest.
    available = mapping_model.objects.filter(
        device_model_metric__device_model_id=device.device_model_id, is_active=True
    )
    if protocol in POLLING:
        metric_ids = available.filter(public_id__in=mapping_ids).values("device_model_metric_id")
        available = available.filter(device_model_metric_id__in=metric_ids).order_by(
            "priority", "pk"
        )
    elif protocol == ProtocolCode.SNMP_TRAP:
        available = available.filter(public_id__in=mapping_ids).order_by("pk")
    else:
        available = available.order_by("pk")
    selected = {}
    for mapping in available.select_related("device_model_metric__metric__canonical_unit"):
        key = (
            mapping.public_id
            if protocol == ProtocolCode.SNMP_TRAP
            else (mapping.device_model_metric_id, getattr(mapping, "topic_filter", None))
        )
        if key in selected:
            if protocol == ProtocolCode.MQTT:
                raise ValidationError("A topic may map to a measurement only once.")
            continue
        selected[key] = mapping
    mappings = list(selected.values())
    if {mapping.public_id for mapping in mappings} != mapping_ids or any(
        not mapping.device_model_metric.is_active
        or not mapping.device_model_metric.metric.is_active
        for mapping in mappings
    ):
        raise ValidationError("Use the active mappings actually selected by the protocol runtime.")
    if protocol == ProtocolCode.SNMP and len(mappings) > options["max_oids_per_request"]:
        raise ValidationError("The existing SNMP client sends the configured OIDs in one request.")
    contracts = [_mapping_contract(mapping, options) for mapping in mappings]
    if protocol == ProtocolCode.SNMP_TRAP:
        for contract, mapping in zip(contracts, mappings, strict=True):
            contract["value_type"] = mapping.device_model_metric.metric.value_type
        by_id = {item["mapping"]: item for item in contracts}
        for notification in options["notifications"]:
            selected = [by_id[identifier] for identifier in notification["mappings"]]
            if len({item["oid"] for item in selected}) != len(selected) or len(
                {item["measurement"] for item in selected}
            ) != len(selected):
                raise ValidationError(
                    "A notification must have distinct varbind OIDs and measurements."
                )
    if protocol in MODBUS and len(
        {(item["function_code"], item["address"], item["register_count"]) for item in contracts}
    ) != len(contracts):
        raise ValidationError("Each Modbus register mapping must select a distinct reading.")
    return {mapping.device_model_metric_id for mapping in mappings}, contracts


def commissioning_scope(device):
    return {
        "tenant": str(device.organization.tenant.public_id),
        "organization": str(device.organization.public_id),
        "site": str(device.site.public_id),
        "device": str(device.public_id),
        "location": str(device.location.public_id) if device.location_id else None,
    }


def _resolve_rtu_gateway(device, gateway_id, protocol, address, port, options):
    if gateway_id is None:
        return None
    gateway = Gateway.objects.select_for_update().get(
        public_id=gateway_id, organization=device.organization, site=device.site, is_active=True
    )
    if gateway.max_concurrency != 1:
        raise ValidationError("RTU requires a gateway limited to one outstanding request.")
    peers = DeviceEndpoint.objects.exclude(device=device).filter(
        device__organization=device.organization,
        device__site=device.site,
        protocol=protocol,
        address=address,
        port=port,
    )
    if protocol == ProtocolCode.MODBUS_RTU:
        peers = peers.filter(gateway=gateway)
        serial_options = {
            f"modbus_rtu_config__{name}": options[name]
            for name in ("baud_rate", "parity", "stop_bits")
        }
        if peers.exclude(**serial_options).exists():
            raise ValidationError("Configure the same serial settings for every unit on the bus.")
    elif peers.exclude(gateway=gateway).exists():
        raise ValidationError("Every unit on the TCP listener must share one gateway.")
    if peers.filter(modbus_rtu_config__unit_id=options["unit_id"]).exists():
        raise ValidationError("This RTU unit is already assigned on the bus.")
    return gateway


@transaction.atomic
def configure_protocol(*, actor, tenant_id, device_id, document, action="preview"):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    if action not in {"preview", "stage", "publish"}:
        raise ValueError("Unknown commissioning action.")
    protocol, address, port, options, references, credential_types, mapping_ids, gateway_id = (
        parse_protocol_setup(document)
    )
    tenant = Tenant.objects.select_for_update().get(public_id=tenant_id, status=TenantStatus.ACTIVE)
    device = (
        Device.objects.select_for_update(of=("self",))
        .select_related("organization", "location")
        .get(
            Q(location__isnull=True) | Q(location__site_id=F("site_id")),
            scoped_organizations("organization"),
            public_id=device_id,
            organization__tenant=tenant,
            is_active=True,
            site__is_active=True,
            site__organization_id=F("organization_id"),
        )
    )
    if device.location_id and not device.location.is_active:
        raise ValidationError("The device location must be active.")
    capability_field = (
        "can_poll"
        if protocol in POLLING
        else "can_receive_events"
        if protocol == ProtocolCode.SNMP_TRAP
        else "can_subscribe"
    )
    if not ProtocolCapability.objects.filter(
        device_model_id=device.device_model_id,
        protocol=protocol,
        is_active=True,
        **{capability_field: True},
    ).exists():
        raise ValidationError("The device model does not advertise this collection mode.")
    metric_ids, mappings = _resolve_mappings(device, protocol, mapping_ids, options)
    credential = None
    if references["credential"] is not None:
        credential = CredentialProfile.objects.get(
            public_id=references["credential"],
            organization=device.organization,
            credential_type__in=credential_types,
            is_active=True,
        )

    assignment = DeviceCollectionAssignment.objects.filter(device=device).first()
    if (
        device.endpoints.filter(is_active=True).exists()
        or (assignment and assignment.is_active)
        or CollectionSchedule.objects.filter(device=device, is_active=True).exists()
        or EdgeAssignment.objects.filter(
            controller__endpoint__device=device, is_active=True
        ).exists()
    ):
        raise ValidationError("Existing collection ownership requires a reviewed cutover.")
    collection = None
    if protocol in POLLING:
        profile = CollectionProfile.objects.get(
            Q(organization=device.organization) | Q(organization__isnull=True),
            Q(device_type_id=device.device_model.device_type_id) | Q(device_type__isnull=True),
            public_id=references["profile"],
            is_active=True,
        )
        assignment = assignment or DeviceCollectionAssignment(
            device=device, profile=profile, is_active=False
        )
        if assignment.profile_id != profile.pk:
            raise ValidationError("A different profile is already staged.")
        collection = CollectionConfigurationService.resolve(assignment)
        if (
            set(collection["metric_ids"]) != metric_ids
            or not 1 <= collection["interval_seconds"] <= 86400
            or collection["timeout_seconds"] != options["timeout_seconds"]
            or collection["timeout_seconds"] > collection["interval_seconds"]
            or not 0 <= collection["retry_count"] <= 10
        ):
            raise ValidationError("The polling profile must match the mappings and bounded timing.")
    elif assignment:
        raise ValidationError("Event-driven endpoints cannot have a polling assignment.")

    storage_port = 0 if port is None else port
    if (
        protocol == ProtocolCode.SNMP_TRAP
        and DeviceEndpoint.objects.filter(
            device__organization=device.organization,
            device__site=device.site,
            protocol=protocol,
            address=address,
            port=storage_port,
            credential=credential,
            snmp_trap_config__receiver=options["receiver"],
        )
        .exclude(device=device)
        .exists()
    ):
        raise ValidationError("This authenticated trap source is already assigned at the receiver.")
    gateway = _resolve_rtu_gateway(device, gateway_id, protocol, address, storage_port, options)
    config_model = PROTOCOLS[protocol][0]
    endpoints = list(device.endpoints.all()[:2])
    endpoint = endpoints[0] if endpoints else None
    if endpoint and (
        len(endpoints) > 1
        or (endpoint.protocol, endpoint.address, endpoint.port, endpoint.credential_id)
        != (protocol, address, storage_port, credential.pk if credential else None)
        or endpoint.gateway_id != (gateway.pk if gateway else None)
    ):
        raise ValidationError("Existing staged endpoint differs from the manifest.")
    if endpoint:
        config_fields = (
            (*options, "delivery")
            if protocol == ProtocolCode.MQTT and "delivery" not in options
            else tuple(options)
        )
        staged = config_model.objects.filter(endpoint=endpoint).values(*config_fields).first()
        if staged is not None and not staged.get("delivery") and "delivery" not in options:
            staged.pop("delivery", None)
        if staged != options:
            raise ValidationError("Existing staged endpoint options differ from the manifest.")
    if action == "publish" and (endpoint is None or (assignment and assignment.pk is None)):
        raise ValidationError("Stage the reviewed manifest before publication.")
    if action == "stage" and endpoint is None:
        endpoint = DeviceEndpoint.objects.create(
            device=device,
            protocol=protocol,
            address=address,
            port=storage_port,
            gateway=gateway,
            credential=credential,
            is_active=False,
            is_primary=False,
        )
        config_model.objects.create(endpoint=endpoint, **options)
    assignment_created = action == "stage" and assignment is not None and assignment.pk is None
    if assignment_created:
        assignment.save()
    revision = None
    if action == "publish":
        snapshot = {
            "contract_version": 1,
            "purpose": "commissioning",
            "device": str(device.public_id),
            "endpoint": str(endpoint.public_id),
            "protocol": protocol,
            "address": address,
            "port": port,
            "options": options,
            "credential": str(credential.public_id) if credential else None,
            "collection": collection,
            "mappings": mappings,
        }
        if protocol == ProtocolCode.SNMP_TRAP or "delivery" in options or gateway:
            snapshot["scope"] = commissioning_scope(device)
        if gateway:
            snapshot["gateway"] = str(gateway.public_id)
            snapshot["max_concurrency"] = gateway.max_concurrency
            snapshot["framing"] = "rtu_crc16"
        revision = CollectionConfigurationService.publish_snapshot(device, snapshot, actor=actor)
    if action != "preview":
        AuditWriter.write(
            category="COMMISSIONING",
            action=action.upper(),
            actor_user=actor,
            organization=device.organization,
            object_type="DeviceEndpoint",
            object_id=str(endpoint.public_id),
            metadata={"protocol": protocol, "mappings": len(mappings)},
        )
    return {
        "action": action,
        "protocol": protocol,
        "device": str(device.public_id),
        "endpoint": str(endpoint.public_id) if endpoint else None,
        "mode": "polling" if collection else "event",
        "mappings": len(mappings),
        "revision": revision.revision if revision else None,
        "collection_active": False,
    }
