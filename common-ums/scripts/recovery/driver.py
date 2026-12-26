"""Backup and recovery qualification driver (runs inside common-ums-recovery).

Phases are invoked by scripts/qualify_recovery.ps1 around real pg_basebackup,
WAL archiving, pg_dump, point-in-time recovery and logical restore. Snapshots
compare tenant ownership, configuration and onboarding history, telemetry
content and private report artifacts before and after restoration.
Evidence is written to /qualification/evidence.
"""

import hashlib
import json
import sys
import tarfile
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, "/workspace/backend")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.db import connection  # noqa: E402
from django.utils import timezone  # noqa: E402

EXCHANGE = Path("/qualification")
EVIDENCE = EXCHANGE / "evidence"
REPORTS = Path("/reports")
RESTORED_REPORTS = Path("/reports_restored")
BACKUP = Path("/backup")


def record(phase, **values):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    payload = {"phase": phase, "recorded_at": timezone.now().isoformat(), **values}
    (EVIDENCE / f"{phase}.json").write_text(json.dumps(payload, indent=2, default=str))
    print(json.dumps(payload, default=str), flush=True)


def verify():
    config = connection.settings_dict
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), inet_server_addr() IS NOT NULL")
        database, remote = cursor.fetchone()
    if (
        config["HOST"] not in settings.QUALIFICATION_DATABASE_HOSTS
        or database not in settings.QUALIFICATION_DATABASE_NAMES
        or config["NAME"] != database
        or not remote
    ):
        raise SystemExit("Unexpected qualification database identity.")
    return config["HOST"], database


