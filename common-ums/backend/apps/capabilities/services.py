from apps.audit.services.writer import AuditWriter
from apps.capabilities.models import (
    CapabilityCatalog,
    ProductFeature,
    ProductModule,
    TenantCapabilityConfiguration,
)
from apps.capabilities.registry import CapabilityRegistry, Feature, Module
from apps.tenancy.models import Tenant, TenantStatus
from django.core.exceptions import PermissionDenied
from django.db import transaction


def code_list(value):
    if not isinstance(value, list) or any(not isinstance(code, str) for code in value):
        raise ValueError("Expected a list of capability codes.")
    if len(set(value)) != len(value):
        raise ValueError("Duplicate capability codes.")
    return tuple(value)


def _lock_catalog():
    CapabilityCatalog.objects.select_for_update().get_or_create(pk=1)


def _require_admin(actor):
    if not (actor.is_active and actor.is_superuser):
        raise PermissionDenied("Platform administrator required.")


def _registry(modules, features):
    return CapabilityRegistry(
        [Module(row.code, tuple(row.dependencies)) for row in modules],
        [
            Feature(row.code, row.module.code, tuple(row.dependencies), tuple(row.permissions))
            for row in features
        ],
    )


@transaction.atomic
def publish_catalog(document, *, actor):
    _require_admin(actor)
    _lock_catalog()
    if not isinstance(document, dict) or set(document) != {"modules", "features"}:
        raise ValueError("Catalog requires modules and features.")
    modules, features = {}, {}
    for section, result, required, optional in (
        ("modules", modules, {"code", "label"}, {"dependencies"}),
        ("features", features, {"code", "label", "module"}, {"dependencies", "permissions"}),
    ):
        if not isinstance(document[section], list):
            raise ValueError(f"{section} must be a list.")
        for row in document[section]:
            if not isinstance(row, dict) or not required <= row.keys() <= required | optional:
                raise ValueError(f"Invalid {section} definition.")
            if any(not isinstance(row[key], str) or not row[key].strip() for key in required):
                raise ValueError("Codes, labels and module identifiers must be nonempty strings.")
            if row["code"] in result:
                raise ValueError("Duplicate catalog code.")
            result[row["code"]] = row

    registry = CapabilityRegistry(
        [Module(code, code_list(row.get("dependencies", []))) for code, row in modules.items()],
        [
            Feature(
                code,
                row["module"],
                code_list(row.get("dependencies", [])),
                code_list(row.get("permissions", [])),
            )
            for code, row in features.items()
        ],
    )
    for configuration in TenantCapabilityConfiguration.objects.all():
        registry.validate_configuration(configuration.modules, configuration.features)

    for code, row in modules.items():
        item, _ = ProductModule.objects.get_or_create(code=code)
        item.label, item.dependencies, item.is_active = (
            row["label"],
            row.get("dependencies", []),
            True,
        )
        item.full_clean()
        item.save()
    for code, row in features.items():
        item, _ = ProductFeature.objects.get_or_create(
            code=code, defaults={"module_id": ProductModule.objects.get(code=row["module"]).pk}
        )
        if item.module.code != row["module"]:
            raise ValueError("An existing feature cannot change modules.")
        item.label = row["label"]
        item.dependencies = row.get("dependencies", [])
        item.permissions = row.get("permissions", [])
        item.is_active = True
        item.full_clean()
        item.save()
    ProductFeature.objects.exclude(code__in=features).update(is_active=False)
    ProductModule.objects.exclude(code__in=modules).update(is_active=False)
    AuditWriter.write(
        category="CAPABILITIES",
        action="PUBLISH",
        actor_user=actor,
        metadata={"modules": sorted(modules), "features": sorted(features)},
    )


@transaction.atomic
def configure_tenant(tenant_id, *, modules, features, actor):
    _require_admin(actor)
    _lock_catalog()
    tenant = Tenant.objects.select_for_update().get(public_id=tenant_id, status=TenantStatus.ACTIVE)
    registry = _registry(
        ProductModule.objects.filter(is_active=True),
        ProductFeature.objects.filter(is_active=True, module__is_active=True).select_related(
            "module"
        ),
    )
    selected_modules, selected_features = registry.validate_configuration(
        code_list(modules), code_list(features)
    )
    config, _ = TenantCapabilityConfiguration.objects.update_or_create(
        tenant=tenant,
        defaults={"modules": sorted(selected_modules), "features": sorted(selected_features)},
    )
    AuditWriter.write(
        category="CAPABILITIES",
        action="CONFIGURE_TENANT",
        actor_user=actor,
        object_id=str(config.public_id),
        metadata={"tenant_id": str(tenant.public_id)},
    )
    return config


def tenant_capabilities(tenant):
    if tenant.status != TenantStatus.ACTIVE:
        return frozenset(), frozenset()
    config = TenantCapabilityConfiguration.objects.filter(tenant=tenant).first()
    if config is None:
        return frozenset(), frozenset()
    return frozenset(config.modules), frozenset(config.features)
