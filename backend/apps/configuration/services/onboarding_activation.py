"""Explicit activation lifecycle for an onboarded organization.

Configuration and activation are separate decisions. Activation enables live
behavior selectively: edge collector registration and controller publication,
alert evaluation, maintenance plans and report schedules. Every step reuses the
existing domain service, runs atomically, is idempotent and is audited.
Preview executes the activation and rolls it back, so it can produce no
persistent side effects; collector credentials are only returned by a real
activation and are never stored in revision evidence.
"""

from apps.alerts.management.commands.configure_derived_alert import Command as DerivedAlert
from apps.alerts.management.commands.configure_measurement_monitor import (
    Command as MeasurementMonitor,
)
from apps.alerts.management.commands.configure_numeric_alert import Command as NumericAlert
from apps.alerts.models import AlertRule
from apps.audit.services.writer import AuditWriter
from apps.configuration.models import DeviceCollectionAssignment, OnboardingRevision
from apps.configuration.services.schedules import CollectionScheduleService
from apps.devices.models import BacnetController, Device, DeviceEndpoint
from apps.edge.models import EdgeAssignment, EdgeCollector, EdgeRevision
from apps.edge.services import change_credential, publish_controller, register_collector
from apps.maintenance.management.commands.configure_runtime_maintenance import (
    Command as RuntimeMaintenance,
)
from apps.maintenance.models import MaintenancePlan
from apps.maintenance.services.plans import configure_time_plan
from apps.organizations.models import Organization, Site
from apps.reports.models import ReportDefinition, ReportSchedule
from apps.reports.services.scheduling import configure_schedule, set_schedule_active
from apps.scheduler.models import CollectionSchedule
from apps.users.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction

SCHEMA = "common_ums.activation.v1"
SECTIONS = {
    "schema",
    "organization",
    "edge",
    "collection",
    "alerts",
    "maintenance",
    "schedules",
    "deactivate",
}
POLLING = ("MODBUS_TCP", "MODBUS_RTU", "MODBUS_RTU_TCP", "SNMP")


class _PreviewRollback(Exception):
    pass


class _Activation:
    def __init__(self, organization, actor, references):
        self.organization = organization
        self.actor = actor
        self.references = dict(references)
        self.actions = []
        self.credentials = {}

    def resolve(self, value):
        if isinstance(value, str) and value.startswith("@"):
            if value[1:] not in self.references:
                raise ValueError(f"Unknown reference {value}.")
            return self.references[value[1:]]
        if isinstance(value, dict):
            return {key: self.resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.resolve(item) for item in value]
        return value

    def record(self, section, ref, action, public_id):
        if ref:
            self.references[ref] = str(public_id)
        self.actions.append(
            {"section": section, "ref": ref, "action": action, "id": str(public_id)}
        )


def _edge(run, entries):
    tenant = run.organization.tenant
    for row in entries:
        site = Site.objects.get(
            public_id=run.resolve(row["site"]), organization=run.organization, is_active=True
        )
        collector = EdgeCollector.objects.filter(
            site=site, name=row["name"], is_active=True
        ).first()
        if collector is None:
            collector, token = register_collector(
                actor=run.actor,
                tenant_id=tenant.public_id,
                site_id=site.public_id,
                name=row["name"],
            )
            run.credentials[row.get("ref") or str(collector.public_id)] = token
            run.record("edge.collectors", row.get("ref"), "CREATED", collector.public_id)
        else:
            run.record("edge.collectors", row.get("ref"), "UNCHANGED", collector.public_id)
        for value in row.get("controllers", []):
            controller = BacnetController.objects.get(public_id=run.resolve(value))
            assigned = EdgeAssignment.objects.filter(
                collector=collector, controller=controller, is_active=True
            ).exists()
            if assigned:
                run.record("edge.controllers", None, "UNCHANGED", controller.public_id)
                continue
            revision = publish_controller(
                actor=run.actor,
                tenant_id=tenant.public_id,
                collector_id=collector.public_id,
                controller_id=controller.public_id,
            )
            run.record("edge.controllers", None, "ACTIVATED", revision.public_id)


def _alerts(run, document):
    org_id = run.organization.public_id
    handlers = (
        ("numeric", lambda raw: NumericAlert._configure(raw, run.actor, org_id, True), "rule"),
        (
            "monitors",
            lambda raw: MeasurementMonitor._configure(raw, org_id, run.actor, True),
            "monitor",
        ),
        ("derived", lambda raw: DerivedAlert._configure(raw, org_id, run.actor, True), "rule"),
    )
    rules = AlertRule.objects.filter(organization=run.organization)
    for key, configure, field in handlers:
        for row in document.get(key, []):
            before = rules.count()
            result = configure(run.resolve(row["document"]))
            action = "ACTIVATED" if rules.count() > before else "UNCHANGED"
            run.record(f"alerts.{key}", row.get("ref"), action, result[field])