def _scalar(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()[0]


def snapshot():
    """Content fingerprint of the state that a restore must preserve."""
    from apps.audit.models import AuditEvent
    from apps.configuration.models import OnboardingRevision
    from apps.devices.models import Device
    from apps.organizations.models import Organization, Site
    from apps.reports.models import ReportDefinition
    from apps.tenancy.models import Tenant
    from apps.users.models import User

    def digest(rows):
        return hashlib.sha256(json.dumps(list(rows), default=str).encode()).hexdigest()

    return {
        "tenants": digest(Tenant.objects.order_by("code").values_list("public_id", "code")),
        "organizations": digest(
            Organization.objects.order_by("public_id").values_list("public_id", "tenant__public_id")
        ),
        "sites": digest(
            Site.objects.order_by("public_id").values_list("public_id", "organization__public_id")
        ),
        "device_ownership": digest(
            Device.objects.order_by("public_id").values_list(
                "public_id", "organization__public_id", "site__public_id", "location__public_id"
            )
        ),
        "onboarding_revisions": digest(
            OnboardingRevision.objects.order_by("pk").values_list("pk", "checksum")
        ),
        "onboarding_revision_count": OnboardingRevision.objects.count(),
        "report_definitions": ReportDefinition.objects.count(),
        "users": User.objects.count(),
        "telemetry": _scalar(
            "SELECT json_build_object('rows', count(*), 'sum', round(sum(value)::numeric, 3),"
            " 'tenants', count(DISTINCT observed_tenant_id),"
            " 'first', min(observed_at), 'last', max(observed_at))::text FROM telemetry_numeric"
        ),
        "telemetry_ownership": _scalar(
            "SELECT md5(string_agg(DISTINCT observed_tenant_id::text || '/' ||"
            " observed_organization_id::text || '/' || observed_site_id::text, ','))"
            " FROM telemetry_numeric"
        ),
        "hypertable": _scalar(
            "SELECT count(*) FROM timescaledb_information.hypertables"
            " WHERE hypertable_name = 'telemetry_numeric'"
        ),
        "audit_events": AuditEvent.objects.count(),
        **_coverage(),
        **_tables(),
        **_schema(),
    }


# Record classes the recovery evidence must cover, by table. A zero count is reported,
# not hidden: it means that class had no rows to prove in this run.
COVERAGE = {
    "tenants": "tenancy_tenant",
    "tenant_memberships": "tenancy_tenantmembership",
    "roles": "organizations_role",
    "organization_memberships": "organizations_organizationmembership",
    "invitations": "organizations_userinvitation",
    "installed_licenses": "licensing_installedlicense",
    "trust_snapshots": "licensing_licensetrustsnapshot",
    "tenant_capabilities": "capabilities_tenantcapabilityconfiguration",
    "devices": "devices_device",
    "device_endpoints": "devices_deviceendpoint",
    "edge_collectors": "edge_edgecollector",
    "edge_assignments": "edge_edgeassignment",
    "edge_revisions": "edge_edgerevision",
    "edge_receipts": "edge_edgereceipt",
    "snmp_trap_events": "alerts_trapevent",
    "alert_rules": "alerts_alertrule",
    "alert_instances": "alerts_alertinstance",
    "alert_occurrences": "alerts_alertoccurrence",
    "work_orders": "maintenance_workorder",
    "report_definitions_table": "reports_reportdefinition",
    "report_runs": "reports_reportrun",
    "report_artifacts": "reports_reportartifact",
}


def _coverage():
    return {
        f"coverage:{name}": _scalar(f'SELECT count(*) FROM "{table}"')  # noqa: S608
        for name, table in COVERAGE.items()
    }


def _tables():
    """Row count and content digest of every application table.

    The telemetry hypertable is summarized separately above (its size makes a
    row-text digest expensive); every other table must match row for row.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            " AND table_type = 'BASE TABLE' AND table_name <> 'telemetry_numeric'"
            " ORDER BY table_name"
        )
        names = [row[0] for row in cursor.fetchall()]
    fingerprint = {}
    for name in names:
        fingerprint[f"table:{name}"] = _scalar(
            f"SELECT count(*) || '/' || md5(coalesce(string_agg(t::text, '|' ORDER BY t::text),"  # noqa: S608
            f" '')) FROM \"{name}\" t"
        )
    return fingerprint


def _schema():
    """Definitions of every constraint and index in the application schema.

    Compared directly between the source and the restored database: a restore that
    lost, renamed or altered a constraint or index, or left an index invalid, differs.
    """

    def fingerprint(sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            rows = cursor.fetchall()
        return (
            f"{len(rows)}/"
            + hashlib.md5(  # noqa: S324 - fingerprint, not security
                json.dumps(rows, default=str).encode()
            ).hexdigest()
        )

    return {
        "schema:constraints": fingerprint(
            "SELECT c.conrelid::regclass::text, c.conname, c.contype,"
            " pg_get_constraintdef(c.oid), c.convalidated"
            " FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace"
            " WHERE n.nspname = 'public' ORDER BY 1, 2"
        ),
        "schema:indexes": fingerprint(
            "SELECT i.indrelid::regclass::text, ci.relname, pg_get_indexdef(i.indexrelid),"
            " i.indisvalid, i.indisready, i.indisunique, i.indisprimary"
            " FROM pg_index i JOIN pg_class ci ON ci.oid = i.indexrelid"
            " JOIN pg_namespace n ON n.oid = ci.relnamespace"
            " WHERE n.nspname = 'public' ORDER BY 1, 2"
        ),
        "schema:invalid_indexes": _scalar(
            "SELECT count(*) FROM pg_index i JOIN pg_class ci ON ci.oid = i.indexrelid"
            " JOIN pg_namespace n ON n.oid = ci.relnamespace"
            " WHERE n.nspname = 'public' AND NOT (i.indisvalid AND i.indisready)"
        ),
    }


def _sequences_behind():
    """Owned sequences whose position is behind their column's largest value.

    PostgreSQL logs sequences ahead of use, so after recovery a sequence may be
    further ahead than before; it must never be behind, or the next insert collides.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname, a.attname, s.oid::regclass::text"
            " FROM pg_class s JOIN pg_depend d ON d.objid = s.oid AND d.deptype IN ('a', 'i')"
            " JOIN pg_class c ON c.oid = d.refobjid"
            " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.refobjsubid"
            " JOIN pg_namespace n ON n.oid = s.relnamespace"
            " WHERE s.relkind = 'S' AND n.nspname = 'public' ORDER BY 1, 2"
        )
        owned = cursor.fetchall()
    behind, checked = [], 0
    for table, column, sequence in owned:
        largest = _scalar(f'SELECT coalesce(max("{column}"), 0) FROM "{table}"')  # noqa: S608
        position = _scalar(f"SELECT last_value FROM {sequence}")  # noqa: S608
        checked += 1
        if position < largest:
            behind.append({"sequence": sequence, "position": position, "largest": largest})
    return checked, behind


