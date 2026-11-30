"""Unified, versioned customer onboarding over the existing configuration services.

A manifest declares a customer in dependency order. Entities carry stable
manifest references (``"ref": "main_site"``); any later string ``"@main_site"``
resolves to that entity's public UUID. Where a domain configuration service
already exists (capabilities, equipment catalog, equipment, indicators, rollups,
workspace templates) it is called unchanged; the remaining administrative
objects use the small create-or-verify helpers below.

The configure phase never activates collection, alert evaluation, maintenance
plans or report schedules. Preview runs the complete apply inside a transaction
and rolls it back, so dependency resolution and conflict detection are real.
Apply is atomic: any failure leaves the database unchanged.
"""

import hashlib
import json
import re

from apps.audit.services.writer import AuditWriter
from apps.business.services.indicators import configure_indicator
from apps.business.services.utility_rollups import configure_utility_rollup
from apps.capabilities.effective import effective_capabilities
from apps.capabilities.services import configure_tenant
from apps.catalog.models import DeviceModel, DeviceType, Manufacturer, Unit
from apps.configuration.models import EquipmentAsset, OnboardingRevision
from apps.configuration.services.equipment import configure_equipment
from apps.configuration.services.equipment_catalog import configure_equipment_catalog
from apps.configuration.services.equipment_readiness import (
    BLOCKING_STATES,
    measurement_collection_state,
)
from apps.devices.models import Device
from apps.licensing.entitlements import evaluate_license
from apps.metrics.models import DeviceModelMetric, Metric
from apps.organizations.models import (
    Location,
    Organization,
    OrganizationMembership,
    OrganizationUnit,
    Role,
    Site,
)
from apps.tenancy.models import MembershipStatus, Tenant, TenantMembership
from apps.tenancy.services import set_membership
from apps.users.models import User
from apps.workspace.template_catalog import apply_templates, template_readiness
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

SCHEMA = "common_ums.onboarding.v1"
REF = re.compile(r"[a-z][a-z0-9_]{0,62}")
SECTIONS = (
    "tenant",
    "organization",
    "license",
    "hierarchy",
    "catalog",
    "collection",
    "capabilities",
    "roles",
    "users",
    "memberships",
    "credentials",
    "equipment_catalog",
    "devices",
    "protocols",
    "bacnet",
    "equipment",
    "indicators",
    "rollups",
    "emissions",
    "notifications",
    "report_definitions",
    "workspace",
)
SECRET_KEYS = re.compile(r"(password|secret|token|private_key|api_key|passphrase)", re.I)
LIMITS = {"units": 100, "sites": 100, "locations": 500, "devices": 1000, "equipment": 500}


class _PreviewRollback(Exception):
    pass


class OnboardingConflict(ValueError):
    """A declared entity differs from the existing configuration."""


def _reject_secrets(value, path="manifest"):
    if isinstance(value, dict):
        for key, item in value.items():
            if SECRET_KEYS.search(str(key)):
                raise ValueError(f"{path}.{key}: manifests must reference, not contain, secrets.")
            _reject_secrets(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_secrets(item, f"{path}[{index}]")


class _Context:
    def __init__(self, actor):
        self.actor = actor
        self.refs = {}
        self.actions = []
        self.tenant = None
        self.organization = None

    def resolve(self, value):
        if isinstance(value, str) and value.startswith("@"):
            if value[1:] not in self.refs:
                raise ValueError(f"Unknown reference {value}.")
            return self.refs[value[1:]][1]
        if isinstance(value, dict):
            return {key: self.resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.resolve(item) for item in value]
        return value

    def obj(self, value, model):
        """Return the model instance for a reference (or raw public UUID)."""
        if isinstance(value, str) and value.startswith("@"):
            ref = value[1:]
            if ref not in self.refs:
                raise ValueError(f"Unknown reference {value}.")
            instance = self.refs[ref][0]
            if not isinstance(instance, model):
                raise ValueError(f"Reference {value} is not a {model.__name__}.")
            return instance
        return model.objects.get(public_id=value)

    def define(self, ref, instance, *, section, action):
        if ref is not None:
            if not isinstance(ref, str) or not REF.fullmatch(ref):
                raise ValueError(f"Invalid reference name {ref!r}.")
            if ref in self.refs:
                raise ValueError(f"Reference {ref!r} is declared twice.")
            self.refs[ref] = (instance, str(instance.public_id))
        self.actions.append(
            {"section": section, "ref": ref, "action": action, "id": str(instance.public_id)}
        )


def _entries(document, key, limit=1000):
    value = document.get(key, [])
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"{key} must be a list of at most {limit} entries.")
    for entry in value:
        if not isinstance(entry, dict):
            raise ValueError(f"Each {key} entry must be an object.")
    return value


