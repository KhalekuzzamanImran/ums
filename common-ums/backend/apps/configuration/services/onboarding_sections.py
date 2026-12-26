"""Configure-phase onboarding sections for protocols, notifications, reports, ESG and licensing.

Each section reuses an existing domain service when one exists. Objects that are
otherwise maintained only through platform administration are created or verified
with the shared create-or-verify helper. Nothing here activates collection,
alert evaluation, maintenance or report schedules.
"""

import json
from datetime import date

from apps.business.models import EmissionFactor
from apps.business.services.emissions import publish_emission_inventory
from apps.catalog.models import DeviceModel, DeviceType, Unit, Utility
from apps.configuration.models import CollectionProfile, CollectionProfileMetric
from apps.credentials.models import CredentialProfile
from apps.devices.bacnet_setup import configure_bacnet
from apps.devices.models import BacnetController, Device, DeviceEndpoint
from apps.devices.protocol_setup import configure_protocol
from apps.licensing.exchange import accept_response
from apps.licensing.models import Installation
from apps.metrics.models import (
    DeviceModelMetric,
    ModbusMetricMapping,
    MqttMetricMapping,
    SnmpMetricMapping,
)
from apps.notifications.models import (
    NotificationChannel,
    NotificationPreference,
    NotificationRecipientGroup,
    NotificationRoute,
    NotificationTemplate,
)
from apps.organizations.models import Location, Role, Site
from apps.protocols.models import ProtocolCapability
from apps.reports.models import ReportDefinition, ReportFormat, ReportParameter
from apps.reports.services.scoped_handlers import INTERACTIVE_REPORTS
from apps.users.models import User

MAPPINGS = {
    "MODBUS": (ModbusMetricMapping, ("function_code", "address")),
    "SNMP": (SnmpMetricMapping, ("oid",)),
    "MQTT": (MqttMetricMapping, ("topic_filter", "value_path")),
}


def _upsert(ctx, *args):
    from apps.configuration.services.onboarding import _upsert as upsert

    return upsert(ctx, *args)


def _entries(document, key, limit=1000):
    from apps.configuration.services.onboarding import _entries as entries

    return entries(document, key, limit)


def license_section(ctx, document):
    if not isinstance(document, dict) or document.keys() != {"response"}:
        raise ValueError("license needs the signed vendor response object.")
    if not Installation.objects.exists():
        raise ValueError("Establish the installation identity before importing a license.")
    raw = json.dumps(document["response"], separators=(",", ":")).encode()
    installed = accept_response(raw, tenant_id=ctx.tenant.public_id, actor=ctx.actor)
    ctx.actions.append(
        {
            "section": "license",
            "ref": None,
            "action": "APPLIED",
            "id": str(installed.public_id),
        }
    )


def credentials_section(ctx, entries):
    """Bind manifest references to existing credential profiles; secrets are never declared."""
    for row in entries:
        profile = CredentialProfile.objects.filter(
            public_id=row["id"], organization=ctx.organization, is_active=True
        ).first()
        if profile is None:
            raise ValueError(f"Credential {row['id']} is unavailable in this organization.")
        ctx.define(row.get("ref"), profile, section="credentials", action="UNCHANGED")


def collection_section(ctx, document):
    """Protocol capabilities, shared collection profiles and register/OID/topic mappings."""
    for row in _entries(document, "capabilities", 200):
        _upsert(
            ctx,
            "collection.capabilities",
            row.get("ref"),
            ProtocolCapability,
            {
                "device_model": ctx.obj(row["device_model"], DeviceModel),
                "protocol": row["protocol"],
            },
            {
                "can_poll": row.get("can_poll", True),
                "can_subscribe": row.get("can_subscribe", False),
                "can_receive_events": row.get("can_receive_events", False),
            },
        )
    for row in _entries(document, "profiles", 100):
        profile = _upsert(
            ctx,
            "collection.profiles",
            row.get("ref"),
            CollectionProfile,
            {"organization": None, "code": row["code"]},
            {
                "name": row["name"],
                "device_type": ctx.obj(row["device_type"], DeviceType)
                if row.get("device_type")
                else None,
                "interval_seconds": row.get("interval_seconds", 60),
                "timeout_seconds": row.get("timeout_seconds", 3),
                "retry_count": row.get("retry_count", 1),
            },
        )
        for order, value in enumerate(row.get("measurements", [])):
            measurement = ctx.obj(value, DeviceModelMetric)
            CollectionProfileMetric.objects.get_or_create(
                profile=profile,
                device_model_metric=measurement,
                defaults={"sort_order": order},
            )
    for row in _entries(document, "mappings", 1000):
        if row.get("protocol") not in MAPPINGS:
            raise ValueError("Mapping protocol must be MODBUS, SNMP or MQTT.")
        model, keys = MAPPINGS[row["protocol"]]
        fields = dict(row["fields"])
        measurement = ctx.obj(row["measurement"], DeviceModelMetric)
        lookup = {"device_model_metric": measurement, **{key: fields.pop(key) for key in keys}}
        _upsert(ctx, "collection.mappings", row.get("ref"), model, lookup, fields)