def _telemetry(label, minutes, offset_minutes):
    """Insert one synthetic series per onboarded device measurement."""
    from apps.devices.models import Device
    from apps.telemetry.models import IngestionBatch

    batch = IngestionBatch.objects.create(source_protocol="MODBUS_TCP")
    end = timezone.now() - timedelta(minutes=offset_minutes)
    with connection.cursor() as cursor:
        for device in Device.objects.select_related("site", "location", "organization__tenant"):
            for metric in device.device_model.model_metrics.all():
                cursor.execute(
                    """
                    INSERT INTO telemetry_numeric (observed_at, device_id,
                        device_model_metric_id, value, quality, source_protocol, event_key,
                        ingestion_batch_id, observed_tenant_id, observed_organization_id,
                        observed_site_id, observed_location_id)
                    SELECT ts, %s, %s, extract(epoch FROM ts) / 1e6, 'GOOD', 'MODBUS_TCP',
                           md5(%s || ts::text), %s, %s, %s, %s, %s
                    FROM generate_series(%s::timestamptz - %s * interval '1 minute',
                                         %s::timestamptz, interval '30 seconds') AS ts
                    """,
                    [
                        device.pk,
                        metric.pk,
                        f"{label}|{device.pk}|{metric.pk}|",
                        batch.pk,
                        device.organization.tenant.public_id,
                        device.organization.public_id,
                        device.site.public_id,
                        device.location.public_id if device.location_id else None,
                        end,
                        minutes,
                        end,
                    ],
                )
    return _scalar(
        "SELECT count(*) FROM telemetry_numeric WHERE ingestion_batch_id = %s", [batch.pk]
    )


def _edge_and_events(tenant_id):
    """Representative collector, revision, durable receipt and SNMP event rows.

    Recovery fixtures only (the restore must reproduce them byte for byte); the
    collector-originated path is qualified by Track E, not here.
    """
    from uuid import uuid4

    from apps.alerts.models import TrapEvent
    from apps.devices.models import Device
    from apps.edge.models import EdgeCollector, EdgeReceipt, EdgeRevision

    device = (
        Device.objects.select_related("organization", "site")
        .filter(organization__tenant__public_id=tenant_id)
        .order_by("pk")
        .first()
    )
    collector = EdgeCollector.objects.create(
        site=device.site,
        name="Recovery gateway",
        token_digest=hashlib.sha256(b"recovery-only").hexdigest(),
    )
    EdgeRevision.objects.create(
        collector=collector, number=1, payload={"assignments": []}, acknowledged_at=timezone.now()
    )
    for index in range(3):
        batch = uuid4()
        EdgeReceipt.objects.create(
            collector=collector,
            batch_id=batch,
            payload_digest=hashlib.sha256(str(batch).encode()).hexdigest(),
            acknowledgment={
                "batch_id": str(batch),
                "accepted": index + 1,
                "inserted": index + 1,
                "duplicates": 0,
                "rejected": 0,
            },
        )
    now = timezone.now()
    for index in range(3):
        TrapEvent.objects.create(
            organization=device.organization,
            device=device,
            source_ip="192.0.2.10",
            source_port=162,
            version="3",
            trap_oid="1.3.6.1.4.1.20.4",
            received_at=now,
            observed_at=now - timedelta(seconds=index),
            receiver_event_id=uuid4(),
            processing_status="PROCESSED",
            varbinds=[{"oid": "1.3.6.1.4.1.20.4.1", "value": index}],
        )