def _upsert(ctx, section, ref, model, lookup, values):
    """Create an object or verify that the existing one matches every declared value."""
    existing = model.objects.filter(**lookup).first()
    if existing is None:
        instance = model(**lookup, **values)
        instance.full_clean()
        instance.save()
        ctx.define(ref, instance, section=section, action="CREATED")
        return instance

    def differs(field, value):
        model_field = model._meta.get_field(field)
        if model_field.is_relation:
            return getattr(existing, model_field.attname) != (value.pk if value else None)
        return getattr(existing, field) != model_field.to_python(value)

    differences = sorted(field for field, value in values.items() if differs(field, value))
    if differences:
        raise OnboardingConflict(
            f"{section} {ref or lookup}: existing values differ for {', '.join(differences)}."
        )
    ctx.define(ref, existing, section=section, action="UNCHANGED")
    return existing


def _tenant(ctx, document):
    if not isinstance(document, dict) or document.keys() != {"code", "name"}:
        raise ValueError("tenant needs code and name.")
    ctx.tenant = _upsert(
        ctx, "tenant", "tenant", Tenant, {"code": document["code"]}, {"name": document["name"]}
    )
    if ctx.tenant.status != "ACTIVE":
        raise ValueError("The tenant is not active.")


def _organization(ctx, document):
    if not isinstance(document, dict) or not {"code", "name"} <= document.keys() <= {
        "code",
        "name",
        "timezone",
    }:
        raise ValueError("organization needs code, name and optional timezone.")
    ctx.organization = _upsert(
        ctx,
        "organization",
        "organization",
        Organization,
        {"code": document["code"]},
        {
            "name": document["name"],
            "tenant": ctx.tenant,
            "timezone": document.get("timezone", "UTC"),
        },
    )


def _hierarchy(ctx, document):
    org = ctx.organization
    for unit in _entries(document, "units", LIMITS["units"]):
        parent = ctx.obj(unit["parent"], OrganizationUnit) if unit.get("parent") else None
        _upsert(
            ctx,
            "hierarchy.units",
            unit.get("ref"),
            OrganizationUnit,
            {"organization": org, "code": unit["code"].strip().upper()},
            {"type": unit["type"], "name": unit["name"], "parent_unit": parent},
        )
    for site in _entries(document, "sites", LIMITS["sites"]):
        _upsert(
            ctx,
            "hierarchy.sites",
            site.get("ref"),
            Site,
            {"organization": org, "code": site["code"].strip().upper()},
            {
                "name": site["name"],
                "concern": ctx.obj(site["concern"], OrganizationUnit),
                "timezone": site.get("timezone", "UTC"),
            },
        )
    for location in _entries(document, "locations", LIMITS["locations"]):
        site = ctx.obj(location["site"], Site)
        if site.organization_id != org.pk:
            raise ValueError("A location's site must belong to the onboarded organization.")
        parent = ctx.obj(location["parent"], Location) if location.get("parent") else None
        _upsert(
            ctx,
            "hierarchy.locations",
            location.get("ref"),
            Location,
            {"site": site, "code": location["code"].strip().upper()},
            {
                "name": location["name"],
                "parent_location": parent,
                "location_type": location.get("type", ""),
            },
        )