def protocols_section(ctx, entries):
    """Stage and publish a protocol revision; the endpoint and assignment stay inactive."""
    for row in entries:
        device = ctx.obj(row["device"], Device)
        document = ctx.resolve(row["document"])
        common = {
            "actor": ctx.actor,
            "tenant_id": ctx.tenant.public_id,
            "device_id": device.public_id,
            "document": document,
        }
        configure_protocol(**common, action="stage")
        result = configure_protocol(**common, action="publish")
        if result["collection_active"]:  # pragma: no cover - guarded by the protocol service
            raise ValueError("Onboarding must not activate collection.")
        endpoint = DeviceEndpoint.objects.get(public_id=result["endpoint"])
        ctx.define(row.get("ref"), endpoint, section="protocols", action="APPLIED")


def bacnet_section(ctx, entries):
    for row in entries:
        device = ctx.obj(row["device"], Device)
        result = configure_bacnet(
            actor=ctx.actor,
            tenant_id=ctx.tenant.public_id,
            device_id=device.public_id,
            document=ctx.resolve(row["document"]),
            apply=True,
        )
        controller = BacnetController.objects.get(public_id=result["controller"])
        ctx.define(row.get("ref"), controller, section="bacnet", action="APPLIED")


def emissions_section(ctx, document):
    for row in _entries(document, "factors", 200):
        utility = ctx.resolve(row["utility"])
        _upsert(
            ctx,
            "emissions.factors",
            row.get("ref"),
            EmissionFactor,
            {
                "organization": ctx.organization,
                "name": row["name"],
                "valid_from": date.fromisoformat(row["valid_from"]),
            },
            {
                "utility": Utility.objects.get(public_id=utility),
                "factor": row["factor"],
                "input_unit": Unit.objects.get(code=row["input_unit"]),
                "output_unit": Unit.objects.get(code=row["output_unit"]),
                "valid_to": date.fromisoformat(row["valid_to"]) if row.get("valid_to") else None,
                "source": row["source"],
            },
        )
    for row in _entries(document, "inventories", 50):
        result = publish_emission_inventory(
            ctx.resolve(row["document"]),
            actor=ctx.actor,
            organization_id=ctx.organization.public_id,
            publish=True,
        )
        ref = row.get("ref")
        if ref:
            ctx.refs[ref] = (None, result["revision"])
        ctx.actions.append(
            {"section": "emissions", "ref": ref, "action": "APPLIED", "id": result["revision"]}
        )


def _optional(ctx, value, model):
    return ctx.obj(value, model) if value else None


