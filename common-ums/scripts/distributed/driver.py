"""Distributed Celery/Redis qualification driver (runs inside the isolated project).

Each phase is invoked by scripts/qualify_distributed.ps1 between fault injections.
Tasks are published through the real Redis broker and executed by separate worker
containers; the driver only seeds data, publishes, holds database locks for
deterministic fault windows and observes durable outcomes. Evidence is written to
/qualification/evidence.
"""

import json
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, "/workspace/backend")

import django  # noqa: E402

django.setup()

from config.celery import app  # noqa: E402
from django.conf import settings  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from django.utils import timezone  # noqa: E402

EXCHANGE = Path("/qualification")
STATE = EXCHANGE / "state.json"
EVIDENCE = EXCHANGE / "evidence"
CALCULATION_PERIOD = EXCHANGE / "calculation_period.json"
QUEUES = ("scheduler", "operations", "notifications", "business", "reports", "telemetry")


def record(phase, **values):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    payload = {"phase": phase, "recorded_at": timezone.now().isoformat(), **values}
    (EVIDENCE / f"{phase}.json").write_text(json.dumps(payload, indent=2, default=str))
    print(json.dumps(payload, default=str), flush=True)


def wait_for(description, predicate, timeout, interval=1.0):
    started, last_error = time.monotonic(), None
    while time.monotonic() - started < timeout:
        try:
            value = predicate()
        except Exception as exc:  # noqa: BLE001 - transient broker errors while recovering
            value, last_error = None, f"{exc.__class__.__name__}: {exc}"
        if value:
            return value, round(time.monotonic() - started, 2)
        time.sleep(interval)
    raise SystemExit(
        f"Timed out after {timeout}s waiting for {description}; last error: {last_error}."
    )


def state():
    return json.loads(STATE.read_text())


def verify():
    import redis

    config = connection.settings_dict
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), inet_server_addr() IS NOT NULL")
        database, remote = cursor.fetchone()
    if (
        config["NAME"] != settings.QUALIFICATION_DATABASE_NAME
        or database != settings.QUALIFICATION_DATABASE_NAME
        or config["HOST"] != "postgres"
        or not remote
    ):
        raise SystemExit("Unexpected qualification database identity.")
    broker = redis.Redis.from_url(settings.CELERY_BROKER_URL)
    info = broker.info("server")
    if broker.connection_pool.connection_kwargs["host"] != settings.QUALIFICATION_BROKER_HOST:
        raise SystemExit("Unexpected qualification broker identity.")
    record(
        "verify",
        database=database,
        database_host=config["HOST"],
        broker_host=settings.QUALIFICATION_BROKER_HOST,
        redis_version=info["redis_version"],
        redis_run_id=info["run_id"],
        always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
        acks_late=settings.CELERY_TASK_ACKS_LATE,
        reject_on_worker_lost=settings.CELERY_TASK_REJECT_ON_WORKER_LOST,
        prefetch_multiplier=settings.CELERY_WORKER_PREFETCH_MULTIPLIER,
        visibility_timeout=getattr(settings, "CELERY_BROKER_TRANSPORT_OPTIONS", {}).get(
            "visibility_timeout", "kombu default (3600 s)"
        ),
    )


