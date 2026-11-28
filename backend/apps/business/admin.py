from django.contrib import admin

from .models import (
    CalculationRun,
    ContractMeter,
    DerivedMetric,
    DerivedMetricFormula,
    DerivedMetricValue,
    EmissionFactor,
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