def notifications_section(ctx, document):
    org = ctx.organization
    for row in _entries(document, "channels", 50):
        credential = _optional(ctx, row.get("credential"), CredentialProfile)
        if credential is not None and credential.organization_id != org.pk:
            raise ValueError("Notification credentials must belong to the organization.")
        _upsert(
            ctx,
            "notifications.channels",
            row.get("ref"),
            NotificationChannel,
            {"organization": org, "code": row["code"]},
            {
                "name": row["name"],
                "channel_type": row["type"],
                "credential": credential,
                "configuration": row.get("configuration", {}),
            },
        )
    for row in _entries(document, "recipient_groups", 50):
        group = _upsert(
            ctx,
            "notifications.recipient_groups",
            row.get("ref"),
            NotificationRecipientGroup,
            {"organization": org, "name": row["name"]},
            {},
        )
        members = {ctx.obj(member, User).pk for member in row.get("members", [])}
        current = set(group.members.values_list("pk", flat=True))
        if current and current != members:
            raise ValueError(f"Recipient group {row['name']} has different members.")
        group.members.set(members)
    for row in _entries(document, "preferences", 500):
        # Delivery is opt-in per recipient; SMS addresses keep their separate approval path.
        _upsert(
            ctx,
            "notifications.preferences",
            row.get("ref"),
            NotificationPreference,
            {"organization": org, "user": ctx.obj(row["user"], User)},
            {
                "web_enabled": bool(row.get("web", True)),
                "email_enabled": bool(row.get("email", False)),
            },
        )
    for row in _entries(document, "templates", 50):
        _upsert(
            ctx,
            "notifications.templates",
            row.get("ref"),
            NotificationTemplate,
            {"organization": org, "code": row["code"]},
            {
                "event_type": row["event_type"],
                "subject_template": row.get("subject", ""),
                "body_template": row["body"],
            },
        )
    for row in _entries(document, "routes", 200):
        selectors = {
            "recipient_user": _optional(ctx, row.get("recipient_user"), User),
            "recipient_group": _optional(
                ctx, row.get("recipient_group"), NotificationRecipientGroup
            ),
            "recipient_role": _optional(ctx, row.get("recipient_role"), Role),
        }
        if sum(value is not None for value in selectors.values()) != 1:
            raise ValueError("Each route needs exactly one recipient user, group or role.")
        values = {
            "channel": ctx.obj(row["channel"], NotificationChannel),
            **selectors,
            "template": _optional(ctx, row.get("template"), NotificationTemplate),
            "event_type": row["event_type"],
            "minimum_severity": row.get("minimum_severity", "WARNING"),
            "site": _optional(ctx, row.get("site"), Site),
            "location": _optional(ctx, row.get("location"), Location),
            "device": _optional(ctx, row.get("device"), Device),
            # Escalation tiers are delayed routes that stop once an alert is acknowledged.
            "delay_seconds": row.get("delay_seconds", 0),
            "suppress_if_acknowledged": row.get("suppress_if_acknowledged", False),
        }
        if values["channel"].organization_id != org.pk:
            raise ValueError("Routes must use a channel of the onboarded organization.")
        existing = NotificationRoute.objects.filter(**values).first()
        if existing is not None:
            ctx.define(row.get("ref"), existing, section="notifications.routes", action="UNCHANGED")
            continue
        route = NotificationRoute(**values)
        route.full_clean()
        route.save()
        ctx.define(row.get("ref"), route, section="notifications.routes", action="CREATED")


def report_definitions_section(ctx, entries):
    for row in entries:
        handler = row["handler"]
        if handler not in INTERACTIVE_REPORTS:
            raise ValueError(f"Report handler {handler} is not a registered scoped source.")
        formats = row.get("formats", ["CSV"])
        if not formats or any(item not in ReportFormat.values for item in formats):
            raise ValueError("Report formats must be CSV, XLSX or PDF.")
        definition = _upsert(
            ctx,
            "report_definitions",
            row.get("ref"),
            ReportDefinition,
            {"organization": ctx.organization, "code": row["code"]},
            {
                "name": row["name"],
                "handler_key": handler,
                "data_source": handler.split(".")[0],
                "allowed_formats": formats,
                "default_format": formats[0],
            },
        )
        declared = {
            item["key"]: (item["type"], bool(item.get("required", False)))
            for item in row.get("parameters", [])
        }
        current = {
            item.key: (item.data_type, item.is_required) for item in definition.parameters.all()
        }
        if current and current != declared:
            raise ValueError(f"Report definition {row['code']} has different parameters.")
        for order, (key, (data_type, required)) in enumerate(declared.items()):
            if key not in current:
                ReportParameter.objects.create(
                    definition=definition,
                    key=key,
                    label=key,
                    data_type=data_type,
                    is_required=required,
                    display_order=order,
                )
