from config.admin import ReadOnlyModelAdmin
from django.contrib import admin

from .models import (
    CalculationRun,
    ContractMeter,
    DerivedMetric,
    DerivedMetricFormula,
    DerivedMetricValue,
    EmissionFactor,
    EmissionInventoryResult,
    EmissionInventoryRevision,
    FormulaVariable,
    FormulaVariableBinding,
    ReferenceQuantity,
    ReferenceQuantityValue,
    TariffPlan,
    TariffRule,
    UtilityContract,
)

for model in (
    UtilityContract,
    ContractMeter,
    TariffPlan,
    TariffRule,
    EmissionFactor,
    ReferenceQuantity,
    ReferenceQuantityValue,
    DerivedMetric,
    DerivedMetricFormula,
    FormulaVariable,
    FormulaVariableBinding,
    CalculationRun,
    DerivedMetricValue,
):
    admin.site.register(model)


@admin.register(EmissionInventoryRevision)
class EmissionInventoryAdmin(ReadOnlyModelAdmin):
    list_display = ("code", "version", "organization", "created_at")
    list_filter = ("organization",)
    search_fields = ("code",)


@admin.register(EmissionInventoryResult)
class EmissionResultAdmin(ReadOnlyModelAdmin):
    list_display = ("public_id", "inventory", "period_start", "period_end")
    list_filter = ("period_end",)