def seed():
    from django.core.management import call_command

    call_command("migrate", verbosity=0)
    from apps.configuration.services.onboarding_activation import activate_onboarding
    from apps.devices.models import Device
    from tests.test_customer_scenarios import Platform, _reading, utility_manifest

    platform = Platform(settings)
    manifest = utility_manifest()
    # The analyst also executes background calculations, which authorize writes.
    analyst_role = next(role for role in manifest["roles"] if role["ref"] == "analyst")
    analyst_role["permissions"] += [
        "business.add_derivedmetricvalue",
        "business.add_emissioninventoryresult",
    ]
    # Synthetic Modbus endpoint on the isolated network; never real equipment.
    document = manifest["protocols"][0]["document"]
    document.update({"address": "modbus-sim.qualification.test", "port": 5020})
    document["options"]["timeout_seconds"] = 25
    manifest["collection"]["profiles"][0]["timeout_seconds"] = 25
    result = platform.onboard(
        manifest, ["alerts", "business", "maintenance", "notifications", "utility"]
    )
    refs = result["references"]
    genset = Device.objects.get(public_id=refs["genset"])
    ownership = {
        "observed_tenant_id": result["tenant"],
        "observed_organization_id": result["organization"],
        "observed_site_id": str(genset.site.public_id),
        "observed_location_id": str(genset.location.public_id),
    }
    from apps.devices.models import Device as _Device

    boiler = _Device.objects.get(public_id=refs["boiler"])
    _reading(
        genset,
        refs["output_m"],
        timezone.now() - timedelta(hours=2),
        1,
        ownership,
        latest=True,
    )
    _reading(
        genset, refs["hours_m"], timezone.now() - timedelta(seconds=30), 100, ownership, latest=True
    )
    from apps.users.models import User

    operator = User.objects.get(email="operator@scenario-utility.test")
    activation = {
        "schema": "common_ums.activation.v1",
        "organization": result["organization"],
        "alerts": {
            "numeric": [
                {
                    "ref": "high_energy",
                    "document": {
                        "code": "HIGH_ENERGY",
                        "name": "High genset energy",
                        "device": refs["genset"],
                        "metric": refs["energy_m"],
                        "severity": "WARNING",
                        "operator": "GT",
                        "threshold": "90",
                        "clear_operator": "LT",
                        "clear_threshold": "80",
                        "duration_seconds": 0,
                        "clear_duration_seconds": 0,
                    },
                }
            ],
            "monitors": [
                {
                    "ref": "boiler_missing",
                    "document": {
                        "code": "BOILER_MISSING",
                        "name": "Boiler energy missing",
                        "device": refs["boiler"],
                        "metric": refs["energy_m"],
                        "condition": "MISSING",
                        "severity": "WARNING",
                        "max_age_seconds": 60,
                        "evaluation_interval": 15,
                        "abnormal_state": "",
                    },
                },
                {
                    "ref": "output_stale",
                    "document": {
                        "code": "OUTPUT_STALE",
                        "name": "Genset output stale",
                        "device": refs["genset"],
                        "metric": refs["output_m"],
                        "condition": "STALE",
                        "severity": "WARNING",
                        "max_age_seconds": 60,
                        "evaluation_interval": 15,
                        "abnormal_state": "",
                    },
                },
            ],
        },
        "maintenance": {
            "runtime": [
                {
                    "ref": "genset_service",
                    "document": {
                        "asset": refs["genset_asset"],
                        "code": "GENSET_SERVICE",
                        "title": "Genset service",
                        "runtime_role": "operating_hours",
                        "runtime_threshold": "1.5",
                        "max_age_seconds": 3600,
                        "max_gap_seconds": 3600,
                        "modulus": None,
                        "wrap_band": None,
                        "evaluation_actor": str(operator.public_id),
                        "checklist": [],
                    },
                }
            ]
        },
        "schedules": [
            {
                "ref": "hourly_energy",
                "definition": "@energy_report",
                "name": "Hourly energy",
                "expression": "0 * * * *",
                "zone": "UTC",
                "output_format": "CSV",
                "parameters": {"revision": refs["org_energy"]},
                "lookback_hours": 1,
                "execution_user": "@energy_analyst",
            }
        ],
    }
    activated = activate_onboarding(activation, actor=platform.admin)
    _ = boiler
    payload = {
        "tenant": result["tenant"],
        "organization": result["organization"],
        "references": {**refs, **activated["references"]},
        "ownership": ownership,
    }
    STATE.write_text(json.dumps(payload, indent=2))
    (EXCHANGE / "license_keys.json").write_text(settings.LICENSE_VERIFICATION_KEYS)
    record("seed", organization=result["organization"], status=activated["status"])


def _inspect():
    return app.control.inspect(timeout=5)


def registration():
    inspect = _inspect()
    registered = inspect.registered() or {}
    queues = inspect.active_queues() or {}
    expected = {
        "apps.alerts.tasks.evaluate_numeric_rule",
        "apps.notifications.tasks.route_recent_occurrences",
        "apps.notifications.tasks.dispatch_pending",
        "apps.reports.tasks.dispatch_due_reports",
        "apps.reports.tasks.generate_report",
        "apps.maintenance.tasks.dispatch_due_maintenance",
    }
    workers = sorted(name for name in registered if name.startswith("worker-"))
    collectors = sorted(name for name in registered if name.startswith("modbus@"))
    if len(workers) < 2 or len(collectors) != 1:
        raise SystemExit(
            f"Expected two general and one collector worker, found {sorted(registered)}."
        )
    collector_queues = {queue["name"] for queue in queues.get(collectors[0], [])}
    if collector_queues != {"collector.modbus"}:
        raise SystemExit(f"Collector worker consumes {sorted(collector_queues)}.")
    for worker in workers:
        missing = expected - set(registered[worker])
        if missing:
            raise SystemExit(f"{worker} lacks tasks {sorted(missing)}.")
        consumed = {queue["name"] for queue in queues.get(worker, [])}
        if not set(QUEUES) <= consumed:
            raise SystemExit(f"{worker} does not consume {sorted(set(QUEUES) - consumed)}.")
    record(
        "registration",
        workers=workers,
        collector_workers=collectors,
        queues=list(QUEUES),
        collector_queues=sorted(collector_queues),
        checked_tasks=sorted(expected),
    )


def _latest_energy(value):
    from apps.devices.models import Device
    from tests.test_customer_scenarios import _reading

    current = state()
    genset = Device.objects.get(public_id=current["references"]["genset"])
    _reading(
        genset,
        current["references"]["energy_m"],
        timezone.now(),
        value,
        current["ownership"],
        latest=True,
    )