def _maintenance(run, document):
    org_id = run.organization.public_id
    for row in document.get("time", []):
        plan, created = configure_time_plan(
            run.resolve(row["document"]), organization_id=org_id, actor=run.actor, publish=True
        )
        run.record(
            "maintenance.time",
            row.get("ref"),
            "ACTIVATED" if created else "UNCHANGED",
            plan.public_id,
        )
    plans = MaintenancePlan.objects.filter(asset__device__organization=run.organization)
    for row in document.get("runtime", []):
        before = plans.count()
        result = RuntimeMaintenance._configure(
            run.resolve(row["document"]), org_id, run.actor, True
        )
        action = "ACTIVATED" if plans.count() > before else "UNCHANGED"
        run.record("maintenance.runtime", row.get("ref"), action, result["plan"])


def _schedules(run, entries):
    for row in entries:
        owner = User.objects.get(public_id=run.resolve(row["execution_user"]))
        definition = ReportDefinition.objects.get(
            public_id=run.resolve(row["definition"]), organization=run.organization
        )
        schedule = ReportSchedule.objects.filter(
            organization=run.organization,
            definition=definition,
            name=row["name"],
            execution_actor=owner,
        ).first()
        if schedule is None:
            # The declared execution user owns the schedule and its authorization.
            schedule = configure_schedule(
                organization=run.organization,
                actor=owner,
                definition_id=definition.public_id,
                name=row["name"],
                expression=row["expression"],
                zone=row.get("zone", "UTC"),
                output_format=row["output_format"],
                parameters=run.resolve(row.get("parameters", {})),
                lookback_hours=row.get("lookback_hours"),
            )
        was_active = schedule.is_active
        set_schedule_active(
            organization=run.organization, actor=owner, schedule_id=schedule.public_id, active=True
        )
        run.record(
            "schedules",
            row.get("ref"),
            "UNCHANGED" if was_active else "ACTIVATED",
            schedule.public_id,
        )


def _deactivate_rows(run, model, values, field, section):
    for value in values:
        row = model.objects.get(public_id=run.resolve(value), **{field: run.organization})
        if row.is_active:
            row.is_active = False
            row.save(update_fields=["is_active", "updated_at"])
            AuditWriter.write(
                category="ONBOARDING",
                action="DEACTIVATE",
                actor_user=run.actor,
                organization=run.organization,
                object_type=model.__name__,
                object_id=str(row.public_id),
            )
        run.record(section, None, "DEACTIVATED", row.public_id)


def _polling(run, value):
    device = Device.objects.select_related("organization").get(
        public_id=run.resolve(value), organization=run.organization, is_active=True
    )
    endpoints = list(
        DeviceEndpoint.objects.filter(device=device, protocol__in=POLLING).order_by("pk")[:2]
    )
    if len(endpoints) != 1:
        raise ValueError(f"Device {device.code} needs exactly one commissioned polling endpoint.")
    assignment = DeviceCollectionAssignment.objects.filter(device=device).first()
    if assignment is None:
        raise ValueError(f"Device {device.code} has no staged collection assignment.")
    return device, endpoints[0], assignment


def _audit(run, action, instance):
    AuditWriter.write(
        category="ONBOARDING",
        action=action,
        actor_user=run.actor,
        organization=run.organization,
        object_type=instance.__class__.__name__,
        object_id=str(instance.public_id),
    )


def _collection(run, entries):
    """Explicitly activate staged legacy polling for named devices."""
    for row in entries:
        device, endpoint, assignment = _polling(run, row["device"])
        schedule = CollectionSchedule.objects.filter(device=device, is_active=True).first()
        if endpoint.is_active and assignment.is_active and schedule is not None:
            run.record("collection", row.get("ref"), "UNCHANGED", schedule.public_id)
            continue
        endpoint.is_active = True
        endpoint.save(update_fields=["is_active", "updated_at"])
        assignment.is_active = True
        assignment.save(update_fields=["is_active", "updated_at"])
        schedule = CollectionScheduleService.rebuild_for_assignment(assignment, actor=run.actor)
        _audit(run, "ACTIVATE_COLLECTION", schedule)
        run.record("collection", row.get("ref"), "ACTIVATED", schedule.public_id)


