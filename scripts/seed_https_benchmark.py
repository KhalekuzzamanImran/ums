"""Commission synthetic BACnet devices inside the disposable HTTPS stack."""

import base64
import json
import os
from uuid import uuid4

import django
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

django.setup()

from apps.capabilities.services import publish_catalog  # noqa: E402
from apps.configuration.services.onboarding import apply_onboarding  # noqa: E402
from apps.configuration.services.onboarding_activation import activate_onboarding  # noqa: E402
from apps.edge.services import publish_controller  # noqa: E402
from apps.licensing.models import Installation  # noqa: E402
from apps.users.models import User  # noqa: E402
from django.utils import timezone  # noqa: E402


def seed(count, *, multicontroller=False):
    collector_count = min(5, count) if multicontroller else count
    actor = User.objects.get(email="qualification-admin@example.test", is_superuser=True)
    vendor = Ed25519PrivateKey.from_private_bytes(
        base64.b64decode(os.environ["UMS_HTTPS_BENCHMARK_PRIVATE_KEY"], validate=True)
    )
    features = ["bms.edge", "bms.telemetry"]
    publish_catalog(
        {
            "modules": [{"code": "bms", "label": "BMS"}],
            "features": [{"code": name, "label": name, "module": "bms"} for name in features],
        },
        actor=actor,
    )
    manifest = {
        "schema": "common_ums.onboarding.v1",
        "tenant": {"code": "https-benchmark", "name": "Synthetic collector benchmark"},
        "organization": {"code": "HTTPSBENCH", "name": "Synthetic collector benchmark"},
    }
    base = apply_onboarding(manifest, actor=actor)
    installation, _ = Installation.objects.get_or_create(singleton=1)
    now = int(timezone.now().timestamp())
    payload = json.dumps(
        {
            "version": 1,
            "algorithm": "Ed25519",
            "key_id": "synthetic-bench",
            "license_id": str(uuid4()),
            "installation_id": str(installation.public_id),
            "tenant_id": base["tenant"],
            "sequence": 1,
            "issued_at": now - 60,
            "not_before": now - 60,
            "expires_at": now + 86400,
            "modules": ["bms"],
            "features": features,
            "device_capacity": count,
            "collector_capacity": collector_count,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    manifest["license"] = {
        "response": {
            "version": 1,
            "payload": base64.b64encode(payload).decode(),
            "signature": base64.b64encode(vendor.sign(payload)).decode(),
        }
    }
    manifest["hierarchy"] = {
        "units": [{"ref": "root", "type": "CONCERN", "code": "BENCH", "name": "Synthetic"}],
        "sites": [{"ref": "site", "code": "BENCH", "name": "Synthetic", "concern": "@root"}],
    }
    manifest["capabilities"] = {"modules": ["bms"], "features": features}
    manifest["users"] = [{"ref": "reader", "email": actor.email}]
    manifest["roles"] = [
        {
            "ref": "report_reader",
            "code": "REPORT_READER",
            "name": "Synthetic report reader",
            "permissions": [
                "reports.add_reportrun",
                "reports.view_reportartifact",
                "telemetry.view_numerictelemetry",
            ],
        }
    ]
    manifest["memberships"] = [{"user": "@reader", "role": "@report_reader"}]
    manifest["report_definitions"] = [
        {
            "ref": "history_report",
            "code": "BENCH_HISTORY",
            "name": "Synthetic device history",
            "handler": "bms.device_history.v1",
            "formats": ["CSV"],
            "parameters": [
                {"key": key, "type": datatype, "required": True}
                for key, datatype in (
                    ("device", "STRING"),
                    ("metric", "STRING"),
                    ("start", "DATETIME"),
                    ("end", "DATETIME"),
                )
            ],
        }
    ]
    manifest["catalog"] = {
        "device_types": [{"ref": "type", "code": "HTTPSBENCH", "name": "Synthetic BACnet"}],
        "manufacturers": [{"ref": "maker", "code": "HTTPSBENCH", "name": "Synthetic BACnet"}],
        "device_models": [
            {
                "ref": "model",
                "manufacturer": "@maker",
                "device_type": "@type",
                "model_number": "HTTPSBENCH",
                "name": "Synthetic BACnet",
            }
        ],
        "metrics": [
            {
                "code": f"bench_{i}",
                "name": f"Synthetic point {i}",
                "semantic": "GAUGE",
                "value_type": "NUMERIC",
            }
            for i in range(80)
        ],
        "measurements": [
            {"ref": f"metric_{i}", "device_model": "@model", "metric": f"bench_{i}"}
            for i in range(80)
        ],
    }
    points = [
        {
            "object_type": 0,
            "object_instance": i,
            "property_identifier": 85,
            "name": f"Synthetic point {i}",
            "metric": f"@metric_{i}",
        }
        for i in range(80)
    ]
    manifest["devices"] = [
        {
            "ref": f"device_{i}",
            "code": f"BENCH-{i}",
            "name": f"Synthetic BACnet {i}",
            "site": "@site",
            "model": "@model",
        }
        for i in range(count)
    ]
    manifest["bacnet"] = [
        {
            "ref": f"controller_{i}",
            "device": f"@device_{i}",
            "document": {
                "controller": {"host": "192.0.2.20", "device_instance": 1000 + i},
                "points": points,
            },
        }
        for i in range(count)
    ]
    provisioned = apply_onboarding(manifest, actor=actor)
    activated = activate_onboarding(
        {
            "schema": "common_ums.activation.v1",
            "organization": provisioned["organization"],
            "edge": [
                {
                    "ref": f"collector_{i}",
                    "name": f"Synthetic collector {i}",
                    "site": "@site",
                    "controllers": [] if multicontroller else [f"@controller_{i}"],
                }
                for i in range(collector_count)
            ],
        },
        actor=actor,
    )
    collectors = [
        {"id": activated["references"][ref], "token": activated["collector_credentials"][ref]}
        for ref in (f"collector_{i}" for i in range(collector_count))
    ]
    refs = provisioned["references"]
    if multicontroller:
        for collector in collectors:
            collector["assignments"] = []
        for index in range(count):
            collector = collectors[index % collector_count]
            revision = publish_controller(
                actor=actor,
                tenant_id=provisioned["tenant"],
                collector_id=collector["id"],
                controller_id=refs[f"controller_{index}"],
                additive=True,
            )
            collector["assignments"].append(revision.payload["assignment_id"])
    return {
        "collectors": collectors,
        "tenant": provisioned["tenant"],
        "organization": provisioned["organization"],
        "definition": refs["history_report"],
        "device": refs["device_0"],
        "metric": refs["metric_0"],
    }


if __name__ == "__main__":
    device_count = int(os.environ["UMS_HTTPS_BENCHMARK_DEVICES"])
    if device_count not in (1, 50, 500):
        raise SystemExit("Unsupported synthetic device count.")
    print(json.dumps(seed(device_count, multicontroller=os.environ.get("UMS_HTTPS_MULTI_CONTROLLER") == "1")))