def alerts():
    from apps.alerts.models import AlertInstance, AlertOccurrence, AlertRule
    from apps.alerts.tasks import evaluate_numeric_rule
    from apps.notifications.models import NotificationDelivery

    current = state()
    rule = AlertRule.objects.get(
        organization__public_id=current["organization"], code="HIGH_ENERGY"
    )
    _latest_energy(97)
    # Ten concurrent evaluations across two workers must open exactly one incident.
    results = [
        evaluate_numeric_rule.delay(current["tenant"], str(rule.public_id)) for _ in range(10)
    ]
    _, elapsed = wait_for("evaluations", lambda: all(result.ready() for result in results), 90)
    failures = [str(result.result) for result in results if result.failed()]
    alerts_ = AlertInstance.objects.filter(rule=rule)
    triggered = AlertOccurrence.objects.filter(alert__rule=rule, occurrence_type="TRIGGERED")
    if failures or alerts_.count() != 1 or triggered.count() != 1:
        raise SystemExit(
            f"Evaluation produced {alerts_.count()} alerts and {triggered.count()} "
            f"triggers; failures {failures}."
        )
    deliveries = NotificationDelivery.objects.filter(alert__rule=rule)
    _, routed = wait_for(
        "beat routing and web delivery",
        lambda: deliveries.filter(status="SENT").count() >= 1,
        120,
    )
    sent = deliveries.filter(status="SENT").count()
    escalation = deliveries.filter(route__delay_seconds__gt=0)
    record(
        "alerts",
        concurrent_evaluations=10,
        evaluation_seconds=elapsed,
        incidents=alerts_.count(),
        triggered_occurrences=triggered.count(),
        delivery_seconds=routed,
        sent_deliveries=sent,
        pending_escalations=escalation.filter(status="PENDING").count(),
        escalation_scheduled_for=[row.scheduled_for for row in escalation],
    )


def _due_run(trigger_slot, *, require_new=False):
    from apps.reports.models import ReportRun, ReportRunStatus, ReportSchedule
    from apps.reports.services.scheduling import authorized_scheduled_parameters

    current = state()
    schedule = ReportSchedule.objects.get(public_id=current["references"]["hourly_energy"])
    # Mirrors the dispatcher's durable run creation for a pinned slot.
    run, created = ReportRun.objects.get_or_create(
        schedule=schedule,
        scheduled_for=trigger_slot,
        defaults={
            "organization": schedule.organization,
            "definition": schedule.definition,
            "requested_by": schedule.execution_actor,
            "trigger_type": "SCHEDULED",
            "scheduled_handler_key": schedule.definition.handler_key,
            "status": ReportRunStatus.QUEUED,
            "output_format": schedule.output_format,
            "parameters": authorized_scheduled_parameters(schedule, trigger_slot),
            "requested_at": timezone.now(),
        },
    )
    if require_new and not created:
        raise SystemExit(f"Throughput fixture reused report slot {trigger_slot.isoformat()}.")
    return run


def _hold_generation(phase, *, minutes_ago):
    """Hold the run row so a real worker blocks inside generate_report, then signal."""
    from apps.reports.models import ReportRun
    from apps.reports.tasks import generate_report

    slot = timezone.now().replace(second=0, microsecond=0) - timedelta(minutes=minutes_ago)
    run = _due_run(slot)
    ready, release = EXCHANGE / f"{phase}.ready", EXCHANGE / f"{phase}.release"
    for marker in (ready, release):
        marker.unlink(missing_ok=True)
    with transaction.atomic():
        ReportRun.objects.select_for_update().get(pk=run.pk)
        generate_report.delay(run.pk, state()["tenant"])

        def holder():
            for worker, tasks in (_inspect().active() or {}).items():
                if any(task["name"] == "apps.reports.tasks.generate_report" for task in tasks):
                    return worker
            return None

        worker, _ = wait_for("a worker blocked in generate_report", holder, 60)
        ready.write_text(worker)
        wait_for("orchestrator release", release.exists, 300)
    released = time.monotonic()
    return run, worker, released


def report_crash():
    from apps.reports.models import ReportArtifact, ReportRun

    run, worker, released = _hold_generation("report_crash", minutes_ago=10)
    run_rows = ReportRun.objects.filter(pk=run.pk)
    _, recovered = wait_for(
        "dispatcher re-offer and successful generation",
        lambda: run_rows.filter(status="SUCCEEDED").exists(),
        240,
        interval=2,
    )
    artifacts = ReportArtifact.objects.filter(report_run=run)
    files = [Path(settings.REPORT_STORAGE_ROOT) / artifact.storage_key for artifact in artifacts]
    if artifacts.count() != 1 or not all(path.exists() for path in files):
        raise SystemExit(f"Expected one stored artifact, found {artifacts.count()}.")
    record(
        "report_crash",
        killed_worker=worker,
        recovery_seconds_after_release=recovered,
        run_status="SUCCEEDED",
        runs_for_slot=ReportRun.objects.filter(
            schedule=run.schedule, scheduled_for=run.scheduled_for
        ).count(),
        artifacts=artifacts.count(),
        recovery_mechanism="dispatcher re-offers QUEUED runs; killed transaction rolled back",
        released_monotonic=released,
    )


def report_revocation_check():
    from apps.reports.models import ReportArtifact, ReportRun

    current = state()
    run = (
        ReportRun.objects.filter(schedule__public_id=current["references"]["hourly_energy"])
        .order_by("-scheduled_for")
        .first()
    )
    rows = ReportRun.objects.filter(pk=run.pk)
    wait_for("revoked run to fail", lambda: rows.filter(status="FAILED").exists(), 240, interval=2)
    run.refresh_from_db()
    record(
        "report_revocation",
        run_status=run.status,
        error_code=run.error_code,
        artifacts=ReportArtifact.objects.filter(report_run=run).count(),
    )


