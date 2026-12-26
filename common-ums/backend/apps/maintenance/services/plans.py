import re
from uuid import UUID

from apps.audit.services.writer import AuditWriter
from apps.business.services.indicators import _datetime
from apps.configuration.models import EquipmentAsset
from apps.maintenance.models import MaintenancePlan
from apps.maintenance.services.orders import asset_device
from apps.organizations.models import Organization
from django.core.exceptions import PermissionDenied
from django.db import transaction

PLAN_FIELDS = {"asset", "code", "title", "anchor", "interval_days", "checklist"}


@transaction.atomic
def configure_time_plan(raw, *, organization_id, actor, publish):
    """Preview or publish a recurring time-based plan; identical republication is a no-op."""
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    if (
        not isinstance(raw, dict)
        or raw.keys() != PLAN_FIELDS
        or not isinstance(raw["code"], str)
        or not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,63}", raw["code"])
        or not isinstance(raw["title"], str)
        or not 1 <= len(raw["title"].strip()) <= 180
        or type(raw["interval_days"]) is not int
        or not 1 <= raw["interval_days"] <= 365
    ):
        raise ValueError("Invalid maintenance plan manifest.")
    org = Organization.objects.select_for_update(of=("self",)).get(
        public_id=organization_id, is_active=True, tenant__status="ACTIVE"
    )
    asset = EquipmentAsset.objects.get(public_id=UUID(raw["asset"]), device__organization=org)
    asset_device(org, asset)
    anchor = _datetime(raw["anchor"])
    defaults = {
        "title": raw["title"].strip(),
        "anchor": anchor,
        "interval_days": raw["interval_days"],
        "checklist": raw["checklist"],
    }
    plan = MaintenancePlan.objects.filter(asset=asset, code=raw["code"]).first()
    if plan:
        if not plan.is_active or any(
            getattr(plan, key) != value for key, value in defaults.items()
        ):
            raise ValueError("This plan already exists with different settings.")
        return plan, False
    plan = MaintenancePlan(asset=asset, code=raw["code"], next_due_at=anchor, **defaults)
    plan.full_clean()
    if publish:
        plan.save()
        AuditWriter.write(
            category="MAINTENANCE",
            action="PUBLISH",
            actor_user=actor,
            organization=org,
            object_type="MaintenancePlan",
            object_id=str(plan.public_id),
        )
    return plan, publish