def _invitation_and_trust(platform, result):
    """A pending tenant invitation (manual delivery: nothing is sent) and a signed trust
    snapshot imported with a disposable root key."""
    import base64

    from apps.licensing.trust_store import import_trust
    from apps.organizations.models import Organization, OrganizationMembership, Role
    from apps.organizations.services.invitations import create_invitation
    from apps.tenancy.models import MembershipStatus, Tenant, TenantMembership
    from apps.users.models import User
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from django.contrib.auth.models import Permission

    organization = Organization.objects.get(public_id=result["organization"])
    target = Role.objects.filter(organization=organization).order_by("pk").first()
    inviter_role = Role.objects.create(
        organization=organization, code="RECOVERY_INVITER", name="Recovery inviter"
    )
    inviter_role.permissions.set(
        [
            *target.permissions.all(),
            *Permission.objects.filter(
                content_type__app_label="organizations",
                codename__in=("add_userinvitation", "add_organizationmembership"),
            ),
        ]
    )
    inviter = User.objects.create_user(email="recovery-inviter@example.test")
    TenantMembership.objects.create(
        tenant=organization.tenant, user=inviter, status=MembershipStatus.ACTIVE
    )
    OrganizationMembership.objects.create(
        user=inviter, organization=organization, role=inviter_role
    )
    settings.TENANT_INVITATIONS_API_ENABLED = True
    settings.TENANT_INVITATION_DELIVERY = "manual"
    settings.TENANT_INVITATION_ACCEPT_URL = "https://ums.invalid/activate"
    create_invitation(
        inviter,
        organization,
        {"email": "recovery-invitee@example.test", "role": str(target.public_id)},
    )

    def encode(raw):
        return base64.b64encode(raw).decode()

    root = Ed25519PrivateKey.generate()
    settings.LICENSE_TRUST_ROOT_KEYS = json.dumps(
        {"recovery-root": encode(root.public_key().public_bytes_raw())}
    )
    tenant = Tenant.objects.get(public_id=result["tenant"])
    document = {
        "version": 1,
        "algorithm": "Ed25519",
        "kind": "common-ums-trust",
        "root_key_id": "recovery-root",
        "sequence": 1,
        "issued_at": int(timezone.now().timestamp()),
        "keys": {
            "synthetic": {
                "public_key": encode(platform.vendor.public_key().public_bytes_raw()),
                "state": "ACTIVE",
            }
        },
        "license_status": {},
        "installation_id": str(platform.installation.public_id),
        "tenant_id": str(tenant.public_id),
    }
    payload = json.dumps(document, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    signed = json.dumps(
        {
            "version": 1,
            "payload": encode(payload.encode()),
            "signature": encode(root.sign(payload.encode())),
        }
    ).encode()
    import_trust(signed, actor=platform.admin, tenant_id=tenant.public_id)


def seed():
    from django.core.management import call_command
    from tests.test_customer_scenarios import Platform, _scenario_a, _scenario_b

    verify()
    call_command("migrate", verbosity=0)
    call_command("configure_timescale")
    platform = Platform(settings)
    # The scenarios read through Django's in-process test client (host 'testserver');
    # this seeding process only, inside the isolated recovery network.
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]
    # The two acceptance customers, through their real services: scenario A (BMS) activates
    # a collector with controller assignments, alert rules, notifications and a scheduled
    # private report run; scenario B (utility) adds equipment, emissions, alerts,
    # maintenance plans and work orders, and its own report run. Report artifacts land in
    # the archived /reports volume.
    _scenario_a(platform, settings, None)
    result, *_ = _scenario_b(platform, settings, None)
    rows = _telemetry("A", minutes=7 * 24 * 60, offset_minutes=30)
    _edge_and_events(result["tenant"])
    _invitation_and_trust(platform, result)
    REPORTS.mkdir(parents=True, exist_ok=True)
    for index in range(3):
        path = REPORTS / result["tenant"] / f"artifact-{index}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("period,quantity\n" + "".join(f"{n},{n * index}\n" for n in range(500)))
    # Every private artifact in the volume, including those the scenarios' reports wrote.
    artifacts = {
        str(path.relative_to(REPORTS)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(REPORTS.rglob("*"))
        if path.is_file()
    }
    (EXCHANGE / "artifacts.json").write_text(json.dumps(artifacts, sort_keys=True))
    baseline = snapshot()
    (EXCHANGE / "baseline.json").write_text(json.dumps(baseline, sort_keys=True))
    record(
        "seed",
        tenant=result["tenant"],
        telemetry_rows_a=rows,
        artifacts=len(artifacts),
        snapshot=baseline,
    )


def archive_reports():
    started = time.monotonic()
    with tarfile.open(BACKUP / "reports.tar.gz", "w:gz") as archive:
        archive.add(REPORTS, arcname=".")
    record(
        "archive_reports",
        seconds=round(time.monotonic() - started, 2),
        bytes=(BACKUP / "reports.tar.gz").stat().st_size,
    )


def mark_target():
    """Write after the base backup, fix the recovery target, then write past it."""
    verify()
    rows_b = _telemetry("B", minutes=60, offset_minutes=0)
    target = snapshot()
    target_time = _scalar("SELECT clock_timestamp()")
    time.sleep(2)
    rows_c = _telemetry("C", minutes=10, offset_minutes=0)
    after = snapshot()
    # Close the segment holding the post-target writes and wait until it is archived.
    closed = _scalar("SELECT pg_walfile_name(pg_switch_wal())")
    started = time.monotonic()
    while (_scalar("SELECT last_archived_wal FROM pg_stat_archiver") or "") < closed:
        if time.monotonic() - started > 120:
            raise SystemExit("WAL archiving did not catch up within 120 s.")
        time.sleep(1)
    archive_lag = round(time.monotonic() - started, 2)
    archiver = {
        "closed_segment": closed,
        "archive_seconds_after_switch": archive_lag,
        "last_archived_wal": _scalar("SELECT last_archived_wal FROM pg_stat_archiver"),
        "archived_count": _scalar("SELECT archived_count FROM pg_stat_archiver"),
        "failed_count": _scalar("SELECT failed_count FROM pg_stat_archiver"),
        "archive_timeout": _scalar("SELECT current_setting('archive_timeout')"),
    }
    (EXCHANGE / "target.json").write_text(json.dumps(target, sort_keys=True))
    (EXCHANGE / "after_target.json").write_text(json.dumps(after, sort_keys=True))
    (EXCHANGE / "target_time.txt").write_text(target_time.isoformat())
    record(
        "mark_target",
        telemetry_rows_b=rows_b,
        telemetry_rows_c=rows_c,
        target_time=target_time,
        archiver=archiver,
    )


def verify_restore(kind):
    from apps.configuration.services.onboarding import apply_onboarding
    from apps.telemetry.models import NumericTelemetry
    from apps.users.models import User
    from django.core.management import call_command

    host, database = verify()
    expected_name = {"pitr": "target.json", "logical": "baseline.json"}[kind]
    expected = json.loads((EXCHANGE / expected_name).read_text())
    actual = snapshot()
    mismatched = sorted(key for key in expected if expected[key] != actual.get(key))
    if kind == "pitr":
        after = json.loads((EXCHANGE / "after_target.json").read_text())
        if actual["telemetry"] == after["telemetry"]:
            raise SystemExit("Writes after the recovery target were restored.")
    sequences_checked, sequences_behind = _sequences_behind()
    call_command("migrate", "--check", verbosity=0)
    # Post-restore application writes: onboarding a new tenant and ingesting telemetry.
    admin = User.objects.filter(is_superuser=True).order_by("pk").first()
    created = apply_onboarding(
        {
            "schema": "common_ums.onboarding.v1",
            "tenant": {"code": f"post-restore-{kind}", "name": "Post-restore"},
            "organization": {"code": f"POST{kind.upper()}", "name": "Post-restore"},
        },
        actor=admin,
    )
    template = NumericTelemetry.objects.order_by("-observed_at").first()
    NumericTelemetry.objects.create(
        observed_at=timezone.now(),
        device_id=template.device_id,
        device_model_metric_id=template.device_model_metric_id,
        value=1.0,
        quality="GOOD",
        source_protocol="MODBUS_TCP",
        event_key=hashlib.sha256(f"post-restore|{kind}".encode()).hexdigest()[:40],
        ingestion_batch_id=template.ingestion_batch_id,
        observed_tenant_id=template.observed_tenant_id,
        observed_organization_id=template.observed_organization_id,
        observed_site_id=template.observed_site_id,
        observed_location_id=template.observed_location_id,
    )
    record(
        f"verify_{kind}",
        host=host,
        database=database,
        mismatched=mismatched,
        snapshot=actual,
        post_restore_tenant=created["tenant"],
        sequences_checked=sequences_checked,
        sequences_behind=sequences_behind,
    )
    if sequences_behind:
        raise SystemExit(f"Restored sequences are behind their columns: {sequences_behind}")
    if mismatched:
        raise SystemExit(f"Restored state differs from {expected_name}: {mismatched}")


def restore_reports():
    expected = json.loads((EXCHANGE / "artifacts.json").read_text())
    started = time.monotonic()
    with tarfile.open(BACKUP / "reports.tar.gz") as archive:
        archive.extractall(RESTORED_REPORTS, filter="data")
    actual = {
        name: hashlib.sha256((RESTORED_REPORTS / name).read_bytes()).hexdigest()
        for name in expected
        if (RESTORED_REPORTS / name).is_file()
    }
    record(
        "restore_reports",
        seconds=round(time.monotonic() - started, 2),
        restored=len(actual),
        expected=len(expected),
        identical=actual == expected,
    )
    if actual != expected:
        raise SystemExit("Restored report artifacts differ from the backup.")


PHASES = {
    "verify": lambda: record("verify", identity=verify()),
    "seed": seed,
    "archive_reports": archive_reports,
    "mark_target": mark_target,
    "verify_pitr": lambda: verify_restore("pitr"),
    "verify_logical": lambda: verify_restore("logical"),
    "restore_reports": restore_reports,
}

if __name__ == "__main__":
    PHASES[sys.argv[1]]()