def revoke_analyst_source():
    from apps.users.models import User
    from django.contrib.auth.models import Permission

    analyst = User.objects.get(email="analyst@scenario-utility.test")
    role = analyst.organization_memberships.get().role
    role.permissions.remove(Permission.objects.get(codename="view_numerictelemetry"))
    record("revoke_analyst_source", role=role.code)


def restore_analyst_source():
    from apps.users.models import User
    from django.contrib.auth.models import Permission

    analyst = User.objects.get(email="analyst@scenario-utility.test")
    analyst.organization_memberships.get().role.permissions.add(
        Permission.objects.get(codename="view_numerictelemetry")
    )
    record("restore_analyst_source")


def hold_revocation():
    """Hold a queued run while a separate driver process revokes the owner's source grant."""
    _hold_generation("report_revocation", minutes_ago=5)


def maintenance():
    """Beat re-evaluation creates one order; concurrent forced dispatches add none."""
    from apps.devices.models import Device
    from apps.maintenance.models import MaintenancePlan, WorkOrder
    from apps.maintenance.tasks import dispatch_due_maintenance
    from tests.test_customer_scenarios import _reading

    current = state()
    plan = MaintenancePlan.objects.get(public_id=current["references"]["genset_service"])
    genset = Device.objects.get(public_id=current["references"]["genset"])
    orders = WorkOrder.objects.filter(plan=plan)
    _reading(
        genset,
        current["references"]["hours_m"],
        timezone.now(),
        102,
        current["ownership"],
        latest=True,
    )
    # 1. Normal Beat scheduling: due deferral is at most 60 s, Beat runs every 60 s.
    try:
        _, natural = wait_for("Beat-created work order", orders.exists, 180, 2)
    except SystemExit:
        plan.refresh_from_db()
        raise SystemExit(
            f"No work order from Beat: next_due_at={plan.next_due_at}, "
            f"accumulated={plan.runtime_accumulated}, "
            f"last_observed={plan.runtime_last_observed_at}, "
            f"baseline={plan.runtime_baseline_at}"
        ) from None
    # 2. Concurrent duplicate dispatch while the order is active must create nothing.
    MaintenancePlan.objects.filter(pk=plan.pk).update(next_due_at=timezone.now())
    results = [dispatch_due_maintenance.delay() for _ in range(6)]
    _, elapsed = wait_for("maintenance dispatch", lambda: all(r.ready() for r in results), 90)
    failures = [repr(r.result) for r in results if r.failed()]
    if failures or orders.count() != 1:
        raise SystemExit(f"Maintenance produced {orders.count()} orders; failures {failures}.")
    record(
        "maintenance",
        beat_created_seconds=natural,
        concurrent_dispatches=6,
        dispatch_seconds=elapsed,
        dispatch_results=[r.result for r in results],
        work_orders=orders.count(),
    )


def schedule_due():
    from apps.reports.models import ReportSchedule

    slot = timezone.now().replace(second=0, microsecond=0)
    current = state()
    ReportSchedule.objects.filter(public_id=current["references"]["hourly_energy"]).update(
        next_run_at=slot
    )
    (EXCHANGE / "beat_slot").write_text(slot.isoformat())
    record("schedule_due", slot=slot)


def schedule_verify():
    from datetime import datetime

    from apps.reports.models import ReportRun

    slot = datetime.fromisoformat((EXCHANGE / "beat_slot").read_text())
    current = state()
    runs = ReportRun.objects.filter(
        schedule__public_id=current["references"]["hourly_energy"], scheduled_for=slot
    )
    _, elapsed = wait_for("beat dispatch after restarts", runs.exists, 240, interval=2)
    time.sleep(70)  # One further beat dispatch interval must not duplicate the slot.
    if runs.count() != 1:
        raise SystemExit(f"Scheduler restarts produced {runs.count()} runs for one slot.")
    wait_for(
        "scheduled generation", lambda: runs.filter(status="SUCCEEDED").exists(), 180, interval=2
    )
    record(
        "schedule_verify",
        slot=slot,
        runs_for_slot=runs.count(),
        dispatch_seconds=elapsed,
        status="SUCCEEDED",
    )


def broker_outage():
    from apps.alerts.models import AlertRule
    from apps.alerts.tasks import evaluate_numeric_rule

    current = state()
    rule = AlertRule.objects.get(
        organization__public_id=current["organization"], code="HIGH_ENERGY"
    )
    started = time.monotonic()
    try:
        evaluate_numeric_rule.apply_async(
            (current["tenant"], str(rule.public_id)),
            retry=True,
            retry_policy={"max_retries": 2, "interval_start": 0.5, "interval_step": 0.5},
        )
        outcome = "PUBLISHED"
    except Exception as exc:  # noqa: BLE001 - record the actual publication failure type
        outcome = f"PUBLISH_FAILED:{exc.__class__.__name__}"
    publish_seconds = round(time.monotonic() - started, 2)
    # Durable work committed while the broker is down must be recovered afterwards.
    slot = timezone.now().replace(second=0, microsecond=0) - timedelta(minutes=20)
    run = _due_run(slot)
    (EXCHANGE / "outage_run").write_text(str(run.pk))
    record(
        "broker_outage",
        publish_outcome=outcome,
        publish_seconds=publish_seconds,
        durable_run=run.pk,
    )
    if outcome == "PUBLISHED":
        raise SystemExit("Publication unexpectedly succeeded while the broker was stopped.")