def _catalog(ctx, document):
    for unit in _entries(document, "units"):
        _upsert(
            ctx,
            "catalog.units",
            unit.get("ref"),
            Unit,
            {"code": unit["code"]},
            {
                "name": unit["name"],
                "symbol": unit["symbol"],
                "dimension": unit.get("dimension", ""),
            },
        )
    for key, model in (("device_types", DeviceType), ("manufacturers", Manufacturer)):
        for row in _entries(document, key):
            _upsert(
                ctx,
                f"catalog.{key}",
                row.get("ref"),
                model,
                {"code": row["code"]},
                {"name": row["name"]},
            )
    for row in _entries(document, "device_models"):
        _upsert(
            ctx,
            "catalog.device_models",
            row.get("ref"),
            DeviceModel,
            {
                "manufacturer": ctx.obj(row["manufacturer"], Manufacturer),
                "model_number": row["model_number"],
            },
            {"name": row["name"], "device_type": ctx.obj(row["device_type"], DeviceType)},
        )
    for row in _entries(document, "metrics"):
        unit = Unit.objects.get(code=row["unit"]) if row.get("unit") else None
        _upsert(
            ctx,
            "catalog.metrics",
            row.get("ref"),
            Metric,
            {"code": row["code"]},
            {
                "name": row["name"],
                "semantic": row["semantic"],
                "value_type": row["value_type"],
                "canonical_unit": unit,
            },
        )
    for row in _entries(document, "measurements"):
        _upsert(
            ctx,
            "catalog.measurements",
            row.get("ref"),
            DeviceModelMetric,
            {
                "device_model": ctx.obj(row["device_model"], DeviceModel),
                "metric": Metric.objects.get(code=row["metric"]),
            },
            {"metadata": row.get("metadata", {})},
        )


def _capabilities(ctx, document):
    if not isinstance(document, dict) or document.keys() != {"modules", "features"}:
        raise ValueError("capabilities needs modules and features.")
    configure_tenant(ctx.tenant.public_id, actor=ctx.actor, **document)
    ctx.actions.append(
        {
            "section": "capabilities",
            "ref": None,
            "action": "APPLIED",
            "id": str(ctx.tenant.public_id),
        }
    )


def _roles(ctx, entries):
    for row in entries:
        role = _upsert(
            ctx,
            "roles",
            row.get("ref"),
            Role,
            {"organization": ctx.organization, "code": row["code"]},
            {"name": row["name"]},
        )
        wanted = set()
        for label in row.get("permissions", []):
            app_label, _, codename = label.partition(".")
            permission = Permission.objects.filter(
                content_type__app_label=app_label, codename=codename
            ).first()
            if permission is None:
                raise ValueError(f"Unknown permission {label}.")
            wanted.add(permission.pk)
        current = set(role.permissions.values_list("pk", flat=True))
        if current and current != wanted:
            raise OnboardingConflict(f"roles {row['code']}: existing permissions differ.")
        role.permissions.set(wanted)


def _users(ctx, entries):
    for row in entries:
        email = User.objects.normalize_email(row["email"]).lower()
        user = User.objects.filter(email__iexact=email).first()
        action = "UNCHANGED"
        if user is None:
            if not row.get("create"):
                raise ValueError(f"User {email} does not exist; set create to invite them.")
            # No password is ever accepted; the account cannot sign in until enrolled.
            user = User.objects.create_user(email=email)
            action = "CREATED"
        ctx.define(row.get("ref"), user, section="users", action=action)
        if not TenantMembership.objects.filter(tenant=ctx.tenant, user=user).exists():
            set_membership(
                tenant_id=ctx.tenant.public_id,
                user_id=user.pk,
                status=MembershipStatus.ACTIVE,
                actor=ctx.actor,
            )


SCOPES = {"organization": None, "unit": OrganizationUnit, "site": Site, "location": Location}


def _memberships(ctx, entries):
    for row in entries:
        user = ctx.obj(row["user"], User)
        role = ctx.obj(row["role"], Role)
        kind = row.get("scope", "organization")
        if kind not in SCOPES:
            raise ValueError("Membership scope must be organization, unit, site or location.")
        scope = {"site": None, "organization_unit": None, "location": None}
        if kind != "organization":
            target = ctx.obj(row["target"], SCOPES[kind])
            scope[{"unit": "organization_unit"}.get(kind, kind)] = target
        _upsert(
            ctx,
            "memberships",
            row.get("ref"),
            OrganizationMembership,
            {"user": user, "organization": ctx.organization, "role": role, **scope},
            {},
        )


def _equipment_catalog(ctx, document):
    result = configure_equipment_catalog(ctx.resolve(document), actor=ctx.actor, publish=True)
    for code, public_id in result["templates"].items():
        ctx.actions.append(
            {"section": "equipment_catalog", "ref": None, "action": "APPLIED", "id": str(public_id)}
        )
        ctx.refs.setdefault(f"template_{code.lower().replace('-', '_')}", (None, str(public_id)))
    for code, public_id in result["utilities"].items():
        ctx.refs.setdefault(f"utility_{code.lower()}", (None, str(public_id)))


