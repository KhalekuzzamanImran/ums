from uuid import UUID

from apps.capabilities.effective import BMS_TELEMETRY
from apps.workspace.services import validate_definition

# Roles in this template describe measurement bindings, independent of controller addresses.
MEASUREMENTS = {
    "temperature": ("Temperature", "numeric"),
    "humidity": ("Relative humidity", "numeric"),
    "co2": ("CO₂ concentration", "numeric"),
    "fan": ("Fan status", "status"),
    "filter_alarm": ("Filter alarm", "status"),
    "setpoint": ("Setpoint", "numeric"),
    "equipment": ("Equipment status", "status"),
}


def environmental_workspace(device_id: UUID, bindings):
    if not isinstance(bindings, dict) or not bindings or bindings.keys() - MEASUREMENTS.keys():
        raise ValueError("Provide at least one supported environmental measurement binding.")
    widgets = []
    for code, (label, kind) in MEASUREMENTS.items():
        if code not in bindings:
            continue
        if not isinstance(bindings[code], str) or str(UUID(bindings[code])) != bindings[code]:
            raise ValueError("Measurement bindings must be canonical metric UUIDs.")
        index = len(widgets)
        widgets.append(
            {
                "code": code,
                "label": label,
                "kind": kind,
                "device": str(device_id),
                "metric": bindings[code],
                "x": 4 * (index % 3),
                "y": 2 * (index // 3),
                "width": 4,
                "height": 2,
            }
        )
    trend_y = 2 * ((len(widgets) + 2) // 3)
    for index, code in enumerate(
        code for code in ("temperature", "humidity", "co2") if code in bindings
    ):
        widgets.append(
            {
                "code": f"{code}.trend",
                "label": f"{MEASUREMENTS[code][0]} trend",
                "kind": "line",
                "device": str(device_id),
                "metric": bindings[code],
                "x": 0,
                "y": trend_y + 3 * index,
                "width": 12,
                "height": 3,
            }
        )
    permission = (
        "telemetry.view_latestnumerictelemetry"
        if any(widget["kind"] == "numeric" for widget in widgets)
        else "telemetry.view_lateststatetelemetry"
    )
    definition = {
        "navigation": [
            {
                "code": "environment",
                "label": "Environmental monitoring",
                "icon": "chart",
                "route": "dashboard",
                "feature": BMS_TELEMETRY,
                "permission": permission,
                "children": [],
                "order": 100,
            }
        ],
        "dashboards": [
            {"code": "environment", "label": "Environmental monitoring", "widgets": widgets}
        ],
    }
    validate_definition(definition)
    return definition