def broker_recovery():
    from apps.reports.models import ReportRun

    started = time.monotonic()

    def _both_workers():
        replies = _inspect().ping() or {}
        return replies if len(replies) >= 2 else None

    workers, _ = wait_for("worker reconnection", _both_workers, 180, interval=3)
    reconnected = round(time.monotonic() - started, 2)
    run = ReportRun.objects.filter(pk=int((EXCHANGE / "outage_run").read_text()))
    _, recovered = wait_for(
        "durable queued run recovery",
        lambda: run.filter(status="SUCCEEDED").exists(),
        240,
        interval=2,
    )
    record(
        "broker_recovery",
        reconnected_workers=sorted(workers),
        reconnect_seconds=reconnected,
        durable_run_recovery_seconds=recovered,
    )


def monitors():
    """Beat-dispatched stale and missing monitors open exactly one incident each."""
    from apps.alerts.models import AlertInstance, AlertOccurrence

    current = state()
    codes = ("BOILER_MISSING", "OUTPUT_STALE")
    # MISSING applies a grace period of max_age_seconds after monitor creation.
    alerts_ = AlertInstance.objects.filter(
        rule__organization__public_id=current["organization"], rule__code__in=codes
    )
    _, opened = wait_for("monitor incidents", lambda: alerts_.count() == len(codes), 120, 2)
    time.sleep(35)  # At least two further beat cycles must not duplicate incidents.
    triggered = AlertOccurrence.objects.filter(
        alert__in=alerts_, occurrence_type="TRIGGERED"
    ).count()
    if alerts_.count() != len(codes) or triggered != len(codes):
        raise SystemExit(f"Monitors produced {alerts_.count()} incidents, {triggered} triggers.")
    record(
        "monitors",
        conditions=["MISSING", "STALE"],
        incidents=alerts_.count(),
        triggered_occurrences=triggered,
        open_seconds=opened,
    )


def _boiler_ownership(current, boiler):
    return {
        **current["ownership"],
        "observed_site_id": str(boiler.site.public_id),
        "observed_location_id": None,
    }


def missing_window():
    """A fresh MISSING monitor stays quiet inside its window, opens once after it, recovers."""
    from apps.alerts.models import AlertInstance, AlertOccurrence, MeasurementMonitor
    from apps.configuration.services.onboarding_activation import activate_onboarding
    from apps.devices.models import Device
    from apps.users.models import User
    from tests.test_customer_scenarios import _reading

    current = state()
    refs = current["references"]
    window = 60
    admin = User.objects.get(email="scenario-platform@example.test")
    activate_onboarding(
        {
            "schema": "common_ums.activation.v1",
            "organization": current["organization"],
            "alerts": {
                "monitors": [
                    {
                        "ref": "boiler_output_missing",
                        "document": {
                            "code": "BOILER_OUTPUT_MISSING",
                            "name": "Boiler output missing",
                            "device": refs["boiler"],
                            "metric": refs["output_m"],
                            "condition": "MISSING",
                            "severity": "WARNING",
                            "max_age_seconds": window,
                            "evaluation_interval": 15,
                            "abnormal_state": "",
                        },
                    }
                ]
            },
        },
        actor=admin,
    )
    monitor = MeasurementMonitor.objects.get(
        rule__organization__public_id=current["organization"], rule__code="BOILER_OUTPUT_MISSING"
    )
    alerts_ = AlertInstance.objects.filter(rule=monitor.rule)
    # Beat evaluates the monitor every 15 s; none of those evaluations may open an incident.
    evaluations = set()
    quiet_until = monitor.created_at + timedelta(seconds=window - 3)
    while timezone.now() < quiet_until:
        monitor.refresh_from_db()
        evaluations.add(monitor.next_check_at)
        if alerts_.exists():
            raise SystemExit("MISSING incident opened before the configured window expired.")
        time.sleep(1)
    _, opened = wait_for("missing incident after the window", alerts_.exists, 120, 1)
    alert = alerts_.get()
    delay = (alert.first_triggered_at - monitor.created_at).total_seconds()
    time.sleep(35)  # Two further Beat cycles must not duplicate the incident.
    occurrences = AlertOccurrence.objects.filter(alert__rule=monitor.rule)
    triggered = occurrences.filter(occurrence_type="TRIGGERED").count()
    if delay < window or alerts_.count() != 1 or triggered != 1:
        raise SystemExit(
            f"MISSING opened after {delay}s with {alerts_.count()} incidents, {triggered} triggers."
        )
    boiler = Device.objects.get(public_id=refs["boiler"])
    _reading(
        boiler, refs["output_m"], timezone.now(), 5, _boiler_ownership(current, boiler), latest=True
    )
    _, recovered = wait_for(
        "recovery on first observation", lambda: alerts_.filter(status="RESOLVED").exists(), 90, 1
    )
    record(
        "missing_window",
        window_seconds=window,
        evaluations_inside_window=len(evaluations),
        incidents_inside_window=0,
        first_trigger_after_creation_seconds=round(delay, 2),
        open_wait_seconds=opened,
        incidents=alerts_.count(),
        triggered_occurrences=triggered,
        recovery_seconds=recovered,
        occurrence_history=list(
            occurrences.order_by("pk").values_list("occurrence_type", flat=True)
        ),
    )