def _deactivate(run, document):
    for value in document.get("collection", []):
        device, endpoint, assignment = _polling(run, value)
        CollectionSchedule.objects.filter(device=device).update(is_active=False)
        for instance in (assignment, endpoint):
            if instance.is_active:
                instance.is_active = False
                instance.save(update_fields=["is_active", "updated_at"])
        _audit(run, "DEACTIVATE_COLLECTION", assignment)
        run.record("deactivate.collection", None, "DEACTIVATED", device.public_id)
    for value in document.get("schedules", []):
        schedule = ReportSchedule.objects.get(
            public_id=run.resolve(value), organization=run.organization
        )
        set_schedule_active(
            organization=run.organization,
            actor=schedule.execution_actor,
            schedule_id=schedule.public_id,
            active=False,
        )
        run.record("deactivate.schedules", None, "DEACTIVATED", schedule.public_id)
    _deactivate_rows(
        run, AlertRule, document.get("alert_rules", []), "organization", "deactivate.alert_rules"
    )
    plans = [
        MaintenancePlan.objects.get(
            public_id=run.resolve(value), asset__device__organization=run.organization
        ).public_id
        for value in document.get("maintenance_plans", [])
    ]
    for public_id in plans:
        plan = MaintenancePlan.objects.get(public_id=public_id)
        if plan.is_active:
            plan.is_active = False
            plan.save(update_fields=["is_active", "updated_at"])
            AuditWriter.write(
                category="ONBOARDING",
                action="DEACTIVATE",
                actor_user=run.actor,
                organization=run.organization,
                object_type="MaintenancePlan",
                object_id=str(plan.public_id),
            )
        run.record("deactivate.maintenance_plans", None, "DEACTIVATED", plan.public_id)
    for value in document.get("collectors", []):
        collector = EdgeCollector.objects.get(
            public_id=run.resolve(value), site__organization=run.organization
        )
        if collector.is_active:
            # The existing audited revocation also invalidates the collector credential.
            change_credential(
                actor=run.actor,
                tenant_id=run.organization.tenant.public_id,
                collector_id=collector.public_id,
                revoke=True,
            )
        run.record("deactivate.collectors", None, "DEACTIVATED", collector.public_id)


def _status(organization):
    collectors = []
    for collector in EdgeCollector.objects.filter(site__organization=organization).order_by("pk"):
        latest = EdgeRevision.objects.filter(collector=collector).order_by("-number").first()
        collectors.append(
            {
                "collector": str(collector.public_id),
                "active": collector.is_active,
                "revision": latest.number if latest else None,
                "acknowledged": bool(latest and latest.acknowledged_at),
                "last_heartbeat_at": collector.last_heartbeat_at,
            }
        )
    return {
        "collectors": collectors,
        "active_alert_rules": AlertRule.objects.filter(
            organization=organization, is_active=True
        ).count(),
        "active_maintenance_plans": MaintenancePlan.objects.filter(
            asset__device__organization=organization, is_active=True
        ).count(),
        "active_collection_schedules": CollectionSchedule.objects.filter(
            device__organization=organization, is_active=True
        ).count(),
        "active_schedules": ReportSchedule.objects.filter(
            organization=organization, is_active=True
        ).count(),
    }


def _execute(run, document):
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise ValueError(f"Use activation manifest schema {SCHEMA}.")
    if document.keys() - SECTIONS:
        raise ValueError(f"Unknown activation sections: {sorted(document.keys() - SECTIONS)}.")
    steps = (
        ("deactivate", _deactivate),
        ("edge", _edge),
        ("collection", _collection),
        ("alerts", _alerts),
        ("maintenance", _maintenance),
        ("schedules", _schedules),
    )
    for section, step in steps:
        if section in document:
            try:
                step(run, document[section])
            except (KeyError, TypeError) as exc:
                raise ValueError(f"{section}: missing or invalid field {exc}.") from exc


def _prepare(document, actor):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied
    organization = Organization.objects.select_related("tenant").get(
        public_id=document.get("organization"), is_active=True, tenant__status="ACTIVE"
    )
    latest = (
        OnboardingRevision.objects.filter(organization=organization).order_by("-version").first()
    )
    if latest is None:
        raise ValueError("Apply the onboarding configuration before activation.")
    return _Activation(organization, actor, latest.references), latest


def preview_activation(document, *, actor):
    run, _ = _prepare(document, actor)
    try:
        with transaction.atomic():
            _execute(run, document)
            result = {
                "preview": True,
                "actions": run.actions,
                "status": _status(run.organization),
            }
            raise _PreviewRollback
    except _PreviewRollback:
        return result


@transaction.atomic
def activate_onboarding(document, *, actor):
    from apps.configuration.services.onboarding import _checksum

    run, latest = _prepare(document, actor)
    _execute(run, document)
    if all(action["action"] == "UNCHANGED" for action in run.actions):
        return {
            "preview": False,
            "revision": str(latest.public_id),
            "version": latest.version,
            "actions": run.actions,
            "references": run.references,
            "status": _status(run.organization),
            "collector_credentials": {},
        }
    revision = OnboardingRevision.objects.create(
        tenant=run.organization.tenant,
        organization=run.organization,
        version=latest.version + 1,
        schema=SCHEMA,
        checksum=_checksum(document),
        manifest=document,
        references=run.references,
        actions=run.actions,
        applied_by=actor,
    )
    AuditWriter.write(
        category="ONBOARDING",
        action="ACTIVATE",
        actor_user=actor,
        organization=run.organization,
        object_type="OnboardingRevision",
        object_id=str(revision.public_id),
    )
    return {
        "preview": False,
        "revision": str(revision.public_id),
        "version": revision.version,
        "actions": run.actions,
        "references": run.references,
        "status": _status(run.organization),
        # Returned once for secure transfer to the collector host; never stored.
        "collector_credentials": run.credentials,
    }