def _devices(ctx, entries):
    for row in entries:
        site = ctx.obj(row["site"], Site)
        if site.organization_id != ctx.organization.pk:
            raise ValueError("Devices must be placed in the onboarded organization.")
        _upsert(
            ctx,
            "devices",
            row.get("ref"),
            Device,
            {"organization": ctx.organization, "code": row["code"]},
            {
                "name": row["name"],
                "site": site,
                "location": ctx.obj(row["location"], Location) if row.get("location") else None,
                "device_model": ctx.obj(row["model"], DeviceModel),
            },
        )


def _equipment(ctx, entries):
    for row in entries:
        result = configure_equipment(
            actor=ctx.actor,
            tenant_id=ctx.tenant.public_id,
            document=ctx.resolve(row["document"]),
            apply=True,
        )
        asset = EquipmentAsset.objects.get(public_id=result["asset"])
        ctx.define(row.get("ref"), asset, section="equipment", action="APPLIED")


def _indicators(ctx, entries):
    for row in entries:
        result = configure_indicator(
            ctx.resolve(row["document"]),
            actor=ctx.actor,
            organization_id=ctx.organization.public_id,
            publish=True,
        )
        ref = row.get("ref")
        if ref:
            ctx.refs[ref] = (None, str(result["formula"]))
        ctx.actions.append(
            {"section": "indicators", "ref": ref, "action": "APPLIED", "id": str(result["formula"])}
        )


def _rollups(ctx, entries):
    for row in entries:
        result = configure_utility_rollup(
            ctx.resolve(row["document"]),
            actor=ctx.actor,
            organization_id=ctx.organization.public_id,
            publish=True,
        )
        ref = row.get("ref")
        if ref:
            ctx.refs[ref] = (None, str(result["id"]))
        ctx.actions.append(
            {"section": "rollups", "ref": ref, "action": "APPLIED", "id": str(result["id"])}
        )


def _workspace(ctx, document, publish_workspace):
    result = apply_templates(
        ctx.organization.public_id,
        ctx.resolve(document),
        actor=ctx.actor,
        publish=publish_workspace,
    )
    ctx.actions.append(
        {
            "section": "workspace",
            "ref": None,
            "action": "CREATED" if result["created"] else "UNCHANGED",
            "id": str(result["revision"].public_id),
        }
    )


def _readiness(ctx):
    evaluation = evaluate_license(ctx.tenant)
    features = sorted(effective_capabilities(ctx.tenant).features)
    assets = []
    for asset in EquipmentAsset.objects.filter(
        device__organization=ctx.organization, is_active=True
    ).select_related("template"):
        required = [
            role for role, rule in asset.template.measurement_roles.items() if rule["required"]
        ]
        bindings = {
            binding.role: binding
            for binding in asset.role_bindings.select_related(
                "device__site", "device__location", "device__device_model", "measurement"
            )
        }
        states = {
            role: measurement_collection_state(bindings[role].device, bindings[role].measurement)
            if role in bindings
            else "UNBOUND"
            for role in required
        }
        assets.append(
            {
                "asset": str(asset.public_id),
                "configured": bool(required)
                and all(state not in BLOCKING_STATES for state in states.values()),
                "roles": states,
            }
        )
    from apps.workspace.models import WorkspaceRevision

    latest = (
        WorkspaceRevision.objects.filter(organization=ctx.organization).order_by("-version").first()
    )
    return {
        "license": evaluation.status,
        "effective_features": features,
        "equipment": assets,
        "workspace": {
            "version": latest.version if latest else None,
            "published": bool(latest and latest.published_at),
            "templates": template_readiness(ctx.organization, latest.definition) if latest else [],
        },
        "collection_active": False,
    }


def _validate_manifest(manifest):
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        raise ValueError(f"Use onboarding manifest schema {SCHEMA}.")
    if manifest.keys() - {"schema", *SECTIONS}:
        raise ValueError(f"Unknown sections: {sorted(manifest.keys() - {'schema', *SECTIONS})}.")
    if not {"tenant", "organization"} <= manifest.keys():
        raise ValueError("A manifest needs tenant and organization sections.")
    _reject_secrets(manifest)


