"""Independent edge collection entitlements, one per industrial protocol family.

Codes match the Common UMS backend (`apps/capabilities/effective.py`). Registering them only
adds catalog rows: no plan, issued license or customer gains a feature until an operator
deliberately selects it in a plan and signs a new license.
"""

from django.db import transaction

from licensing.models import AuditEvent, ProductFeature, ProductModule

EDGE_MODULE = ("edge", "Edge protocol collection")
EDGE_PROTOCOL_FEATURES = (
    ("edge.modbus", "Modbus TCP, RTU and RTU over TCP collection"),
    ("edge.snmp", "SNMP polling"),
    ("edge.snmp.events", "SNMP trap and inform reception"),
    ("edge.mqtt", "MQTT telemetry subscriptions"),
)


@transaction.atomic
def register_edge_protocol_features(actor):
    """Create missing catalog rows; never reactivate, relabel or move existing ones."""
    module, created_module = ProductModule.objects.get_or_create(
        code=EDGE_MODULE[0], defaults={"label": EDGE_MODULE[1]}
    )
    created = [module.code] if created_module else []
    for code, label in EDGE_PROTOCOL_FEATURES:
        feature, made = ProductFeature.objects.get_or_create(
            code=code, defaults={"label": label, "module": module}
        )
        if not made and feature.module_id != module.pk:
            raise ValueError(f"{code} already exists under module {feature.module.code}.")
        if made:
            created.append(code)
    if created:
        AuditEvent.objects.create(
            actor=actor, action="catalog.edge_protocols_registered", target="edge", detail={"created": created}
        )
    return created