def calculations():
    """Concurrent indicator and ESG calculations persist one result each."""
    from apps.business.models import DerivedMetricValue, EmissionInventoryResult
    from apps.business.tasks import calculate_emissions, calculate_indicator
    from apps.devices.models import Device
    from apps.users.models import User
    from django.contrib.auth.models import Permission
    from tests.test_customer_scenarios import _reading

    current = state()
    refs = current["references"]
    # A past hour isolated from readings written by the other phases.
    end = timezone.now().replace(minute=0, second=0, microsecond=0) - timedelta(hours=6)
    start = end - timedelta(hours=1)
    genset = Device.objects.get(public_id=refs["genset"])
    boiler = Device.objects.get(public_id=refs["boiler"])
    boiler_ownership = _boiler_ownership(current, boiler)
    for device, ref, value, ownership in (
        (genset, "energy_m", 96, current["ownership"]),
        (genset, "output_m", 12, current["ownership"]),
        (boiler, "energy_m", 40, boiler_ownership),
    ):
        _reading(device, refs[ref], end, value, ownership)
    analyst = User.objects.get(email="analyst@scenario-utility.test")
    common = (current["tenant"], current["organization"])
    period = (start.isoformat(), end.isoformat())
    CALCULATION_PERIOD.write_text(json.dumps(period), encoding="utf-8")
    indicator_tasks = [
        calculate_indicator.delay(
            *common, refs["genset_intensity"], str(analyst.public_id), *period
        )
        for _ in range(4)
    ]
    emission_tasks = [
        calculate_emissions.delay(*common, refs["scope2"], str(analyst.public_id), *period)
        for _ in range(4)
    ]
    tasks = indicator_tasks + emission_tasks
    _, elapsed = wait_for("calculations", lambda: all(task.ready() for task in tasks), 120, 2)
    failures = [repr(task.result) for task in tasks if task.failed()]
    values = DerivedMetricValue.objects.filter(formula__public_id=refs["genset_intensity"])
    results = EmissionInventoryResult.objects.filter(inventory__public_id=refs["scope2"])
    indicator_ids = {task.result for task in indicator_tasks}
    emission_ids = {task.result for task in emission_tasks}
    if failures or values.count() != 1 or results.count() != 1:
        raise SystemExit(
            f"Calculations: {values.count()} values, {results.count()} results, {failures}."
        )
    value = values.get()
    # A revoked source grant prevents a further background calculation.
    role = analyst.organization_memberships.get().role
    role.permissions.remove(Permission.objects.get(codename="view_derivedmetric"))
    later = (end.isoformat(), (end + timedelta(hours=1)).isoformat())
    denied = calculate_indicator.delay(
        *common, refs["genset_intensity"], str(analyst.public_id), *later
    )
    wait_for("revoked calculation", denied.ready, 60, 1)
    role.permissions.add(Permission.objects.get(codename="view_derivedmetric"))
    record(
        "calculations",
        concurrent_indicator_tasks=4,
        concurrent_emission_tasks=4,
        seconds=elapsed,
        indicator_values=values.count(),
        indicator_value=str(value.value),
        distinct_indicator_results=len(indicator_ids),
        emission_results=results.count(),
        distinct_emission_results=len(emission_ids),
        revoked_task_failed=denied.failed(),
        revoked_task_error=type(denied.result).__name__ if denied.failed() else None,
        values_after_revocation=values.count(),
    )