def _checksum(manifest):
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _run(ctx, manifest, publish_workspace):
    from apps.configuration.services import onboarding_sections as sections

    _tenant(ctx, manifest["tenant"])
    _organization(ctx, manifest["organization"])
    steps = {
        "hierarchy": _hierarchy,
        "catalog": _catalog,
        "capabilities": _capabilities,
        "roles": _roles,
        "users": _users,
        "memberships": _memberships,
        "equipment_catalog": _equipment_catalog,
        "devices": _devices,
        "equipment": _equipment,
        "indicators": _indicators,
        "rollups": _rollups,
        "license": sections.license_section,
        "collection": sections.collection_section,
        "credentials": sections.credentials_section,
        "protocols": sections.protocols_section,
        "bacnet": sections.bacnet_section,
        "emissions": sections.emissions_section,
        "notifications": sections.notifications_section,
        "report_definitions": sections.report_definitions_section,
    }
    for section in SECTIONS[2:]:
        if section not in manifest:
            continue
        try:
            if section == "workspace":
                _workspace(ctx, manifest[section], publish_workspace)
            else:
                steps[section](ctx, manifest[section])
        except (KeyError, TypeError) as exc:
            raise ValueError(f"{section}: missing or invalid field {exc}.") from exc
        except ValidationError as exc:
            raise OnboardingConflict(f"{section}: {exc}") from exc


def preview_onboarding(manifest, *, actor):
    """Execute the manifest and roll back, returning the actions it would take."""
    _require(actor)
    _validate_manifest(manifest)
    ctx = _Context(actor)
    try:
        with transaction.atomic():
            _run(ctx, manifest, publish_workspace=False)
            result = _result(ctx, manifest, revision=None, preview=True)
            raise _PreviewRollback
    except _PreviewRollback:
        return result


def _require(actor):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied


def _result(ctx, manifest, *, revision, preview):
    return {
        "preview": preview,
        "schema": SCHEMA,
        "checksum": _checksum(manifest),
        "tenant": str(ctx.tenant.public_id),
        "organization": str(ctx.organization.public_id),
        "revision": str(revision.public_id) if revision else None,
        "version": revision.version if revision else None,
        "actions": ctx.actions,
        "references": {ref: value for ref, (_, value) in sorted(ctx.refs.items())},
        "readiness": _readiness(ctx),
    }


@transaction.atomic
def apply_onboarding(manifest, *, actor, publish_workspace=False):
    """Apply atomically and record a revision; unchanged reapplication records nothing new."""
    _require(actor)
    _validate_manifest(manifest)
    ctx = _Context(actor)
    _run(ctx, manifest, publish_workspace=publish_workspace)
    checksum = _checksum(manifest)
    revisions = OnboardingRevision.objects.filter(organization=ctx.organization)
    latest = revisions.filter(schema=SCHEMA).order_by("-version").first()
    newest = revisions.order_by("-version").first()
    changed = any(action["action"] == "CREATED" for action in ctx.actions)
    if latest and latest.checksum == checksum and not changed:
        return _result(ctx, manifest, revision=latest, preview=False) | {"created": False}
    references = {ref: value for ref, (_, value) in ctx.refs.items()}
    revision = OnboardingRevision.objects.create(
        tenant=ctx.tenant,
        organization=ctx.organization,
        version=newest.version + 1 if newest else 1,
        schema=SCHEMA,
        checksum=checksum,
        manifest=manifest,
        references=references,
        actions=ctx.actions,
        applied_by=actor,
    )
    AuditWriter.write(
        category="ONBOARDING",
        action="APPLY",
        actor_user=actor,
        organization=ctx.organization,
        object_type="OnboardingRevision",
        object_id=str(revision.public_id),
    )
    return _result(ctx, manifest, revision=revision, preview=False) | {"created": True}


def export_onboarding(organization_id, *, actor):
    """Return the latest applied manifest and resolved references (never secrets)."""
    _require(actor)
    revision = (
        OnboardingRevision.objects.filter(organization__public_id=organization_id, schema=SCHEMA)
        .order_by("-version")
        .first()
    )
    if revision is None:
        raise OnboardingRevision.DoesNotExist
    return {
        "schema": revision.schema,
        "version": revision.version,
        "checksum": revision.checksum,
        "applied_at": revision.created_at,
        "manifest": revision.manifest,
        "references": revision.references,
    }


def onboarding_history(organization_id, *, actor, limit=20):
    _require(actor)
    return [
        {
            "revision": str(row.public_id),
            "version": row.version,
            "checksum": row.checksum,
            "applied_at": row.created_at,
            "applied_by": str(row.applied_by.public_id),
            "created": sum(action["action"] == "CREATED" for action in row.actions),
        }
        for row in OnboardingRevision.objects.filter(organization__public_id=organization_id)
        .select_related("applied_by")
        .order_by("-version")[:limit]
    ]