def collection_late():
    """A late poll result after watchdog expiry is rejected; the next poll ingests once."""
    from apps.configuration.services.onboarding_activation import activate_onboarding
    from apps.devices.models import Device
    from apps.scheduler.models import PollRun, PollRunAttempt
    from apps.scheduler.services.runtime import SchedulerService
    from apps.telemetry.models import IngestionBatch, NumericTelemetry
    from apps.users.models import User

    current = state()
    refs = current["references"]
    hold, release = EXCHANGE / "modbus.hold", EXCHANGE / "modbus.release"
    release.unlink(missing_ok=True)
    hold.write_text("hold")
    admin = User.objects.get(email="scenario-platform@example.test")
    activation = {
        "schema": "common_ums.activation.v1",
        "organization": current["organization"],
        "collection": [{"ref": "genset_polling", "device": refs["genset"]}],
    }
    activated = activate_onboarding(activation, actor=admin)
    genset = Device.objects.get(public_id=refs["genset"])
    runs = PollRun.objects.filter(device=genset)
    telemetry = NumericTelemetry.objects.filter(device=genset, source_protocol="MODBUS_TCP")

    def blocked_attempt():
        return PollRunAttempt.objects.filter(
            poll_run__device=genset, status="RUNNING", poll_run__status="RUNNING"
        ).first()

    attempt, claimed = wait_for("a collector blocked in its Modbus read", blocked_attempt, 90, 0.5)
    run = attempt.poll_run
    expired = SchedulerService.recover_stale(max_age_seconds=0)
    release.write_text("release")

    def finished():
        active = _inspect().active() or {}
        return not any(
            task["name"] == "collectors.modbus.execute_poll_run"
            for tasks in active.values()
            for task in tasks
        )

    wait_for("the late collector result", finished, 90, 1)
    time.sleep(3)
    run.refresh_from_db()
    attempt.refresh_from_db()
    # Attribute rows by ingestion batch: later scheduled polls may finish in the same window.
    late_batches = IngestionBatch.objects.filter(poll_run=run)
    late_rows = sum(late_batches.values_list("inserted_count", flat=True))
    if run.status != "FAILED" or run.error_code != "STALE_RUN" or late_rows:
        raise SystemExit(
            f"Late result was not rejected: run {run.status}/{run.error_code}, rows {late_rows}."
        )
    hold.unlink(missing_ok=True)
    release.unlink(missing_ok=True)
    succeeded = runs.filter(status="SUCCEEDED", pk__gt=run.pk)
    _, recovered = wait_for("next successful poll", succeeded.exists, 150, 2)
    good = succeeded.order_by("pk").first()
    accepted = list(
        IngestionBatch.objects.filter(poll_run=good).values_list(
            "received_count", "inserted_count", "duplicate_count"
        )
    )
    if len(accepted) != 1 or accepted[0][1] != good.metrics_expected:
        raise SystemExit(f"Successful poll {good.pk} batches {accepted}, expected one full batch.")
    # Seed helpers write a placeholder batch id; the poll's rows are also newer than its start.
    poll_rows = telemetry.filter(
        ingestion_batch_id=IngestionBatch.objects.get(poll_run=good).pk,
        observed_at__gte=good.started_at,
    )
    poll_values = sorted(poll_rows.values_list("value", flat=True))
    rows = list(
        poll_rows.values(
            "observed_tenant_id",
            "observed_organization_id",
            "observed_site_id",
            "observed_location_id",
        )
    )
    expected = {key: str(value) if value else None for key, value in current["ownership"].items()}
    owned = all(
        {key: str(value) if value else None for key, value in row.items()} == expected
        for row in rows
    )
    if len(rows) != good.metrics_expected or not owned:
        raise SystemExit(f"Successful poll ingested {len(rows)} rows; ownership ok={owned}.")
    deactivated = activate_onboarding(
        {
            "schema": "common_ums.activation.v1",
            "organization": current["organization"],
            "deactivate": {"collection": [refs["genset"]]},
        },
        actor=admin,
    )
    record(
        "collection_late",
        activation_status=activated["status"]["active_collection_schedules"],
        blocked_attempt_seconds=claimed,
        watchdog_expired_runs=expired,
        late_run_status=run.status,
        late_run_error=run.error_code,
        late_attempt_status=attempt.status,
        rows_from_late_result=late_rows,
        late_batches=late_batches.count(),
        next_success_seconds=recovered,
        next_poll_batches=accepted,
        next_poll_values=poll_values,
        rows_from_next_poll=len(rows),
        ownership_matches=owned,
        collection_after_deactivation=deactivated["status"]["active_collection_schedules"],
    )


def observability(label="observability"):
    import redis

    broker = redis.Redis.from_url(settings.CELERY_BROKER_URL)
    inspect = _inspect()
    stats = inspect.stats() or {}
    record(
        label,
        queue_depths={queue: broker.llen(queue) for queue in QUEUES},
        workers={
            name: {
                "pool": data.get("pool", {}).get("max-concurrency"),
                "total": data.get("total", {}),
                "uptime": data.get("uptime"),
            }
            for name, data in stats.items()
        },
        reserved={name: len(tasks) for name, tasks in (inspect.reserved() or {}).items()},
        active={name: len(tasks) for name, tasks in (inspect.active() or {}).items()},
        active_queues={
            name: sorted(queue["name"] for queue in queues)
            for name, queues in (inspect.active_queues() or {}).items()
        },
        registered_tasks={name: len(tasks) for name, tasks in (inspect.registered() or {}).items()},
        workers_responding=sorted(inspect.ping() or {}),
    )


def throughput():
    """Bounded bursts of real production tasks through the broker and both workers."""
    import redis
    from apps.alerts.models import AlertInstance, AlertRule
    from apps.alerts.tasks import evaluate_numeric_rule
    from apps.business.models import DerivedMetricValue, EmissionInventoryResult
    from apps.business.tasks import calculate_emissions, calculate_indicator
    from apps.maintenance.models import WorkOrder
    from apps.maintenance.tasks import dispatch_due_maintenance
    from apps.reports.models import ReportArtifact, ReportRun
    from apps.reports.tasks import generate_report
    from apps.users.models import User

    broker = redis.Redis.from_url(settings.CELERY_BROKER_URL)
    current = state()
    refs = current["references"]
    common = (current["tenant"], current["organization"])
    analyst = str(User.objects.get(email="analyst@scenario-utility.test").public_id)
    measured = {}

    def burst(name, queue, publish):
        started = time.monotonic()
        tasks = publish()
        published = time.monotonic() - started
        peak = [broker.llen(queue)]

        def drained():
            peak.append(broker.llen(queue))
            return all(task.ready() for task in tasks)

        _, seconds = wait_for(f"{name} burst", drained, 900, 0.5)
        total = published + seconds
        measured[name] = {
            "queue": queue,
            "tasks": len(tasks),
            "publish_seconds": round(published, 2),
            "completion_seconds": round(total, 2),
            "tasks_per_second": round(len(tasks) / total, 2),
            "peak_queue_depth": max(peak),
            "failures": sum(1 for task in tasks if task.failed()),
        }
        return tasks

    rule = AlertRule.objects.get(
        organization__public_id=current["organization"], code="HIGH_ENERGY"
    )
    incidents = AlertInstance.objects.filter(rule=rule).count()
    burst(
        "alert_evaluations",
        "operations",
        lambda: [evaluate_numeric_rule.delay(common[0], str(rule.public_id)) for _ in range(200)],
    )
    if CALCULATION_PERIOD.exists():
        # Reuse the seeded period even when earlier qualification phases cross an hour.
        period = tuple(json.loads(CALCULATION_PERIOD.read_text(encoding="utf-8")))
    else:
        end = timezone.now().replace(minute=0, second=0, microsecond=0) - timedelta(hours=6)
        period = ((end - timedelta(hours=1)).isoformat(), end.isoformat())
    burst(
        "calculations",
        "business",
        lambda: [
            task.delay(*common, reference, analyst, *period)
            for _ in range(20)
            for task, reference in (
                (calculate_indicator, refs["genset_intensity"]),
                (calculate_emissions, refs["scope2"]),
            )
        ],
    )
    orders = WorkOrder.objects.count()
    burst(
        "maintenance_dispatch",
        "operations",
        lambda: [dispatch_due_maintenance.delay() for _ in range(20)],
    )
    # Use one reference instant, with a distinct second from minute-aligned
    # scheduler and fault-injection slots used by earlier phases.
    anchor = timezone.now().replace(second=30, microsecond=0)
    runs = [_due_run(anchor - timedelta(minutes=m), require_new=True) for m in range(40, 50)]
    burst(
        "report_generation",
        "reports",
        lambda: [generate_report.delay(run.pk, common[0]) for run in runs],
    )
    report_rows = ReportRun.objects.filter(pk__in=[run.pk for run in runs])

    def reports_settled():
        outcomes = report_outcomes()
        if any(row["status"] == "FAILED" for row in outcomes):
            raise SystemExit("A burst report failed.")
        return len(outcomes) == 10 and all(row["status"] == "SUCCEEDED" for row in outcomes)

    def report_outcomes():
        return list(report_rows.order_by("scheduled_for").values("id", "status", "error_code"))

    try:
        wait_for("report runs settled", reports_settled, 240, 1)
    except SystemExit:
        record("throughput_report_failure", bursts=measured, runs=report_outcomes())
        raise
    checks = {
        "alert_incidents_unchanged": AlertInstance.objects.filter(rule=rule).count() == incidents,
        "single_indicator_value": DerivedMetricValue.objects.filter(
            formula__public_id=refs["genset_intensity"]
        ).count()
        == 1,
        "single_emission_result": EmissionInventoryResult.objects.filter(
            inventory__public_id=refs["scope2"]
        ).count()
        == 1,
        "work_orders_unchanged": WorkOrder.objects.count() == orders,
        "one_artifact_per_report": ReportArtifact.objects.filter(report_run__in=runs).count() == 10,
    }
    queues_after, settle = wait_for(
        "queues drained after the bursts",
        lambda: (lambda depths: depths if not any(depths.values()) else None)(
            {queue: broker.llen(queue) for queue in QUEUES}
        ),
        120,
        1,
    )
    record(
        "throughput",
        bursts=measured,
        integrity=checks,
        queue_depths_after=queues_after,
        settle_seconds=settle,
        workers="two general workers, concurrency 1 each (qualification sizing)",
    )
    failed = [name for name, data in measured.items() if data["failures"]]
    if failed or not all(checks.values()):
        raise SystemExit(f"Throughput integrity failed: {failed} {checks}")


PHASES = {
    "verify": verify,
    "seed": seed,
    "registration": registration,
    "alerts": alerts,
    "report_crash": report_crash,
    "hold_revocation": hold_revocation,
    "revoke_analyst_source": revoke_analyst_source,
    "restore_analyst_source": restore_analyst_source,
    "report_revocation_check": report_revocation_check,
    "maintenance": maintenance,
    "monitors": monitors,
    "calculations": calculations,
    "collection_late": collection_late,
    "schedule_due": schedule_due,
    "schedule_verify": schedule_verify,
    "broker_outage": broker_outage,
    "broker_recovery": broker_recovery,
    "observability": observability,
    "observability_baseline": lambda: observability("observability_baseline"),
    "observability_degraded": lambda: observability("observability_degraded"),
    "observability_after_burst": lambda: observability("observability_after_burst"),
    "missing_window": missing_window,
    "throughput": throughput,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in PHASES:
        raise SystemExit(f"Use one of: {', '.join(PHASES)}")
    try:
        PHASES[sys.argv[1]]()
    except SystemExit as exc:
        if exc.code not in (None, 0):
            print(json.dumps({"phase": sys.argv[1], "failure": str(exc.code)}), flush=True)
        raise
    except Exception:
        import traceback

        print(json.dumps({"phase": sys.argv[1], "failure": traceback.format_exc()}), flush=True)
        raise
